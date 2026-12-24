"""The setup finds the rooms of a home that has far too many sensors."""

from __future__ import annotations

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.house_fingerprint.const import DOMAIN
from custom_components.house_fingerprint.discovery import (
    FLOW,
    OUTDOOR,
    RETURN,
    find_thermometers,
    find_water,
)
from tests.conftest import START, record_means
from tests.simulation import weather


class Home:
    """Areas, devices and sensors, as the integrations of a real home make them."""

    def __init__(self, hass):
        self.hass = hass
        self.entry = MockConfigEntry(domain="test")
        self.entry.add_to_hass(hass)

    def device(self, name, area, *sensors, climate=False, **more):
        device = dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.entry.entry_id, identifiers={("test", name)}, name=name
        )
        if area:
            area_id = ar.async_get(self.hass).async_get_or_create(area).id
            dr.async_get(self.hass).async_update_device(device.id, area_id=area_id)
        registry = er.async_get(self.hass)
        if climate:
            registry.async_get_or_create(
                "climate", "test", name, device_id=device.id, config_entry=self.entry
            )
        units = {"temperature": "°C", "humidity": "%", None: "%"}
        for object_id, device_class, state in sensors:
            entity = registry.async_get_or_create(
                "sensor",
                "test",
                object_id,
                suggested_object_id=object_id,
                device_id=device.id,
                config_entry=self.entry,
                original_device_class=device_class,
                **more,
            )
            self.hass.states.async_set(
                entity.entity_id,
                state,
                {
                    "device_class": device_class,
                    "unit_of_measurement": units[device_class],
                },
            )

    def thermometer(self, name, area, celsius):
        self.device(
            name,
            area,
            (f"{name}_temperature", "temperature", celsius),
            (f"{name}_humidity", "humidity", "50"),
        )

    def valve(self, name, area, celsius):
        self.device(
            name,
            area,
            (f"{name}_local_temperature", "temperature", celsius),
            (f"{name}_humidity", "humidity", "50"),
            climate=True,
        )


@pytest.fixture
def busy(home):
    """An office with five temperature sensors, and much that is no room."""
    house = Home(home)
    house.valve("a_valve", "Office", "24")
    house.valve("b_valve", "Office", "23")
    house.thermometer("office_thermometer", "Office", "19.1")
    house.device("ac", "Office", ("ac_temperature", "temperature", "30"), climate=True)
    house.device(
        "zone",
        None,
        ("office_zone_temperature", "temperature", "19"),
        ("office_dew_point", "temperature", "9"),
        ("office_heating_power", None, "100"),
    )
    dr.async_get(home).async_update_device(
        er.async_get(home).async_get("sensor.office_heating_power").device_id,
        name_by_user="Office",
    )
    house.thermometer("bath_thermometer", "Bathroom", "22.7")
    house.valve("living_valve", "Living Room", "20.5")
    house.thermometer("cellar_thermometer", "Basement", "15")
    house.device("inverter", "Pantry", ("inverter_temperature", "temperature", "43"))
    house.thermometer("pantry_thermometer", "Pantry", "unavailable")
    house.thermometer("outside_thermometer", "Outside", "2.5")
    house.thermometer("north_thermometer", "Balkon", "2.9")
    return home


async def test_each_area_gives_its_best_thermometer(busy):
    found = {t.area: t for t in await find_thermometers(busy)}
    assert {area: t.entity_id for area, t in found.items()} == {
        "Balkon": "sensor.north_thermometer_temperature",
        "Basement": "sensor.cellar_thermometer_temperature",
        "Bathroom": "sensor.bath_thermometer_temperature",
        "Living Room": "sensor.living_valve_local_temperature",
        "Office": "sensor.office_thermometer_temperature",
        "Outside": "sensor.outside_thermometer_temperature",
        "Pantry": "sensor.pantry_thermometer_temperature",
    }
    assert {a for a, t in found.items() if t.outdoor} == {"Balkon", "Outside"}
    assert {a for a, t in found.items() if t.heated} == {
        "Bathroom",
        "Living Room",
        "Office",
    }
    assert found["Office"].label == "Office, 19.1 °C (office_thermometer)"
    assert found["Pantry"].label == "Pantry, no data (pantry_thermometer)"


async def test_right_after_a_restart_the_recorder_stands_in(busy):
    """Zigbee sensors say nothing for a minute, just when the setup is opened."""
    hours = weather(START, 62, 1)
    office = "sensor.office_thermometer_temperature"
    outside = "sensor.outside_thermometer_temperature"
    await record_means(
        busy, {office: dict.fromkeys(hours, 19.0), outside: dict.fromkeys(hours, 2.0)}
    )
    for state in busy.states.async_all("sensor"):
        busy.states.async_set(state.entity_id, "unknown", state.attributes)
    found = {t.area: t for t in await find_thermometers(busy)}
    assert found["Office"].entity_id == office
    assert found["Office"].heated
    assert found["Outside"].celsius == pytest.approx(2)
    assert found["Pantry"].celsius is None
    done = await start(busy)
    keys = {str(k): k.default() for k in done["data_schema"].schema if k in ("rooms",)}
    assert keys == {"rooms": [office]}


async def start(hass):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert flow["type"] is FlowResultType.FORM
    return flow


async def test_the_whole_setup_is_three_taps(busy):
    """Everything on the first page is filled in. Then the curve."""
    outdoor = weather(START, 62, 1)
    await record_means(
        busy,
        {
            "sensor.outside_thermometer_temperature": outdoor,
            "sensor.office_thermometer_temperature": dict.fromkeys(outdoor, 19.1),
            "sensor.bath_thermometer_temperature": dict.fromkeys(outdoor, 24.6),
        },
    )
    flow = await start(busy)
    menu = await busy.config_entries.flow.async_configure(flow["flow_id"], {})
    assert menu["type"] is FlowResultType.MENU
    form = await busy.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": "curve"}
    )
    assert form["type"] is FlowResultType.FORM
    done = await busy.config_entries.flow.async_configure(
        flow["flow_id"], {"design_flow": 61, "start": "2026-12-09", "spread": 4}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await busy.async_block_till_done(wait_background_tasks=True)

    entry = done["result"]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.options["design_temperature"] == -14.0
    assert set(entry.options["outdoor_sensors"]) == {
        "sensor.north_thermometer_temperature",
        "sensor.outside_thermometer_temperature",
    }
    *rooms, curve = entry.subentries.values()
    assert curve.title == "61 °C from 2026-12-09"
    assert curve.data["spread"] == 4
    settings = {s.title: s.data for s in rooms}
    # Only the warm bathroom gets a temperature of its own. The office has 19 °C,
    # but that can be the best it gets.
    assert entry.options["target_temperature"] == 20
    assert {n: d.get("target_temperature") for n, d in settings.items()} == {
        "Bathroom": 23.0,
        "Living Room": None,
        "Office": None,
    }
    assert settings["Office"]["demand_sensor"] == "sensor.office_heating_power"
    assert "demand_sensor" not in settings["Bathroom"]


async def test_summer_temperatures_are_no_targets(busy):
    warm = dict.fromkeys(weather(START, 62, 1), 22.0)
    await record_means(
        busy,
        {
            "sensor.outside_thermometer_temperature": warm,
            "sensor.office_thermometer_temperature": dict.fromkeys(warm, 25.0),
        },
    )
    flow = await start(busy)
    await busy.config_entries.flow.async_configure(flow["flow_id"], {})
    done = await busy.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": "later"}
    )
    await busy.async_block_till_done(wait_background_tasks=True)
    rooms = done["result"].subentries.values()
    assert not any("target_temperature" in s.data for s in rooms)


async def test_the_setup_with_water_sensors(busy):
    Home(busy).device(
        "boiler",
        None,
        ("boiler_curflowtemp", "temperature", "47"),
        ("boiler_rettemp", "temperature", "43"),
    )
    assert find_water(busy, FLOW) == "sensor.boiler_curflowtemp"
    assert find_water(busy, RETURN) == "sensor.boiler_rettemp"
    flow = await start(busy)
    await busy.config_entries.flow.async_configure(flow["flow_id"], {})
    await busy.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": "sensors"}
    )
    done = await busy.config_entries.flow.async_configure(
        flow["flow_id"],
        {
            "flow_sensor": ["sensor.boiler_curflowtemp"],
            "return_sensor": ["sensor.boiler_rettemp"],
        },
    )
    await busy.async_block_till_done(wait_background_tasks=True)
    assert done["result"].options["return_sensor"] == ["sensor.boiler_rettemp"]


async def test_a_home_without_areas_can_still_pick(home):
    home.states.async_set("sensor.study", "20", {"friendly_name": "Study"})
    flow = await start(home)
    assert "rooms" not in flow["data_schema"].schema
    wrong = await home.config_entries.flow.async_configure(
        flow["flow_id"], {"outdoor_sensors": ["sensor.out"]}
    )
    assert wrong["errors"] == {"base": "no_rooms"}
    await home.config_entries.flow.async_configure(
        flow["flow_id"],
        {"outdoor_sensors": ["sensor.out"], "more_rooms": ["sensor.study"]},
    )
    done = await home.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": "later"}
    )
    await home.async_block_till_done(wait_background_tasks=True)
    assert [s.title for s in done["result"].subentries.values()] == ["Study"]


async def test_adding_a_room_takes_only_its_thermometer(busy):
    flow = await start(busy)
    await busy.config_entries.flow.async_configure(
        flow["flow_id"], {"rooms": ["sensor.bath_thermometer_temperature"]}
    )
    done = await busy.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": "later"}
    )
    await busy.async_block_till_done(wait_background_tasks=True)
    entry = done["result"]
    add = await busy.config_entries.subentries.async_init(
        (entry.entry_id, "room"), context={"source": "user"}
    )
    await busy.config_entries.subentries.async_configure(
        add["flow_id"],
        {"temperature_sensor": "sensor.office_thermometer_temperature"},
    )
    await busy.async_block_till_done(wait_background_tasks=True)
    office = next(s for s in entry.subentries.values() if s.title == "Office")
    assert office.data["demand_sensor"] == "sensor.office_heating_power"


@pytest.mark.parametrize("name", ("Garten", "garden", "Balkon"))
def test_names_of_places_outside(name):
    assert OUTDOOR.search(name)


@pytest.mark.parametrize("name", ("Wintergarten", "Kindergarten", "Office"))
def test_names_of_rooms(name):
    assert not OUTDOOR.search(name)


async def test_a_thermometer_without_a_unit_does_not_stop_the_setup(busy):
    registry = er.async_get(busy)
    entry = next(
        e
        for e in registry.entities.values()
        if e.entity_id == "sensor.office_thermometer_temperature"
    )
    busy.states.async_set(entry.entity_id, "20", {"device_class": "temperature"})
    assert await find_thermometers(busy)
