"""What the boiler counts: its gas, the hot water, and a heat pump in its place."""

from __future__ import annotations

from datetime import date
from itertools import pairwise

import pytest

from custom_components.house_fingerprint.core import (
    BURNER_KWH,
    EXPONENT,
    HOUR,
    Curve,
    Night,
    boiler_use,
    burner_days,
    calibrate,
    cold,
    fill_up,
    fit_house,
    fit_room,
    judge_nights,
    meter_days,
    pump_fit,
    reading_periods,
    tank_hours,
    weeks,
)
from tests.simulation import DESIGN, TZ, flows, heat_by_day, room, weather

START = date(2026, 12, 1)
CURVE = Curve(date(2026, 11, 1), 60.0)
# What the simulated boiler counts for 1 m³: wrong by 12 %, like a real one
COUNTS = BURNER_KWH * 1.12


def ratio(indoor, outdoor, flow, tank=None):
    back = {h: f - 5 for h, f in flow.items()}
    nights = judge_nights(
        indoor, outdoor, flow, back, {}, [], DESIGN, TZ, tank=tank
    ).values()
    return fit_room([n for n in nights if isinstance(n, Night)]).ratio


@pytest.mark.parametrize("every", (3, 4, 8))
def test_a_tank_that_is_heated_often_does_not_change_the_room(every):
    """A quarter of an hour of hot water, which is only 5 K in the hourly mean."""
    outdoor = weather(START, 60, 1)
    flow = flows(outdoor, CURVE)
    true = ratio(room(outdoor, flow), outdoor, flow)
    charged = [h for i, h in enumerate(outdoor) if i % every == 0]
    # The radiators get three quarters of the hour.
    radiators = flow | {
        h: 22.5 + (flow[h] - 22.5) * 0.75 ** (1 / EXPONENT) for h in charged
    }
    indoor = room(outdoor, radiators)
    shown = flow | {h: flow[h] + 5 for h in charged}
    tank = tank_hours(dict.fromkeys(charged, 1.5), dict.fromkeys(outdoor, 6.0))
    assert ratio(indoor, outdoor, shown, tank) == pytest.approx(true, rel=0.02)
    if every < 8:
        assert ratio(indoor, outdoor, shown) < 0.92 * true


def test_a_boiler_with_only_hot_water_leaves_the_hours_as_they_are():
    assert tank_hours({0: 2.0, HOUR: 0.01, 2 * HOUR: 1.0}, {0: 2.0, HOUR: 5.0}) == {
        0: 1.0,
        2 * HOUR: 0.0,
    }


def boiler(days=60, loss=270):
    """The outdoor temperature, the gas in m³ and what the boiler counts."""
    outdoor = weather(START, days, 3)
    gas = {h: k / 9.5 for h, k in heat_by_day(outdoor, loss).items()}
    return outdoor, gas, {h: m * COUNTS for h, m in gas.items()}


def read(gas, *hours):
    """The meter at the given hours after the start, to whole m³."""
    values, times = list(gas.values()), list(gas)
    return {times[0] + int(n * HOUR): round(5000 + sum(values[:n])) for n in hours}


def test_two_readings_calibrate_the_boiler():
    _, gas, burner = boiler()
    found = calibrate(read(gas, 24, 24 * 8), burner)
    assert found.factor == pytest.approx(1 / COUNTS, rel=0.02)
    assert abs(found.factor * COUNTS - 1) < found.error


@pytest.mark.parametrize("hours", ((24,), (24, 72), ()))
def test_too_few_readings_do_not(hours):
    _, gas, burner = boiler()
    assert calibrate(read(gas, *hours), burner) is None
    assert calibrate(read(gas, 24, 24 * 8), {}) is None


def test_readings_from_before_the_boiler_counted_do_not_calibrate_it():
    _, gas, burner = boiler()
    late = {h: k for i, (h, k) in enumerate(burner.items()) if i >= 24 * 20}
    readings = read(gas, 0, 24 * 25, 24 * 35)
    assert calibrate(readings, late).factor == pytest.approx(1 / COUNTS, rel=0.02)
    assert calibrate(read(gas, 0, 24 * 25), late) is None


def test_the_boiler_measures_the_house_without_more_readings():
    outdoor, gas, burner = boiler()
    factor = calibrate(read(gas, 0, 24 * 7), burner).factor * 9.5
    periods = weeks(meter_days(burner_days(burner, factor, TZ), outdoor, TZ))
    fit = fit_house(periods, DESIGN)
    assert fit.heat_loss == pytest.approx(270, rel=0.06)


def test_readings_fill_the_time_before_the_boiler_counted():
    outdoor, gas, burner = boiler()
    late = {h: k for i, (h, k) in enumerate(burner.items()) if i >= 24 * 28}
    readings = read(gas, 0, 24 * 7, 24 * 14, 24 * 21, 24 * 28, 24 * 35)
    counted = weeks(meter_days(burner_days(late, 9.5 / COUNTS, TZ), outdoor, TZ))
    periods = fill_up(counted, reading_periods(readings, 9.5, outdoor, TZ))
    assert all(a.end < b.start for a, b in pairwise(periods))
    assert len(cold(periods)) == len(cold(counted)) + 4


def test_a_gap_puts_no_lost_energy_on_one_day():
    _, _, burner = boiler(10)
    hours = list(burner)
    lost = {h: k for h, k in burner.items() if not hours[96] <= h < hours[120]}
    days = burner_days(lost, 1.0, TZ)
    # The day itself, both beside it, and the first and the last
    assert len(days) == 10 - 5


def test_what_the_boiler_did():
    hours = [i * HOUR for i in range(48)]
    burner = dict.fromkeys(hours, 5.0)
    hot_water = dict.fromkeys(hours[::5], 2.5)
    back = {h: 60.0 if h in hot_water else 40.0 for h in hours}
    use = boiler_use(burner, hot_water, back)
    assert use.days == 2
    assert use.kwh == 120
    assert use.hot_water == pytest.approx(10 * 2.5 / 240)
    # Not the 60 °C of the tank
    assert use.back == 40
    assert 0.93 < use.efficiency < 0.943
    warm = boiler_use(burner, {}, dict.fromkeys(hours, 65.0))
    assert warm.efficiency == pytest.approx(0.88)
    assert warm.hot_water is None
    assert boiler_use(burner, hot_water, {}).efficiency is None
    assert boiler_use(dict.fromkeys(hours, 0.0), {}, back) is None


def test_where_a_heat_pump_needs_help():
    small, large = (pump_fit(400, 13, kw, DESIGN) for kw in (6, 10))
    assert small.alone > large.alone > DESIGN
    assert small.missing > large.missing > 0
    # At that temperature, the house needs just what the heat pump gives.
    needs = 13 - 0.4 * (large.alone - DESIGN)
    assert needs == pytest.approx(10 * (1 + 0.02 * (large.alone + 7)))
    enough = pump_fit(200, 7, 10, DESIGN)
    assert (enough.alone, enough.missing) == (DESIGN, 0)
