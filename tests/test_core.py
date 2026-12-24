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
    judge_nights,
    meter_days,
    needed_flow,
    phase_of,
    reading_periods,
    room_at,
    weeks,
    with_rooms,
)
from tests.simulation import DESIGN, TZ, flows, heat_by_day, room, stamp, weather

DEC = date(2026, 12, 1)
NEXT_DEC = date(2027, 12, 1)
CURVE = Curve(date(2026, 11, 1), 60.0)
WINDOWS = Change("New windows", date(2027, 5, 3), date(2027, 5, 20))


def room_nights(*args):
    """Only the nights that count."""
    return [n for n in judge_nights(*args).values() if isinstance(n, Night)]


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

    # From 6:00 to 6:00
    hours = tuple(stamp(date(2026, 12, 5)) + i * HOUR for i in range(-18, 6))

    def one(self, *, indoor=20.0, outdoor=0.0, flow=45.0, drift=0.0, **more):
        return room_nights(
            {h: indoor + drift * max(0, i - 18) / 5 for i, h in enumerate(self.hours)},
            dict.fromkeys(self.hours[: more.pop("n", 24)], outdoor),
            (flow if isinstance(flow, dict) else dict.fromkeys(self.hours, flow))
            if flow
            else {},
            more.pop("back", {}),
            more.pop("demand", {}),
            more.pop("curves", []),
            DESIGN,
            TZ,
        )

    def test_a_steady_night_counts(self):
        (night,) = self.one()
        assert (night.day, night.indoor, night.outdoor) == (date(2026, 12, 5), 20, 0)
        assert (night.water, night.source) == (pytest.approx(42.5), "flow")
        assert night.start == date(2026, 12, 4)

    def test_a_return_sensor_gives_the_mean(self):
        (night,) = self.one(back=dict.fromkeys(self.hours, 37.0))
        assert (night.water, night.source, night.half_spread) == (
            pytest.approx(41.0),
            "both",
            4.0,
        )

    @pytest.mark.parametrize(
        "case",
        (
            {"n": 22},
            {"drift": -1.0},
            {"outdoor": 13.0},
            {"flow": 28.0},
            {"flow": None},
            {"flow": None, "curves": [Curve(date(2026, 12, 4), 60)]},
        ),
    )
    def test_a_night_out_of_balance_does_not(self, case):
        assert self.one(**case) == []

    def test_the_curve_counts_after_its_first_whole_day(self):
        curves = [Curve(date(2026, 12, 3), 60), Curve(date(2026, 11, 1), 70)]
        (night,) = self.one(flow=None, curves=curves)
        assert night.source == "curve"
        assert night.water == pytest.approx(curve_flow(0, curves[0], DESIGN) - 2.5)

    def test_a_setback_counts_with_the_whole_day(self):
        """8 of 24 hours are 9 K cooler."""
        flow = {h: 36.0 if i >= 16 else 45.0 for i, h in enumerate(self.hours)}
        (night,) = self.one(flow=flow)
        assert night.water == pytest.approx(42.5 - 3, abs=0.3)
        curve = Curve(date(2026, 11, 1), 60, night_reduction=9)
        (entered,) = self.one(flow=None, curves=[curve])
        steady = curve_flow(0, curve, DESIGN) - 2.5
        assert entered.water == pytest.approx(steady - 3, abs=0.3)

    def test_hot_water_for_the_tank_does_not_heat_the_room(self):
        flow = {h: 70.0 if i in (3, 9) else 45.0 for i, h in enumerate(self.hours)}
        (night,) = self.one(flow=flow)
        assert night.water == pytest.approx(42.5)

    def test_heating_for_a_part_of_the_day_is_not_taken_for_the_tank(self):
        flow = {h: 55.0 if i < 9 else 25.0 for i, h in enumerate(self.hours)}
        (night,) = self.one(flow=flow)
        assert night.water > 30

    def test_a_valve_that_closes_by_day_is_noted(self):
        demand = {h: 100.0 if i >= 18 else 40.0 for i, h in enumerate(self.hours)}
        (night,) = self.one(demand=demand)
        assert night.throttled

    def test_a_new_heating_ends_the_curve_before_it(self):
        curve = Curve(date(2026, 11, 1), 60)
        nights = [
            judge_nights(
                dict.fromkeys(self.hours, 20.0),
                dict.fromkeys(self.hours, 0.0),
                {},
                {},
                {},
                [curve],
                DESIGN,
                TZ,
                [renewed],
            )[date(2026, 12, 5)]
            for renewed in (date(2026, 12, 1), date(2026, 11, 1))
        ]
        assert nights[0] == "no_water"
        assert isinstance(nights[1], Night)

    def test_a_closed_valve_does_not_count(self):
        assert self.one(demand=dict.fromkeys(self.hours, 40.0)) == []
        assert len(self.one(demand=dict.fromkeys(self.hours, 95.0))) == 1


@pytest.mark.parametrize("valve", (True, False))
def test_a_valve_that_holds_back_shows_when_the_curve_changes(valve):
    """With an open valve, cooler water makes the room cooler."""
    outdoor = weather(DEC, 40, 1)
    hot, cool = Curve(date(2026, 11, 1), 65.0), Curve(date(2026, 12, 20), 57.0)
    flow = flows(outdoor, hot) | {
        h: f for h, f in flows(outdoor, cool).items() if h >= stamp(cool.start)
    }
    indoor = dict.fromkeys(outdoor, 20.0) if valve else room(outdoor, flow)
    nights = room_nights(indoor, outdoor, {}, {}, {}, [hot, cool], DESIGN, TZ)
    assert fit_room(nights).held_back is valve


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
    outdoor = weather(DEC, 120, 1)
    fit = fit_house(
        weeks(meter_days(daily(heat_by_day(outdoor, loss)), outdoor, TZ)), DESIGN
    )
    assert fit.heat_loss == pytest.approx(loss, rel=0.05)
    load = loss * 31 / 1000 + 0.4
    assert fit.heat_load == pytest.approx(load, rel=0.05)
    assert abs(fit.heat_load - load) < fit.heat_load_error < 0.2 * load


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
    phases = {p: weeks(d) for p, d in by_phase(periods, [WINDOWS]).items()}
    (result,) = compare_house(phases, [WINDOWS])
    assert result.clear
    assert result.error < 0.1
    # Free heat stays, so a little more heat is saved than heat loss.
    assert result.heat_loss == pytest.approx(220 / 270 - 1, abs=0.04)


@pytest.mark.parametrize("limit", (15.0, 19.0))
def test_a_cool_spring_is_not_taken_for_a_change(limit):
    """The warm weeks before the change still have heating in them."""
    old = weather(DEC, 90, 2) | weather(date(2027, 3, 1), 60, 15, seed=5)
    new = weather(date(2027, 6, 1), 60, 20, seed=6) | weather(NEXT_DEC, 90, 2, seed=8)
    outdoor = old | new
    heat = {h: 0.27 * max(0, limit - t) + 0.4 for h, t in outdoor.items()}
    periods = meter_days(daily(heat), outdoor, TZ)
    phases = {p: weeks(d) for p, d in by_phase(periods, [WINDOWS]).items()}
    (result,) = compare_house(phases, [WINDOWS])
    assert not result.clear


def test_two_readings_on_the_day_with_25_hours():
    start = stamp(date(2026, 10, 25))
    outdoor = dict.fromkeys(range(start, start + 25 * HOUR, HOUR), 5.0)
    (period,) = reading_periods({start: 0.0, start + 24 * HOUR: 9.0}, 9.5, outdoor, TZ)
    assert period.start == period.end
    assert with_rooms([period], {"a": {}})[0].rooms == {}


def test_warmer_rooms_are_not_taken_for_worse_windows():
    """The house is heated to 21.5 °C instead of 20 °C after the change."""
    old, new = weather(DEC, 90, 2), weather(NEXT_DEC, 90, 2, seed=8)
    heat = {h: 0.27 * (20 - t) + 0.4 for h, t in old.items()} | {
        h: 0.27 * (21.5 - t) + 0.4 for h, t in new.items()
    }
    periods = meter_days(daily(heat), old | new, TZ)
    phases = {p: weeks(d) for p, d in by_phase(periods, [WINDOWS]).items()}
    days = {
        day: 20.0 if day < WINDOWS.start else 21.5 for day in (p.start for p in periods)
    }
    known = {p: with_rooms(w, {"a": days}) for p, w in phases.items()}
    (without,) = compare_house(phases, [WINDOWS])
    (result,) = compare_house(known, [WINDOWS])
    assert without.heat_loss > 0.07
    assert result.heat_loss == pytest.approx(0, abs=0.01)


def test_house_needs_cold_and_mild_days():
    flat = dict.fromkeys(weather(DEC, 60, 1), 3.0)
    periods = weeks(meter_days(daily(heat_by_day(flat, 270)), flat, TZ))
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
    assert weeks([]) == []
    assert fit_house(periods, DESIGN).heat_loss == pytest.approx(270, rel=0.1)
