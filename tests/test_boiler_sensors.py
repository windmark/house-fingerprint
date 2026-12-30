"""The sensors of a boiler, in a real Home Assistant."""

from __future__ import annotations

from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.house_fingerprint.const import DOMAIN
from tests.conftest import NOW, START, record_means, record_meter
from tests.simulation import flows, heat_by_day, room, stamp, weather
from tests.test_integration import (
    CURVE,
    HOUSE_SENSOR,
    OUT,
    RETURN,
    STUDY,
    curve,
    results,
    set_up,
    study,
)

FLOW = "sensor.flow_temperature"
BURNER = "sensor.boiler_nrgtotal"
HOT_WATER = "sensor.boiler_dhw_nrg"
SETTING = "number.thermostat_hc1_designtemp"
COUNTS = 10.6


@pytest.fixture
async def boiler(home):
    """A house with a gateway at the boiler for the last days."""

    async def record(days):
        outdoor = weather(START, 62, 1)
        flow = flows(outdoor, CURVE)
        since = NOW.timestamp() - days * 86400
        new = {h: t for h, t in flow.items() if h >= since}
        gas = {h: k / 9.5 for h, k in heat_by_day(outdoor, 270).items()}
        burner = {h: m * COUNTS for h, m in gas.items() if h >= since}
        await record_means(
            home,
            {
                OUT: outdoor,
                STUDY: room(outdoor, flow, loss=45),
                FLOW: new,
                RETURN: {h: t - 5 for h, t in new.items()},
            },
        )
        await record_meter(home, BURNER, burner, "kWh", "energy")
        hot = {h: 1.0 if i % 6 == 0 else 0.0 for i, h in enumerate(burner)}
        await record_meter(home, HOT_WATER, hot, "kWh", "energy")
        return gas

    return record


OPTIONS = {
    "outdoor_sensors": [OUT],
    "flow_sensor": [FLOW],
    "return_sensor": [RETURN],
    "burner_energy": [BURNER],
    "hot_water_energy": [HOT_WATER],
}


async def read_meter(hass, gas, day):
    until = stamp(day)
    await hass.services.async_call(
        DOMAIN,
        "add_meter_reading",
        {
            "value": round(5000 + sum(m for h, m in gas.items() if h < until), 1),
            "time": f"{day} 00:00:00",
        },
        blocking=True,
    )


async def test_new_sensors_take_the_place_of_the_curve(boiler, home):
    await boiler(6)
    await set_up(home, study(), curve(), **OPTIONS)
    report = await results(home)
    (found,) = report["rooms"]
    assert found["source"] == "curve"
    assert report["sensor_nights"] == 6
    assert "6 so far" in report["detail"]
    assert not any("Add sensors" in s for s in report["next_steps"])
    # The nights with the sensors count for the next step from the first one on.
    assert report["test"]["advice"] != "wait"
    assert report["test"]["current"] == 60


async def test_after_enough_nights_only_the_sensors_count(boiler, home):
    await boiler(20)
    await set_up(home, study(), curve(), **OPTIONS)
    report = await results(home)
    assert report["rooms"][0]["source"] == "both"
    assert report["curve"] is None
    # The sensors agree with the curve that was entered.
    assert report["test"]["current"] == 60


async def test_the_boiler_is_calibrated_by_the_meter(boiler, home):
    gas = await boiler(30)
    await set_up(home, study(), curve(), heat_pump_output=6, **OPTIONS)
    report = await results(home)
    assert report["boiler"]["calibrated"] is False
    assert any("Read the gas meter now" in s for s in report["next_steps"])
    await read_meter(home, gas, NOW.date() - timedelta(days=20))
    await read_meter(home, gas, NOW.date() - timedelta(days=10))
    report = await results(home)
    used = report["boiler"]
    last = [m for h, m in gas.items() if NOW.timestamp() - 7 * 86400 <= h]
    assert used["calibrated"] is True
    assert used["gas"] == pytest.approx(sum(last[: 7 * 24]) / 7, rel=0.03)
    assert 0 < used["hot_water"] < 0.1
    assert 0.88 < used["efficiency"] < 0.98
    assert not any("gas meter" in s for s in report["next_steps"])
    assert "BOILER, LAST 7 DAYS" in report["summary"]
    state = home.states.get(f"{HOUSE_SENSOR}_gas_use_per_day")
    assert float(state.state) == pytest.approx(used["gas"], abs=0.1)
    assert home.states.get(f"{HOUSE_SENSOR}_boiler_efficiency")
    # Three weeks from the boiler alone, without a reading for each of them
    assert report["house"]["periods"] == 3


async def test_a_heat_pump_against_the_house(boiler, home):
    gas = await boiler(60)
    await set_up(home, study(), curve(), heat_pump_output=6, **OPTIONS)
    await read_meter(home, gas, NOW.date() - timedelta(days=50))
    await read_meter(home, gas, NOW.date() - timedelta(days=10))
    report = await results(home)
    pump = report["house"]["pump"]
    # The house needs 8.8 kW at −14 °C, and 270 W less for each K.
    assert pump["missing"] == pytest.approx(8.8 - 6 * 0.86, abs=0.6)
    assert pump["alone"] == pytest.approx(-4.6, abs=1.6)
    assert "heats this house alone down to" in report["summary"]
    state = home.states.get(f"{HOUSE_SENSOR}_heat_pump_alone_down_to")
    assert float(state.state) == pytest.approx(pump["alone"], abs=0.1)


async def test_a_new_setting_at_the_controller_is_noted(boiler, home):
    await boiler(6)
    home.states.async_set(SETTING, "60")
    entry = await set_up(home, study(), curve(), curve_setting=SETTING, **OPTIONS)

    def curves():
        return [
            (s.data["start"], s.data["design_flow"], s.data.get("offset"))
            for s in entry.subentries.values()
            if s.subentry_type == "curve"
        ]

    async def next_morning(freezer_time):
        async_fire_time_changed(home, freezer_time)
        await home.async_block_till_done(wait_background_tasks=True)

    assert curves() == [("2026-11-01", 60.0, 0.0)]
    seven = NOW.replace(hour=7, minute=0) + timedelta(days=1)
    for state in ("unavailable", "5"):
        home.states.async_set(SETTING, state)
        await next_morning(seven)
        assert len(curves()) == 1
    home.states.async_set(SETTING, "57")
    await next_morning(seven + timedelta(days=1))
    assert curves()[1][1:] == (57.0, 0.0)
    # A second change on the same day takes the place of the first.
    home.states.async_set(SETTING, "56")
    await next_morning(seven + timedelta(days=2))
    assert [c[1] for c in curves()] == [60.0, 56.0]


async def test_an_old_boiler_may_be_silent(boiler, home):
    await boiler(30)
    pump = {
        "subentry_type": "change",
        "title": "Heat pump",
        "unique_id": None,
        "data": {
            "name": "Heat pump",
            "start": "2027-01-20",
            "end": "2027-01-22",
            "new_heating": True,
        },
    }
    # Nothing is counted any more since long before now.
    await record_meter(
        home,
        "sensor.old_boiler",
        dict.fromkeys(weather(START, 48, 1), 1.0),
        "kWh",
        "energy",
    )
    old = OPTIONS | {"burner_energy": ["sensor.old_boiler"], "hot_water_energy": []}
    await set_up(home, study(), pump, **old)
    assert (await results(home))["silent_sensors"] == []


async def test_a_boiler_that_stops_counting_is_silent(boiler, home):
    await boiler(6)
    old = OPTIONS | {"burner_energy": ["sensor.renamed"]}
    await set_up(home, study(), curve(), **old)
    assert (await results(home))["silent_sensors"] == ["sensor.renamed"]
