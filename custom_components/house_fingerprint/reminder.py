"""A weekly notification that asks for the gas meter, and takes the reply."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any

from homeassistant.const import CONF_ENABLED, WEEKDAYS
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_change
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


def async_setup_reminder(
    hass: HomeAssistant,
    entry: FingerprintConfigEntry,
    coordinator: FingerprintCoordinator,
) -> None:
    settings = entry.options.get(CONF_REMINDER, {})
    if not settings.get(CONF_ENABLED):
        return

    def fresh() -> tuple[int, float] | None:
        """The last reading, if it is new."""
        since = (dt_util.utcnow() - FRESH).timestamp()
        last = max(coordinator.readings.items(), default=None)
        return last if last and last[0] > since else None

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
        # In summer, a reading says nothing about the house.
        mild = coordinator.data and coordinator.data["mild"]
        if WEEKDAYS[now.weekday()] != settings[CONF_DAY] or mild or fresh():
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
