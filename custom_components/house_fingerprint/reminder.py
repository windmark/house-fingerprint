"""A weekly notification that asks for the gas meter, and takes the reply."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any

from homeassistant.const import CONF_ENABLED, WEEKDAYS
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import CONF_DAY, CONF_PHONES, CONF_REMINDER, CONF_TIME, DOMAIN
from .coordinator import FingerprintConfigEntry, FingerprintCoordinator

_LOGGER = logging.getLogger(__name__)
ACTION = "HOUSE_FINGERPRINT_READING"
# Followed by the time of the reading
CORRECT = "HOUSE_FINGERPRINT_CORRECT_"
EVENT = "mobile_app_notification_action"
TITLE = "Gas meter"
# A reading this new answers the question of this week.
FRESH = timedelta(days=2)
# With a boiler that counts its gas, so many seconds between two questions
MONTH = 27 * 86400
# A reminder that Home Assistant missed is sent up to this late.
LATE = timedelta(days=2)
PHONE_ISSUE = "missing_phone"


def _button(action: str, title: str) -> dict[str, str]:
    return {
        "action": action,
        "title": title,
        "behavior": "textInput",
        "textInputButtonTitle": "Save",
        "textInputPlaceholder": "m³",
    }


ASK = _button(ACTION, "Enter reading")


def _correct(time: int) -> dict[str, str]:
    return _button(f"{CORRECT}{time}", "Correct it")


def _date(stamp: int) -> str:
    day = dt_util.as_local(dt_util.utc_from_timestamp(stamp))
    return f"{day.day} {day:%B}"


def asked_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """When the last question was due, and for which day and time."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.reminder")


def async_setup_reminder(
    hass: HomeAssistant,
    entry: FingerprintConfigEntry,
    coordinator: FingerprintCoordinator,
) -> None:
    settings = entry.options.get(CONF_REMINDER, {})
    if not settings.get(CONF_ENABLED):
        ir.async_delete_issue(hass, DOMAIN, PHONE_ISSUE)
        return
    store = asked_store(hass, entry.entry_id)
    schedule = [settings[CONF_DAY], settings[CONF_TIME]]

    @callback
    def check_phones() -> None:
        """A phone that was replaced or renamed gets nothing, and says nothing."""
        known = hass.services.async_services_for_domain("notify")
        lost = [p for p in settings[CONF_PHONES] if p not in known]
        if not lost:
            ir.async_delete_issue(hass, DOMAIN, PHONE_ISSUE)
            return
        ir.async_create_issue(
            hass,
            DOMAIN,
            PHONE_ISSUE,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=PHONE_ISSUE,
            translation_placeholders={
                "phones": ", ".join(p.removeprefix("mobile_app_") for p in lost)
            },
        )

    def fresh() -> tuple[int, float] | None:
        """The last reading, if it is new."""
        since = (dt_util.utcnow() - FRESH).timestamp()
        last = max(coordinator.readings.items(), default=None)
        return last if last and last[0] > since else None

    def enough(now: datetime) -> bool:
        """The boiler counts the gas, and needs the meter only now and then."""
        boiler = coordinator.data and coordinator.data["boiler"]
        last = max(coordinator.readings, default=0)
        return bool(boiler and boiler["calibrated"] and now.timestamp() - last < MONTH)

    async def send(message: str, button: dict[str, str]) -> None:
        for phone in settings[CONF_PHONES]:
            try:
                await hass.services.async_call(
                    "notify",
                    phone,
                    {
                        "title": TITLE,
                        "message": message,
                        # The same tag, so an answer takes the place of the question.
                        "data": {"tag": DOMAIN, "actions": [button]},
                    },
                    blocking=True,
                )
            except HomeAssistantError as err:
                _LOGGER.warning("No gas meter notification to %s: %s", phone, err)

    async def remind(now: datetime) -> None:
        if WEEKDAYS[now.weekday()] == settings[CONF_DAY]:
            await ask(now)

    async def ask(now: datetime) -> None:
        await store.async_save({"asked": now.timestamp(), "schedule": schedule})
        check_phones()
        # In summer, a reading says nothing about the house.
        mild = coordinator.data and coordinator.data["mild"]
        if mild or fresh() or enough(now):
            return
        message = "What does the gas meter show?"
        if last := max(coordinator.readings.items(), default=None):
            message += f" Last: {last[1]:.10g} m³ on {_date(last[0])}."
        await send(message, ASK)

    async def reply(event: Event) -> None:
        action = str(event.data.get("action"))
        if action != ACTION and not action.startswith(CORRECT):
            return
        saved = action.removeprefix(CORRECT)
        button = _correct(int(saved)) if saved.isdigit() else ASK
        if (last := fresh()) and button is ASK:
            message = f"Already saved: {last[1]:.10g} m³ on {_date(last[0])}."
            await send(message, _correct(last[0]))
            return
        text = re.sub(r"\s|m[³3]$", "", str(event.data.get("reply_text") or ""))
        if not re.fullmatch(r"\d+([.,]\d+)?", text):
            await send("That is not a number. Type it like 12345.6.", button)
            return
        value = float(text.replace(",", "."))
        data: dict[str, Any] = {"value": value}
        if saved.isdigit():
            time = dt_util.utc_from_timestamp(int(saved))
            data |= {"time": time, "replaces": time}
        try:
            await hass.services.async_call(
                DOMAIN, "add_meter_reading", data, blocking=True
            )
        except HomeAssistantError as err:
            await send(f"Not saved. {err}", button)
            return
        message = f"Saved: {value:.10g} m³."
        # A typing mistake shows in the use per day.
        time_saved = int(saved) if saved.isdigit() else max(coordinator.readings)
        older = [r for r in coordinator.readings.items() if r[0] < time_saved]
        if older and (days := (time_saved - max(older)[0]) / 86400) >= 1:
            before, was = max(older)
            rate = (value - was) / days
            message += f" That is {rate:.1f} m³ a day since {_date(before)}."
        await send(message, _correct(time_saved))

    at = dt_util.parse_time(settings[CONF_TIME])
    assert at  # From a time selector.
    entry.async_on_unload(
        async_track_time_change(
            hass, remind, hour=at.hour, minute=at.minute, second=at.second
        )
    )
    entry.async_on_unload(hass.bus.async_listen(EVENT, reply))

    async def catch_up(_hass: HomeAssistant) -> None:
        """Ask now if Home Assistant was off at the time of the reminder."""
        check_phones()
        now = dt_util.now()
        saved = await store.async_load()
        if not saved or saved["schedule"] != schedule:
            # New settings count from now on.
            await store.async_save({"asked": now.timestamp(), "schedule": schedule})
            return
        back = (now.weekday() - WEEKDAYS.index(settings[CONF_DAY])) % 7
        due = datetime.combine(now.date() - timedelta(days=back), at, now.tzinfo)
        if due > now:
            due -= timedelta(days=7)
        if saved["asked"] < due.timestamp() and now - due < LATE:
            await ask(now)

    entry.async_on_unload(async_at_started(hass, catch_up))
