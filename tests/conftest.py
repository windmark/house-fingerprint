"""Home Assistant with the recorder and a simulated house."""

from __future__ import annotations

import logging
from datetime import date, datetime

import pytest
from homeassistant.components.recorder.models import StatisticData, StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from tests.simulation import TZ

logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

NOW = datetime(2027, 1, 31, 9, 20, tzinfo=TZ)
START = date(2026, 12, 1)


@pytest.fixture
async def home(
    recorder_mock,  # noqa: ARG001 - must be set up before hass
    enable_custom_integrations,  # noqa: ARG001
    hass,
    freezer,
):
    """A home in Augsburg on a January morning."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(NOW)
    yield hass
    await hass.async_block_till_done(wait_background_tasks=True)


async def record_means(hass: HomeAssistant, series: dict[str, dict[int, float]]):
    for entity_id, values in series.items():
        async_import_statistics(
            hass,
            {
                "mean_type": StatisticMeanType.ARITHMETIC,
                "has_sum": False,
                "name": None,
                "source": "recorder",
                "statistic_id": entity_id,
                "unit_class": "temperature",
                "unit_of_measurement": "°C",
            },
            [
                StatisticData(start=dt_util.utc_from_timestamp(h), mean=v)
                for h, v in values.items()
                if h < NOW.timestamp()
            ],
        )
    await async_wait_recording_done(hass)


async def record_meter(
    hass: HomeAssistant,
    entity_id: str,
    hourly: dict[int, float],
    unit: str,
    unit_class: str,
):
    total, rows = 0.0, []
    for hour, amount in hourly.items():
        total += amount
        if hour < NOW.timestamp():
            rows.append(
                StatisticData(
                    start=dt_util.utc_from_timestamp(hour), state=total, sum=total
                )
            )
    async_import_statistics(
        hass,
        {
            "mean_type": StatisticMeanType.NONE,
            "has_sum": True,
            "name": None,
            "source": "recorder",
            "statistic_id": entity_id,
            "unit_class": unit_class,
            "unit_of_measurement": unit,
        },
        rows,
    )
    await async_wait_recording_done(hass)
