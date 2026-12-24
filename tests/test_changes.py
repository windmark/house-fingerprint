"""Before and after a change: what is claimed, and what is not."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.house_fingerprint.core import (
    HOUR,
    Change,
    Curve,
    by_phase,
    compare_house,
    compare_room,
    meter_days,
    reading_periods,
    weeks,
)
from tests.simulation import DESIGN, TZ, heat_by_day, stamp, weather
from tests.test_core import DEC, NEXT_DEC, WINDOWS, daily, nights_of

PUMP = Change("Heat pump", date(2027, 4, 5), date(2027, 4, 12), new_heating=True)
CURVE = Curve(date(2026, 11, 1), 60.0)
COOL = Curve(date(2027, 4, 12), 50.0)

# What the user of an unchanged house can have before and after a heat pump:
# another spread, a return sensor or none, and a curve that is not quite right.
UNCHANGED = {
    "other spread, return measured": (
        {"half_spread": 7.5, "back": True},
        {"half_spread": 2.5, "back": True},
    ),
    "other spread, return unknown": ({"half_spread": 4.0}, {"half_spread": 2.5}),
    "curve 3 K too low": (
        {"sensor": False},
        {"sensor": False, "entered": Curve(date(2027, 11, 1), 57.0)},
    ),
    "curve 3 K too high": (
        {"sensor": False},
        {"sensor": False, "entered": Curve(date(2027, 11, 1), 63.0)},
    ),
    "curve, then sensors": ({"sensor": False}, {"back": True}),
    "curve, then sensors and cooler water": (
        {"sensor": False},
        {"back": True, "curve": COOL},
    ),
}


@pytest.mark.parametrize("case", UNCHANGED)
def test_a_heat_pump_is_not_taken_for_better_walls(case):
    before, after = UNCHANGED[case]
    clear = 0
    for seed in range(10):
        nights = nights_of(seed=seed, **before) + nights_of(
            NEXT_DEC, seed=seed + 50, **after
        )
        (result,) = compare_room(by_phase(nights, [PUMP]), [PUMP], 20, DESIGN)
        clear += result.clear
    assert clear <= 1


def test_new_windows_show_through_a_heat_pump():
    """The way it goes in many homes: a curve now, sensors after the heat pump,
    and new windows in the same spring."""
    changes = [PUMP, WINDOWS]
    clear = 0
    for seed in range(8):
        nights = (
            nights_of(seed=seed, sensor=False)
            + nights_of(date(2027, 4, 13), 20, 6, seed=seed + 20, back=True, curve=COOL)
            + nights_of(NEXT_DEC, seed=seed + 50, back=True, loss=45 * 0.7, curve=COOL)
        )
        last = compare_room(by_phase(nights, changes), changes, 20, DESIGN)[-1]
        assert "New windows" in last.changes
        assert last.heat_loss == pytest.approx(-0.3, abs=last.error)
        clear += last.clear
    assert clear >= 7


def test_a_short_spring_does_not_block_the_result():
    changes = [PUMP, WINDOWS]
    nights = (
        nights_of(back=True)
        + nights_of(date(2027, 4, 14), 18, 9, seed=3, back=True)
        + nights_of(NEXT_DEC, seed=9, mean=-3, loss=30, back=True)
    )
    (*_, last) = compare_room(by_phase(nights, changes), changes, 20, DESIGN)
    assert last.changes == ("Heat pump", "New windows")
    assert last.heat_loss is not None


@pytest.mark.parametrize("true_factor", (8.5, 9.5, 10.4))
def test_a_wrong_gas_factor_is_not_taken_for_better_walls(true_factor):
    """9.5 kWh from 1 m³ is entered. The house stays the same."""
    old, new = weather(DEC, 90, 2), weather(NEXT_DEC, 90, 2, seed=8)
    gas = {h: k / true_factor * 9.5 for h, k in heat_by_day(old, 270).items()}
    periods = meter_days(daily(gas, "gas"), old, TZ) + meter_days(
        daily(heat_by_day(new, 270)), new, TZ
    )
    phases = {p: weeks(d) for p, d in by_phase(periods, [PUMP]).items()}
    (result,) = compare_house(phases, [PUMP])
    assert not result.clear


def test_a_reading_on_the_first_day_of_the_work_ends_the_week_before():
    start = stamp(WINDOWS.start) + 8 * HOUR
    outdoor = weather(date(2027, 4, 1), 40, 5)
    periods = reading_periods(
        {start - 7 * 24 * HOUR: 100.0, start: 150.0}, 9.5, outdoor, TZ
    )
    assert list(by_phase(periods, [WINDOWS])) == [0]
