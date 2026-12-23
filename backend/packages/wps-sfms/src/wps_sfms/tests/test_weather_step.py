"""Tests for the SFMS weather interpolation step."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.sfms.cadence import HOURLY_CADENCE

from wps_sfms.processors.idw import RasterProcessor
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.tests.run_test_utils import (
    a_run,
    station_weather,
)
from wps_sfms.weather_step import interpolate_weather

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")


def stub_weather_addresser(addresser: MagicMock) -> None:
    """Give an addresser realistic static and weather keys."""
    addresser.get_mask_key.return_value = "/vsis3/some bucket/sfms/static/bc_mask.tif"
    addresser.get_dem_key.return_value = "/vsis3/some bucket/sfms/static/bc_elevation.tif"
    addresser.get_weather_key.side_effect = lambda datetime_utc, param, run_type, cadence: (
        SFMSNGRasterAddresser().get_raster_key(datetime_utc, run_type, param.value, cadence)
    )


@pytest.mark.anyio
async def test_weather_interpolation_step_records_statics_and_outputs(
    mocker: MockerFixture, tracked_jobs
):
    addresser = MagicMock()
    stub_weather_addresser(addresser)
    process = mocker.patch.object(
        RasterProcessor, "process", new=AsyncMock(return_value="ignored.tif")
    )
    run = a_run(addresser=addresser)

    await interpolate_weather(run, station_weather())

    assert [call.args[3] for call in process.await_args_list] == [
        "°C",
        "%",
        "km/h",
        "degrees",
        "mm",
    ]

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
    assert run.manifest.output.weather == {
        "temperature": "sfms_ng/actual/2025/07/04/temperature_20250704.tif",
        "relative_humidity": "sfms_ng/actual/2025/07/04/relative_humidity_20250704.tif",
        "wind_speed": "sfms_ng/actual/2025/07/04/wind_speed_20250704.tif",
        "wind_direction": "sfms_ng/actual/2025/07/04/wind_direction_20250704.tif",
        "precipitation": "sfms_ng/actual/2025/07/04/precipitation_20250704.tif",
    }


@pytest.mark.anyio
async def test_hourly_weather_is_written_to_the_hours_keys(mocker: MockerFixture, tracked_jobs):
    addresser = MagicMock()
    stub_weather_addresser(addresser)
    mocker.patch.object(RasterProcessor, "process", new=AsyncMock(return_value="ignored.tif"))
    run = a_run(hour=3, addresser=addresser)

    await interpolate_weather(run, station_weather(), HOURLY_CADENCE)

    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_TEMPERATURE_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_RH_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_WIND_SPEED_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_WIND_DIRECTION_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_PRECIPITATION_INTERPOLATION,
    ]

    assert run.manifest.output.weather["temperature"] == (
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
        await interpolate_weather(run, observations, HOURLY_CADENCE)

    assert tracked_jobs == [SFMSRunLogJobName.HOURLY_TEMPERATURE_INTERPOLATION]
    assert run.manifest.failed_step == "hourly_temperature_interpolation"
    assert run.manifest.output.weather == {}
