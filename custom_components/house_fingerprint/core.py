"""The method: heat balances of rooms at night, and of the whole house.

Plain Python with no Home Assistant import. docs/design.md explains the method.
Temperatures are in °C, times are Unix seconds, energy is in kWh of heat.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, tzinfo
from itertools import pairwise, product
from math import hypot, sqrt
from statistics import fmean, median, stdev
from typing import Literal

type Hourly = Mapping[int, float]
# Where the water temperature comes from: flow and return sensors, a flow sensor
# with an assumed spread, or the heating curve that was entered.
type Source = Literal["both", "flow", "curve"]
type Kind = Literal["heat", "gas"]
# Why a night does not count
type Skip = Literal[
    "no_data", "unsteady", "valve_closed", "no_water", "mild", "heating_off"
]

HOUR = 3600
# Radiator output grows with (water − room) to this power (EN 442).
EXPONENT = 1.3
# Half of a usual 5 K spread between flow and return.
HALF_SPREAD = 2.5
# How far off the mean water temperature can be, in K. It cancels between two
# phases with the same source and the same heating.
WATER_ERROR: dict[Source, float] = {"both": 0.5, "flow": 2.0, "curve": 4.0}
CURVE_FOOT = 20.0
# What people, devices and stored sun add, as K of indoor over outdoor.
FREE_HEAT = 2.0

NIGHT_HOURS = 6
MIN_HOURS = 5
# A night setback runs from this hour to the end of the night.
SETBACK_HOUR = 22
# The room at night lives on the heat of the whole day before it.
MIN_DAY_HOURS = 20
# Water this much hotter than usual is on its way to the hot water tank, in K.
TANK = 8.0
# In more hours than this, it is the heating itself, which is off for the rest.
TANK_HOURS = 4
# So many hours without hot water must be left to tell the heating water.
MIN_CLEAN_HOURS = 8
# Less hot water than this in one hour, in kWh, is only the rest of the hour before.
MIN_HOT_WATER = 0.05
MAX_DRIFT = 0.7
MIN_LIFT = 8.0
MIN_WATER_LIFT = 6.0
MIN_DEMAND = 80.0
MIN_NIGHTS = 10
# To see if a valve holds back: nights with each of two curves that are at least
# this far apart, in K, and how much more the radiator then seems to give.
MIN_CURVE_NIGHTS = 3
MIN_CURVE_STEP = 4.0
HELD_BACK = 1.12
# In these months, the sun in the walls would look the same.
SUNNY = (2, 3, 4)

# A test with cooler water: so many good nights with one setting, in at most so
# many days, that are cold enough to say something.
TEST_NIGHTS = 3
TEST_DAYS = 7
TEST_OUTDOOR = 7.0
# One step goes down by at most this, in K on the design day, and no measured
# room may get colder than wanted by more than this.
TEST_STEP = 3
TEST_SAG = 1.0
# How far the setting that the sensors show may move in one test, in K.
TEST_STEADY = 3.0
LOWEST_FLOW = 35.0

HEATING_LIMIT = 14.0
# The part of a reading period that may be warmer than that.
MAX_WARM = 0.1
WEEK = 7
MIN_PERIODS = 6
MIN_SPREAD = 5.0
# Heat for hot water, in kW, until a summer has shown it
HOT_WATER = 0.4
# The room temperature that the heat of a period is converted to
INDOOR = 20.0
# What the comparison of the house cannot see, such as sun and habits, as a
# share, and how far off the rooms can be if no thermometer covers them, in K.
HOUSE_BIAS = 0.03
INDOOR_ERROR = 1.0

# To compare what the boiler counts with the gas meter: at least so many days and m³
MIN_CALIBRATION_DAYS = 3
MIN_CALIBRATION_GAS = 20.0
# What a boiler counts for 1 m³ of gas, in kWh, until the gas meter has shown it
BURNER_KWH = 10.0
# The part of the energy in the gas (gross calorific value) that a condensing boiler
# gives to the water, by its return temperature. Above the last one, nothing condenses.
EFFICIENCY = ((30.0, 0.975), (40.0, 0.943), (50.0, 0.907), (57.0, 0.88))
EFFICIENCY_ERROR = 0.04
# While the tank is heated, the return is mostly too hot to condense.
TANK_EFFICIENCY = 0.88
# The outdoor temperature at which the output of a heat pump is given, and how much
# more it gives for each K above that, as a share
PUMP_OUTDOOR = -7.0
PUMP_PER_K = 0.02

Z95 = 1.96
# A night is at least this similar to the one before it.
MIN_SIMILAR = 0.3
# How far off the heat from 1 m³ of gas can be, as a share.
GAS_ERROR = 0.15
# How much the ratio can drift for each K outside that no night has measured.
DRIFT_PER_K = 0.01
# Free heat is only roughly known. This part of a difference in radiator output
# between two phases can look like a change of the heat loss.
BIAS = 0.05
BIAS_PER_OUTPUT = 0.25


@dataclass(frozen=True)
class Curve:
    """A heating curve, set at the controller on a day."""

    start: date
    design_flow: float
    offset: float = 0.0
    spread: float = 2 * HALF_SPREAD
    # How much cooler the water is during a night setback, in K
    night_reduction: float = 0.0


@dataclass(frozen=True)
class Change:
    """Work on the house. The days from start to end belong to no phase."""

    name: str
    start: date
    end: date
    # A new heat source, or another water flow
    new_heating: bool = False


@dataclass(frozen=True)
class Night:
    """The room in one night, and the 24 hours before its end."""

    day: date
    indoor: float
    outdoor: float
    # Mean of flow and return. Steady water of this temperature gives as much heat.
    water: float
    source: Source
    half_spread: float = HALF_SPREAD
    # The design flow of the curve that was entered
    curve: float | None = None
    # The valve was open at night, but not on the day before.
    throttled: bool = False

    @property
    def start(self) -> date:
        return self.day - timedelta(days=1)

    @property
    def end(self) -> date:
        return self.day

    @property
    def ratio(self) -> float:
        """Radiator size over heat loss. Higher is better."""
        return (self.indoor - self.outdoor - FREE_HEAT) / self.output

    @property
    def output(self) -> float:
        """What the radiator gives, without its size."""
        return _power(self.water - self.indoor)


@dataclass(frozen=True)
class RoomFit:
    ratio: float
    # Half of the 95 % interval, as a share of the ratio.
    error: float
    nights: int
    coldest: float
    mildest: float
    source: Source
    half_spread: float
    # The water error, as a share of the ratio
    water_error: float
    # The room did not follow the curve: its valve holds back, or the water was
    # not what the curve says. It then needs cooler water than this fit tells.
    held_back: bool = False


@dataclass(frozen=True)
class Period:
    """Heat used over some time, from a meter."""

    start: date
    end: date
    outdoor: float
    kw: float
    days: float
    kind: Kind
    # The mean temperature of each room that has one
    rooms: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class HouseFit:
    # W/K
    heat_loss: float
    heat_loss_error: float
    # kW at the design temperature, hot water included
    heat_load: float
    heat_load_error: float
    periods: int
    coldest: float
    mildest: float


@dataclass(frozen=True)
class Calibration:
    """What the boiler counts, compared with the gas meter."""

    # m³ of gas for each kWh that the boiler counts
    factor: float
    # The 1 m³ that two readings can be off, as a share
    error: float
    start: int
    end: int


@dataclass(frozen=True)
class BoilerUse:
    """The boiler in the last days."""

    days: float
    # As the boiler counts it, for each day
    kwh: float
    # The part for hot water
    hot_water: float | None
    # The return temperature without the hours with hot water
    back: float | None
    # Of the energy in the gas. An estimate from the return temperature.
    efficiency: float | None
    efficiency_error: float = EFFICIENCY_ERROR


@dataclass(frozen=True)
class PumpFit:
    """How far a heat pump of a given size heats the house as it is now."""

    # The outdoor temperature down to which it needs no help
    alone: float
    # What is missing on the design day, in kW
    missing: float


@dataclass(frozen=True)
class Comparison:
    """What the changes between two phases did."""

    changes: tuple[str, ...]
    before: int
    after: int
    # Change as a share, −0.2 for 20 % less, and its 95 % error: of the heat loss
    # of a room, or of the heat that the house needs in the same weather.
    # None while the phases share too little weather.
    heat_loss: float | None = None
    error: float | None = None
    # Needed flow temperature, for rooms only.
    flow_before: float | None = None
    flow_after: float | None = None

    @property
    def clear(self) -> bool:
        return (
            self.heat_loss is not None
            and self.error is not None
            and abs(self.heat_loss) > self.error
        )


def _power(lift: float, exponent: float = EXPONENT) -> float:
    return float(max(0.0, lift) ** exponent)


def curve_flow(outdoor: float, curve: Curve, design: float) -> float:
    """The flow temperature that a heating curve gives."""
    foot = CURVE_FOOT + curve.offset
    share = (CURVE_FOOT - outdoor) / (CURVE_FOOT - design)
    return foot + (curve.design_flow - CURVE_FOOT) * _power(share, 1 / EXPONENT)


def is_renewed(curve: Curve, renewed: Sequence[date], day: date) -> bool:
    """If a new heating came after the curve, so that it says nothing any more."""
    return any(curve.start < start <= day for start in renewed)


def _curve_on(
    day: date, curves: Sequence[Curve], renewed: Sequence[date]
) -> Curve | None:
    """The curve of the 24 hours before the end of a night. It was set at an
    unknown hour, so its first day does not count. A new heating ends it."""
    usable = [
        c
        for c in curves
        if c.start < day - timedelta(days=1) and not is_renewed(c, renewed, day)
    ]
    return max(usable, key=lambda c: c.start, default=None)


def judge_nights(
    indoor: Hourly,
    outdoor: Hourly,
    flow: Hourly,
    back: Hourly,
    demand: Hourly,
    curves: Sequence[Curve],
    design: float,
    tz: tzinfo,
    renewed: Sequence[date] = (),
    tank: Hourly | None = None,
) -> dict[date, Night | Skip]:
    """Each night, or why it does not count: the room and its radiator must be in
    balance. The room is measured at night, without sun and people who come and
    go. Its heat is the mean of the 24 hours before, because the walls store it:
    a night setback cools the water far more than the room.

    renewed: the days on which a new heating made the older curves useless.
    tank: the hours in which the boiler heated the hot water tank, and the part of
    the hour that this took. The radiators get nothing then."""
    tank = tank or {}
    clock = {hour: datetime.fromtimestamp(hour, tz) for hour in indoor}
    by_day: dict[date, list[int]] = defaultdict(list)
    for hour in sorted(indoor.keys() & outdoor.keys()):
        if clock[hour].hour < NIGHT_HOURS:
            by_day[clock[hour].date()].append(hour)

    nights: dict[date, Night | Skip] = {}
    for day, hours in by_day.items():
        end = hours[-1] + (NIGHT_HOURS - clock[hours[-1]].hour) * HOUR
        whole = [
            h for h in range(end - 24 * HOUR, end, HOUR) if h in indoor and h in outdoor
        ]
        if len(hours) < MIN_HOURS or len(whole) < MIN_DAY_HOURS:
            nights[day] = "no_data"
            continue
        room = [indoor[h] for h in hours]
        if abs(room[-1] - room[0]) > MAX_DRIFT:
            nights[day] = "unsteady"
            continue
        # A sensor that is gone, for example with its valve, closes nothing.
        asked = [demand[h] for h in hours if h in demand]
        if asked and fmean(asked) < MIN_DEMAND:
            nights[day] = "valve_closed"
            continue

        source: Source
        curve = _curve_on(day, curves, renewed)
        water = {h: flow[h] for h in whole if h in flow}
        away = 0.0
        if len(water) >= MIN_DAY_HOURS:
            away = sum(tank.get(h, 0.0) for h in water) / len(water)
            clean = {h: t for h, t in water.items() if h not in tank}
            if len(clean) >= MIN_CLEAN_HOURS:
                water = clean
            usual = median(water.values())
            hot = {h for h, t in water.items() if t > usual + TANK}
            if len(hot) <= TANK_HOURS:
                water = {h: t for h, t in water.items() if h not in hot}
            halves = [(t - back[h]) / 2 for h, t in water.items() if h in back]
            if len(halves) >= len(water) / 2:
                source, half = "both", max(0.0, median(halves))
            else:
                source, half = "flow", HALF_SPREAD
        elif curve:
            source, half = "curve", curve.spread / 2
            water = {
                h: curve_flow(outdoor[h], curve, design)
                - curve.night_reduction
                * (not NIGHT_HOURS <= clock[h].hour < SETBACK_HOUR)
                for h in whole
            }
        else:
            nights[day] = "no_water"
            continue
        output = fmean(_power(t - half - indoor[h]) for h, t in water.items())
        output *= 1 - away
        inside = fmean(room)
        night = Night(
            day,
            inside,
            fmean(outdoor[h] for h in whole),
            inside + _power(output, 1 / EXPONENT),
            source,
            half,
            curve.design_flow + curve.offset if curve else None,
            fmean([demand[h] for h in whole if h in demand] or [100.0]) < MIN_DEMAND,
        )
        if night.indoor - night.outdoor < MIN_LIFT:
            nights[day] = "mild"
        elif night.water - night.indoor < MIN_WATER_LIFT:
            nights[day] = "heating_off"
        else:
            nights[day] = night
    return nights


def _independent(values: Sequence[float], least: float = 0.0) -> float:
    """How many independent values a series is worth, given that each one is
    similar to the one before it."""
    mean = fmean(values)
    total = sum((v - mean) ** 2 for v in values)
    rho = (
        sum((a - mean) * (b - mean) for a, b in pairwise(values)) / total
        if total
        else 0.0
    )
    rho = min(max(rho, least), 0.9)
    return max(2.0, len(values) * (1 - rho) / (1 + rho))


def _t95(freedom: float) -> float:
    """Student's t for 95 %, from its expansion around the normal value."""
    z = Z95
    return (
        z
        + (z**3 + z) / (4 * freedom)
        + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * freedom**2)
    )


def _held_back(nights: Sequence[Night]) -> bool:
    """If a radiator gets cooler water and the room stays as it was, its valve
    has opened further, or the water did not follow the curve. The same is true
    if the valve closes on most days."""
    if 2 * sum(n.throttled for n in nights) > len(nights):
        return True
    ratios: dict[float, list[float]] = defaultdict(list)
    for night in nights:
        if night.curve is not None and night.day.month not in SUNNY:
            ratios[night.curve].append(night.ratio)
    enough = {c: median(r) for c, r in ratios.items() if len(r) >= MIN_CURVE_NIGHTS}
    if not enough:
        return False
    cool, hot = min(enough), max(enough)
    return hot - cool >= MIN_CURVE_STEP and enough[cool] > HELD_BACK * enough[hot]


def fit_room(nights: Sequence[Night]) -> RoomFit | None:
    """The room's ratio, from nights with the same source."""
    if len(nights) < MIN_NIGHTS:
        return None
    nights = sorted(nights, key=lambda n: n.day)
    ratios = [n.ratio for n in nights]
    middle = median(ratios)
    worth = _independent(ratios, MIN_SIMILAR)
    # 1.253: the median of a normal sample scatters that much more than its mean.
    error = _t95(worth - 1) * 1.253 * stdev(ratios) / sqrt(worth) / middle
    source = nights[0].source
    lift = median(n.water - n.indoor for n in nights)
    return RoomFit(
        middle,
        error,
        len(nights),
        min(n.outdoor for n in nights),
        max(n.outdoor for n in nights),
        source,
        median(n.half_spread for n in nights),
        EXPONENT * WATER_ERROR[source] / lift,
        _held_back(nights),
    )


def by_source(nights: Sequence[Night]) -> list[list[Night]]:
    """The nights of each source, the best source first."""
    groups = [[n for n in nights if n.source == source] for source in WATER_ERROR]
    return [group for group in groups if group]


def best_fit(nights: Sequence[Night]) -> RoomFit | None:
    """The fit from the best source that has enough nights."""
    return next((fit for g in by_source(nights) if (fit := fit_room(g))), None)


def flow_for(
    ratio: float, target: float, outdoor: float, half_spread: float = HALF_SPREAD
) -> float:
    """The flow temperature that holds a room at its target."""
    lift = _power((target - outdoor - FREE_HEAT) / ratio, 1 / EXPONENT)
    return target + lift + half_spread


def needed_flow(fit: RoomFit, target: float, design: float) -> tuple[float, float]:
    """The flow temperature for the design day, and its error."""
    beyond = max(0.0, fit.coldest - design) * DRIFT_PER_K
    error = min(0.9, sqrt(fit.error**2 + beyond**2 + fit.water_error**2))
    flow = flow_for(fit.ratio, target, design, fit.half_spread)
    worst = flow_for(fit.ratio * (1 - error), target, design, fit.half_spread)
    return flow, worst - flow


def room_at(
    ratio: float, flow: float, outdoor: float, half_spread: float = HALF_SPREAD
) -> float:
    """The temperature a room gets at a flow temperature."""
    water = flow - half_spread
    low, high = min(outdoor, water), water
    for _ in range(40):
        room = (low + high) / 2
        if ratio * _power(water - room) > room - outdoor - FREE_HEAT:
            low = room
        else:
            high = room
    return low


def _design_flow(night: Night, design: float) -> float:
    """The flow temperature on the design day of the curve through this night."""
    share = (CURVE_FOOT - night.outdoor) / (CURVE_FOOT - design)
    flow = night.water + night.half_spread
    return CURVE_FOOT + (flow - CURVE_FOOT) / _power(share, 1 / EXPONENT)


@dataclass(frozen=True)
class Tested:
    """A room that a test with cooler water must keep warm."""

    name: str
    target: float
    fit: RoomFit
    # Its good nights with the present setting, the last ones
    nights: Sequence[Night]


@dataclass(frozen=True)
class Step:
    """What to do with the heating curve next."""

    # wait: too few nights with this setting. mild: too warm outside to tell.
    # raise: a room is too cold. lower: try flow. limit: one degree less would
    # make a room too cold. goal: the curve is as low as it has to be.
    advice: Literal["wait", "mild", "raise", "lower", "limit", "goal"]
    nights: int = 0
    # Flow temperatures on the design day: the present and the advised one
    current: float | None = None
    flow: float | None = None
    # The room that decides, what it has or is expected to get, and what it wants
    room: str | None = None
    temperature: float | None = None
    target: float | None = None


def measured_setting(nights: Sequence[Night], design: float) -> float | None:
    """The heating curve that the water sensors show, as the flow temperature on
    the design day. None if it moved."""
    settings = [_design_flow(n, design) for n in nights]
    if not settings or max(settings) - min(settings) > TEST_STEADY:
        return None
    return float(round(fmean(settings)))


def next_step(
    rooms: Sequence[Tested], current: float | None, goal: float | None, design: float
) -> Step:
    """A small step to cooler water, only as far as every measured room stays
    warm enough in the weather of the last nights.

    It starts from what the rooms have now, not from the needed flow
    temperature: that one is a calculation for a day that is far colder, and its
    error is larger than a step.

    current: the setting that was entered, or None to take it from the nights."""
    ready = [r for r in rooms if len(r.nights) >= TEST_NIGHTS]
    count = max((len(r.nights) for r in rooms), default=0)
    if not ready:
        return Step("wait", count, current)
    if current is None:
        current = measured_setting(ready[0].nights, design)
        if current is None:
            return Step("wait", 0)
    now = {r.name: fmean(n.indoor for n in r.nights) for r in ready}
    coldest = min(ready, key=lambda r: now[r.name] - r.target)

    def step(
        advice: Literal["mild", "raise", "lower", "limit", "goal"],
        flow: float | None = None,
        room: Tested = coldest,
        temperature: float | None = None,
    ) -> Step:
        got = now[room.name] if temperature is None else temperature
        return Step(advice, count, current, flow, room.name, got, room.target)

    if now[coldest.name] < coldest.target - TEST_SAG:
        return step("raise", current + TEST_STEP)
    if fmean(n.outdoor for n in ready[0].nights) > TEST_OUTDOOR:
        return step("mild")
    lowest = LOWEST_FLOW if goal is None else goal
    if current <= lowest:
        return step("goal")

    def expected(room: Tested, flow: float) -> float:
        """In the coldest of the nights, so with some reserve."""
        outdoor = min(n.outdoor for n in room.nights)
        share = _power((CURVE_FOOT - outdoor) / (CURVE_FOOT - design), 1 / EXPONENT)

        def at(design_flow: float) -> float:
            water = CURVE_FOOT + (design_flow - CURVE_FOOT) * share
            return room_at(room.fit.ratio, water, outdoor, room.fit.half_spread)

        return now[room.name] - at(current) + at(flow)

    limiting, got = coldest, now[coldest.name]
    for less in range(TEST_STEP, 0, -1):
        flow = max(lowest, current - less)
        after = {r.name: expected(r, flow) for r in ready}
        limiting = min(ready, key=lambda r: after[r.name] - r.target)
        got = after[limiting.name]
        if got >= limiting.target - TEST_SAG:
            return step("lower", flow, limiting, got)
    return step("limit", None, limiting, got)


def phase_of(first: date, last: date, changes: Sequence[Change]) -> int | None:
    """The phase of a time: how many changes were done before it. None if any
    work was going on, or if a change lies inside it."""
    if any(first <= c.end and last >= c.start for c in changes):
        return None
    return sum(c.end < first for c in changes)


def changes_between(changes: Sequence[Change], before: int, after: int) -> list[Change]:
    return sorted(changes, key=lambda c: c.end)[before:after]


def by_phase[T: (Night, Period)](
    items: Iterable[T], changes: Sequence[Change]
) -> dict[int, list[T]]:
    phases: dict[int, list[T]] = defaultdict(list)
    for item in items:
        if (phase := phase_of(item.start, item.end, changes)) is not None:
            phases[phase].append(item)
    return dict(sorted(phases.items()))


def _shared[T: (Night, Period)](
    before: Sequence[T], after: Sequence[T]
) -> tuple[list[T], list[T]]:
    """The items in the outdoor range that both sides have."""
    low = max(min(i.outdoor for i in side) for side in (before, after))
    high = min(max(i.outdoor for i in side) for side in (before, after))
    return (
        [i for i in before if low - 0.5 <= i.outdoor <= high + 0.5],
        [i for i in after if low - 0.5 <= i.outdoor <= high + 0.5],
    )


def _compare_phases[T: (Night, Period)](
    phases: Mapping[int, Sequence[T]],
    ready: Sequence[int],
    changes: Sequence[Change],
    compare: Callable[[Sequence[T], Sequence[T], list[Change]], Comparison | None],
) -> list[Comparison]:
    """Each phase against the one before it. If the two cannot be compared, for
    example after a short spring between two changes, against an earlier one."""
    results: list[Comparison] = []
    for i, b in enumerate(ready[1:], 1):
        for a in reversed(ready[:i]):
            between = changes_between(changes, a, b)
            if result := compare(phases[a], phases[b], between):
                names = set(result.changes)
                results = [
                    r
                    for r in results
                    if r.heat_loss is not None or not names.issuperset(r.changes)
                ]
                results.append(result)
                break
        else:
            a = ready[i - 1]
            names_only = tuple(c.name for c in changes_between(changes, a, b))
            results.append(Comparison(names_only, len(phases[a]), len(phases[b])))
    return results


def compare_room(
    phases: Mapping[int, Sequence[Night]],
    changes: Sequence[Change],
    target: float,
    design: float,
) -> list[Comparison]:
    def compare(
        old: Sequence[Night], new: Sequence[Night], between: list[Change]
    ) -> Comparison | None:
        new_heating = any(c.new_heating for c in between)
        best: Comparison | None = None
        for a, b in product(by_source(old), by_source(new)):
            a, b = _shared(a, b)
            before, after = fit_room(a), fit_room(b)
            if not before or not after:
                continue
            share = before.ratio / after.ratio
            outputs = [median(n.output for n in side) for side in (a, b)]
            bias = BIAS + BIAS_PER_OUTPUT * abs(1 - outputs[1] / outputs[0])
            errors = [before.error, after.error, bias]
            if new_heating or before.source != after.source:
                errors += [before.water_error, after.water_error]
            result = Comparison(
                tuple(c.name for c in between),
                before.nights,
                after.nights,
                share - 1,
                share * hypot(*errors),
                flow_for(before.ratio, target, design, before.half_spread),
                flow_for(after.ratio, target, design, after.half_spread),
            )
            if best is None or (result.error or 0) < (best.error or 0):
                best = result
        return best

    ready = [p for p, nights in phases.items() if best_fit(nights)]
    return _compare_phases(phases, ready, changes, compare)


def by_date(hourly: Hourly, tz: tzinfo) -> dict[date, float]:
    """The mean of each day that has almost all hours."""
    days: dict[date, list[float]] = defaultdict(list)
    for hour, value in hourly.items():
        days[datetime.fromtimestamp(hour, tz).date()].append(value)
    return {d: fmean(v) for d, v in days.items() if len(v) >= MIN_DAY_HOURS}


def _one_season(days: Sequence[float]) -> bool:
    """On warm days the heat no longer follows the weather, so a period with
    warm and cold days lies on no line. One of only warm days shows the hot
    water."""
    warm = sum(day >= HEATING_LIMIT for day in days) / len(days)
    return not MAX_WARM < warm < 1 - MAX_WARM


def meter_days(
    daily: Mapping[date, tuple[float, Kind]], outdoor: Hourly, tz: tzinfo
) -> list[Period]:
    """One period for each whole day of a meter sensor."""
    means = by_date(outdoor, tz)
    return [
        Period(day, day, means[day], kwh / 24, 1.0, kind)
        for day, (kwh, kind) in sorted(daily.items())
        if day in means and kwh >= 0
    ]


def weeks(days: Sequence[Period]) -> list[Period]:
    """Seven days in a row as one period. The walls follow the weather days
    later, so single days make the heat loss look too small."""
    periods = []
    row: list[Period] = []
    for day in days:
        if row and day.start != row[-1].end + timedelta(days=1):
            row = []
        row.append(day)
        if len(row) == WEEK:
            if _one_season([d.outdoor for d in row]):
                periods.append(
                    Period(
                        row[0].start,
                        day.end,
                        fmean(d.outdoor for d in row),
                        fmean(d.kw for d in row),
                        WEEK,
                        day.kind,
                    )
                )
            row = []
    return periods


def reading_periods(
    readings: Mapping[int, float], factor: float, outdoor: Hourly, tz: tzinfo
) -> list[Period]:
    """One period between each two manual readings, at least a day apart."""
    periods = []
    times = sorted(readings)
    if not times:
        return []
    hours = sorted(outdoor)
    start = times[0]
    for end in times[1:]:
        if end - start < 24 * HOUR:
            continue
        first, last = bisect_left(hours, start), bisect_left(hours, end)
        inside = [outdoor[h] for h in hours[first:last]]
        length = (end - start) / HOUR
        days = [fmean(inside[i : i + 24]) for i in range(0, len(inside), 24)]
        if len(inside) >= 0.8 * length and _one_season(days):
            periods.append(
                Period(
                    datetime.fromtimestamp(start, tz).date(),
                    # The day of the reading itself belongs to what comes after it.
                    max(
                        datetime.fromtimestamp(start, tz).date(),
                        datetime.fromtimestamp(end, tz).date() - timedelta(days=1),
                    ),
                    fmean(inside),
                    (readings[end] - readings[start]) * factor / length,
                    length / 24,
                    "gas",
                )
            )
        start = end
    return periods


def tank_hours(hot_water: Hourly, burner: Hourly) -> dict[int, float]:
    """The hours in which the boiler heated the tank, and the part of the hour that
    it took: its part of the energy, as the burner runs at much the same power.
    Without the energy of the burner, that part is not known and taken as 0."""
    return {
        hour: min(1.0, kwh / burner[hour]) if burner.get(hour) else 0.0
        for hour, kwh in hot_water.items()
        if kwh >= MIN_HOT_WATER
    }


def calibrate(readings: Mapping[int, float], burner: Hourly) -> Calibration | None:
    """How much gas the boiler really takes for each kWh that it counts, from the
    first and the last reading of the gas meter while it counted."""
    if not burner:
        return None
    begin, finish = min(burner), max(burner) + HOUR
    inside = [t for t in sorted(readings) if begin <= t <= finish]
    if len(inside) < 2:
        return None
    start, end = inside[0], inside[-1]
    gas = readings[end] - readings[start]
    counted = sum(
        kwh * (min(end, hour + HOUR) - max(start, hour)) / HOUR
        for hour, kwh in burner.items()
        if hour < end and hour + HOUR > start
    )
    if (
        end - start < MIN_CALIBRATION_DAYS * 24 * HOUR
        or gas < MIN_CALIBRATION_GAS
        or counted <= 0
    ):
        return None
    return Calibration(gas / counted, 1 / gas, start, end)


def burner_days(
    burner: Hourly, factor: float, tz: tzinfo
) -> dict[date, tuple[float, Kind]]:
    """The heat of each whole day, from what the boiler counts.

    factor: the heat for each kWh that it counts"""
    days: dict[date, list[float]] = defaultdict(list)
    for hour, kwh in burner.items():
        days[datetime.fromtimestamp(hour, tz).date()].append(kwh)
    whole = {d for d, v in days.items() if len(v) >= MIN_DAY_HOURS}
    one = timedelta(days=1)
    # After a gap, all the missed energy is on one day.
    return {
        d: (sum(days[d]) * factor, "gas")
        for d in sorted(whole)
        if {d - one, d + one} <= whole
    }


def fill_up(weeks: Sequence[Period], readings: Sequence[Period]) -> list[Period]:
    """The weeks that the boiler counted, and the reading periods outside them."""
    more = [
        r for r in readings if all(r.end < w.start or r.start > w.end for w in weeks)
    ]
    return sorted([*weeks, *more], key=lambda p: p.start)


def _efficiency(back: float) -> float:
    if back <= EFFICIENCY[0][0]:
        return EFFICIENCY[0][1]
    for (cool, high), (hot, low) in pairwise(EFFICIENCY):
        if back <= hot:
            return high + (low - high) * (back - cool) / (hot - cool)
    return EFFICIENCY[-1][1]


def boiler_use(burner: Hourly, hot_water: Hourly, back: Hourly) -> BoilerUse | None:
    """What the boiler did in the hours given, at least a day of them."""
    total = sum(burner.values())
    if len(burner) < 24 or total <= 0:
        return None
    for_tank = {h: min(kwh, hot_water.get(h, 0.0)) for h, kwh in burner.items()}
    # The return of an hour with both says little about the heating.
    heating = [
        (kwh, back[h])
        for h, kwh in burner.items()
        if kwh > 0 and h in back and for_tank[h] < MIN_HOT_WATER
    ]
    weight = sum(kwh for kwh, _ in heating)
    share = sum(for_tank.values()) / total
    mean = sum(kwh * t for kwh, t in heating) / weight if weight else None
    efficiency = None
    if weight:
        alone = sum(kwh * _efficiency(t) for kwh, t in heating) / weight
        efficiency = share * TANK_EFFICIENCY + (1 - share) * alone
    days = len(burner) / 24
    return BoilerUse(days, total / days, share if hot_water else None, mean, efficiency)


def pump_fit(
    heat_loss: float, heat_load: float, output: float, design: float
) -> PumpFit:
    """Where the line of the house meets that of the heat pump.

    heat_loss in W/K and heat_load in kW: of the house. output: of the heat pump at
    PUMP_OUTDOOR, in kW."""
    slope = heat_loss / 1000
    more = output * PUMP_PER_K

    def gives(outdoor: float) -> float:
        return output + more * (outdoor - PUMP_OUTDOOR)

    missing = heat_load - gives(design)
    return PumpFit(design + max(0.0, missing) / (slope + more), max(0.0, missing))


def with_rooms(
    periods: Sequence[Period], rooms: Mapping[str, Mapping[date, float]]
) -> list[Period]:
    """The periods with the temperature of each room that was measured for most
    of the time. rooms: the mean of each day."""
    result = []
    for period in periods:
        span = (period.end - period.start).days + 1
        dates = [period.start + timedelta(days=i) for i in range(span)]
        found = {
            name: [means[d] for d in dates if d in means]
            for name, means in rooms.items()
        }
        measured = {n: fmean(v) for n, v in found.items() if v and len(v) >= 0.8 * span}
        result.append(replace(period, rooms=measured))
    return result


def cold(periods: Sequence[Period]) -> list[Period]:
    """The periods in which the house was heated."""
    return [p for p in periods if p.outdoor < HEATING_LIMIT]


@dataclass(frozen=True)
class _Line:
    """Heat power against outdoor temperature, around the mean of the periods."""

    x: float
    y: float
    slope: float
    weight: float
    sxx: float
    # Half of a 95 % interval for one day of weight
    scatter: float

    def at(self, outdoor: float) -> tuple[float, float]:
        off = outdoor - self.x
        error = self.scatter * sqrt(1 / self.weight + off**2 / self.sxx)
        return self.y + self.slope * off, error


def _line(points: Sequence[tuple[float, float, float]]) -> _Line:
    """Through points of outdoor temperature, kW and days."""
    weight = sum(d for _, _, d in points)
    x = sum(d * out for out, _, d in points) / weight
    y = sum(d * kw for _, kw, d in points) / weight
    sxx = sum(d * (out - x) ** 2 for out, _, d in points) or 1e-9
    slope = sum(d * (out - x) * (kw - y) for out, kw, d in points) / sxx
    left = [sqrt(d) * (kw - y - slope * (out - x)) for out, kw, d in points]
    freedom = max(1.0, _independent(left) - 2)
    scatter = _t95(freedom) * sqrt(sum(r * r for r in left) / freedom)
    return _Line(x, y, slope, weight, sxx, scatter)


def fit_house(periods: Sequence[Period], design: float) -> HouseFit | None:
    """The line through heat power against outdoor temperature."""
    periods = cold(periods)
    if len(periods) < MIN_PERIODS:
        return None
    coldest = min(p.outdoor for p in periods)
    mildest = max(p.outdoor for p in periods)
    if mildest - coldest < MIN_SPREAD:
        return None
    line = _line([(p.outdoor, p.kw, p.days) for p in periods])
    if line.slope >= 0:
        return None
    load, load_error = line.at(design)
    return HouseFit(
        -line.slope * 1000,
        line.scatter / sqrt(line.sxx) * 1000,
        load,
        load_error,
        len(periods),
        coldest,
        mildest,
    )


def _hot_water(periods: Sequence[Period]) -> float | None:
    """What the meter shows in summer, in kW. Holidays and a cool week make a
    single one wrong."""
    warm = sorted(p.kw for p in periods if p.outdoor >= HEATING_LIMIT)
    return warm[len(warm) // 4] if warm else None


def compare_house(
    phases: Mapping[int, Sequence[Period]], changes: Sequence[Change]
) -> list[Comparison]:
    """The heat for the same weather and the same room temperature. That is far
    more certain than the W/K, which is only the slope of a line."""

    def compare(
        old: Sequence[Period], new: Sequence[Period], between: list[Change]
    ) -> Comparison | None:
        # One value for both: in a cool spring, the warm weeks still have some
        # heating in them, and two values would look like a change.
        known = [w for side in (old, new) if (w := _hot_water(side)) is not None]
        hot_water = min(known, default=HOT_WATER)
        sides = _shared(cold(old), cold(new))
        if min(map(len, sides)) < MIN_PERIODS:
            return None
        both = [*sides[0], *sides[1]]
        # Only rooms that were always measured, or another room looks like a
        # warmer house.
        rooms = set.intersection(*(set(p.rooms) for p in both))
        same = sum(p.days * p.outdoor for p in both) / sum(p.days for p in both)

        def heat(period: Period) -> float:
            inside = fmean(period.rooms[r] for r in rooms) if rooms else INDOOR
            lift = (INDOOR - period.outdoor) / max(1.0, inside - period.outdoor)
            return (period.kw - hot_water) * lift

        (before, error_a), (after, error_b) = (
            _line([(p.outdoor, heat(p), p.days) for p in side]).at(same)
            for side in sides
        )
        if before <= 0 or after <= 0:
            return None
        share = after / before
        errors = [error_a / before, error_b / after, HOUSE_BIAS]
        if not rooms:
            errors.append(INDOOR_ERROR / (INDOOR - same))
        kinds = {p.kind for p in both}
        new_heating = any(c.new_heating for c in between)
        # The heat from 1 m³ cancels only with the same boiler on both sides.
        if len(kinds) > 1 or (new_heating and "gas" in kinds):
            errors.append(GAS_ERROR)
        return Comparison(
            tuple(c.name for c in between),
            len(sides[0]),
            len(sides[1]),
            share - 1,
            share * hypot(*errors),
        )

    ready = [p for p, periods in phases.items() if len(cold(periods)) >= MIN_PERIODS]
    return _compare_phases(phases, ready, changes, compare)
