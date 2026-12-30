"""The weekly notification that asks for the gas meter."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.house_fingerprint.const import DOMAIN
from tests.conftest import NOW, START, record_means
from tests.simulation import weather

PHONE = "mobile_app_my_phone"
OUT = "sensor.outside_temperature"
HOUSE = {"outdoor_sensors": [OUT], "design_temperature": -14.0, "gas_factor": 9.5}
TOMORROW = NOW + timedelta(days=1)
DAY = f"{TOMORROW:%a}".lower()


def weekly(**changes):
    return {
        "enabled": True,
        "phones": [PHONE],
        "day": DAY,
        "time": "10:00:00",
        **changes,
    }


async def set_up(hass, **options):
    entry = MockConfigEntry(domain=DOMAIN, options=HOUSE | options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def at_ten(hass, freezer, day):
    time = day.replace(hour=10, minute=0, second=0, microsecond=0)
    freezer.move_to(time)
    async_fire_time_changed(hass, time)
    await hass.async_block_till_done(wait_background_tasks=True)


async def answer(hass, text, action="HOUSE_FINGERPRINT_READING"):
    hass.bus.async_fire(
        "mobile_app_notification_action", {"action": action, "reply_text": text}
    )
    await hass.async_block_till_done(wait_background_tasks=True)


async def add(hass, value, days_ago):
    await hass.services.async_call(
        DOMAIN,
        "add_meter_reading",
        {"value": value, "time": NOW - timedelta(days=days_ago)},
        blocking=True,
    )


async def test_it_asks_once_a_week_and_saves_the_reply(home, freezer):
    sent = async_mock_service(home, "notify", PHONE)
    entry = await set_up(home, reminder=weekly())
    await add(home, 22800, 6)

    await at_ten(home, freezer, TOMORROW)
    await at_ten(home, freezer, TOMORROW + timedelta(days=1))
    assert len(sent) == 1
    assert "Last: 22800 m³" in sent[0].data["message"]
    (button,) = sent[0].data["data"]["actions"]
    assert button["behavior"] == "textInput"

    await at_ten(home, freezer, TOMORROW + timedelta(days=7))
    assert len(sent) == 2
    await answer(home, "22 900,5 m³", button["action"])
    assert max(entry.runtime_data.readings.values()) == 22900.5
    assert sent[-1].data["message"].startswith("Saved: 22900.5 m³. That is 7.")
    (button,) = sent[-1].data["data"]["actions"]
    assert button["title"] == "Correct it"
    assert sent[-1].data["data"]["tag"] == sent[0].data["data"]["tag"]


async def test_a_second_phone_does_not_change_the_reading(home):
    sent = async_mock_service(home, "notify", PHONE)
    entry = await set_up(home, reminder=weekly())
    await add(home, 22800, 6)
    await answer(home, "22880")
    await answer(home, "22881")
    assert sorted(entry.runtime_data.readings.values()) == [22800, 22880]
    assert sent[-1].data["message"].startswith("Already saved: 22880 m³")
    (button,) = sent[-1].data["data"]["actions"]
    await add(home, 22810, 5)
    await answer(home, "22881", button["action"])
    assert sorted(entry.runtime_data.readings.values()) == [22800, 22810, 22881]
    assert sent[-1].data["message"].startswith("Saved: 22881 m³. That is 14.")


async def test_no_question_after_a_new_reading(home, freezer):
    sent = async_mock_service(home, "notify", PHONE)
    await set_up(home, reminder=weekly())
    await add(home, 22800, 0)
    await at_ten(home, freezer, TOMORROW)
    assert not sent
    await at_ten(home, freezer, TOMORROW + timedelta(days=7))
    assert len(sent) == 1


async def test_a_calibrated_boiler_is_asked_about_once_a_month(home, freezer):
    sent = async_mock_service(home, "notify", PHONE)
    entry = await set_up(home, reminder=weekly())
    await add(home, 22800, 6)
    report = entry.runtime_data.data
    report["boiler"] = {"calibrated": True}
    await at_ten(home, freezer, TOMORROW)
    assert not sent
    report["boiler"] = {"calibrated": False}
    await at_ten(home, freezer, TOMORROW + timedelta(days=7))
    assert len(sent) == 1
    entry.runtime_data.data["boiler"] = {"calibrated": True}
    await at_ten(home, freezer, TOMORROW + timedelta(days=28))
    assert len(sent) == 2


async def test_no_question_in_warm_weeks(home, freezer):
    sent = async_mock_service(home, "notify", PHONE)
    await record_means(home, {OUT: weather(START, 62, 20)})
    await set_up(home, reminder=weekly())
    await at_ten(home, freezer, TOMORROW)
    assert not sent


@pytest.mark.parametrize(
    "text", ("", None, "nan", "-5", "22.800,5", "hi", "100", "228000")
)
async def test_a_wrong_reply_is_asked_again(home, text):
    sent = async_mock_service(home, "notify", PHONE)
    entry = await set_up(home, reminder=weekly())
    await add(home, 22800, 6)
    await answer(home, text)
    assert list(entry.runtime_data.readings.values()) == [22800]
    assert sent[-1].data["data"]["actions"]
    if text == "228000":
        assert "m³ a day" in sent[-1].data["message"]
    if text == "100":
        assert "the meter showed 22800 m³" in sent[-1].data["message"]


async def test_it_is_off_unless_turned_on(home, freezer):
    sent = async_mock_service(home, "notify", PHONE)
    entry = await set_up(home, reminder=weekly(enabled=False))
    await at_ten(home, freezer, TOMORROW)
    await answer(home, "5")
    assert not sent
    assert not entry.runtime_data.readings


async def test_other_notifications_and_a_lost_phone_do_no_harm(home, freezer, caplog):
    sent = async_mock_service(home, "notify", PHONE)
    phones = ["mobile_app_lost", PHONE]
    entry = await set_up(home, reminder=weekly(phones=phones))
    await answer(home, "5", "OTHER")
    assert not entry.runtime_data.readings
    await at_ten(home, freezer, TOMORROW)
    assert len(sent) == 1
    assert "mobile_app_lost" in caplog.text


async def test_the_settings(home, freezer):
    sent = async_mock_service(home, "notify", PHONE)
    entry = await set_up(home)
    options = home.config_entries.options
    flow = await options.async_init(entry.entry_id)
    empty = HOUSE | {"outdoor_sensors": [], "reminder": weekly()}
    refused = await options.async_configure(flow["flow_id"], empty)
    assert refused["errors"] == {"outdoor_sensors": "no_outdoor"}
    refused = await options.async_configure(
        flow["flow_id"], HOUSE | {"reminder": weekly(phones=[])}
    )
    assert refused["errors"] == {"base": "no_phones"}
    done = await options.async_configure(
        flow["flow_id"], HOUSE | {"reminder": weekly()}
    )
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await home.async_block_till_done(wait_background_tasks=True)
    await at_ten(home, freezer, TOMORROW)
    assert len(sent) == 1


async def restart_at(hass, entry, freezer, time):
    """Home Assistant is off until this time."""
    await hass.config_entries.async_unload(entry.entry_id)
    freezer.move_to(time)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_a_missed_reminder_comes_after_the_start(home, freezer):
    sent = async_mock_service(home, "notify", PHONE)
    entry = await set_up(home, reminder=weekly())
    assert not sent
    noon = TOMORROW.replace(hour=12, minute=0)
    await restart_at(home, entry, freezer, noon)
    assert len(sent) == 1
    await restart_at(home, entry, freezer, noon + timedelta(hours=1))
    assert len(sent) == 1
    # Four days late is too late.
    await restart_at(home, entry, freezer, noon + timedelta(days=11))
    assert len(sent) == 1


async def test_a_new_schedule_does_not_ask_for_the_past(home):
    sent = async_mock_service(home, "notify", PHONE)
    entry = await set_up(home, reminder=weekly())
    today = weekly(day=f"{NOW:%a}".lower(), time="01:00:00")
    home.config_entries.async_update_entry(entry, options=HOUSE | {"reminder": today})
    await home.async_block_till_done(wait_background_tasks=True)
    assert not sent


async def test_a_phone_that_is_gone_is_a_repair(home):
    async_mock_service(home, "notify", PHONE)
    phones = ["mobile_app_old_phone", PHONE]
    entry = await set_up(home, reminder=weekly(phones=phones))
    issue = ir.async_get(home).async_get_issue(DOMAIN, "missing_phone")
    assert issue.translation_placeholders == {"phones": "old_phone"}
    home.config_entries.async_update_entry(
        entry, options=HOUSE | {"reminder": weekly()}
    )
    await home.async_block_till_done(wait_background_tasks=True)
    assert ir.async_get(home).async_get_issue(DOMAIN, "missing_phone") is None
