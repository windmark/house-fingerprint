"""The method: heat balances of rooms at night, and of the whole house.

Plain Python with no Home Assistant import. docs/design.md explains the method.
Temperatures are in °C, times are Unix seconds, energy is in kWh of heat.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from itertools import pairwise
from math import sqrt
from statistics import fmean, median, stdev
from typing import Literal

type Hourly = Mapping[int, float]
type Source = Literal["sensor", "curve"]

HOUR = 3600
# Radiator output grows with (water − room) to this power (EN 442).
EXPONENT = 1.3
# Half of a usual 5 K spread between flow and return.
HALF_SPREAD = 2.5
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
MIN_DAYS = 10
MIN_PERIODS = 6
MIN_SPREAD = 5.0

Z95 = 1.96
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


@dataclass(frozen=True)
class Change:
    """Work on the house. The days from start to end belong to no phase."""

    name: str
    start: date
    end: date


@dataclass(frozen=True)
class Night:
    day: date
    indoor: float
    outdoor: float
    water: float
    source: Source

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


@dataclass(frozen=True)
class Period:
    """Heat used over some time, from a meter."""

    start: date
    end: date
    outdoor: float
    kw: float
    days: float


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
    # None while the phases share no weather or no source of the flow temperature.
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


def room_nights(
    indoor: Hourly,
    outdoor: Hourly,
    flow: Hourly,
    demand: Hourly,
    curves: Sequence[Curve],
    design: float,
    tz: tzinfo,
) -> list[Night]:
    """The nights on which the room and its radiator were in balance."""
    by_day: dict[date, list[int]] = defaultdict(list)
    for hour in sorted(indoor.keys() & outdoor.keys()):
        local = datetime.fromtimestamp(hour, tz)
        if local.hour < NIGHT_HOURS:
            by_day[local.date()].append(hour)

    curves = sorted(curves, key=lambda c: c.start)
    nights = []
    for day, hours in by_day.items():
        if len(hours) < MIN_HOURS:
            continue
        room = [indoor[h] for h in hours]
        outside = fmean(outdoor[h] for h in hours)
        if abs(room[-1] - room[0]) > MAX_DRIFT:
            continue
        # A sensor that is gone, for example with its valve, closes nothing.
        asked = [demand[h] for h in hours if h in demand]
        if asked and fmean(asked) < MIN_DEMAND:
            continue

        measured = [flow[h] for h in hours if h in flow]
        curve = next((c for c in reversed(curves) if c.start < day), None)
        if len(measured) >= MIN_HOURS:
            source: Source = "sensor"
            water = median(measured) - HALF_SPREAD
        elif curve:
            source = "curve"
            water = curve_flow(outside, curve, design) - HALF_SPREAD
        else:
            continue
        night = Night(day, fmean(room), outside, water, source)
        if (
            night.indoor - night.outdoor >= MIN_LIFT
            and night.water - night.indoor >= MIN_WATER_LIFT
        ):
            nights.append(night)
    return nights


def _independent(values: Sequence[float]) -> float:
    """How many independent values a series is worth, given that each one is
    similar to the one before it."""
    mean = fmean(values)
    total = sum((v - mean) ** 2 for v in values)
    if not total:
        return len(values)
    rho = sum((a - mean) * (b - mean) for a, b in pairwise(values)) / total
    rho = min(max(rho, 0.0), 0.9)
    return max(2.0, len(values) * (1 - rho) / (1 + rho))


def fit_room(nights: Sequence[Night]) -> RoomFit | None:
    """The room's ratio, from nights with the same source."""
    if len(nights) < MIN_NIGHTS:
        return None
    ratios = [n.ratio for n in sorted(nights, key=lambda n: n.day)]
    middle = median(ratios)
    # 1.253: the median of a normal sample scatters that much more than its mean.
    error = Z95 * 1.253 * stdev(ratios) / sqrt(_independent(ratios)) / middle
    return RoomFit(
        middle,
        error,
        len(nights),
        min(n.outdoor for n in nights),
        max(n.outdoor for n in nights),
        nights[0].source,
    )


def best_fit(nights: Sequence[Night]) -> RoomFit | None:
    """The fit from the measured flow temperature, or else from the curve."""
    return fit_room([n for n in nights if n.source == "sensor"]) or fit_room(
        [n for n in nights if n.source == "curve"]
    )


def flow_for(ratio: float, target: float, outdoor: float) -> float:
    """The flow temperature that holds a room at its target."""
    lift = _power((target - outdoor - FREE_HEAT) / ratio, 1 / EXPONENT)
    return target + lift + HALF_SPREAD


def needed_flow(fit: RoomFit, target: float, design: float) -> tuple[float, float]:
    """The flow temperature for the design day, and its error."""
    beyond = max(0.0, fit.coldest - design) * DRIFT_PER_K
    error = min(0.9, sqrt(fit.error**2 + beyond**2))
    flow = flow_for(fit.ratio, target, design)
    return flow, flow_for(fit.ratio * (1 - error), target, design) - flow


def room_at(ratio: float, flow: float, outdoor: float) -> float:
    """The temperature a room gets at a flow temperature."""
    water = flow - HALF_SPREAD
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


def names_between(
    changes: Sequence[Change], before: int, after: int
) -> tuple[str, ...]:
    ordered = sorted(changes, key=lambda c: c.end)
    return tuple(c.name for c in ordered[before:after])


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


def compare_room(
    phases: Mapping[int, Sequence[Night]],
    changes: Sequence[Change],
    target: float,
    design: float,
) -> list[Comparison]:
    """Each phase with enough nights against the one before it."""
    ready = [p for p, nights in phases.items() if best_fit(nights)]
    results = []
    for a, b in pairwise(ready):
        names = names_between(changes, a, b)
        result = Comparison(names, len(phases[a]), len(phases[b]))
        for source in ("sensor", "curve"):
            old = [n for n in phases[a] if n.source == source]
            new = [n for n in phases[b] if n.source == source]
            if not old or not new:
                continue
            old, new = _shared(old, new)
            before, after = fit_room(old), fit_room(new)
            if before and after:
                share = before.ratio / after.ratio
                outputs = [median(n.output for n in side) for side in (old, new)]
                bias = BIAS + BIAS_PER_OUTPUT * abs(1 - outputs[1] / outputs[0])
                result = Comparison(
                    names,
                    before.nights,
                    after.nights,
                    share - 1,
                    share * sqrt(before.error**2 + after.error**2 + bias**2),
                    flow_for(before.ratio, target, design),
                    flow_for(after.ratio, target, design),
                )
                break
        results.append(result)
    return results


def meter_days(
    daily: Mapping[date, float], outdoor: Hourly, tz: tzinfo
) -> list[Period]:
    """One period for each whole day of a meter sensor."""
    hours: dict[date, list[float]] = defaultdict(list)
    for hour, value in outdoor.items():
        hours[datetime.fromtimestamp(hour, tz).date()].append(value)
    return [
        Period(day, day, fmean(hours[day]), kwh / 24, 1.0)
        for day, kwh in sorted(daily.items())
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
        inside = [v for h, v in outdoor.items() if start <= h < end]
        length = (end - start) / HOUR
        if len(inside) >= 0.8 * length:
            periods.append(
                Period(
                    datetime.fromtimestamp(start, tz).date(),
                    datetime.fromtimestamp(end, tz).date(),
                    fmean(inside),
                    (readings[end] - readings[start]) * factor / length,
                    length / 24,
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
    error = sqrt(sum(r * r for r in left) / freedom / sxx)
    return HouseFit(
        -slope * 1000,
        Z95 * error * 1000,
        y + slope * (design - x),
        len(cold),
        coldest,
        mildest,
    )


def compare_house(
    phases: Mapping[int, Sequence[Period]], changes: Sequence[Change], design: float
) -> list[Comparison]:
    ready = [p for p, periods in phases.items() if fit_house(periods, design)]
    results = []
    for a, b in pairwise(ready):
        names = names_between(changes, a, b)
        old, new = _shared(phases[a], phases[b])
        before, after = fit_house(old, design), fit_house(new, design)
        if not before or not after:
            results.append(Comparison(names, len(phases[a]), len(phases[b])))
            continue
        share = after.heat_loss / before.heat_loss
        error = share * sqrt(
            (before.heat_loss_error / before.heat_loss) ** 2
            + (after.heat_loss_error / after.heat_loss) ** 2
        )
        results.append(
            Comparison(names, before.periods, after.periods, share - 1, error)
        )
    return results
