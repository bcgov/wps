"""Tests for the primary fire behaviour prediction step."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import PRIMARY_FBP_PARAMETERS, FWIParameter
from wps_shared.sfms.raster_addresser import SFMSInterpolatedWeatherParameter as WeatherParameter

from wps_sfms.raster_inputs import PrimaryFireBehaviourInputs
from wps_sfms.steps.fbp import _resolve_percent_conifer_path, calculate_primary_fbp
from wps_sfms.steps.weather import WeatherKeys
from wps_sfms.tests.run_test_utils import (
    FMC_KEY,
    FWI_KEYS,
    WEATHER_KEYS,
    a_run,
)

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")

GRASS_CURING_KEY = "sfms_ng/static/archive/percent_grass_curing/abc123.tif"

WEATHER = WeatherKeys(
    temperature=WEATHER_KEYS[WeatherParameter.TEMP],
    relative_humidity=WEATHER_KEYS[WeatherParameter.RH],
    wind_speed=WEATHER_KEYS[WeatherParameter.WIND_SPEED],
    wind_direction=WEATHER_KEYS[WeatherParameter.WIND_DIRECTION],
    precipitation=WEATHER_KEYS[WeatherParameter.PRECIP],
)
# the keys primary FBP writes
FBP_KEYS = {
    parameter: f"sfms_ng/actual/2025/07/04/{parameter.value}_20250704.tif"
    for parameter in PRIMARY_FBP_PARAMETERS
}


def an_fbp_addresser() -> MagicMock:
    addresser = MagicMock()
    addresser.get_slope_key.side_effect = lambda: "sfms_ng/static/bc_slope.tif"
    addresser.get_aspect_key.side_effect = lambda: "sfms_ng/static/bc_aspect.tif"
    addresser.gdal_path.side_effect = lambda key: f"/vsis3/some bucket/{key}"
    addresser.get_fbp_key.side_effect = lambda _datetime, parameter, _run_type: FBP_KEYS[parameter]
    return addresser


async def calculate(run):
    """Primary FBP on the temporal fuel, from the date's FMC, FFMC, BUI and wind."""
    return await calculate_primary_fbp(
        run, "fuel.tif", FMC_KEY, FWI_KEYS[FWIParameter.FFMC], FWI_KEYS[FWIParameter.BUI], WEATHER
    )


@pytest.mark.anyio
async def test_resolve_percent_conifer_path_uses_fuel_raster_year():
    addresser = MagicMock()
    addresser.get_percent_conifer_key.side_effect = lambda year: f"sfms/static/m12_{year}.tif"
    addresser.gdal_path.side_effect = lambda key: f"/vsis3/test/{key}"
    s3_client = MagicMock()
    s3_client.object_exists = AsyncMock(return_value=True)

    result = await _resolve_percent_conifer_path(2025, addresser, s3_client)

    assert result == "/vsis3/test/sfms/static/m12_2025.tif"
    s3_client.object_exists.assert_awaited_once_with("sfms/static/m12_2025.tif")


@pytest.mark.anyio
async def test_resolve_percent_conifer_path_does_not_fall_back_one_year():
    addresser = MagicMock()
    addresser.get_percent_conifer_key.side_effect = lambda year: f"sfms/static/m12_{year}.tif"
    s3_client = MagicMock()
    s3_client.object_exists = AsyncMock(side_effect=[False, True])

    with pytest.raises(
        RuntimeError,
        match="fuel-grid year 2025: sfms/static/m12_2025.tif",
    ):
        await _resolve_percent_conifer_path(2025, addresser, s3_client)

    addresser.get_percent_conifer_key.assert_called_once_with(2025)
    s3_client.object_exists.assert_awaited_once_with("sfms/static/m12_2025.tif")
    addresser.gdal_path.assert_not_called()


@pytest.mark.anyio
async def test_primary_fbp_runs_one_tracked_calculation(
    mocker: MockerFixture,
    tracked_jobs,
):
    datetime_to_process = datetime(2025, 7, 4, 20, tzinfo=timezone.utc)
    addresser = an_fbp_addresser()
    s3_client = MagicMock()
    resolve_percent_conifer = mocker.patch(
        "wps_sfms.steps.fbp._resolve_percent_conifer_path",
        new=AsyncMock(return_value="/vsis3/some bucket/sfms/static/m12_2025.tif"),
    )
    archive_grass_curing = mocker.patch(
        "wps_sfms.steps.fbp.archive_grass_curing_raster",
        new=AsyncMock(return_value=GRASS_CURING_KEY),
    )
    primary_processor = MagicMock()
    primary_processor.process = AsyncMock()
    primary_processor_class = mocker.patch(
        "wps_sfms.steps.fbp.PrimaryFireBehaviourProcessor",
        return_value=primary_processor,
    )
    run = a_run(addresser=addresser, s3_client=s3_client)

    output_keys = await calculate(run)

    resolve_percent_conifer.assert_awaited_once_with(2025, addresser, s3_client)
    archive_grass_curing.assert_awaited_once_with(s3_client, addresser)
    primary_processor_class.assert_called_once_with(datetime_to_process)
    primary_processor.process.assert_awaited_once()
    assert primary_processor.process.await_args.args[0] is s3_client
    assert primary_processor.process.await_args.args[2] == PrimaryFireBehaviourInputs(
        fuel_key="/vsis3/some bucket/fuel.tif",
        percent_conifer_key="/vsis3/some bucket/sfms/static/m12_2025.tif",
        # FBP reads the archived grass curing raster, the exact bytes that were hashed
        grass_curing_key=f"/vsis3/some bucket/{GRASS_CURING_KEY}",
        # FFMC, BUI, wind and FMC are the raster keys it was handed
        ffmc_key="/vsis3/some bucket/sfms_ng/actual/2025/07/04/ffmc_20250704.tif",
        bui_key="/vsis3/some bucket/sfms_ng/actual/2025/07/04/bui_20250704.tif",
        wind_speed_key="/vsis3/some bucket/sfms_ng/actual/2025/07/04/wind_speed_20250704.tif",
        wind_direction_key="/vsis3/some bucket/sfms_ng/actual/2025/07/04/wind_direction_20250704.tif",
        fmc_key="/vsis3/some bucket/sfms_ng/static/fmc/2025/07/04/fmc_20250704.tif",
        slope_key="/vsis3/some bucket/sfms_ng/static/bc_slope.tif",
        aspect_key="/vsis3/some bucket/sfms_ng/static/bc_aspect.tif",
        output_keys=FBP_KEYS,
        run_type=RunType.ACTUAL,
    )
    assert tracked_jobs == [SFMSRunLogJobName.PRIMARY_FBP_CALCULATION]

    # the manifest records the percent-conifer, terrain and grass curing rasters FBP read
    assert run.manifest.input.fuel_raster.percent_conifer == "sfms/static/m12_2025.tif"
    assert run.manifest.input.static_rasters == {
        "slope": "sfms_ng/static/bc_slope.tif",
        "aspect": "sfms_ng/static/bc_aspect.tif",
        "grass_curing": GRASS_CURING_KEY,
    }
    assert output_keys == FBP_KEYS
    assert run.manifest.output.fbp == {parameter.value: key for parameter, key in FBP_KEYS.items()}


@pytest.mark.anyio
async def test_primary_fbp_records_its_inputs_but_no_outputs_when_it_fails(
    mocker: MockerFixture, tracked_jobs
):
    addresser = an_fbp_addresser()
    mocker.patch(
        "wps_sfms.steps.fbp._resolve_percent_conifer_path",
        new=AsyncMock(return_value="/vsis3/some bucket/sfms/static/m12_2025.tif"),
    )
    mocker.patch(
        "wps_sfms.steps.fbp.archive_grass_curing_raster",
        new=AsyncMock(return_value=GRASS_CURING_KEY),
    )
    processor = mocker.patch("wps_sfms.steps.fbp.PrimaryFireBehaviourProcessor").return_value
    processor.process = AsyncMock(side_effect=RuntimeError("fbp failed"))
    run = a_run(addresser=addresser)

    with pytest.raises(RuntimeError, match="fbp failed"):
        await calculate(run)

    assert run.manifest.failed_step == SFMSRunLogJobName.PRIMARY_FBP_CALCULATION.value
    assert run.manifest.input.static_rasters == {
        "slope": "sfms_ng/static/bc_slope.tif",
        "aspect": "sfms_ng/static/bc_aspect.tif",
        "grass_curing": GRASS_CURING_KEY,
    }
    assert run.manifest.input.fuel_raster.percent_conifer == "sfms/static/m12_2025.tif"
    assert run.manifest.output.fbp == {}
