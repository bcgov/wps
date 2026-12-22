"""Tests for the weather interpolation step."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.sfms.cadence import HOURLY_CADENCE

from wps_sfms.processors.idw import RasterProcessor
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.steps.weather import (
    DAILY_WEATHER_JOBS,
    HOURLY_WEATHER_JOBS,
    WeatherKeys,
    interpolate_weather,
)
from wps_sfms.tests.run_test_utils import a_run, station_weather

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")


def a_weather_addresser() -> MagicMock:
    """The real addresser, with realistic static keys."""
    addresser = MagicMock(wraps=SFMSNGRasterAddresser())
    addresser.get_mask_key.return_value = "/vsis3/some bucket/sfms/static/bc_mask.tif"
    addresser.get_dem_key.return_value = "/vsis3/some bucket/sfms/static/bc_elevation.tif"
    return addresser


@pytest.mark.anyio
async def test_weather_interpolation_records_statics_and_outputs(
    mocker: MockerFixture, tracked_jobs
):
    mocker.patch.object(RasterProcessor, "process", new=AsyncMock(return_value="ignored.tif"))
    run = a_run(addresser=a_weather_addresser())

    weather = await interpolate_weather(run, station_weather(), DAILY_WEATHER_JOBS)

    assert tracked_jobs == [
        SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
        SFMSRunLogJobName.RH_INTERPOLATION,
        SFMSRunLogJobName.WIND_SPEED_INTERPOLATION,
        SFMSRunLogJobName.WIND_DIRECTION_INTERPOLATION,
        SFMSRunLogJobName.PRECIPITATION_INTERPOLATION,
    ]
    assert run.manifest.input.static_rasters == {
        "dem": "sfms/static/bc_elevation.tif",
        "mask": "sfms/static/bc_mask.tif",
    }
    assert weather == WeatherKeys(
        temperature="sfms_ng/actual/2025/07/04/temperature_20250704.tif",
        relative_humidity="sfms_ng/actual/2025/07/04/relative_humidity_20250704.tif",
        wind_speed="sfms_ng/actual/2025/07/04/wind_speed_20250704.tif",
        wind_direction="sfms_ng/actual/2025/07/04/wind_direction_20250704.tif",
        precipitation="sfms_ng/actual/2025/07/04/precipitation_20250704.tif",
    )
    assert run.manifest.output.weather == {
        parameter.value: key for parameter, key in weather.by_parameter().items()
    }


@pytest.mark.anyio
async def test_hourly_weather_is_written_to_the_hours_keys_as_hourly_jobs(
    mocker: MockerFixture, tracked_jobs
):
    mocker.patch.object(RasterProcessor, "process", new=AsyncMock(return_value="ignored.tif"))
    run = a_run(hour=3, cadence=HOURLY_CADENCE, addresser=a_weather_addresser())

    weather = await interpolate_weather(run, station_weather(), HOURLY_WEATHER_JOBS)

    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_TEMPERATURE_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_RH_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_WIND_SPEED_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_WIND_DIRECTION_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_PRECIPITATION_INTERPOLATION,
    ]
    assert weather.temperature == "sfms_ng/actual/hourly/2025/07/04/03/temperature_2025070403.tif"


@pytest.mark.anyio
async def test_a_failure_partway_leaves_the_weather_already_written_recorded(
    mocker: MockerFixture, tracked_jobs
):
    mocker.patch.object(
        RasterProcessor,
        "process",
        new=AsyncMock(side_effect=["temperature.tif", RuntimeError("rh failed")]),
    )
    run = a_run(hour=3, cadence=HOURLY_CADENCE, addresser=a_weather_addresser())

    with pytest.raises(RuntimeError, match="rh failed"):
        await interpolate_weather(run, station_weather(), HOURLY_WEATHER_JOBS)

    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_TEMPERATURE_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_RH_INTERPOLATION,
    ]
    assert run.manifest.failed_step == "hourly_rh_interpolation"
    assert run.manifest.output.weather == {
        "temperature": "sfms_ng/actual/hourly/2025/07/04/03/temperature_2025070403.tif"
    }
