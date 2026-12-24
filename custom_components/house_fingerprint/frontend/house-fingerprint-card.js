/* House Fingerprint card: the needed flow temperature, every room at a flow
   temperature that you pick, what each change did, and the gas meter.
   Everything comes from the get_results action. No build step. */
(() => {
  "use strict";
  const DOMAIN = "house_fingerprint";
  const REFRESH_MS = 10 * 60e3;
  const RETRY_MS = 5e3;
  // The same balance as core.py; tests/test_card.py holds the two together.
  const EXPONENT = 1.3;
  const FREE_HEAT = 2;

  const roomAt = (ratio, flow, outdoor, halfSpread) => {
    const water = flow - halfSpread;
    let low = Math.min(outdoor, water);
    let high = water;
    for (let i = 0; i < 40; i++) {
      const room = (low + high) / 2;
      if (ratio * (water - room) ** EXPONENT > room - outdoor - FREE_HEAT)
        low = room;
      else high = room;
    }
    return low;
  };

  // How many times larger the radiator must be to hold the target at this flow
  const radiatorFactor = (room, flow, outdoor) => {
    const lift = flow - room.half_spread - room.target;
    return lift > 0
      ? (room.target - outdoor - FREE_HEAT) / room.ratio / lift ** EXPONENT
      : Infinity;
  };

  const esc = (text) =>
    String(text).replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
  const num = (value, digits = 0) => {
    const text = Math.abs(value).toFixed(digits);
    return value < 0 && Number(text) !== 0 ? `−${text}` : text;
  };
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  const STYLE = `
    :host { display: block; }
    ha-card { padding: 16px; display: block; }
    h2 { font-size: 1.15em; font-weight: 500; margin: 0 0 12px; }
    h3 { font-size: 1em; font-weight: 500; margin: 0 0 6px; }
    p { margin: 0; line-height: 1.45; }
    section + section { margin-top: 18px; padding-top: 16px;
      border-top: 1px solid var(--divider-color, #ddd); }
    .note { margin-top: 10px; }
    .rooms { margin-top: 6px; }
    .soft { color: var(--secondary-text-color, #666); font-size: 0.92em; }
    .big { font-size: 2.6em; font-weight: 500; line-height: 1.1; margin: 2px 0 4px;
      font-variant-numeric: tabular-nums; }
    .big small { font-size: 0.42em; font-weight: 400;
      color: var(--secondary-text-color, #666); }
    label.slide { display: flex; justify-content: space-between; gap: 12px;
      align-items: baseline; }
    output { font-weight: 500; font-size: 1.25em; white-space: nowrap;
      font-variant-numeric: tabular-nums; }
    input[type="range"] { width: 100%; height: 32px; margin: 2px 0 6px;
      accent-color: var(--primary-color, #03a9f4); }
    .room { display: grid; grid-template-columns: minmax(0, 1fr) auto;
      gap: 2px 12px; padding: 7px 0; }
    .room b { font-weight: 500; font-variant-numeric: tabular-nums; }
    .room .soft { grid-column: 1 / -1; }
    .bar { grid-column: 1 / -1; position: relative; height: 6px; border-radius: 3px;
      background: var(--divider-color, #ddd); }
    .bar i { position: absolute; inset: 0 auto 0 0; border-radius: 3px;
      background: var(--success-color, #43a047); }
    .cold .bar i { background: var(--warning-color, #ffa600); }
    .bar u { position: absolute; top: -3px; width: 2px; height: 12px;
      background: var(--primary-text-color, #222); }
    ul { list-style: none; margin: 0; padding: 0; }
    li { display: flex; justify-content: space-between; gap: 12px; padding: 4px 0; }
    li span:last-child { text-align: right; }
    .steps { list-style: disc; padding-left: 20px; }
    .steps li { display: list-item; line-height: 1.45; }
    textarea { width: 100%; box-sizing: border-box; height: 220px; padding: 10px;
      font: 13px/1.4 monospace; border-radius: 8px; margin: 4px 0 8px;
      border: 1px solid var(--divider-color, #ccc); background: transparent;
      color: var(--primary-text-color, #222); }
    .facts { display: flex; gap: 28px; }
    .facts b { display: block; font-size: 1.5em; font-weight: 500; }
    form { display: grid; gap: 10px; margin-top: 10px; }
    form label { min-width: 0; font-size: 0.92em;
      color: var(--secondary-text-color, #666); }
    form input { display: block; width: 100%; box-sizing: border-box; font: inherit;
      font-size: 16px; height: 44px; padding: 0 10px; margin-top: 4px;
      border-radius: 8px; border: 1px solid var(--divider-color, #ccc);
      background: transparent; color: var(--primary-text-color, #222); }
    button { font: inherit; height: 44px; padding: 0 18px; border: 0;
      border-radius: 8px; cursor: pointer;
      background: var(--primary-color, #03a9f4);
      color: var(--text-primary-color, #fff); }
    input[type="datetime-local"] { -webkit-appearance: none; appearance: none;
      text-align: left; }
    .buttons { display: flex; gap: 8px; }
    details { margin-top: 12px; }
    summary { min-height: 32px; cursor: pointer;
      color: var(--secondary-text-color, #666); }
    li:has(.edit) { padding: 0; }
    button.edit { display: flex; flex: 1; justify-content: space-between; }
    button.link { min-height: 44px; padding: 0 6px; background: none;
      color: var(--primary-color, #03a9f4); }
    .error { color: var(--error-color, #db4437); margin-top: 8px; }
    :focus-visible { outline: 2px solid var(--primary-color, #03a9f4);
      outline-offset: 2px; }`;

  const SKIPS = {
    valve_closed: "valve closed",
    unsteady: "temperature not steady",
    no_data: "no data",
    mild: "too mild outside",
    heating_off: "heating off",
  };
  const skipped = (room) =>
    Object.entries(room.skipped)
      .map(([reason, n]) => `${n} × ${SKIPS[reason] ?? esc(reason)}`)
      .join(", ");

  // A time as a datetime-local input wants it, in the time zone of the browser
  const localInput = (seconds) => {
    const d = new Date(seconds * 1000);
    return new Date(d - d.getTimezoneOffset() * 60e3)
      .toISOString()
      .slice(0, 16);
  };
  const dateText = (seconds) =>
    new Date(seconds * 1000).toLocaleDateString(undefined, {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  const reading = (value) =>
    value.toLocaleString(undefined, {
      maximumFractionDigits: 3,
      // A dot between thousands would be taken for a decimal point if typed.
      useGrouping: false,
    });

  // The bar runs from a cold room to a hot one.
  const LOW = 5;
  const HIGH = 25;
  const share = (t) =>
    Math.min(100, Math.max(0, ((t - LOW) / (HIGH - LOW)) * 100));

  const isCold = (room, flow, outdoor) =>
    roomAt(room.ratio, flow, outdoor, room.half_spread) < room.target - 0.25;

  const roomRow = (room, flow, outdoor) => {
    if (room.needed_flow === undefined) {
      return `<div class="room"><span>${esc(room.name)}</span>
        <span class="soft">${room.nights} of ${room.nights_needed} nights${
          room.counts ? "" : ". Not counted for the house"
        }</span>${
          skipped(room) && `<span class="soft">Skipped: ${skipped(room)}</span>`
        }</div>`;
    }
    const got = roomAt(room.ratio, flow, outdoor, room.half_spread);
    const cold = isCold(room, flow, outdoor);
    const factor = radiatorFactor(room, flow, outdoor);
    const larger =
      !cold || factor < 1.05 || factor > 5
        ? ""
        : `, or a radiator ${num(factor, 1)}\u00a0×\u00a0as strong`;
    return `<div class="room ${cold ? "cold" : ""}">
      <span>${esc(room.name)}</span><b>${num(got, 1)} °C</b>
      <div class="bar"><i style="width:${share(got)}%"></i>
        <u style="left:${share(room.target)}%"></u></div>
      <span class="soft">Needs ${room.held_back ? "at most " : ""}${num(
        room.needed_flow,
      )} ± ${num(room.needed_flow_error)} °C water for ${num(
        room.target,
        room.target % 1 ? 1 : 0,
      )} °C${larger}${
        room.outdated ? ". Measured before the last change" : ""
      }${room.counts ? "" : ". Not counted for the house"}</span></div>`;
  };

  const percent = (x) =>
    `${num(Math.abs(x * 100))} % ${x < 0 ? "less" : "more"}`;

  // what: the heat that a room loses, or that the house needs
  const effect = (c, what) => {
    if (c.heat_loss === null)
      return `<span class="soft">Waiting for similar weather</span>`;
    const flow =
      c.flow_before === null || !(c.clear || c.changed_room)
        ? ""
        : `${num(c.flow_before)} → ${num(c.flow_after)} °C water`;
    // With another radiator, the balance no longer tells the heat loss alone.
    if (c.changed_room)
      return `<span>${flow}<br><span class="soft">Heat loss unknown: the radiator or valve changed</span></span>`;
    if (!c.clear)
      return `<span>Cannot tell yet<br><span class="soft">between ${percent(
        Math.max(-1, c.heat_loss - c.error),
      )} and ${percent(c.heat_loss + c.error)}</span></span>`;
    return `<span>${percent(c.heat_loss)} ${what}<br><span class="soft">± ${num(
      c.error * 100,
    )} %${flow && `, ${flow}`}</span></span>`;
  };

  // Why a finished change has no result yet, or never will
  const waitingFor = (r, c) => {
    const needed = r.rooms[0]?.nights_needed ?? 10;
    const nights = Math.max(0, ...r.rooms.map((x) => x.nights));
    const weeks = r.house.periods_needed;
    const lines = [
      c.nights_before < needed
        ? `Rooms: no comparison, because less than ${needed} nights before it had a known water temperature.`
        : `Rooms: ${Math.min(
            nights,
            needed,
          )} of ${needed} cold nights after it.`,
      c.periods_before < weeks
        ? `Whole house: no comparison, because less than ${weeks} cold gas or meter periods were recorded before it.`
        : `Whole house: ${Math.min(
            r.house.periods,
            weeks,
          )} of ${weeks} cold weeks after it.`,
    ];
    const possible = c.nights_before >= needed || c.periods_before >= weeks;
    if (r.mild && possible) lines.push("This goes on when it gets cold.");
    return lines.join("<br>");
  };

  const changesPart = (r) => {
    const groups = new Map();
    const add = (name, c, what) => {
      const key = c.changes.join(" + ");
      if (!groups.has(key)) groups.set(key, []);
      groups
        .get(key)
        .push(`<li><span>${esc(name)}</span>${effect(c, what)}</li>`);
    };
    r.house.comparisons.forEach((c) => add("Whole house", c, "heat needed"));
    r.rooms.forEach((room) =>
      room.comparisons.forEach((c) => add(room.name, c, "heat lost")),
    );
    const seen = new Set(
      [r.house, ...r.rooms].flatMap((x) =>
        x.comparisons.flatMap((c) => c.changes),
      ),
    );
    let html = [...groups]
      .map(([name, rows]) => `<h3>${esc(name)}</h3><ul>${rows.join("")}</ul>`)
      .join("");
    const waiting = r.changes.filter((c) => !seen.has(c.name));
    html += waiting
      .map((c) => {
        const ready = r.rooms.filter((x) => x.nights >= x.nights_needed).length;
        const state = c.done
          ? waitingFor(r, c)
          : c.started
            ? "The work goes on. Nights do not count until it is done."
            : `Planned. The nights before it are recorded: ${ready} of ${plural(
                r.rooms.length,
                "room",
              )} ready.`;
        return `<h3>${esc(c.name)}</h3><p class="soft">${state}</p>`;
      })
      .join("");
    return (
      html ||
      `<h3>Before and after</h3><p class="soft">Do you plan new windows or a heat pump?
        Add it as a change in the settings of House Fingerprint. The nights before it can only be recorded before the work starts.</p>`
    );
  };

  // edited: the time of the saved reading that is in the form
  const housePart = (r, edited, listOpen) => {
    const h = r.house;
    const progress = `<p class="soft">${Math.min(
      h.periods,
      h.periods_needed,
    )} of ${h.periods_needed} cold weeks${
      r.changes.some((c) => c.done) ? " since the last change" : ""
    }${
      h.periods > 1
        ? `. The mildest and the coldest are ${num(h.spread, 1)} K apart, ${num(
            h.spread_needed,
          )} K is enough`
        : ""
    }.</p>`;
    const facts =
      h.heat_loss === undefined
        ? `<p class="soft">${
            h.has_meter
              ? "Collecting mild and cold weeks from your meter."
              : "Type in the gas meter about once a week. From mild and cold weeks, you see what the whole house loses."
          }</p>${progress}`
        : `<div class="facts"><div><b>${num(h.heat_loss)} W/K</b>
            <span class="soft">heat loss${
              h.outdated ? " before the last change" : ""
            }, ± ${num(h.heat_loss_error)}</span></div>
            <div><b>${num(h.heat_load, 1)} kW</b><span class="soft">at ${num(
              r.design_temperature,
            )} °C with hot water, ± ${num(
              h.heat_load_error,
              1,
            )}</span></div></div>${h.outdated ? progress : ""}`;
    if (h.has_meter && !h.readings.length)
      return `<h3>Whole house</h3>${facts}`;
    const current = h.readings.find((x) => x.time === edited);
    const now = localInput(Date.now() / 1000);
    const form = `<form><label>Gas meter in m³
        <input name="value" inputmode="decimal" autocomplete="off" required
          value="${current ? current.value : ""}"></label>
      <label>Read on
        <input name="time" type="datetime-local" required
          value="${current ? localInput(current.time) : now}"></label>
      <div class="buttons"><button>${
        current ? "Save change" : "Save"
      }</button>${
        current
          ? `<button type="button" class="link cancel">Cancel</button>
            <button type="button" class="link remove">Remove</button>`
          : ""
      }</div></form>`;
    const list = [...h.readings]
      .reverse()
      .map(
        (x) => `<li><button type="button" class="link edit" data-time="${
          x.time
        }"
          aria-label="Change ${reading(x.value)} m³ on ${dateText(x.time)}"
          ><span>${dateText(x.time)}</span><span>${reading(
            x.value,
          )} m³</span></button></li>`,
      )
      .join("");
    return `<h3>Whole house</h3>${facts}${form}
      <p class="error" role="alert" hidden></p>${
        list &&
        `<details class="readings" ${listOpen ? "open" : ""}><summary>${plural(
          h.readings.length,
          "reading",
        )}, last on ${dateText(h.readings.at(-1).time)}</summary>
        <p class="soft">Tap a reading to change it.</p><ul>${list}</ul></details>`
      }`;
  };

  // What only a person can do, and a small test with cooler water
  const nextPart = (r) => {
    const steps = r.next_steps.map((s) => `<li>${esc(s)}</li>`).join("");
    return (
      (r.test.text
        ? `<section><h3>Heating curve</h3><p>${esc(r.test.text)}</p></section>`
        : "") +
      (steps
        ? `<section><h3>What to do next</h3><ul class="steps">${steps}</ul></section>`
        : "")
    );
  };

  class HouseFingerprintCard extends HTMLElement {
    static roomAt = roomAt;
    static radiatorFactor = radiatorFactor;
    static getStubConfig = () => ({});
    static getConfigForm = () => ({
      schema: [
        { name: "title", selector: { text: {} } },
        {
          name: "flow",
          selector: { number: { min: 30, max: 75, unit_of_measurement: "°C" } },
        },
        { name: "show_house", default: true, selector: { boolean: {} } },
      ],
      computeLabel: (s) =>
        ({
          title: "Title",
          flow: "Flow temperature to start from",
          show_house: "Show the whole house and the gas meter",
        })[s.name],
    });

    setConfig(config) {
      this._config = config;
      // Follows the result until a person moves the slider.
      this._picked =
        config.flow === undefined ? undefined : Number(config.flow);
      if (this._report) this._draw();
    }

    set hass(hass) {
      const first = !this._hass;
      this._hass = hass;
      if (first && this.isConnected) this._load();
    }

    connectedCallback() {
      if (!this.shadowRoot) {
        this.attachShadow({ mode: "open" });
        this._message("Loading …");
      }
      if (this._hass) this._load();
      this._timer = setInterval(() => this._load(), REFRESH_MS);
    }

    disconnectedCallback() {
      clearInterval(this._timer);
      clearTimeout(this._retry);
    }

    getCardSize() {
      return 8;
    }

    async _load() {
      try {
        const answer = await this._hass.connection.sendMessagePromise({
          type: "call_service",
          domain: DOMAIN,
          service: "get_results",
          service_data: {},
          return_response: true,
        });
        this._report = answer.response;
        // A person who types a reading or moves the slider is not disturbed.
        const editing = this._dirty || this._edited !== undefined;
        const inForm = this.shadowRoot.activeElement?.closest("form");
        if (!editing && !inForm && !this._sliding) this._draw();
      } catch (error) {
        if (this._report) return;
        this._message(error.message || "No answer");
        // For example while Home Assistant starts
        clearTimeout(this._retry);
        this._retry = setTimeout(() => this._load(), RETRY_MS);
      }
    }

    _message(text) {
      this.shadowRoot.innerHTML = `<style>${STYLE}</style>
        <ha-card><p class="soft">${esc(text)}</p></ha-card>`;
    }

    _draw() {
      const r = this._report;
      const root = this.shadowRoot;
      if (!root) return;
      const cold = `${num(r.design_temperature)} °C`;
      const known = r.rooms.filter((x) => x.needed_flow !== undefined);
      this._flow = Math.round(
        this._picked ?? r.goal_flow ?? r.needed_flow ?? 0,
      );
      const limit = known.find((x) => x.id === r.limiting_room_id);
      const onSlider = root.activeElement?.id === "flow";

      const counted = r.rooms.filter((x) => x.counts);
      const measured = counted.filter((x) => x.needed_flow !== undefined);
      const open = counted.length - measured.length;
      const head = limit
        ? `<p>On a ${cold} day, your house needs</p>
          <div class="big">${num(r.needed_flow)} °C <small>water, ± ${num(
            r.needed_flow_error,
          )}</small></div>
          <p>${esc(limit.name)} sets this.${
            limit.held_back
              ? " It may do with less: the valve of this room seems to hold back, or the water is cooler than the heating curve says."
              : ""
          }</p>
          ${
            open
              ? `<p>${measured.length} of ${plural(
                  counted.length,
                  "room",
                )} measured. Another one can need more.</p>`
              : ""
          }
          <p class="soft">From ${plural(
            limit.fit_nights,
            "night",
          )}, the coldest day at ${num(limit.coldest_night, 1)} °C${
            limit.outdated ? ", all before the last change" : ""
          }.</p>`
        : `<p>${esc(r.detail)}</p><p class="soft">${
            r.knows_flow
              ? r.curve
                ? "Only nights after the day that you entered for the heating curve count."
                : ""
              : "Do this in the settings of House Fingerprint. Past nights count too."
          }</p>`;

      const rooms = known.length
        ? `<label class="slide" for="flow"><span>Water on a ${cold} day</span>
            <output for="flow">${num(this._flow)} °C</output></label>
          <input id="flow" type="range" min="${Math.min(30, this._flow)}"
            max="${Math.max(75, this._flow)}" step="1" value="${
              this._flow
            }"><p class="soft sum"></p><div class="rooms"></div>`
        : `<div class="rooms"></div>`;

      root.innerHTML = `<style>${STYLE}</style><ha-card>
        ${this._config.title ? `<h2>${esc(this._config.title)}</h2>` : ""}
        <section>${head}</section>
        <section>${rooms}</section>
        ${nextPart(r)}
        <section>${changesPart(r)}</section>
        ${
          this._config.show_house === false
            ? ""
            : `<section>${housePart(r, this._edited, this._listOpen)}</section>`
        }
        <section><details class="summary"${this._summaryOpen ? " open" : ""}>
          <summary>Summary to send or keep</summary>
          <textarea readonly aria-label="Summary">${esc(r.summary)}</textarea>
          <button type="button" class="copy">Copy</button></details></section>
      </ha-card>`;
      this._drawRooms();
      // The calendar icon of the date field follows the theme, not the system.
      root.host.style.colorScheme = this._hass.themes?.darkMode
        ? "dark"
        : "light";
      const slider = root.querySelector("#flow");
      slider?.addEventListener("input", () => {
        this._sliding = true;
        this._flow = this._picked = Number(slider.value);
        root.querySelector("output").textContent = `${num(this._flow)} °C`;
        this._drawRooms();
      });
      slider?.addEventListener("change", () => (this._sliding = false));
      if (onSlider) slider?.focus();
      this._bindReadings(root);
      this._bindSummary(root);
    }

    _bindSummary(root) {
      root.querySelector(".summary").addEventListener("toggle", (event) => {
        this._summaryOpen = event.target.open;
      });
      const button = root.querySelector(".copy");
      button.addEventListener("click", async () => {
        const text = root.querySelector("textarea");
        text.focus();
        text.select();
        let copied = false;
        try {
          await navigator.clipboard.writeText(text.value);
          copied = true;
        } catch {
          // Without https there is no clipboard, but the old way works.
          copied = document.execCommand("copy");
        }
        button.textContent = copied ? "Copied" : "Select the text and copy it";
      });
    }

    _bindReadings(root) {
      const form = root.querySelector("form");
      if (!form) return;
      // What a person has typed stays until it is saved or cancelled.
      this._dirty = false;
      form.addEventListener("input", () => (this._dirty = true));
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        this._save(form);
      });
      const edit = (time) => {
        this._edited = time;
        this._draw();
        const next = this.shadowRoot.querySelector("form");
        next.scrollIntoView?.({ block: "nearest" });
        if (time !== undefined) next.elements.value.focus();
      };
      root
        .querySelector("details.readings")
        ?.addEventListener("toggle", (event) => {
          this._listOpen = event.target.open;
        });
      root
        .querySelectorAll(".edit")
        .forEach((b) =>
          b.addEventListener("click", () => edit(Number(b.dataset.time))),
        );
      root.querySelector(".cancel")?.addEventListener("click", () => edit());
      root.querySelector(".remove")?.addEventListener("click", () => {
        this._act("remove_meter_reading", {
          time: this._iso(this._edited * 1000),
        });
      });
    }

    _iso(time) {
      return new Date(time).toISOString();
    }

    _drawRooms() {
      const r = this._report;
      const need = (x) => x.needed_flow ?? -1;
      const known = r.rooms.filter(
        (x) => x.counts && x.needed_flow !== undefined,
      );
      const cold = known.filter((x) =>
        isCold(x, this._flow, r.design_temperature),
      ).length;
      const sum = this.shadowRoot.querySelector(".sum");
      if (sum)
        sum.textContent = cold
          ? `${cold} of ${plural(known.length, "room")} stay too cold.`
          : "Warm enough for every measured room.";
      this.shadowRoot.querySelector(".rooms").innerHTML = [...r.rooms]
        .sort((a, b) => need(b) - need(a))
        .map((room) => roomRow(room, this._flow, r.design_temperature))
        .join("");
    }

    async _save(form) {
      const { value, time } = form.elements;
      const text = value.value.trim().replace(",", ".");
      if (!/^\d+(\.\d+)?$/.test(text))
        return this._fail("Type a number like 5123.4");
      const data = { value: Number(text) };
      // Left as it was, the time is now, also if the card was open for hours.
      if (time.value !== time.defaultValue || this._edited !== undefined)
        data.time = this._iso(time.value);
      if (this._edited !== undefined)
        data.replaces = this._iso(this._edited * 1000);
      await this._act("add_meter_reading", data);
    }

    async _act(action, data) {
      this.shadowRoot.querySelector(".error").hidden = true;
      try {
        await this._hass.callService(DOMAIN, action, data, undefined, false);
      } catch (error) {
        this._fail(error.message || String(error));
        return;
      }
      this._edited = undefined;
      this._dirty = false;
      this.shadowRoot.activeElement?.blur();
      await this._load();
    }

    _fail(text) {
      const error = this.shadowRoot.querySelector(".error");
      error.textContent = text;
      error.hidden = false;
    }
  }

  customElements.define("house-fingerprint-card", HouseFingerprintCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "house-fingerprint-card",
    name: "House Fingerprint",
    description: "The heat each room needs, and what a renovation changed.",
    documentationURL: "https://github.com/windmark/house-fingerprint",
  });
})();
