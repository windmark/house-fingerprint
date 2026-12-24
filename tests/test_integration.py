"""The integration in a real Home Assistant with a real recorder."""

from __future__ import annotations

import json
from datetime import date, timedelta

import probatio
import pytest
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.house_fingerprint.const import DOMAIN
from custom_components.house_fingerprint.core import Curve
from tests.conftest import NOW, START, record_means, record_meter
from tests.simulation import flows, heat_by_day, room, stamp, weather

CURVE = Curve(date(2026, 11, 1), 60.0)
OUT = "sensor.outside_temperature"
WARM_OUT = "sensor.balcony_temperature"
FLOW = "sensor.flow_temperature"
RETURN = "sensor.return_temperature"
STUDY = "sensor.study_temperature"
BATH = "sensor.bath_temperature"
METER = "sensor.gas"
HOUSE_SENSOR = "sensor.house_fingerprint"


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
            RETURN: {h: f - 5 for h, f in flow.items()},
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
    own = recorded.states.get(
        "sensor.house_fingerprint_bathroom_needed_flow_temperature"
    )
    assert float(own.state) == pytest.approx(best["needed_flow"], abs=0.1)


async def test_a_flow_sensor_comes_before_the_curve(recorded):
    await set_up(recorded, study(), curve(), flow_sensor=FLOW)
    report = await results(recorded)
    assert report["rooms"][0]["source"] == "flow"
    assert report["silent_sensors"] == []


async def test_a_return_sensor_is_better_still(recorded):
    await set_up(recorded, study(), flow_sensor=FLOW, return_sensor=RETURN)
    room_report = (await results(recorded))["rooms"][0]
    assert room_report["source"] == "both"
    assert room_report["half_spread"] == pytest.approx(2.5)


async def test_a_flow_sensor_added_in_winter_does_not_inflate_the_nights(home):
    outdoor = weather(START, 14, 1)
    flow = flows(outdoor, CURVE)
    late = dict(list(flow.items())[7 * 24 :])
    await record_means(home, {OUT: outdoor, FLOW: late, STUDY: room(outdoor, flow)})
    await set_up(home, study(), curve(), flow_sensor=FLOW, outdoor_sensors=[OUT])
    (report,) = (await results(home))["rooms"]
    assert "needed_flow" not in report
    assert report["nights"] < report["nights_needed"]


async def test_a_silent_sensor_raises_a_repair(recorded):
    entry = await set_up(recorded, study(temperature_sensor="sensor.renamed"), curve())
    issue = ir.async_get(recorded).async_get_issue(DOMAIN, "silent_sensors")
    assert "sensor.renamed" in issue.translation_placeholders["sensors"]
    assert OUT not in issue.translation_placeholders["sensors"]
    old = next(s for s in entry.subentries.values() if s.title == "Study")
    recorded.config_entries.async_update_subentry(
        entry, old, data={**old.data, "temperature_sensor": [STUDY]}
    )
    await recorded.async_block_till_done(wait_background_tasks=True)
    assert ir.async_get(recorded).async_get_issue(DOMAIN, "silent_sensors") is None


async def test_a_room_without_new_nights_still_sets_the_flow(recorded):
    """The study needs the hottest water, but its thermometer went silent."""
    outdoor = weather(START, 62, 1)
    short = "sensor.study_short"
    values = room(outdoor, flows(outdoor, CURVE), loss=45)
    await record_means(recorded, {short: dict(list(values.items())[: 42 * 24])})
    change = subentry("change", "Windows", start="2027-01-08", end="2027-01-09")
    await set_up(recorded, study(temperature_sensor=short), BATHROOM, curve(), change)
    report = await results(recorded)
    assert report["limiting_room"] == "Study"
    assert report["outdated"] is True
    assert report["rooms"][1]["outdated"] is False


async def test_a_gap_in_the_meter_does_not_count(recorded):
    outdoor = weather(START, 62, 1)
    held, gappy = 0.0, {}
    for i, (hour, kwh) in enumerate(heat_by_day(outdoor, 270).items()):
        held += kwh / 9.5
        if not 30 * 24 + 10 <= i < 34 * 24:
            gappy[hour], held = held, 0.0
    await record_meter(recorded, "sensor.gappy", gappy, "m³", "volume")
    await set_up(recorded, study(), heat_meters=["sensor.gappy"])
    house = (await results(recorded))["house"]
    assert house["heat_loss"] == pytest.approx(270, rel=0.05)
    assert house["heat_loss_error"] < 10


async def test_a_second_meter_counts_from_its_first_whole_day(recorded):
    """The heat is split between two meters, and one was added later."""
    outdoor = weather(START, 62, 1)
    half = {h: k / 2 for h, k in heat_by_day(outdoor, 270).items()}
    late = dict(list(half.items())[10 * 24 :])
    await record_meter(recorded, "sensor.one", half, "kWh", "energy")
    await record_meter(recorded, "sensor.two", late, "kWh", "energy")
    await set_up(recorded, study(), heat_meters=["sensor.one", "sensor.two"])
    house = (await results(recorded))["house"]
    assert house["heat_loss"] == pytest.approx(270, rel=0.05)


async def test_a_closed_valve_does_not_count(recorded):
    demand = "sensor.demand"
    outdoor = weather(START, 62, 1)
    await record_means(recorded, {demand: dict.fromkeys(outdoor, 40.0)})
    await set_up(recorded, study(demand_sensor=demand), curve())
    (report,) = (await results(recorded))["rooms"]
    assert report["nights"] == 0
    assert report["skipped"]["valve_closed"] > 40
    nights = recorded.states.get(f"{HOUSE_SENSOR}_study_good_nights")
    assert nights.state == "0"
    assert nights.attributes["skipped_valve_closed"] > 40


async def test_the_status_tells_what_is_missing(recorded):
    """No heating curve, then one from last week, then one from last year."""

    def status():
        return recorded.states.get(f"{HOUSE_SENSOR}_status")

    entry = await set_up(recorded, study())
    assert status().state == "no_water"
    await add_subentry(
        recorded, entry, "curve", {"start": "2027-01-25", "design_flow": 60}
    )
    assert status().state == "collecting"
    # Five nights from 27 to 31 January, so five more until 5 February
    assert status().attributes["nights"] == {"Study": 5}
    assert status().attributes["detail"] == (
        "5 of 10 nights. The first result can come on 5 February."
    )
    await add_subentry(
        recorded, entry, "curve", {"start": "2026-11-01", "design_flow": 60}
    )
    assert status().state == "ready"
    assert status().attributes["detail"] == "Results for 1 of 1 rooms."


async def test_the_status_names_a_silent_sensor(recorded):
    await set_up(recorded, study(temperature_sensor="sensor.renamed"), curve())
    status = recorded.states.get(f"{HOUSE_SENSOR}_status")
    assert status.state == "no_data"
    assert "sensor.renamed" in status.attributes["detail"]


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
    assert result["changed_room"] is False
    assert abs(result["heat_loss"]) < 0.12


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
    assert len(house["readings"]) == 9
    assert house["heat_loss"] == pytest.approx(270, rel=0.12)

    assert await recorded.config_entries.async_reload(entry.entry_id)
    assert len((await results(recorded))["house"]["readings"]) == 9

    await recorded.services.async_call(
        DOMAIN,
        "remove_meter_reading",
        {"time": f"{START} 00:10:00"},
        blocking=True,
    )
    assert len((await results(recorded))["house"]["readings"]) == 8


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
    assert (await results(recorded))["house"]["readings"][-1]["value"] == 5000.5


async def test_a_saved_reading_can_be_corrected(recorded):
    """The value, and the day it was read, as the card sends them."""
    await set_up(recorded, study())

    async def add(value, time, **more):
        data = {"value": value, "time": time, **more}
        await recorded.services.async_call(
            DOMAIN, "add_meter_reading", data, blocking=True
        )

    async def saved():
        readings = (await results(recorded))["house"]["readings"]
        return [
            (
                dt_util.as_local(dt_util.utc_from_timestamp(r["time"])).isoformat()[
                    :13
                ],
                r["value"],
            )
            for r in readings
        ]

    await add(5000, "2027-01-10T07:30:00.000Z")
    with pytest.raises(ServiceValidationError, match="4633 m³ a day"):
        await add(51331, "2027-01-20T07:00:00.000Z")
    await add(5331, "2027-01-20T07:00:00.000Z")
    assert await saved() == [("2027-01-10T08", 5000), ("2027-01-20T08", 5331)]
    # The typo is corrected, and it was read the day before.
    await add(5133.1, "2027-01-19T07:00:00Z", replaces="2027-01-20T07:00:00Z")
    assert await saved() == [("2027-01-10T08", 5000), ("2027-01-19T08", 5133.1)]
    # A correction must fit the others, and must not swallow one of them.
    with pytest.raises(ServiceValidationError, match=r"10 January 2027.*5000 m³"):
        await add(4000, "2027-01-19T07:00:00Z", replaces="2027-01-19T07:00:00Z")
    with pytest.raises(ServiceValidationError, match="already a reading"):
        await add(5133.1, "2027-01-10T07:00:00Z", replaces="2027-01-19T07:00:00Z")
    with pytest.raises(ServiceValidationError, match="no reading"):
        await add(5133.1, "2027-01-19T07:00:00Z", replaces="2027-01-15T07:00:00Z")
    assert len(await saved()) == 2


async def test_it_refreshes_after_the_night(recorded, freezer):
    entry = await set_up(recorded, study(), curve())
    before = entry.runtime_data.data
    morning = (NOW + timedelta(days=1)).replace(hour=7, minute=0, second=1)
    freezer.move_to(morning)
    async_fire_time_changed(recorded, morning)
    await recorded.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.data is not before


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
        wrong["flow_id"], data | {"end": "2027-01-10", "changed_rooms": [room_id]}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY


async def test_changing_a_room(recorded):
    entry = await set_up(recorded, study(), curve())
    room_id = next(i for i, s in entry.subentries.items() if s.title == "Study")
    before = (await results(recorded))["needed_flow"]
    flow = await entry.start_subentry_reconfigure_flow(recorded, room_id)
    done = await recorded.config_entries.subentries.async_configure(
        flow["flow_id"],
        {"name": "Library", "temperature_sensor": [STUDY], "target_temperature": 18},
    )
    assert done["type"] is FlowResultType.ABORT
    await recorded.async_block_till_done(wait_background_tasks=True)
    report = await results(recorded)
    assert report["limiting_room"] == "Library"
    assert report["needed_flow"] < before


async def test_one_device_and_a_removed_room_leaves_nothing(recorded):
    entry = await set_up(recorded, study(), BATHROOM, curve())
    devices, entities = dr.async_get(recorded), er.async_get(recorded)
    room_id = next(i for i, s in entry.subentries.items() if s.title == "Study")
    # As version 0.2 had it
    old = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, room_id)}, name="Study"
    )
    assert len(er.async_entries_for_config_entry(entities, entry.entry_id)) == 9
    recorded.config_entries.async_remove_subentry(entry, room_id)
    await recorded.async_block_till_done(wait_background_tasks=True)
    left = er.async_entries_for_config_entry(entities, entry.entry_id)
    assert len(left) == 7
    assert not [e for e in left if "study" in e.entity_id]
    assert devices.async_get(old.id) is None
    (device,) = dr.async_entries_for_config_entry(devices, entry.entry_id)
    assert {e.device_id for e in left} == {device.id}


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
        {
            "outdoor_sensors": [OUT],
            "design_temperature": -10,
            "gas_factor": 9.5,
            "reminder": {},
        },
    )
    await recorded.async_block_till_done(wait_background_tasks=True)
    assert (await results(recorded))["design_temperature"] == -10
    await recorded.config_entries.async_remove(entry.entry_id)
    assert key not in hass_storage


async def test_settings_from_before_lists_still_work(recorded):
    entry = await set_up(recorded, study(), flow_sensor=FLOW, return_sensor=RETURN)
    assert entry.version == 2
    assert entry.options["flow_sensor"] == [FLOW]
    (room_entry,) = entry.subentries.values()
    assert room_entry.data["temperature_sensor"] == [STUDY]
    assert (await results(recorded))["rooms"][0]["source"] == "both"


async def test_the_sensor_of_a_heat_pump_keeps_the_nights_of_the_boiler(recorded):
    """The boiler sensor goes silent on the day that the pump sensor starts."""
    outdoor = weather(START, 62, 1)
    flow = list(flows(outdoor, CURVE).items())
    old, new = dict(flow[: 30 * 24]), dict(flow[34 * 24 :])
    await record_means(recorded, {"sensor.boiler": old, "sensor.pump": new})
    pump = subentry(
        "change", "Heat pump", start="2027-01-01", end="2027-01-02", new_heating=True
    )
    await set_up(recorded, study(), pump, flow_sensor=["sensor.boiler", "sensor.pump"])
    report = await results(recorded)
    assert report["silent_sensors"] == []
    (result,) = report["rooms"][0]["comparisons"]
    assert result["before"] >= 20
    assert result["after"] >= 20
    assert not result["clear"]


async def test_a_new_heating_needs_a_new_curve(recorded):
    pump = subentry(
        "change", "Heat pump", start="2027-01-01", end="2027-01-02", new_heating=True
    )
    entry = await set_up(recorded, study(), curve(), pump)
    report = await results(recorded)
    assert report["knows_flow"] is False
    assert report["status"] == "no_water"
    assert "new heating" in report["detail"]
    assert report["curve"] is None
    assert report["rooms"][0]["comparisons"] == []
    assert report["rooms"][0]["outdated"] is True
    await add_subentry(
        recorded, entry, "curve", {"start": "2027-01-02", "design_flow": 60}
    )
    report = await results(recorded)
    assert report["knows_flow"] is True
    assert report["curve"]["design_flow"] == 60
    assert len(report["rooms"][0]["comparisons"]) == 1


async def test_a_change_without_nights_before_it_says_so(recorded):
    windows = subentry("change", "Windows", start="2027-01-10", end="2027-01-10")
    await set_up(recorded, study(), curve(start="2027-01-08"), windows)
    report = await results(recorded)
    assert report["changes"][0]["nights_before"] == 0
    assert report["changes"][0]["periods_before"] == 0
    assert report["rooms"][0]["nights"] > 10


async def test_the_house_is_compared_at_the_same_weather_and_warmth(home):
    outdoor = weather(date(2026, 8, 1), 183, 1)
    middle = stamp(date(2026, 11, 1))
    before = {h: t for h, t in outdoor.items() if h < middle}
    after = {h: t for h, t in outdoor.items() if h >= middle}
    # 15 % less heat loss, but the rooms are 1 K warmer.
    heat = {h: 0.27 * (20 - t) for h, t in before.items()} | {
        h: 0.2295 * (21 - t) for h, t in after.items()
    }
    indoor = dict.fromkeys(before, 20.0) | dict.fromkeys(after, 21.0)
    await record_means(home, {OUT: outdoor, STUDY: indoor})
    await record_meter(home, METER, heat, "kWh", "energy")
    windows = subentry("change", "Windows", start="2026-11-01", end="2026-11-01")
    await set_up(home, study(), windows, heat_meters=[METER], outdoor_sensors=[OUT])
    (result,) = (await results(home))["house"]["comparisons"]
    assert result["clear"]
    assert result["heat_loss"] == pytest.approx(-0.15, abs=0.02)


async def test_a_curve_from_tomorrow_does_not_make_the_sensors_silent(recorded):
    await set_up(recorded, study(), curve(start="2027-02-10"))
    report = await results(recorded)
    assert report["silent_sensors"] == []
    assert report["status"] == "collecting"


async def test_a_demand_sensor_without_statistics_is_reported(recorded):
    await set_up(recorded, study(demand_sensor="sensor.nothing"), curve())
    report = await results(recorded)
    assert report["silent_sensors"] == ["sensor.nothing"]
    assert report["rooms"][0]["nights"] >= 40


async def test_an_infinite_reading_is_refused(recorded):
    await set_up(recorded, study())
    with pytest.raises(probatio.Invalid):
        await recorded.services.async_call(
            DOMAIN, "add_meter_reading", {"value": "inf"}, blocking=True
        )


async def test_two_changes_cannot_have_the_same_name(recorded):
    windows = subentry("change", "Windows", start="2027-01-10", end="2027-01-11")
    entry = await set_up(recorded, study(), windows)
    again = {"name": "Windows", "start": "2027-01-20", "end": "2027-01-20"}
    flow = await recorded.config_entries.subentries.async_init(
        (entry.entry_id, "change"), context={"source": "user"}
    )
    refused = await recorded.config_entries.subentries.async_configure(
        flow["flow_id"], again
    )
    assert refused["errors"] == {"name": "same_name"}
    old = next(i for i, s in entry.subentries.items() if s.title == "Windows")
    flow = await entry.start_subentry_reconfigure_flow(recorded, old)
    saved = await recorded.config_entries.subentries.async_configure(
        flow["flow_id"], again
    )
    assert saved["type"] is FlowResultType.ABORT


async def test_removing_the_integration_removes_its_repair(recorded):
    entry = await set_up(recorded, study(temperature_sensor="sensor.renamed"), curve())
    issues = ir.async_get(recorded)
    assert issues.async_get_issue(DOMAIN, "silent_sensors")
    await recorded.config_entries.async_remove(entry.entry_id)
    assert issues.async_get_issue(DOMAIN, "silent_sensors") is None


async def test_the_weeks_after_a_change_are_counted_on_their_own(home):
    """Eight weeks before the change make a line. After it there is only one."""
    outdoor = weather(date(2026, 11, 1), 92, 1)
    await record_means(home, {OUT: outdoor, STUDY: dict.fromkeys(outdoor, 20.0)})
    await record_meter(home, METER, heat_by_day(outdoor, 270), "kWh", "energy")
    windows = subentry("change", "Windows", start="2027-01-20", end="2027-01-20")
    await set_up(home, study(), windows, heat_meters=[METER], outdoor_sensors=[OUT])
    house = (await results(home))["house"]
    assert house["outdated"] is True
    assert house["periods"] == 1
    assert house["fit_periods"] >= 6


async def test_the_first_night_of_a_curve_is_not_missing_data(recorded):
    await set_up(recorded, study(), curve(start="2027-01-10"))
    assert (await results(recorded))["rooms"][0]["skipped"] == {}


async def test_the_wanted_temperature_of_the_house_and_of_a_room(recorded):
    own = subentry("room", "Bathroom", temperature_sensor=BATH, target_temperature=23)
    plain = subentry("room", "Study", temperature_sensor=STUDY)
    entry = await set_up(recorded, plain, own, curve(), target_temperature=21.0)
    before = {r["name"]: r for r in (await results(recorded))["rooms"]}
    assert {n: r["target"] for n, r in before.items()} == {"Study": 21, "Bathroom": 23}
    options = {**entry.options, "target_temperature": 19.0}
    recorded.config_entries.async_update_entry(entry, options=options)
    await recorded.async_block_till_done(wait_background_tasks=True)
    after = {r["name"]: r for r in (await results(recorded))["rooms"]}
    assert {n: r["target"] for n, r in after.items()} == {"Study": 19, "Bathroom": 23}
    assert after["Study"]["needed_flow"] < before["Study"]["needed_flow"] - 3
    assert after["Bathroom"]["needed_flow"] == before["Bathroom"]["needed_flow"]


async def test_a_room_can_be_left_out_of_the_house(recorded):
    entry = await set_up(recorded, study(), BATHROOM, curve())
    assert (await results(recorded))["limiting_room"] == "Study"
    old = next(s for s in entry.subentries.values() if s.title == "Study")
    recorded.config_entries.async_update_subentry(
        entry, old, data={**old.data, "counts": False}
    )
    await recorded.async_block_till_done(wait_background_tasks=True)
    report = await results(recorded)
    assert report["limiting_room"] == "Bathroom"
    assert report["test"]["room"] == "Bathroom"
    assert report["rooms"][0]["needed_flow"]
    assert "not counted for the house" in report["summary"]


async def test_the_temperature_of_a_room_can_be_cleared(recorded):
    entry = await set_up(recorded, study(target_temperature=23.0), curve())
    (old, _) = entry.subentries
    flow = await entry.start_subentry_reconfigure_flow(recorded, old)
    saved = await recorded.config_entries.subentries.async_configure(
        flow["flow_id"],
        {"name": "Study", "temperature_sensor": [STUDY], "counts": True},
    )
    assert saved["type"] is FlowResultType.ABORT
    await recorded.async_block_till_done(wait_background_tasks=True)
    assert (await results(recorded))["rooms"][0]["target"] == 20


async def test_the_advice_and_the_summary(recorded):
    windows = subentry("change", "Windows", start="2027-03-01", end="2027-03-05")
    await set_up(recorded, study(), BATHROOM, curve(), windows, goal_flow=50)
    await recorded.services.async_call(
        DOMAIN,
        "add_meter_reading",
        {"value": 5000, "time": "2027-01-10 12:00:00"},
        blocking=True,
    )
    report = await results(recorded)
    step = report["test"]
    assert step["current"] == 60
    assert step["advice"] in ("lower", "limit", "raise")
    if step["advice"] == "lower":
        assert 57 <= step["flow"] < 60
    text = " ".join(report["next_steps"])
    assert "Before Windows: 0 of 6 cold weeks" in text
    assert "Read the gas meter. The last reading is from 10 January." in text
    assert "sensors for the flow and return" in text
    assert "- Study: " in report["summary"]
    assert "2027-01-10: 5000 m³" in report["summary"]
    assert status_of(recorded).attributes["next_steps"] == report["next_steps"]


async def test_no_advice_right_after_a_new_curve(recorded):
    new = curve(start="2027-01-30")
    await set_up(recorded, study(), curve(), new)
    step = (await results(recorded))["test"]
    assert (step["advice"], step["nights"]) == ("wait", 0)


async def test_a_valve_that_is_mostly_closed_is_named(recorded):
    hours = weather(START, 62, 1)
    await record_means(recorded, {"sensor.valve": dict.fromkeys(hours, 10.0)})
    await set_up(recorded, study(demand_sensor="sensor.valve"), curve())
    steps = (await results(recorded))["next_steps"]
    assert any(s.startswith("Open the valve of Study fully") for s in steps)


def status_of(hass):
    return hass.states.get(f"{HOUSE_SENSOR}_status")
