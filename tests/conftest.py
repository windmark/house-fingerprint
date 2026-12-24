"""Home Assistant with the recorder and a simulated house."""

from __future__ import annotations

import logging
from datetime import date, datetime

import pytest
from homeassistant.components.recorder.db_schema import Statistics
from homeassistant.components.recorder.models import (
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
from homeassistant.helpers.recorder import get_instance, session_scope
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)
from sqlalchemy import insert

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


async def record(
    hass: HomeAssistant, metadata: StatisticMetaData, rows: list[dict[str, float]]
):
    """Insert all rows at once. Home Assistant's import looks up and inserts each
    row on its own, which takes seconds for a winter of hours."""
    async_import_statistics(hass, metadata, [])
    await async_wait_recording_done(hass)
    recorder = get_instance(hass)

    def insert_rows():
        with session_scope(hass=hass) as session:
            statistic_id = metadata["statistic_id"]
            metadata_id, _ = recorder.statistics_meta_manager.get(session, statistic_id)
            session.execute(
                insert(Statistics), [{"metadata_id": metadata_id, **r} for r in rows]
            )

    await recorder.async_add_executor_job(insert_rows)


async def record_means(hass: HomeAssistant, series: dict[str, dict[int, float]]):
    for entity_id, values in series.items():
        await record(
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
                {"start_ts": h, "mean": v}
                for h, v in values.items()
                if h < NOW.timestamp()
            ],
        )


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
            rows.append({"start_ts": hour, "state": total, "sum": total})
    await record(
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
