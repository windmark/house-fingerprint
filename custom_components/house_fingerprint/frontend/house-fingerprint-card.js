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
    .soft { color: var(--secondary-text-color, #666); font-size: 0.92em; }
    .top { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
    .big { font-size: 2.2em; font-weight: 500; line-height: 1.15;
      font-variant-numeric: tabular-nums; }
    .big small { font-size: 0.45em; font-weight: 400;
      color: var(--secondary-text-color, #666); }
    summary { display: flex; align-items: center; gap: 8px; cursor: pointer;
      min-height: 48px; list-style: none; }
    summary::-webkit-details-marker { display: none; }
    summary::after { content: ""; flex: none; width: 7px; height: 7px;
      margin: -4px 4px 0 2px; transform: rotate(45deg);
      border: solid var(--secondary-text-color, #666); border-width: 0 2px 2px 0; }
    details[open] > summary::after { transform: rotate(225deg); margin-top: 4px; }
    summary > :first-child { flex: 1; }
    .row { margin: 0; border-top: 1px solid var(--divider-color, #ddd); }
    .row > div { padding-bottom: 14px; }
    .tile { margin: 14px 0; padding: 4px 12px; border-radius: 10px;
      background: color-mix(in srgb, var(--primary-color, #03a9f4) 14%, transparent); }
    .tile b { display: block; font-size: 1.25em; font-weight: 500; }
    .tile p { padding-bottom: 10px; }
    .scale { position: relative; margin-top: 4px; }
    input[type="range"] { display: block; width: calc(100% - 96px + 20px);
      margin: 0 0 0 86px; height: 32px; accent-color: var(--primary-color, #03a9f4); }
    .room { display: flex; align-items: center; width: 100%; height: 40px; padding: 0;
      background: none; color: inherit; text-align: left; border-radius: 4px; }
    .room > span:first-child { flex: none; width: 96px; padding-right: 6px;
      box-sizing: border-box; font-size: 0.92em; line-height: 1.15;
      overflow-wrap: anywhere; }
    .track { flex: 1; position: relative; height: 40px; }
    .track::before { content: ""; position: absolute; inset: 20px 0 auto;
      height: 1px; background: var(--divider-color, #ccc); }
    .track i { position: absolute; inset: 0 auto; width: 2px; margin-left: -1px;
      background: var(--primary-color, #03a9f4); }
    .track b { position: absolute; top: 8px; transform: translateX(-50%);
      padding: 0 8px; border-radius: 12px; font-size: 0.88em; font-weight: 500;
      line-height: 24px; color: #fff; background: #2e7d32; white-space: nowrap; }
    .track b.cold { background: #c62828; }
    .track b.out { background: #6b6b6b; }
    .track:has(em)::before { display: none; }
    .track em { font-style: normal; line-height: 40px; }
    .more { padding: 2px 0 10px 96px; }
    .note { margin-top: 10px; }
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

  const degrees = (t) => `${num(t, t % 1 ? 1 : 0)} °C`;
  const measured = (room) => room.needed_flow !== undefined;

  // How far a room stays below the wanted temperature. Less than half a degree
  // says nothing, as the needed water is only known to some degrees.
  const shortBy = (room, flow, outdoor) =>
    room.target - roomAt(room.ratio, flow, outdoor, room.half_spread);
  const isCold = (room, flow, outdoor) =>
    measured(room) && shortBy(room, flow, outdoor) >= 0.5;

  // Where the scale of the rooms begins and ends
  const scaleOf = (r, flow) => {
    const all = r.rooms.filter(measured).map((x) => x.needed_flow);
    all.push(flow, r.test.current ?? flow, r.goal_flow ?? flow);
    return [Math.floor(Math.min(...all)) - 5, Math.ceil(Math.max(...all)) + 4];
  };

  const roomMore = (room, flow, outdoor) => {
    const lines = [];
    if (measured(room)) {
      const short = shortBy(room, flow, outdoor);
      const digits = short >= 0.5 ? 1 : 0;
      lines.push(
        `On a ${num(outdoor)} °C day with ${num(
          flow,
        )} °C water in the radiators, this room gets about ${num(
          room.target - short,
          digits,
        )} °C. ${
          short >= 0.5
            ? `You want ${degrees(room.target)}.`
            : short > -0.5
              ? "That is what you want."
              : `That is more than the ${degrees(room.target)} you want.`
        }`,
        Math.abs(short) < 0.5
          ? `The needed water is only known to ± ${num(
              room.needed_flow_error,
            )} °C.`
          : `For ${degrees(room.target)}, the water needs ${
              room.held_back ? "at most " : ""
            }${num(room.needed_flow)} °C (±\u00a0${num(
              room.needed_flow_error,
            )}).`,
      );
      const factor = radiatorFactor(room, flow, outdoor);
      if (isCold(room, flow, outdoor) && factor <= 5)
        lines.push(`Or a radiator ${num(factor, 1)}\u00a0×\u00a0as strong.`);
      if (room.held_back)
        lines.push("Its valve or the water did not follow the heating curve.");
      if (room.outdated) lines.push("Measured before the last change.");
    } else if (skipped(room)) lines.push(`Skipped: ${skipped(room)}.`);
    if (!room.counts) lines.push("Not counted for the house.");
    return lines.join("<br>");
  };

  const roomRow = (room, flow, outdoor, [low, high], open) => {
    const at = (t) => ((t - low) / (high - low)) * 100;
    const need = Math.round(room.needed_flow);
    const state = !room.counts
      ? "out"
      : isCold(room, flow, outdoor)
        ? "cold"
        : "";
    const chip = measured(room)
      ? `<i style="left:${at(flow)}%"></i><b class="${state}" style="left:${at(
          need,
        )}%">${room.held_back ? "≤ " : ""}${need}°</b>`
      : `<em class="soft">${Math.min(room.nights, room.nights_needed)} of ${
          room.nights_needed
        } nights</em>`;
    const says = measured(room)
      ? `needs ${need} °C water, ${
          isCold(room, flow, outdoor) ? "too cold" : "warm enough"
        }`
      : `${Math.min(room.nights, room.nights_needed)} of ${
          room.nights_needed
        } nights`;
    return `<button type="button" class="room" data-room="${esc(
      room.id,
    )}" aria-expanded="${open}" aria-label="${esc(room.name)}: ${says}">
      <span>${esc(
        room.name,
      )}</span><span class="track">${chip}</span></button>${
        open ? `<p class="soft more">${roomMore(room, flow, outdoor)}</p>` : ""
      }`;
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
      `<p class="soft">Do you plan new windows or a heat pump?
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
            )}</span></div></div>${h.outdated ? progress : ""}${
              h.pump ? `<p class="soft note">${esc(h.pump.text)}</p>` : ""
            }`;
    if (h.has_meter && !h.readings.length) return facts;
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
    return `${facts}${form}
      <p class="error" role="alert" hidden></p>${
        list &&
        `<details class="readings" ${listOpen ? "open" : ""}><summary>${plural(
          h.readings.length,
          "reading",
        )}, last on ${dateText(h.readings.at(-1).time)}</summary>
        <p class="soft">Tap a reading to change it.</p><ul>${list}</ul></details>`
      }`;
  };

  // What the boiler did in the last days
  const boilerPart = (b) => {
    if (b.gas === undefined)
      return `<p class="soft">This starts after one day of data.</p>`;
    const fact = (value, text) =>
      `<div><b>${value}</b><span class="soft">${text}</span></div>`;
    const facts = [fact(`${num(b.gas, 1)} m³`, "gas a day")];
    if (b.hot_water !== null)
      facts.push(fact(`${num(b.hot_water * 100)} %`, "for hot water"));
    if (b.efficiency !== null)
      facts.push(
        fact(
          `${num(b.efficiency * 100)} %`,
          `efficiency, ± ${num(b.efficiency_error * 100)}`,
        ),
      );
    const lines = [
      b.calibrated
        ? `Compared with your gas meter, ± ${num(
            b.calibration_error * 100,
            1,
          )} %.`
        : "The boiler counts this itself. Two readings of the gas meter, a week apart, make it exact.",
    ];
    if (b.efficiency !== null)
      lines.push(
        `The efficiency is estimated: the water comes back with ${num(
          b.back,
        )} °C. The cooler it is, the more heat the boiler gets out of the gas.`,
      );
    return `<div class="facts">${facts.join("")}</div>
      <p class="soft note">${lines.join("<br>")}</p>`;
  };

  // The one thing to do with the heating curve, in a few words
  const adviceTile = (r, open) => {
    const t = r.test;
    const now = `${num(t.current ?? 0)}°`;
    const got = `${num(t.temperature ?? 0, 1)}°`;
    const [title, line] = t.text
      ? {
          lower: [`Try ${num(t.flow)}°`, `${t.room}: about ${got} at night`],
          raise: [
            `Raise to ${num(t.flow)}°`,
            `${t.room} has ${got}, you want ${num(
              t.target,
              t.target % 1 ? 1 : 0,
            )}°`,
          ],
          limit: [`Stay at ${now}`, `${t.room} is at its limit`],
          goal: [`Stay at ${now}`, "Your goal is reached"],
          mild: [`Stay at ${now}`, "Too mild outside to test"],
          wait: [
            t.current ? `Stay at ${now}` : "Leave the curve",
            `${t.nights} of 3 nights measured`,
          ],
        }[t.advice]
      : [
          { no_water: "Water unknown", no_data: "Sensor silent" }[r.status] ??
            "Measuring",
          r.detail,
        ];
    return `<details class="tile" data-row="advice"${open ? " open" : ""}>
      <summary><span><b>${esc(title)}</b>${esc(line)}</span></summary>
      <p class="soft">${esc(
        t.text ??
          (r.knows_flow
            ? ""
            : "Do this in the settings of House Fingerprint. Past nights count too."),
      )}</p></details>`;
  };

  class HouseFingerprintCard extends HTMLElement {
    static roomAt = roomAt;
    static radiatorFactor = radiatorFactor;
    static isCold = isCold;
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

    // The rows that a person has opened
    _open = new Set();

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
      const outside = `${num(r.design_temperature)} °C`;
      const counted = r.rooms.filter((x) => x.counts);
      const now = r.test.current ?? r.curve?.design_flow;
      this._flow = Math.round(
        this._picked ?? r.goal_flow ?? now ?? r.needed_flow ?? 0,
      );
      this._scale = scaleOf(r, this._flow);
      const onSlider = root.activeElement?.id === "flow";
      const limit = r.rooms.find((x) => x.id === r.limiting_room_id);
      const row = (key, title, state, content) =>
        `<details class="row" data-row="${key}"${
          this._open.has(key) ? " open" : ""
        }><summary><span>${title}</span><span class="soft">${state}</span></summary>
          <div>${content}</div></details>`;

      const top = limit
        ? `<div class="top">${
            now === undefined || now === null
              ? ""
              : `<div><div class="soft">Curve now</div>
                <div class="big">${num(now)}°</div></div>`
          }<div><div class="soft">Needed at ${outside}</div>
            <div class="big">${num(r.needed_flow)}°
              <small>± ${num(r.needed_flow_error)}</small></div></div></div>`
        : "";
      const [low, high] = this._scale;
      const rooms = `${
        limit
          ? `<p class="soft">Water that each room needs at ${outside} outside.</p>
          <p class="soft"><output for="flow"></output></p>
          <div class="scale"><input id="flow" type="range" min="${low}" max="${high}"
            step="1" value="${this._flow}" aria-label="Water temperature"></div>`
          : ""
      }<div class="rooms"></div>${
        r.has_water_sensor && r.curve
          ? `<p class="soft note">The water still comes from the heating curve. Your sensors take its place after ${
              r.rooms[0]?.nights_needed ?? 10
            } good nights, ${r.sensor_nights} so far.</p>`
          : ""
      }${
        limit
          ? `<p class="soft note">${esc(limit.name)}: ${plural(
              limit.fit_nights,
              "night",
            )}, the coldest day at ${num(limit.coldest_night)} °C${
              limit.outdated ? ", before the last change" : ""
            }.</p>`
          : ""
      }`;
      const h = r.house;
      const steps = r.next_steps.map((s) => `<li>${esc(s)}</li>`).join("");

      root.innerHTML = `<style>${STYLE}</style><ha-card>
        ${this._config.title ? `<h2>${esc(this._config.title)}</h2>` : ""}
        ${top}${adviceTile(r, this._open.has("advice"))}
        ${row(
          "rooms",
          "Rooms",
          `${counted.filter(measured).length} of ${counted.length} measured`,
          rooms,
        )}
        ${
          this._config.show_house === false
            ? ""
            : row(
                "house",
                "Whole house",
                h.heat_load === undefined || h.outdated
                  ? `${Math.min(h.periods, h.periods_needed)} of ${
                      h.periods_needed
                    } weeks`
                  : `${num(h.heat_load, 1)} kW`,
                housePart(r, this._edited, this._listOpen),
              )
        }
        ${
          r.boiler
            ? row(
                "boiler",
                "Boiler",
                r.boiler.gas === undefined
                  ? ""
                  : `${num(r.boiler.gas, 1)} m³ a day`,
                boilerPart(r.boiler),
              )
            : ""
        }
        ${row(
          "changes",
          "Before and after",
          r.changes.length ? plural(r.changes.length, "change") : "",
          changesPart(r),
        )}
        ${
          steps
            ? row(
                "steps",
                "To do",
                r.next_steps.length,
                `<ul class="steps">${steps}</ul>`,
              )
            : ""
        }
        ${row(
          "summary",
          "Summary to send",
          "",
          `<textarea readonly aria-label="Summary">${esc(r.summary)}</textarea>
          <button type="button" class="copy">Copy</button>`,
        )}
      </ha-card>`;
      this._drawRooms();
      // The calendar icon of the date field follows the theme, not the system.
      root.host.style.colorScheme = this._hass.themes?.darkMode
        ? "dark"
        : "light";
      root.querySelectorAll("details[data-row]").forEach((d) =>
        d.addEventListener("toggle", () => {
          if (d.open) this._open.add(d.dataset.row);
          else this._open.delete(d.dataset.row);
        }),
      );
      root.querySelector(".rooms").addEventListener("click", (event) => {
        const id = event.target.closest(".room")?.dataset.room;
        if (!id) return;
        this._room = this._room === id ? undefined : id;
        this._drawRooms();
        root.querySelector(`.room[data-room="${CSS.escape(id)}"]`).focus();
      });
      const slider = root.querySelector("#flow");
      slider?.addEventListener("input", () => {
        this._sliding = true;
        this._flow = this._picked = Number(slider.value);
        this._drawRooms();
      });
      slider?.addEventListener("change", () => (this._sliding = false));
      if (onSlider) slider?.focus();
      this._bindReadings(root);
      this._bindSummary(root);
    }

    _bindSummary(root) {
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
      const root = this.shadowRoot;
      const need = (x) => x.needed_flow ?? -1;
      const cold = r.rooms.filter(
        (x) => x.counts && isCold(x, this._flow, r.design_temperature),
      ).length;
      const output = root.querySelector("output");
      if (output)
        output.innerHTML = `<b>${num(this._flow)} °C water</b>: ${
          cold ? `too cold for ${plural(cold, "room")}` : "enough for all"
        }`;
      root.querySelector(".rooms").innerHTML = [...r.rooms]
        .sort((a, b) => need(b) - need(a))
        .map((x) =>
          roomRow(
            x,
            this._flow,
            r.design_temperature,
            this._scale,
            x.id === this._room,
          ),
        )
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
