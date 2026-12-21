"""Tests for one hour's SFMS run."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.sfms.cadence import HOURLY_CADENCE

from wps_sfms.hourly import HourlyRasterKeys, run_hour
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.steps.weather import WeatherKeys
from wps_sfms.tests.run_test_utils import a_run, station_weather

WEATHER = WeatherKeys("temperature", "rh", "wind_speed", "wind_direction", "precipitation")

pytestmark = pytest.mark.usefixtures("some_bucket")


@pytest.fixture
def steps(mocker: MockerFixture) -> MagicMock:
    """Every step the hourly run calls, each returning its raster's name as its key."""
    steps = MagicMock()
    for name, return_value in {
        "interpolate_weather": WEATHER,
        "calculate_hourly_ffmc": "ffmc",
        "interpolate_hourly_ffmc_from_stations": "ffmc_from_stations",
        "calculate_hourly_isi": "isi",
        "calculate_hourly_fwi": "fwi",
    }.items():
        setattr(
            steps,
            name,
            mocker.patch(f"wps_sfms.hourly.{name}", new=AsyncMock(return_value=return_value)),
        )
    return steps


def an_hourly_run():
    s3_client = MagicMock()
    s3_client.put_object = AsyncMock()
    return a_run(
        hour=3,
        cadence=HOURLY_CADENCE,
        s3_client=s3_client,
        addresser=MagicMock(wraps=SFMSNGRasterAddresser()),
    )


@pytest.mark.anyio
async def test_an_hour_calculates_forward_from_the_previous_hours_ffmc(steps):
    run = an_hourly_run()
    stations = station_weather()

    hourly_raster_keys = await run_hour(
        run,
        stations,
        interpolated_weather=None,
        previous_ffmc="previous_ffmc",
        daily_bui="daily_bui",
    )

    steps.calculate_hourly_ffmc.assert_awaited_once_with(run, WEATHER, "previous_ffmc")
    steps.calculate_hourly_isi.assert_awaited_once_with(run, "ffmc", "wind_speed")
    steps.calculate_hourly_fwi.assert_awaited_once_with(run, "isi", "daily_bui")
    assert hourly_raster_keys == HourlyRasterKeys(
        weather=WEATHER, ffmc="ffmc", isi="isi", fwi="fwi"
    )
    assert run.manifest.status == "success"


@pytest.mark.anyio
async def test_weather_an_earlier_run_interpolated_isnt_interpolated_again(steps):
    run = an_hourly_run()

    await run_hour(
        run,
        station_weather(),
        interpolated_weather=WEATHER,
        previous_ffmc=None,
        daily_bui="daily_bui",
    )

    steps.interpolate_weather.assert_not_awaited()
    steps.calculate_hourly_ffmc.assert_not_awaited()
    steps.calculate_hourly_isi.assert_awaited_once_with(run, "ffmc_from_stations", "wind_speed")


@pytest.mark.anyio
async def test_without_a_daily_bui_only_fwi_is_skipped_and_the_run_succeeds(steps):
    run = an_hourly_run()

    hourly_raster_keys = await run_hour(
        run,
        station_weather(),
        interpolated_weather=None,
        previous_ffmc="previous_ffmc",
        daily_bui=None,
    )

    steps.calculate_hourly_fwi.assert_not_awaited()
    assert (hourly_raster_keys.ffmc, hourly_raster_keys.isi, hourly_raster_keys.fwi) == (
        "ffmc",
        "isi",
        None,
    )
    # the winter gap is expected, so it's not a failure
    assert run.manifest.status == "success"


@pytest.mark.anyio
async def test_a_failed_step_writes_the_manifest_with_the_failure(steps):
    steps.calculate_hourly_isi.side_effect = RuntimeError("isi failed")
    run = an_hourly_run()

    with pytest.raises(RuntimeError, match="isi failed"):
        await run_hour(
            run,
            station_weather(),
            interpolated_weather=None,
            previous_ffmc="previous_ffmc",
            daily_bui="daily_bui",
        )

    steps.calculate_hourly_fwi.assert_not_awaited()
    run.s3_client.put_object.assert_awaited_once()
    assert run.manifest.failed_step == "hourly_actuals"
