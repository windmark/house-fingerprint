"""The integration in a real Home Assistant with a real recorder."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState, ConfigSubentryData
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.house_fingerprint.const import DOMAIN
from custom_components.house_fingerprint.core import Curve
from tests.conftest import NOW, START, record_means, record_meter
from tests.simulation import flows, heat_by_day, room, weather

CURVE = Curve(date(2026, 11, 1), 60.0)
OUT = "sensor.outside_temperature"
WARM_OUT = "sensor.balcony_temperature"
FLOW = "sensor.flow_temperature"
STUDY = "sensor.study_temperature"
BATH = "sensor.bath_temperature"
METER = "sensor.gas"


def subentry(kind, title, **data):
    return ConfigSubentryData(
        subentry_type=kind, title=title, unique_id=None, data={"name": title, **data}
    )


def study(**data):
    data = {"temperature_sensor": STUDY, "target_temperature": 20.0, **data}
    return subentry("room", "Study", **data)


def curve(start="2026-11-01"):
    return ConfigSubentryData(
        subentry_type="curve",
        title="60 °C",
        unique_id=None,
        data={"start": start, "design_flow": 60.0, "offset": 0.0},
    )


BATHROOM = subentry(
    "room", "Bathroom", temperature_sensor=BATH, target_temperature=20.0
)


@pytest.fixture
async def recorded(home):
    outdoor = weather(START, 62, 1)
    flow = flows(outdoor, CURVE)
    await record_means(
        home,
        {
            OUT: outdoor,
            WARM_OUT: {h: t + 3 for h, t in outdoor.items()},
            FLOW: flow,
            STUDY: room(outdoor, flow, loss=45),
            BATH: room(outdoor, flow, loss=30, seed=7),
        },
    )
    heat = heat_by_day(outdoor, 270)
    await record_meter(
        home, METER, {h: k / 9.5 for h, k in heat.items()}, "m³", "volume"
    )
    return home


async def set_up(hass, *subentries, **options):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="House Fingerprint",
        options={
            "outdoor_sensors": [OUT, WARM_OUT],
            "design_temperature": -14.0,
            "gas_factor": 9.5,
            **options,
        },
        subentries_data=subentries,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def results(hass):
    return await hass.services.async_call(
        DOMAIN, "get_results", blocking=True, return_response=True
    )


async def test_results_from_a_curve(recorded):
    await set_up(recorded, study(), BATHROOM, curve())
    report = await results(recorded)
    json.dumps(report)
    worst, best = report["rooms"]
    assert report["limiting_room"] == "Study"
    assert worst["needed_flow"] > best["needed_flow"] + 5
    assert worst["source"] == "curve"
    assert worst["nights"] >= 40

    state = recorded.states.get("sensor.house_fingerprint_needed_flow_temperature")
    assert float(state.state) == pytest.approx(report["needed_flow"], abs=0.1)
    assert state.attributes["limiting_room"] == "Study"
    assert recorded.states.get("sensor.house_fingerprint_limiting_room").state == (
        "Study"
    )
    own = recorded.states.get("sensor.bathroom_needed_flow_temperature")
    assert float(own.state) == pytest.approx(best["needed_flow"], abs=0.1)


async def test_a_flow_sensor_comes_before_the_curve(recorded):
    await set_up(recorded, study(), curve(), flow_sensor=FLOW)
    report = await results(recorded)
    assert report["rooms"][0]["source"] == "sensor"


async def test_without_a_flow_temperature_it_says_what_is_missing(recorded):
    await set_up(recorded, study())
    report = await results(recorded)
    assert report["knows_flow"] is False
    assert report["needed_flow"] is None
    state = recorded.states.get("sensor.house_fingerprint_needed_flow_temperature")
    assert state.state == "unknown"


async def test_a_planned_change_keeps_the_nights_before_it(recorded):
    windows = subentry("change", "Windows", start="2027-05-03", end="2027-05-20")
    await set_up(recorded, study(), curve(), windows)
    report = await results(recorded)
    assert report["phase"] == 0
    assert report["changes"][0]["done"] is False
    assert report["rooms"][0]["nights"] >= 40


async def test_a_finished_change_splits_the_nights(recorded):
    windows = subentry("change", "Windows", start="2027-01-01", end="2027-01-04")
    await set_up(recorded, study(), curve(), windows)
    report = await results(recorded)
    (result,) = report["rooms"][0]["comparisons"]
    assert result["changes"] == ["Windows"]
    assert result["new_radiator"] is False
    assert abs(result["heat_loss"]) < 0.08


async def test_heat_loss_from_a_gas_meter(recorded):
    await set_up(recorded, study(), curve(), heat_meters=[METER])
    state = recorded.states.get("sensor.house_fingerprint_heat_loss")
    assert float(state.state) == pytest.approx(270, rel=0.05)
    load = recorded.states.get("sensor.house_fingerprint_heat_load_on_the_coldest_day")
    assert float(load.state) == pytest.approx(8.8, abs=0.5)


async def test_readings_by_hand(recorded):
    entry = await set_up(recorded, study(), curve())
    outdoor = weather(START, 62, 1)
    total = 0.0
    for i, kwh in enumerate(heat_by_day(outdoor, 270).values()):
        if i % (7 * 24) == 0:
            await recorded.services.async_call(
                DOMAIN,
                "add_meter_reading",
                {
                    "value": 5000 + total / 9.5,
                    "time": f"{START + timedelta(hours=i):%Y-%m-%d} 00:00:00",
                },
                blocking=True,
            )
        total += kwh
    house = (await results(recorded))["house"]
    assert house["readings"] == 9
    assert house["heat_loss"] == pytest.approx(270, rel=0.12)

    assert await recorded.config_entries.async_reload(entry.entry_id)
    assert (await results(recorded))["house"]["readings"] == 9

    await recorded.services.async_call(
        DOMAIN,
        "remove_meter_reading",
        {"time": f"{START} 00:10:00"},
        blocking=True,
    )
    assert (await results(recorded))["house"]["readings"] == 8


async def test_wrong_readings_are_refused(recorded):
    await set_up(recorded, study())

    async def add(value, time=None):
        data = {"value": value} | ({"time": time} if time else {})
        await recorded.services.async_call(
            DOMAIN, "add_meter_reading", data, blocking=True
        )

    await add(5000, "2027-01-10 08:00:00")
    with pytest.raises(ServiceValidationError, match="does not fit"):
        await add(4990)
    with pytest.raises(ServiceValidationError, match="does not fit"):
        await add(5010, "2027-01-02 08:00:00")
    with pytest.raises(ServiceValidationError, match="future"):
        await add(5010, "2027-03-02 08:00:00")
    with pytest.raises(ServiceValidationError, match="no reading"):
        await recorded.services.async_call(
            DOMAIN,
            "remove_meter_reading",
            {"time": "2027-01-02 08:00:00"},
            blocking=True,
        )
    await add(5000.5)
    assert (await results(recorded))["house"]["last_reading"]["value"] == 5000.5


async def test_it_refreshes_after_the_night(recorded, freezer):
    entry = await set_up(recorded, study(), curve())
    before = entry.runtime_data.data
    morning = (NOW + timedelta(days=1)).replace(hour=7, minute=0, second=1)
    freezer.move_to(morning)
    async_fire_time_changed(recorded, morning)
    await recorded.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.data is not before


async def test_setup_makes_a_room_for_each_thermometer(home):
    area = ar.async_get(home).async_create("Guest room")
    entity = er.async_get(home).async_get_or_create(
        "sensor", "test", "guest", suggested_object_id="guest_temperature"
    )
    er.async_get(home).async_update_entity(entity.entity_id, area_id=area.id)
    home.states.async_set(STUDY, "20", {"friendly_name": "Study thermometer"})

    flow = await home.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert flow["type"] is FlowResultType.FORM
    done = await home.config_entries.flow.async_configure(
        flow["flow_id"],
        {"outdoor_sensors": [OUT], "rooms": [entity.entity_id, STUDY]},
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await home.async_block_till_done(wait_background_tasks=True)
    entry = done["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert [s.title for s in entry.subentries.values()] == [
        "Guest room",
        "Study thermometer",
    ]
    assert entry.options["design_temperature"] == -14.0


async def add_subentry(hass, entry, kind, data):
    flow = await hass.config_entries.subentries.async_init(
        (entry.entry_id, kind), context={"source": "user"}
    )
    assert flow["type"] is FlowResultType.FORM
    done = await hass.config_entries.subentries.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done(wait_background_tasks=True)
    return done


async def test_adding_a_curve_starts_the_results(recorded):
    entry = await set_up(recorded, study())
    done = await add_subentry(
        recorded, entry, "curve", {"start": "2026-11-01", "design_flow": 60}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["title"] == "60 °C from 2026-11-01"
    assert (await results(recorded))["limiting_room"] == "Study"


async def test_a_change_must_end_after_it_starts(recorded):
    entry = await set_up(recorded, study())
    room_id = next(iter(entry.subentries))
    data = {"name": "Radiator", "start": "2027-01-10", "end": "2027-01-09"}
    wrong = await add_subentry(recorded, entry, "change", data)
    assert wrong["errors"] == {"end": "end_before_start"}
    done = await recorded.config_entries.subentries.async_configure(
        wrong["flow_id"], data | {"end": "2027-01-10", "new_radiators": [room_id]}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY


async def test_changing_a_room(recorded):
    entry = await set_up(recorded, study(), curve())
    room_id = next(i for i, s in entry.subentries.items() if s.title == "Study")
    before = (await results(recorded))["needed_flow"]
    flow = await entry.start_subentry_reconfigure_flow(recorded, room_id)
    done = await recorded.config_entries.subentries.async_configure(
        flow["flow_id"],
        {"name": "Library", "temperature_sensor": STUDY, "target_temperature": 18},
    )
    assert done["type"] is FlowResultType.ABORT
    await recorded.async_block_till_done(wait_background_tasks=True)
    report = await results(recorded)
    assert report["limiting_room"] == "Library"
    assert report["needed_flow"] < before


async def test_options_and_removal(recorded, hass_storage):
    entry = await set_up(recorded, study(), curve())
    await recorded.services.async_call(
        DOMAIN, "add_meter_reading", {"value": 5}, blocking=True
    )
    key = f"{DOMAIN}.{entry.entry_id}.readings"
    assert key in hass_storage
    flow = await recorded.config_entries.options.async_init(entry.entry_id)
    await recorded.config_entries.options.async_configure(
        flow["flow_id"],
        {"outdoor_sensors": [OUT], "design_temperature": -10, "gas_factor": 9.5},
    )
    await recorded.async_block_till_done(wait_background_tasks=True)
    assert (await results(recorded))["design_temperature"] == -10
    await recorded.config_entries.async_remove(entry.entry_id)
    assert key not in hass_storage
