"""Tests for the SFMS primary fire behaviour prediction step."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import (
    FBPParameter,
    FWIParameter,
)

from wps_sfms.fbp_step import (
    _resolve_percent_conifer_path,
    calculate_primary_fbp,
)
from wps_sfms.tests.run_test_utils import (
    FMC_KEY,
    FWI_KEYS,
    WEATHER_KEYS,
    a_run,
)

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")

GRASS_CURING_KEY = "sfms_ng/static/archive/percent_grass_curing/abc123.tif"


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
async def test_primary_fbp_step_runs_one_tracked_primary_calculation(
    mocker: MockerFixture,
    tracked_jobs,
):
    datetime_to_process = datetime(2025, 7, 4, 20, tzinfo=timezone.utc)
    addresser = MagicMock()
    addresser.get_slope_key.side_effect = lambda: "sfms_ng/static/bc_slope.tif"
    addresser.get_aspect_key.side_effect = lambda: "sfms_ng/static/bc_aspect.tif"
    addresser.gdal_path.side_effect = lambda key: f"/vsis3/some bucket/{key}"
    addresser.get_fbp_key.return_value = (
        "sfms_ng/actual/2025/07/04/ignition_probability_20250704.tif"
    )
    s3_client = MagicMock()
    fbp_output_keys = {
        parameter: f"sfms_ng/actual/2025/07/04/{parameter.value}_20250704.tif"
        for parameter in FBPParameter
        # ignition probability is published by publish_ignition_probability, not the primary FBP
        # processor
        if parameter != FBPParameter.IGNITION_PROBABILITY
    }
    primary_inputs = MagicMock()
    primary_inputs.output_keys = fbp_output_keys
    addresser.get_primary_fire_behaviour_inputs.return_value = primary_inputs
    resolve_percent_conifer = mocker.patch(
        "wps_sfms.fbp_step._resolve_percent_conifer_path",
        new=AsyncMock(return_value="/vsis3/some bucket/sfms/static/m12_2025.tif"),
    )
    archive_grass_curing = mocker.patch(
        "wps_sfms.fbp_step.archive_grass_curing_raster",
        new=AsyncMock(return_value=GRASS_CURING_KEY),
    )
    primary_processor = MagicMock()
    primary_processor.process = AsyncMock()
    primary_processor_class = mocker.patch(
        "wps_sfms.fbp_step.PrimaryFireBehaviourProcessor", return_value=primary_processor
    )
    ignition_probability = mocker.patch(
        "wps_sfms.fbp_step.publish_ignition_probability", new=AsyncMock()
    )
    run = a_run(addresser=addresser, s3_client=s3_client)

    await calculate_primary_fbp(run, "/vsis3/some bucket/fuel.tif", FMC_KEY, WEATHER_KEYS, FWI_KEYS)

    resolve_percent_conifer.assert_awaited_once_with(2025, addresser, s3_client)
    archive_grass_curing.assert_awaited_once_with(s3_client, addresser)
    addresser.get_primary_fire_behaviour_inputs.assert_called_once_with(
        datetime_to_process,
        RunType.ACTUAL,
        fuel_key="/vsis3/some bucket/fuel.tif",
        percent_conifer_key="/vsis3/some bucket/sfms/static/m12_2025.tif",
        # FBP reads the archived grass curing raster, the exact bytes that were hashed
        grass_curing_key=f"/vsis3/some bucket/{GRASS_CURING_KEY}",
        # FFMC, BUI, wind and FMC are the raster keys the step was handed
        ffmc_key="/vsis3/some bucket/sfms_ng/actual/2025/07/04/ffmc_20250704.tif",
        bui_key="/vsis3/some bucket/sfms_ng/actual/2025/07/04/bui_20250704.tif",
        wind_speed_key="/vsis3/some bucket/sfms_ng/actual/2025/07/04/wind_speed_20250704.tif",
        wind_direction_key="/vsis3/some bucket/sfms_ng/actual/2025/07/04/wind_direction_20250704.tif",
        fmc_key="/vsis3/some bucket/sfms_ng/static/fmc/2025/07/04/fmc_20250704.tif",
        slope_key="/vsis3/some bucket/sfms_ng/static/bc_slope.tif",
        aspect_key="/vsis3/some bucket/sfms_ng/static/bc_aspect.tif",
    )
    primary_processor_class.assert_called_once_with(datetime_to_process)
    primary_processor.process.assert_awaited_once()
    assert primary_processor.process.await_args.args[0] is s3_client
    assert primary_processor.process.await_args.args[2] is primary_inputs
    ignition_probability.assert_awaited_once()
    assert ignition_probability.await_args.args[2] == "/vsis3/some bucket/fuel.tif"
    # Ignition probability reads every index raster the step was handed but FWI
    assert ignition_probability.await_args.args[3] == {
        parameter: f"/vsis3/some bucket/{FWI_KEYS[parameter]}"
        for parameter in (
            FWIParameter.FFMC,
            FWIParameter.DMC,
            FWIParameter.DC,
            FWIParameter.ISI,
            FWIParameter.BUI,
        )
    }
    assert (
        ignition_probability.await_args.args[4]
        == "sfms_ng/actual/2025/07/04/ignition_probability_20250704.tif"
    )
    assert tracked_jobs == [
        SFMSRunLogJobName.PRIMARY_FBP_CALCULATION,
        SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION,
    ]

    # the manifest records the percent-conifer, terrain and grass curing rasters FBP read, and
    # its outputs
    assert run.manifest.input.fuel_raster.percent_conifer == "sfms/static/m12_2025.tif"
    assert run.manifest.input.static_rasters == {
        "slope": "sfms_ng/static/bc_slope.tif",
        "aspect": "sfms_ng/static/bc_aspect.tif",
        "grass_curing": GRASS_CURING_KEY,
    }
    assert run.manifest.output.fbp == {
        **{parameter.value: key for parameter, key in fbp_output_keys.items()},
        "ignition_probability": "sfms_ng/actual/2025/07/04/ignition_probability_20250704.tif",
    }


@pytest.mark.anyio
async def test_primary_fbp_step_records_its_inputs_but_no_outputs_when_it_fails(
    mocker: MockerFixture, tracked_jobs
):
    addresser = MagicMock()
    addresser.get_slope_key.side_effect = lambda: "sfms_ng/static/bc_slope.tif"
    addresser.get_aspect_key.side_effect = lambda: "sfms_ng/static/bc_aspect.tif"
    addresser.gdal_path.side_effect = lambda key: f"/vsis3/some bucket/{key}"
    mocker.patch(
        "wps_sfms.fbp_step._resolve_percent_conifer_path",
        new=AsyncMock(return_value="/vsis3/some bucket/sfms/static/m12_2025.tif"),
    )
    mocker.patch(
        "wps_sfms.fbp_step.archive_grass_curing_raster",
        new=AsyncMock(return_value=GRASS_CURING_KEY),
    )
    processor = mocker.patch("wps_sfms.fbp_step.PrimaryFireBehaviourProcessor").return_value
    processor.process = AsyncMock(side_effect=RuntimeError("fbp failed"))
    run = a_run(addresser=addresser)

    with pytest.raises(RuntimeError, match="fbp failed"):
        await calculate_primary_fbp(
            run, "/vsis3/some bucket/fuel.tif", FMC_KEY, WEATHER_KEYS, FWI_KEYS
        )

    assert run.manifest.failed_step == SFMSRunLogJobName.PRIMARY_FBP_CALCULATION.value
    assert run.manifest.input.static_rasters == {
        "slope": "sfms_ng/static/bc_slope.tif",
        "aspect": "sfms_ng/static/bc_aspect.tif",
        "grass_curing": GRASS_CURING_KEY,
    }
    assert run.manifest.input.fuel_raster.percent_conifer == "sfms/static/m12_2025.tif"
    assert run.manifest.output.fbp == {}


@pytest.mark.anyio
async def test_ignition_probability_failure_keeps_primary_outputs_and_the_run_successful(
    mocker: MockerFixture, tracked_jobs
):
    addresser = MagicMock()
    addresser.get_slope_key.side_effect = lambda: "sfms_ng/static/bc_slope.tif"
    addresser.get_aspect_key.side_effect = lambda: "sfms_ng/static/bc_aspect.tif"
    addresser.gdal_path.side_effect = lambda key: f"/vsis3/some bucket/{key}"
    addresser.get_fbp_key.return_value = (
        "sfms_ng/actual/2025/07/04/ignition_probability_20250704.tif"
    )
    primary_output_keys = {
        parameter: f"sfms_ng/actual/2025/07/04/{parameter.value}_20250704.tif"
        for parameter in FBPParameter
        if parameter != FBPParameter.IGNITION_PROBABILITY
    }
    addresser.get_primary_fire_behaviour_inputs.return_value = MagicMock(
        output_keys=primary_output_keys
    )
    mocker.patch(
        "wps_sfms.fbp_step._resolve_percent_conifer_path",
        new=AsyncMock(return_value="/vsis3/some bucket/sfms/static/m12_2025.tif"),
    )
    mocker.patch(
        "wps_sfms.fbp_step.archive_grass_curing_raster",
        new=AsyncMock(return_value=GRASS_CURING_KEY),
    )
    primary_processor = mocker.patch("wps_sfms.fbp_step.PrimaryFireBehaviourProcessor").return_value
    primary_processor.process = AsyncMock()
    mocker.patch(
        "wps_sfms.fbp_step.publish_ignition_probability",
        new=AsyncMock(side_effect=RuntimeError("ignition_probability")),
    )
    chatops = mocker.patch("wps_sfms.fbp_step.send_chatops_notification")
    run = a_run(addresser=addresser)

    await calculate_primary_fbp(run, "/vsis3/some bucket/fuel.tif", FMC_KEY, WEATHER_KEYS, FWI_KEYS)

    assert tracked_jobs == [
        SFMSRunLogJobName.PRIMARY_FBP_CALCULATION,
        SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION,
    ]
    assert run.manifest.failed_step is None
    assert run.manifest.output.fbp == {
        parameter.value: key for parameter, key in primary_output_keys.items()
    }
    chatops.assert_called_once()
