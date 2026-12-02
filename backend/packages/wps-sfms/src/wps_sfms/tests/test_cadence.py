"""Tests for cadences: when their steps fall, and how their rasters are named."""

from datetime import date, datetime, timezone

import pytest

from wps_sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE


def utc(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2025, 7, day, hour, minute, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "when,step",
    [
        (utc(4, 0), utc(3, 20)),
        (utc(4, 19, 59), utc(3, 20)),
        (utc(4, 20), utc(4, 20)),
        (utc(4, 23, 40), utc(4, 20)),
    ],
)
def test_the_daily_step_at_a_time_is_the_day_befores_until_20_utc(when: datetime, step: datetime):
    assert DAILY_CADENCE.step_at(when) == step


@pytest.mark.parametrize(
    "when,step",
    [(utc(4, 0), utc(4, 0)), (utc(4, 13, 40), utc(4, 13)), (utc(4, 23, 59), utc(4, 23))],
)
def test_the_hourly_step_at_a_time_is_the_start_of_its_hour(when: datetime, step: datetime):
    assert HOURLY_CADENCE.step_at(when) == step


def test_the_daily_step_for_a_date_is_at_20_utc():
    assert DAILY_CADENCE.step_for(date(2025, 7, 4)) == utc(4, 20)


@pytest.mark.parametrize(
    "cadence,when,previous",
    [(DAILY_CADENCE, utc(4, 20), utc(3, 20)), (HOURLY_CADENCE, utc(4, 0), utc(3, 23))],
    ids=["daily", "hourly"],
)
def test_the_previous_step_is_one_step_back(cadence, when: datetime, previous: datetime):
    assert cadence.previous(when) == previous


@pytest.mark.parametrize(
    "cadence,path",
    [
        (DAILY_CADENCE, "2025/07/04/ffmc_20250704.tif"),
        (HOURLY_CADENCE, "hourly/2025/07/04/13/ffmc_2025070413.tif"),
    ],
    ids=["daily", "hourly"],
)
def test_raster_paths_are_dated_by_cadence(cadence, path: str):
    assert cadence.raster_path(utc(4, 13), "ffmc") == path
