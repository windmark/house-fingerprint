"""The method: heat balances of rooms at night, and of the whole house.

Plain Python with no Home Assistant import. docs/design.md explains the method.
Temperatures are in °C, times are Unix seconds, energy is in kWh of heat.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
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
WATER_ERROR: dict[Source, float] = {"both": 0.5, "flow": 2.0, "curve": 2.5}
CURVE_FOOT = 20.0
# What people, devices and stored sun add, as K of indoor over outdoor.
FREE_HEAT = 2.0

NIGHT_HOURS = 6
MIN_HOURS = 5
MAX_DRIFT = 0.7
MIN_LIFT = 8.0
MIN_WATER_LIFT = 6.0
MIN_DEMAND = 80.0
MIN_NIGHTS = 10

HEATING_LIMIT = 14.0
# The part of a reading period that may be warmer than that.
MAX_WARM = 0.1
MIN_DAYS = 10
MIN_PERIODS = 6
MIN_SPREAD = 5.0

Z95 = 1.96
# A night is at least this similar to the one before it.
MIN_SIMILAR = 0.3
# How far off the heat from 1 m³ of gas can be, as a share.
GAS_ERROR = 0.15
# How much the ratio can drift for each K outside that no night has measured.
DRIFT_PER_K = 0.01
# Free heat is only roughly known. This part of a difference in radiator output
# between two phases can look like a change of the heat loss.
BIAS = 0.02
BIAS_PER_OUTPUT = 0.25


@dataclass(frozen=True)
class Curve:
    """A heating curve, set at the controller on a day."""

    start: date
    design_flow: float
    offset: float = 0.0
    spread: float = 2 * HALF_SPREAD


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
    day: date
    indoor: float
    outdoor: float
    # Mean of flow and return
    water: float
    source: Source
    half_spread: float = HALF_SPREAD

    @property
    def start(self) -> date:
        return self.day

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


@dataclass(frozen=True)
class Period:
    """Heat used over some time, from a meter."""

    start: date
    end: date
    outdoor: float
    kw: float
    days: float
    kind: Kind


@dataclass(frozen=True)
class HouseFit:
    # W/K
    heat_loss: float
    heat_loss_error: float
    # kW at the design temperature, hot water included
    heat_load: float
    periods: int
    coldest: float
    mildest: float


@dataclass(frozen=True)
class Comparison:
    """What the changes between two phases did."""

    changes: tuple[str, ...]
    before: int
    after: int
    # Change of the heat loss as a share, −0.2 for 20 % less, and its 95 % error.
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


def judge_nights(
    indoor: Hourly,
    outdoor: Hourly,
    flow: Hourly,
    back: Hourly,
    demand: Hourly,
    curves: Sequence[Curve],
    design: float,
    tz: tzinfo,
) -> dict[date, Night | Skip]:
    """Each night, or why it does not count: the room and its radiator must be in
    balance."""
    by_day: dict[date, list[int]] = defaultdict(list)
    for hour in sorted(indoor.keys() & outdoor.keys()):
        local = datetime.fromtimestamp(hour, tz)
        if local.hour < NIGHT_HOURS:
            by_day[local.date()].append(hour)

    curves = sorted(curves, key=lambda c: c.start)
    nights: dict[date, Night | Skip] = {}
    for day, hours in by_day.items():
        if len(hours) < MIN_HOURS:
            nights[day] = "no_data"
            continue
        room = [indoor[h] for h in hours]
        outside = fmean(outdoor[h] for h in hours)
        if abs(room[-1] - room[0]) > MAX_DRIFT:
            nights[day] = "unsteady"
            continue
        # A sensor that is gone, for example with its valve, closes nothing.
        asked = [demand[h] for h in hours if h in demand]
        if asked and fmean(asked) < MIN_DEMAND:
            nights[day] = "valve_closed"
            continue

        source: Source
        measured = [flow[h] for h in hours if h in flow]
        halves = [(flow[h] - back[h]) / 2 for h in hours if h in flow and h in back]
        curve = next((c for c in reversed(curves) if c.start < day), None)
        if len(halves) >= MIN_HOURS:
            source, water, half = "both", median(measured), max(0.0, median(halves))
        elif len(measured) >= MIN_HOURS:
            source, water, half = "flow", median(measured), HALF_SPREAD
        elif curve:
            source, half = "curve", curve.spread / 2
            water = curve_flow(outside, curve, design)
        else:
            nights[day] = "no_water"
            continue
        night = Night(day, fmean(room), outside, water - half, source, half)
        if night.indoor - night.outdoor < MIN_LIFT:
            nights[day] = "mild"
        elif night.water - night.indoor < MIN_WATER_LIFT:
            nights[day] = "heating_off"
        else:
            nights[day] = night
    return nights


def room_nights(
    indoor: Hourly,
    outdoor: Hourly,
    flow: Hourly,
    back: Hourly,
    demand: Hourly,
    curves: Sequence[Curve],
    design: float,
    tz: tzinfo,
) -> list[Night]:
    """Only the nights that count."""
    judged = judge_nights(indoor, outdoor, flow, back, demand, curves, design, tz)
    return [night for night in judged.values() if isinstance(night, Night)]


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


def meter_days(
    daily: Mapping[date, tuple[float, Kind]], outdoor: Hourly, tz: tzinfo
) -> list[Period]:
    """One period for each whole day of a meter sensor."""
    hours: dict[date, list[float]] = defaultdict(list)
    for hour, value in outdoor.items():
        hours[datetime.fromtimestamp(hour, tz).date()].append(value)
    return [
        Period(day, day, fmean(hours[day]), kwh / 24, 1.0, kind)
        for day, (kwh, kind) in sorted(daily.items())
        if len(hours[day]) >= 20 and kwh >= 0
    ]


def reading_periods(
    readings: Mapping[int, float], factor: float, outdoor: Hourly, tz: tzinfo
) -> list[Period]:
    """One period between each two manual readings, at least a day apart."""
    periods = []
    times = sorted(readings)
    if not times:
        return []
    start = times[0]
    for end in times[1:]:
        if end - start < 24 * HOUR:
            continue
        inside = [outdoor[h] for h in sorted(outdoor) if start <= h < end]
        length = (end - start) / HOUR
        # On warm days the heat no longer follows the weather, so a period with a
        # summer in it lies on no line.
        days = [fmean(inside[i : i + 24]) for i in range(0, len(inside), 24)]
        warm = sum(day >= HEATING_LIMIT for day in days)
        if len(inside) >= 0.8 * length and warm <= MAX_WARM * len(days):
            periods.append(
                Period(
                    datetime.fromtimestamp(start, tz).date(),
                    # The day of the reading itself belongs to what comes after it.
                    datetime.fromtimestamp(end, tz).date() - timedelta(days=1),
                    fmean(inside),
                    (readings[end] - readings[start]) * factor / length,
                    length / 24,
                    "gas",
                )
            )
        start = end
    return periods


def fit_house(periods: Sequence[Period], design: float) -> HouseFit | None:
    """The line through heat power against outdoor temperature."""
    cold = [p for p in periods if p.outdoor < HEATING_LIMIT]
    daily = all(p.days == 1 for p in cold)
    if len(cold) < (MIN_DAYS if daily else MIN_PERIODS):
        return None
    coldest = min(p.outdoor for p in cold)
    mildest = max(p.outdoor for p in cold)
    if mildest - coldest < MIN_SPREAD:
        return None
    weight = sum(p.days for p in cold)
    x = sum(p.days * p.outdoor for p in cold) / weight
    y = sum(p.days * p.kw for p in cold) / weight
    sxx = sum(p.days * (p.outdoor - x) ** 2 for p in cold)
    slope = sum(p.days * (p.outdoor - x) * (p.kw - y) for p in cold) / sxx
    if slope >= 0:
        return None
    left = [sqrt(p.days) * (p.kw - y - slope * (p.outdoor - x)) for p in cold]
    freedom = max(1.0, _independent(left) - 2)
    error = _t95(freedom) * sqrt(sum(r * r for r in left) / freedom / sxx)
    return HouseFit(
        -slope * 1000,
        error * 1000,
        y + slope * (design - x),
        len(cold),
        coldest,
        mildest,
    )


def compare_house(
    phases: Mapping[int, Sequence[Period]], changes: Sequence[Change], design: float
) -> list[Comparison]:
    def compare(
        old: Sequence[Period], new: Sequence[Period], between: list[Change]
    ) -> Comparison | None:
        old, new = _shared(old, new)
        before, after = fit_house(old, design), fit_house(new, design)
        if not before or not after:
            return None
        share = after.heat_loss / before.heat_loss
        errors = [fit.heat_loss_error / fit.heat_loss for fit in (before, after)]
        kinds = {p.kind for p in (*old, *new)}
        new_heating = any(c.new_heating for c in between)
        # The heat from 1 m³ cancels only with the same boiler on both sides.
        if len(kinds) > 1 or (new_heating and "gas" in kinds):
            errors.append(GAS_ERROR)
        return Comparison(
            tuple(c.name for c in between),
            before.periods,
            after.periods,
            share - 1,
            share * hypot(*errors),
        )

    ready = [p for p, periods in phases.items() if fit_house(periods, design)]
    return _compare_phases(phases, ready, changes, compare)
