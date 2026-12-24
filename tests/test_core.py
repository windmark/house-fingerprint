"""The method finds the known values of simulated houses."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime

import pytest

from custom_components.house_fingerprint.core import (
    HOUR,
    MIN_NIGHTS,
    Change,
    Curve,
    Night,
    best_fit,
    by_phase,
    compare_house,
    compare_room,
    curve_flow,
    fit_house,
    fit_room,
    flow_for,
    meter_days,
    needed_flow,
    phase_of,
    reading_periods,
    room_at,
    room_nights,
)
from tests.simulation import DESIGN, TZ, flows, heat_by_day, room, stamp, weather

DEC = date(2026, 12, 1)
NEXT_DEC = date(2027, 12, 1)
CURVE = Curve(date(2026, 11, 1), 60.0)
WINDOWS = Change("New windows", date(2027, 5, 3), date(2027, 5, 20))


def nights_of(
    start=DEC,
    days=60,
    mean=1.0,
    *,
    seed=1,
    sensor=True,
    back=False,
    curve=CURVE,
    entered=None,
    half_spread=2.5,
    **house,
):
    """Nights with a flow sensor, also with a return sensor, or with the curve
    that was entered."""
    outdoor = weather(start, days, mean, seed)
    flow = flows(outdoor, curve)
    indoor = room(outdoor, flow, half_spread=half_spread, **house)
    return room_nights(
        indoor,
        outdoor,
        flow if sensor else {},
        {h: f - 2 * half_spread for h, f in flow.items()} if back else {},
        {},
        [entered or curve],
        DESIGN,
        TZ,
    )


def test_curve_meets_its_end_points():
    assert curve_flow(-14, CURVE, DESIGN) == pytest.approx(60)
    assert curve_flow(20, CURVE, DESIGN) == pytest.approx(20)
    assert curve_flow(25, CURVE, DESIGN) == pytest.approx(20)
    assert curve_flow(-14, Curve(date(2026, 1, 1), 60, 3), DESIGN) == pytest.approx(63)


def test_flow_and_room_are_inverse():
    for ratio in (0.2, 0.3, 0.5):
        for target in (18, 20, 23):
            flow = flow_for(ratio, target, DESIGN)
            assert room_at(ratio, flow, DESIGN) == pytest.approx(target, abs=0.01)


@pytest.mark.parametrize("loss", (30.0, 45.0, 60.0))
@pytest.mark.parametrize("sensor", (True, False))
def test_needed_flow_is_found(loss, sensor):
    """Against the flow that the same room really needs on the design day."""
    fit = best_fit(nights_of(loss=loss, sensor=sensor))
    assert fit is not None
    flow, error = needed_flow(fit, 20, DESIGN)
    # The simulated radiator is 14 W/K^1.3 and the free heat 60 W.
    truth = 20 + ((34 * loss - 60) / 14) ** (1 / 1.3) + 2.5
    assert abs(flow - truth) < error


@pytest.mark.parametrize("seed", range(5))
@pytest.mark.parametrize("cut", (0.15, 0.25, 0.4))
def test_new_windows_are_measured(seed, cut):
    nights = nights_of(seed=seed) + nights_of(
        NEXT_DEC, seed=seed + 50, loss=45 * (1 - cut)
    )
    (result,) = compare_room(by_phase(nights, [WINDOWS]), [WINDOWS], 20, DESIGN)
    assert result.changes == ("New windows",)
    assert result.clear
    assert result.heat_loss == pytest.approx(-cut, abs=0.06)
    assert result.flow_after < result.flow_before


def test_nothing_changed_is_not_clear():
    clear = 0
    for seed in range(20):
        nights = nights_of(seed=seed) + nights_of(NEXT_DEC, seed=seed + 50)
        (result,) = compare_room(by_phase(nights, [WINDOWS]), [WINDOWS], 20, DESIGN)
        clear += result.clear
        assert abs(result.heat_loss) < 0.05
    assert clear <= 1


@pytest.mark.parametrize("cooler", (50.0, 45.0))
@pytest.mark.parametrize("gains", (20.0, 60.0, 120.0))
def test_a_cooler_heating_curve_is_not_taken_for_new_windows(cooler, gains):
    """A heat pump lowers the water, so free heat has a larger share. The house
    itself is the same, or its windows are new, and both must be told apart."""
    for cut in (0.0, 0.25):
        inside = 0
        for seed in range(8):
            nights = nights_of(seed=seed, gains=gains) + nights_of(
                NEXT_DEC,
                seed=seed + 50,
                curve=Curve(date(2027, 11, 1), cooler),
                loss=45 * (1 - cut),
                gains=gains,
            )
            (result,) = compare_room(by_phase(nights, [WINDOWS]), [WINDOWS], 20, DESIGN)
            inside += abs(result.heat_loss + cut) <= result.error
            assert cut == 0 or result.clear
        assert inside >= 7


def test_a_mild_and_a_cold_winter_are_not_compared():
    nights = nights_of(mean=9) + nights_of(NEXT_DEC, mean=-9)
    results = compare_room(by_phase(nights, [WINDOWS]), [WINDOWS], 20, DESIGN)
    assert [r.heat_loss for r in results] == [None]


def test_a_curve_is_compared_with_a_sensor_only_with_a_larger_error():
    after = nights_of(NEXT_DEC, seed=9)
    (mixed,) = compare_room(
        by_phase(nights_of(sensor=False) + after, [WINDOWS]), [WINDOWS], 20, DESIGN
    )
    (same,) = compare_room(
        by_phase(nights_of() + after, [WINDOWS]), [WINDOWS], 20, DESIGN
    )
    assert mixed.error > 3 * same.error


def test_two_changes_in_one_spring_are_shown_together():
    pump = Change("Heat pump", date(2027, 4, 5), date(2027, 4, 12))
    changes = [WINDOWS, pump]
    nights = nights_of() + nights_of(NEXT_DEC, seed=9, loss=30)
    (result,) = compare_room(by_phase(nights, changes), changes, 20, DESIGN)
    assert result.changes == ("Heat pump", "New windows")


def test_phases():
    assert phase_of(date(2027, 5, 2), date(2027, 5, 2), [WINDOWS]) == 0
    assert phase_of(date(2027, 5, 3), date(2027, 5, 3), [WINDOWS]) is None
    assert phase_of(date(2027, 5, 20), date(2027, 5, 20), [WINDOWS]) is None
    assert phase_of(date(2027, 5, 21), date(2027, 5, 21), [WINDOWS]) == 1
    assert phase_of(date(2027, 5, 1), date(2027, 5, 30), [WINDOWS]) is None


class TestNights:
    """Which nights count."""

    hours = tuple(stamp(date(2026, 12, 5)) + i * HOUR for i in range(6))

    def one(self, *, indoor=20.0, outdoor=0.0, flow=45.0, drift=0.0, **more):
        return room_nights(
            {h: indoor + drift * i / 5 for i, h in enumerate(self.hours)},
            dict.fromkeys(self.hours[: more.pop("n", 6)], outdoor),
            dict.fromkeys(self.hours, flow) if flow else {},
            more.pop("back", {}),
            more.pop("demand", {}),
            more.pop("curves", []),
            DESIGN,
            TZ,
        )

    def test_a_steady_night_counts(self):
        (night,) = self.one()
        assert night == Night(date(2026, 12, 5), 20.0, 0.0, 42.5, "flow")

    def test_a_return_sensor_gives_the_mean(self):
        (night,) = self.one(back=dict.fromkeys(self.hours, 37.0))
        assert (night.water, night.source, night.half_spread) == (41.0, "both", 4.0)

    @pytest.mark.parametrize(
        "case",
        (
            {"n": 4},
            {"drift": -1.0},
            {"outdoor": 13.0},
            {"flow": 28.0},
            {"flow": None},
            {"flow": None, "curves": [Curve(date(2026, 12, 5), 60)]},
        ),
    )
    def test_a_night_out_of_balance_does_not(self, case):
        assert self.one(**case) == []

    def test_the_curve_set_the_day_before_is_used(self):
        curves = [Curve(date(2026, 12, 4), 60), Curve(date(2026, 11, 1), 70)]
        (night,) = self.one(flow=None, curves=curves)
        assert night.source == "curve"
        assert night.water == pytest.approx(curve_flow(0, curves[0], DESIGN) - 2.5)

    def test_a_closed_valve_does_not_count(self):
        assert self.one(demand=dict.fromkeys(self.hours, 40.0)) == []
        assert len(self.one(demand=dict.fromkeys(self.hours, 95.0))) == 1


def test_few_nights_give_no_answer():
    assert fit_room(nights_of(days=MIN_NIGHTS - 1)) is None


def test_similar_nights_widen_the_error():
    """Ten nights in a warm spell and ten in a cold one prove less than twenty
    that alternate."""
    low, high = 40.0, 42.0
    spells = [low] * 10 + [high] * 10
    mixed = [low, high] * 10
    first, second = (
        fit_room(
            [
                Night(date.fromordinal(740000 + i), 20.0, 0.0, w, "flow")
                for i, w in enumerate(series)
            ]
        )
        for series in (spells, mixed)
    )
    assert first.error > 2 * second.error


def daily(heat, kind="heat"):
    days = defaultdict(float)
    for hour, kwh in heat.items():
        days[datetime.fromtimestamp(hour, TZ).date()] += kwh
    return {day: (kwh, kind) for day, kwh in days.items()}


@pytest.mark.parametrize("loss", (180.0, 270.0))
def test_house_from_a_meter_sensor(loss):
    outdoor = weather(DEC, 60, 1)
    fit = fit_house(meter_days(daily(heat_by_day(outdoor, loss)), outdoor, TZ), DESIGN)
    assert fit.heat_loss == pytest.approx(loss, rel=0.05)
    assert fit.heat_load == pytest.approx(loss * 31 / 1000 + 0.4, rel=0.05)


def readings_of(heat, every, factor):
    total, out = 0.0, {}
    for i, (hour, kwh) in enumerate(heat.items()):
        if i % (every * 24) == 0:
            out[hour] = 5000 + total / factor
        total += kwh
    return out


def test_house_from_weekly_gas_readings():
    outdoor = weather(DEC, 120, 3)
    readings = readings_of(heat_by_day(outdoor, 270), 7, 9.5)
    periods = reading_periods(readings, 9.5, outdoor, TZ)
    assert len(periods) == 17
    fit = fit_house(periods, DESIGN)
    assert fit.heat_loss == pytest.approx(270, rel=0.1)


def test_house_before_and_after():
    old, new = weather(DEC, 90, 2), weather(NEXT_DEC, 90, 2, seed=8)
    periods = meter_days(
        daily(heat_by_day(old, 270) | heat_by_day(new, 220)), old | new, TZ
    )
    (result,) = compare_house(by_phase(periods, [WINDOWS]), [WINDOWS], DESIGN)
    assert result.clear
    assert result.heat_loss == pytest.approx(220 / 270 - 1, abs=0.04)


def test_house_needs_cold_and_mild_days():
    flat = dict.fromkeys(weather(DEC, 60, 1), 3.0)
    periods = meter_days(daily(heat_by_day(flat, 270)), flat, TZ)
    assert fit_house(periods, DESIGN) is None


def test_a_reading_from_last_winter_does_not_spoil_the_line():
    """Weekly readings, and one old reading from before the summer."""
    summer = weather(date(2026, 3, 1), 275, 14)
    winter = weather(DEC, 100, 3)
    outdoor = summer | winter
    heat = heat_by_day(outdoor, 270)
    total, readings = 0.0, {}
    for i, (hour, kwh) in enumerate(heat.items()):
        if i == 0 or (hour in winter and (hour - stamp(DEC)) % (7 * 24 * HOUR) == 0):
            readings[hour] = 5000 + total / 9.5
        total += kwh
    periods = reading_periods(readings, 9.5, outdoor, TZ)
    assert len(periods) == 14
    assert max(p.days for p in periods) == 7
    assert fit_house(periods, DESIGN).heat_loss == pytest.approx(270, rel=0.1)
