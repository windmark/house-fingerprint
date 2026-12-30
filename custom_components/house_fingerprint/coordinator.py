"""Reads the statistics and turns them into one report."""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from statistics import fmean
from types import MappingProxyType
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import CONF_NAME, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import core
from .advice import curve_text, next_steps, pump_text, summary
from .const import (
    CONF_BURNER,
    CONF_CHANGED_ROOMS,
    CONF_COUNTS,
    CONF_CURVE_SETTING,
    CONF_DEMAND,
    CONF_DESIGN,
    CONF_DESIGN_FLOW,
    CONF_END,
    CONF_FLOW,
    CONF_GAS_FACTOR,
    CONF_GOAL,
    CONF_HOT_WATER,
    CONF_METERS,
    CONF_NEW_HEATING,
    CONF_NIGHT_REDUCTION,
    CONF_OFFSET,
    CONF_OUTDOOR,
    CONF_PUMP,
    CONF_RETURN,
    CONF_SPREAD,
    CONF_START,
    CONF_TARGET,
    CONF_TEMPERATURE,
    DEFAULT_GAS_FACTOR,
    DEFAULT_SPREAD,
    DEFAULT_TARGET,
    DOMAIN,
    SUBENTRY_CHANGE,
    SUBENTRY_CURVE,
    SUBENTRY_ROOM,
)

_LOGGER = logging.getLogger(__name__)

type FingerprintConfigEntry = ConfigEntry[FingerprintCoordinator]
type Report = dict[str, Any]
type Readings = dict[int, float]

# Before any statistics: Home Assistant has kept them since 2021.
EVER = datetime(2020, 1, 1, tzinfo=UTC)
# A sensor without statistics for this long is gone, renamed or has no battery.
SILENT = timedelta(days=3)
SILENT_ISSUE = "silent_sensors"
# How far the entered curve and the one that the sensors show may differ, in K
SAME_CURVE = 1.5
# A setting outside this range is no flow temperature.
CURVE_RANGE = (25.0, 90.0)
BOILER_DAYS = timedelta(days=7)


def curve_title(data: Mapping[str, Any]) -> str:
    return f"{data[CONF_DESIGN_FLOW]:g} °C from {data[CONF_START]}"


def readings_store(
    hass: HomeAssistant, entry_id: str
) -> Store[dict[str, float | None]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.readings")


class FingerprintCoordinator(DataUpdateCoordinator[Report]):
    config_entry: FingerprintConfigEntry

    def __init__(self, hass: HomeAssistant, entry: FingerprintConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN)
        self._store = readings_store(hass, entry.entry_id)
        self.readings: Readings = {}

    async def _async_setup(self) -> None:
        stored = await self._store.async_load() or {}
        self.readings = {
            int(time): value
            for time, value in stored.items()
            # Before 0.8, an infinite value could be saved.
            if value is not None
        }

    async def async_save_readings(self, readings: Readings) -> None:
        self.readings = readings
        await self._store.async_save({str(t): v for t, v in readings.items()})
        await self.async_refresh()

    async def async_scheduled_refresh(self, _now: datetime) -> None:
        if not self.async_follow_curve():
            await self.async_refresh()

    @callback
    def async_follow_curve(self) -> bool:
        """Note a new heating curve if the setting at the controller has changed.
        True if so: the settings then changed, and everything loads again."""
        entity_id = self.config_entry.options.get(CONF_CURVE_SETTING)
        state = self.hass.states.get(entity_id) if entity_id else None
        try:
            setting = float(state.state) if state else 0.0
        except ValueError:
            return False
        if not CURVE_RANGE[0] <= setting <= CURVE_RANGE[1]:
            return False
        last = max(
            self._subentries(SUBENTRY_CURVE),
            key=lambda s: str(s.data[CONF_START]),
            default=None,
        )
        today = dt_util.now().date().isoformat()
        if last and (
            last.data[CONF_DESIGN_FLOW] == setting or last.data[CONF_START] > today
        ):
            return False
        kept = last.data if last else {CONF_SPREAD: DEFAULT_SPREAD, CONF_OFFSET: 0.0}
        data = {**kept, CONF_DESIGN_FLOW: setting, CONF_START: today}
        title = curve_title(data)
        entries = self.hass.config_entries
        if last and last.data[CONF_START] == today:
            return entries.async_update_subentry(
                self.config_entry, last, data=data, title=title
            )
        return entries.async_add_subentry(
            self.config_entry,
            ConfigSubentry(
                data=MappingProxyType(data),
                subentry_type=SUBENTRY_CURVE,
                title=title,
                unique_id=None,
            ),
        )

    async def _async_update_data(self) -> Report:
        report = await get_instance(self.hass).async_add_executor_job(
            self._report, dict(self.readings)
        )
        if report["silent_sensors"]:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                SILENT_ISSUE,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=SILENT_ISSUE,
                translation_placeholders={
                    "sensors": "\n".join(f"- `{e}`" for e in report["silent_sensors"])
                },
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, SILENT_ISSUE)
        return report

    def _subentries(self, kind: str) -> list[ConfigSubentry]:
        return [
            s for s in self.config_entry.subentries.values() if s.subentry_type == kind
        ]

    def _hourly(self, entity_ids: list[str]) -> dict[int, float]:
        """The hourly means. With more than one sensor, a later one took the
        place of the one before it."""
        rows = statistics_during_period(
            self.hass,
            EVER,
            None,
            set(entity_ids),
            "hour",
            {"temperature": UnitOfTemperature.CELSIUS},
            {"mean"},
        )
        return {
            int(row["start"]): mean
            for entity_id in entity_ids
            for row in rows.get(entity_id, [])
            if (mean := row.get("mean")) is not None
        }

    def _energy(self, entity_ids: list[str]) -> dict[int, float]:
        """What was counted in each hour, in kWh, by all of the sensors."""
        if not entity_ids:
            return {}
        rows = statistics_during_period(
            self.hass,
            EVER,
            None,
            set(entity_ids),
            "hour",
            {"energy": "kWh"},
            {"change"},
        )
        total: dict[int, float] = defaultdict(float)
        for row in (r for found in rows.values() for r in found):
            if (change := row.get("change")) is not None:
                total[int(row["start"])] += max(0.0, change)
        return dict(total)

    def _outdoor(self, series: list[dict[int, float]]) -> dict[int, float]:
        """The coldest thermometer of each hour: the sun only ever warms one.

        Only hours that all of them have, or one that starts or stops would
        look like another climate."""
        shared = set.intersection(*(set(s) for s in series))
        return {hour: min(s[hour] for s in series) for hour in shared}

    def _heat_by_day(
        self, changes: list[core.Change]
    ) -> tuple[dict[date, tuple[float, core.Kind]], list[str]]:
        """Heat from all meters, in kWh, on whole days, and the silent meters."""
        options = self.config_entry.options
        meters: list[str] = options.get(CONF_METERS) or []
        if not meters:
            return {}, []
        units = {
            entity_id: meta["unit_class"]
            for entity_id, (_, meta) in get_metadata(
                self.hass, statistic_ids=set(meters)
            ).items()
        }
        rows = statistics_during_period(
            self.hass,
            EVER,
            None,
            set(meters),
            "day",
            {"energy": "kWh", "volume": "m³"},
            {"change"},
        )
        gas_factor = options.get(CONF_GAS_FACTOR, DEFAULT_GAS_FACTOR)
        used: dict[str, dict[date, float]] = {}
        for entity_id in meters:
            factor = gas_factor if units.get(entity_id) == "volume" else 1.0
            used[entity_id] = {
                dt_util.as_local(dt_util.utc_from_timestamp(row["start"])).date(): (
                    change * factor
                )
                for row in rows.get(entity_id, [])
                if (change := row.get("change")) is not None
            }

        # A meter that a phase never had is one that was replaced. One that a
        # phase has must be there on the day and on both days beside it: after a
        # gap, Home Assistant puts all the missed heat on one day.
        by_phase: dict[int | None, set[date]] = defaultdict(set)
        for day in set().union(*used.values()):
            by_phase[core.phase_of(day, day, changes)].add(day)
        by_phase.pop(None, None)
        one = timedelta(days=1)
        total: dict[date, tuple[float, core.Kind]] = {}
        for days in by_phase.values():
            here = [m for m in meters if not days.isdisjoint(used[m])]
            kind: core.Kind = (
                "gas" if any(units.get(m) == "volume" for m in here) else "heat"
            )
            for day in days:
                if all({day - one, day, day + one} <= used[m].keys() for m in here):
                    total[day] = sum(used[m][day] for m in here), kind
        recent = (dt_util.now() - SILENT).date()
        return total, [m for m in meters if max(used[m], default=date.min) < recent]

    def _report(self, readings: Readings) -> Report:
        """Runs in the recorder's executor."""
        options = self.config_entry.options
        design = float(options[CONF_DESIGN])
        tz = dt_util.get_default_time_zone()
        curves = [
            core.Curve(
                date.fromisoformat(s.data[CONF_START]),
                float(s.data[CONF_DESIGN_FLOW]),
                float(s.data.get(CONF_OFFSET, 0)),
                float(s.data.get(CONF_SPREAD, DEFAULT_SPREAD)),
                float(s.data.get(CONF_NIGHT_REDUCTION, 0)),
            )
            for s in self._subentries(SUBENTRY_CURVE)
        ]
        change_entries = self._subentries(SUBENTRY_CHANGE)
        changes = [
            core.Change(
                s.data[CONF_NAME],
                date.fromisoformat(s.data[CONF_START]),
                date.fromisoformat(s.data[CONF_END]),
                bool(s.data.get(CONF_NEW_HEATING)),
            )
            for s in change_entries
        ]
        today = dt_util.now().date()
        phase = sum(c.end < today for c in changes)

        silent: list[str] = []
        recent = (dt_util.utcnow() - SILENT).timestamp()

        def read(entity_ids: list[str]) -> dict[int, float]:
            hourly = self._hourly(entity_ids) if entity_ids else {}
            if entity_ids and max(hourly, default=0) < recent:
                silent.append(entity_ids[-1])
            return hourly

        outdoor = self._outdoor([read([e]) for e in options[CONF_OUTDOOR]])
        flow = read(options.get(CONF_FLOW, []))
        back = read(options.get(CONF_RETURN, []))
        renewed = [c.start for c in changes if c.new_heating]
        burner = self._energy(options.get(CONF_BURNER, []))
        hot_water = self._energy(options.get(CONF_HOT_WATER, []))
        for key, counted in ((CONF_BURNER, burner), (CONF_HOT_WATER, hot_water)):
            last = max(counted, default=0)
            # The one of an old boiler is silent for a good reason.
            replaced = any(
                dt_util.start_of_local_day(day).timestamp()
                >= last - SILENT.total_seconds()
                for day in renewed
                if day <= today
            )
            if options.get(key) and last < recent and not (last and replaced):
                silent.append(options[key][-1])
        tank = core.tank_hours(hot_water, burner)
        usable = [c for c in curves if not core.is_renewed(c, renewed, today)]
        # The one in use, or else the first one to come
        current = max(
            (c for c in usable if c.start <= today),
            key=lambda c: c.start,
            default=min(usable, key=lambda c: c.start, default=None),
        )
        starts = [dt_util.start_of_local_day(c.start).timestamp() for c in curves]
        first = min([*starts, *flow], default=0)
        first_day = datetime.fromtimestamp(first, tz).date()

        wanted = float(options.get(CONF_TARGET, DEFAULT_TARGET))
        rooms = []
        tested = []
        indoor: dict[str, dict[date, float]] = {}
        for entry in self._subentries(SUBENTRY_ROOM):
            hourly = read(entry.data[CONF_TEMPERATURE])
            indoor[entry.subentry_id] = core.by_date(hourly, tz)
            valve = entry.data.get(CONF_DEMAND)
            demand = self._hourly([valve]) if valve else {}
            # One that stopped can be gone with its valve. One that never had
            # any statistics is a mistake.
            if valve and not demand:
                silent.append(valve)
            judged = (
                core.judge_nights(
                    # A night needs the whole day before it.
                    {h: t for h, t in hourly.items() if h >= first - 48 * core.HOUR},
                    outdoor,
                    flow,
                    back,
                    demand,
                    curves,
                    design,
                    tz,
                    renewed,
                    tank,
                )
                if starts or flow
                else {}
            )
            swapped = {
                s.data[CONF_NAME]
                for s in change_entries
                if entry.subentry_id in s.data.get(CONF_CHANGED_ROOMS, [])
            }
            judged = {day: night for day, night in judged.items() if day >= first_day}
            target = float(entry.data.get(CONF_TARGET, wanted))
            room, recent_nights = _room(
                entry, judged, changes, swapped, phase, design, target
            )
            rooms.append(room)
            if recent_nights and room["counts"]:
                fit, good = recent_nights
                good = [
                    n
                    for n in good
                    if n.day > today - timedelta(days=core.TEST_DAYS)
                    # Not before the first whole day of the setting in use
                    and (
                        fit.source != "curve"
                        or (current and n.day > current.start + timedelta(days=1))
                    )
                ]
                tested.append(
                    core.Tested(room["name"], target, fit, good[-core.TEST_NIGHTS :])
                )

        heat, silent_meters = self._heat_by_day(changes)
        calibration = core.calibrate(readings, burner)
        counted_days = None
        if calibration and not options.get(CONF_METERS):
            gas_factor = options.get(CONF_GAS_FACTOR, DEFAULT_GAS_FACTOR)
            counted_days = core.burner_days(burner, calibration.factor * gas_factor, tz)
        house = self._house(
            heat, counted_days, outdoor, readings, changes, phase, indoor
        )
        pump = options.get(CONF_PUMP)
        if pump and "heat_load" in house:
            house["pump"] = {
                "output": pump,
                **asdict(
                    core.pump_fit(house["heat_loss"], house["heat_load"], pump, design)
                ),
            }
            house["pump"]["text"] = pump_text(house["pump"], design)
        known = [r["source"] for r in rooms if "source" in r]
        # Until there are enough nights with the sensors, the entered curve counts.
        by_sensor = bool(flow) and (not known or any(s != "curve" for s in known))
        week_ago = (dt_util.utcnow() - timedelta(days=7)).timestamp()
        week = [t for hour, t in outdoor.items() if hour >= week_ago]
        report = {
            "silent_sensors": silent + silent_meters,
            "design_temperature": design,
            "knows_flow": bool(flow) or current is not None,
            # What the results assume, if no sensor measures the water
            "curve": None if by_sensor or not current else asdict(current),
            "has_water_sensor": bool(options.get(CONF_FLOW)),
            "sensor_nights": max((r["sensor_nights"] for r in rooms), default=0),
            "boiler": self._boiler(burner, hot_water, back, readings, calibration),
            "target": wanted,
            "goal_flow": options.get(CONF_GOAL),
            "mild": bool(week) and fmean(week) >= core.HEATING_LIMIT,
            "phase": phase,
            "changes": [
                asdict(c)
                | {
                    "started": c.start <= today,
                    "done": c.end < today,
                    # The most that was measured in one phase before it
                    "nights_before": max(
                        (n for r in rooms for n in r["phases"][: i + 1]), default=0
                    ),
                    "periods_before": max(house["phases"][: i + 1], default=0),
                }
                for i, c in enumerate(sorted(changes, key=lambda c: c.end))
            ],
            "rooms": rooms,
            **_limit(rooms),
            "house": house,
        }
        report |= _status(report, today)
        sensed = any(r.fit.source != "curve" for r in tested)
        setting = current.design_flow if current else None
        if sensed and setting is not None:
            shown = next(
                (
                    s
                    for r in tested
                    if (s := core.measured_setting(r.nights, design)) is not None
                ),
                None,
            )
            # Without an entry for a new setting, the sensors know better.
            if shown is not None and abs(shown - setting) > SAME_CURVE:
                setting = None
        step = core.next_step(
            tested,
            setting,
            options.get(CONF_GOAL),
            design,
        )
        report["test"] = asdict(step) | {
            "text": curve_text(
                step, entered=not sensed and not options.get(CONF_CURVE_SETTING)
            )
            if tested
            else None
        }
        report["next_steps"] = next_steps(report, today)
        return report | {"summary": summary(report, today)}

    def _boiler(
        self,
        burner: dict[int, float],
        hot_water: dict[int, float],
        back: dict[int, float],
        readings: Readings,
        calibration: core.Calibration | None,
    ) -> Report | None:
        """The boiler in the last days, or None if nothing counts its energy."""
        if not burner:
            return None
        since = (dt_util.utcnow() - BOILER_DAYS).timestamp()
        use = core.boiler_use(
            {h: kwh for h, kwh in burner.items() if h >= since}, hot_water, back
        )
        factor = calibration.factor if calibration else 1 / core.BURNER_KWH
        report: Report = {
            "calibrated": calibration is not None,
            "calibration_error": calibration.error if calibration else None,
            # The first reading of the gas meter while the boiler counts
            "first_reading": min(
                (t for t in readings if t >= min(burner)), default=None
            ),
        }
        return report | ({**asdict(use), "gas": use.kwh * factor} if use else {})

    def _house(
        self,
        heat: dict[date, tuple[float, core.Kind]],
        counted: dict[date, tuple[float, core.Kind]] | None,
        outdoor: dict[int, float],
        readings: Readings,
        changes: list[core.Change],
        phase: int,
        indoor: dict[str, dict[date, float]],
    ) -> Report:
        design = float(self.config_entry.options[CONF_DESIGN])
        tz = dt_util.get_default_time_zone()
        factor = self.config_entry.options.get(CONF_GAS_FACTOR, DEFAULT_GAS_FACTOR)
        # One kind of period in one fit: a week of a meter, or a manual reading.
        # Only the boiler shares one with the readings, as they calibrate it.
        meter_days = core.by_phase(
            core.meter_days(heat if counted is None else counted, outdoor, tz), changes
        )
        meter = {p: core.weeks(days) for p, days in meter_days.items()}
        manual = core.by_phase(
            core.reading_periods(readings, factor, outdoor, tz), changes
        )
        if counted is not None:
            better = {p: core.fill_up(w, manual.get(p, [])) for p, w in meter.items()}
        else:
            better = {
                p: w for p, w in meter.items() if len(core.cold(w)) >= core.MIN_PERIODS
            }
        phases = {
            p: core.with_rooms(periods, indoor)
            for p, periods in sorted((meter | manual | better).items())
        }
        here = core.cold(phases.get(phase, []))
        outside = [p.outdoor for p in here]
        report: Report = {
            "has_meter": bool(self.config_entry.options.get(CONF_METERS)),
            "periods": len(here),
            "periods_needed": core.MIN_PERIODS,
            "spread": max(outside) - min(outside) if outside else 0.0,
            "spread_needed": core.MIN_SPREAD,
            "phases": [
                len(core.cold(phases.get(p, []))) for p in range(len(changes) + 1)
            ],
            "readings": [
                {"time": time, "value": value}
                for time, value in sorted(readings.items())
            ],
            "comparisons": [
                _comparison(c) for c in core.compare_house(phases, changes)
            ],
        }
        for number, periods in reversed(phases.items()):
            if fit := core.fit_house(periods, design):
                return (
                    report
                    | asdict(fit)
                    | {
                        "periods": len(here),
                        "fit_periods": fit.periods,
                        "outdated": number < phase,
                    }
                )
        return report


def _comparison(result: core.Comparison) -> Report:
    return asdict(result) | {"clear": result.clear}


def _room(
    entry: ConfigSubentry,
    judged: dict[date, core.Night | core.Skip],
    changes: list[core.Change],
    swapped: set[str],
    phase: int,
    design: float,
    target: float,
) -> tuple[Report, tuple[core.RoomFit, list[core.Night]] | None]:
    """The report of a room, and its fit with the nights of the present phase."""
    phases = core.by_phase(
        [n for n in judged.values() if isinstance(n, core.Night)], changes
    )
    # The night after the day a curve was set is the first one that can count.
    skipped = Counter(
        reason
        for day, reason in judged.items()
        if isinstance(reason, str)
        and reason != "no_water"
        and core.phase_of(day, day, changes) == phase
    )
    counts = [
        max((len(g) for g in core.by_source(phases.get(p, []))), default=0)
        for p in range(len(changes) + 1)
    ]
    report: Report = {
        "id": entry.subentry_id,
        "name": entry.data[CONF_NAME],
        "target": target,
        # If it may set the flow temperature of the house
        "counts": bool(entry.data.get(CONF_COUNTS, True)),
        # The nights of one source make a fit, so the largest group counts.
        "nights": counts[phase],
        "phases": counts,
        "nights_needed": core.MIN_NIGHTS,
        "sensor_nights": sum(n.source != "curve" for n in phases.get(phase, [])),
        "skipped": dict(skipped),
        "comparisons": [
            _comparison(c) | {"changed_room": not swapped.isdisjoint(c.changes)}
            for c in core.compare_room(phases, changes, target, design)
        ],
    }
    for number, group in reversed(phases.items()):
        if fit := core.best_fit(group):
            flow, error = core.needed_flow(fit, target, design)
            # Of every source: how warm the room was does not depend on it.
            nights = sorted(group, key=lambda n: n.day)
            return report | {
                "outdated": number < phase,
                "needed_flow": flow,
                "needed_flow_error": error,
                "ratio": fit.ratio,
                "half_spread": fit.half_spread,
                "fit_nights": fit.nights,
                "coldest_night": fit.coldest,
                "source": fit.source,
                "held_back": fit.held_back,
            }, ((fit, nights) if number == phase else None)
    return report, None


def _limit(rooms: list[Report]) -> Report:
    """The room that needs the hottest water. A room that was last measured
    before a change still counts: water that is too cold for it is worse than an
    answer that is too careful."""
    known = [r for r in rooms if "needed_flow" in r and r["counts"]]
    if not known:
        return {"needed_flow": None, "limiting_room": None}
    worst = max(known, key=lambda r: r["needed_flow"])
    return {
        "needed_flow": worst["needed_flow"],
        "needed_flow_error": worst["needed_flow_error"],
        "limiting_room": worst["name"],
        "limiting_room_id": worst["id"],
        "outdated": worst["outdated"],
    }


def _status(report: Report, today: date) -> Report:
    """What the integration is doing, in one word and in one sentence."""
    rooms = report["rooms"]
    ready = sum("needed_flow" in r for r in rooms)
    best = max((r["nights"] for r in rooms), default=0)
    needed = core.MIN_NIGHTS
    if not report["knows_flow"]:
        status = "no_water"
        detail = (
            "Add the heating curve of the new heating, or its flow sensor."
            if any(c["new_heating"] and c["started"] for c in report["changes"])
            else "Add the heating curve or a flow temperature sensor."
        )
    elif report["silent_sensors"]:
        status = "no_data"
        detail = f"No data for 3 days from {', '.join(report['silent_sensors'])}."
    elif not ready:
        status = "collecting"
        # Tonight ends tomorrow morning. The first day of a curve does not count.
        curve = report["curve"]
        wait = max(0, (curve["start"] - today).days + 1) if curve else 0
        first = today + timedelta(days=wait + max(1, needed - best))
        detail = (
            f"{best} of {needed} nights. "
            f"The first result can come on {first.day} {first:%B}."
        )
        return {"status": status, "detail": detail, "first_result": first}
    else:
        status = "ready"
        detail = f"Results for {ready} of {len(rooms)} rooms."
        if report["has_water_sensor"] and report["curve"]:
            detail += (
                " The water sensors take the place of the heating curve after "
                f"{needed} nights, {report['sensor_nights']} so far."
            )
    return {"status": status, "detail": detail, "first_result": None}
