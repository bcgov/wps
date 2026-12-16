"""Tests for the weather interpolation node."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE
from wps_shared.sfms.raster_addresser import SFMSInterpolatedWeatherParameter

from wps_sfms.processors.idw import RasterProcessor
from wps_sfms.raster_graph import DAILY_GRAPH, HOURLY_GRAPH
from wps_sfms.raster_graph.nodes.weather import interpolate_weather
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.tests.run_test_utils import (
    a_run,
    station_weather,
)

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")

DAILY_JOBS = DAILY_GRAPH.node("weather").interpolation_jobs
HOURLY_JOBS = HOURLY_GRAPH.node("weather").interpolation_jobs


def stub_weather_addresser(addresser: MagicMock) -> None:
    """Give an addresser realistic static and weather keys."""
    addresser.get_mask_key.return_value = "/vsis3/some bucket/sfms/static/bc_mask.tif"
    addresser.get_dem_key.return_value = "/vsis3/some bucket/sfms/static/bc_elevation.tif"
    addresser.get_weather_key.side_effect = lambda datetime_utc, param, run_type, cadence: (
        SFMSNGRasterAddresser().get_raster_key(datetime_utc, run_type, param.value, cadence)
    )


@pytest.mark.anyio
async def test_weather_interpolation_records_statics_and_returns_outputs(
    mocker: MockerFixture, tracked_jobs
):
    addresser = MagicMock()
    stub_weather_addresser(addresser)
    mocker.patch.object(RasterProcessor, "process", new=AsyncMock(return_value="ignored.tif"))
    run = a_run(addresser=addresser)

    weather_keys = await interpolate_weather(run, station_weather(), DAILY_CADENCE, DAILY_JOBS)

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
    assert {param.value: key for param, key in weather_keys.items()} == {
        "temperature": "sfms_ng/actual/2025/07/04/temperature_20250704.tif",
        "relative_humidity": "sfms_ng/actual/2025/07/04/relative_humidity_20250704.tif",
        "wind_speed": "sfms_ng/actual/2025/07/04/wind_speed_20250704.tif",
        "wind_direction": "sfms_ng/actual/2025/07/04/wind_direction_20250704.tif",
        "precipitation": "sfms_ng/actual/2025/07/04/precipitation_20250704.tif",
    }
    # the raster graph traces a node's outputs once it's produced them
    assert run.manifest.output.weather == {}


@pytest.mark.anyio
async def test_hourly_weather_is_written_to_the_hours_keys(mocker: MockerFixture, tracked_jobs):
    addresser = MagicMock()
    stub_weather_addresser(addresser)
    mocker.patch.object(RasterProcessor, "process", new=AsyncMock(return_value="ignored.tif"))
    run = a_run(hour=3, addresser=addresser)

    weather_keys = await interpolate_weather(run, station_weather(), HOURLY_CADENCE, HOURLY_JOBS)

    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_TEMPERATURE_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_RH_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_WIND_SPEED_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_WIND_DIRECTION_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_PRECIPITATION_INTERPOLATION,
    ]

    assert weather_keys[SFMSInterpolatedWeatherParameter.TEMP] == (
        "sfms_ng/actual/hourly/2025/07/04/03/temperature_2025070403.tif"
    )


@pytest.mark.anyio
async def test_hourly_temperature_failure_records_the_hourly_job_name(
    mocker: MockerFixture, tracked_jobs
):
    addresser = MagicMock()
    stub_weather_addresser(addresser)
    mocker.patch.object(
        RasterProcessor, "process", new=AsyncMock(side_effect=RuntimeError("temperature failed"))
    )
    run = a_run(hour=3, addresser=addresser)
    observations = station_weather()

    with pytest.raises(RuntimeError, match="temperature failed"):
        await interpolate_weather(run, observations, HOURLY_CADENCE, HOURLY_JOBS)

    assert tracked_jobs == [SFMSRunLogJobName.HOURLY_TEMPERATURE_INTERPOLATION]
    assert run.manifest.failed_step == "hourly_temperature_interpolation"
    assert run.manifest.output.weather == {}
