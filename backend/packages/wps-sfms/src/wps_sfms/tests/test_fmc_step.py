"""Tests for the foliar moisture content step."""

from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName

from wps_sfms.processors.foliar_moisture_content import FoliarMoistureContentKeys
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.steps.fmc import calculate_fmc
from wps_sfms.tests.run_test_utils import a_run

FMC_KEY = "sfms_ng/static/fmc/2025/07/04/fmc_20250704.tif"


def a_fmc_run() -> SFMSRunContext:
    return a_run(addresser=MagicMock(wraps=SFMSNGRasterAddresser()))


# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")


@pytest.mark.anyio
async def test_calculating_fmc_records_its_failure(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch("wps_sfms.steps.fmc.FoliarMoistureContentProcessor").return_value
    processor.process = AsyncMock(side_effect=RuntimeError("fmc failed"))
    run = a_fmc_run()

    with pytest.raises(RuntimeError, match="fmc failed"):
        await calculate_fmc(run)

    assert run.manifest.failed_step == SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT.value
    # nothing is recorded until it's known whether it calculated or reused FMC
    assert run.manifest.input.fmc_raster is None
    assert run.manifest.output.fmc_raster is None
    assert run.manifest.reused.fmc_raster is None


@pytest.mark.anyio
async def test_fmc_is_calculated_from_its_static_inputs(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch("wps_sfms.steps.fmc.FoliarMoistureContentProcessor").return_value
    processor.process = AsyncMock(
        return_value=FoliarMoistureContentKeys(
            processed_keys={date(2025, 7, 4): FMC_KEY}, reused_keys={}
        )
    )
    run = a_fmc_run()

    fmc = await calculate_fmc(run)

    assert fmc == FMC_KEY
    assert run.manifest.output.fmc_raster == FMC_KEY
    fmc_inputs = processor.process.await_args.args[2]
    assert fmc_inputs.fuel_key == run.base_fuel_raster_path
    assert fmc_inputs.output_keys == {date(2025, 7, 4): FMC_KEY}
    assert run.manifest.input.static_rasters == {
        "elevation": "sfms_ng/static/bc_elevation.tif",
        "latitude": "sfms_ng/static/latitude.tif",
        "longitude": "sfms_ng/static/longitude.tif",
    }


@pytest.mark.anyio
async def test_fmc_reuses_an_existing_raster(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch("wps_sfms.steps.fmc.FoliarMoistureContentProcessor").return_value
    # the raster already existed, so nothing was calculated
    processor.process = AsyncMock(
        return_value=FoliarMoistureContentKeys(
            processed_keys={}, reused_keys={date(2025, 7, 4): FMC_KEY}
        )
    )
    run = a_fmc_run()

    fmc = await calculate_fmc(run)

    assert fmc == FMC_KEY
    assert run.manifest.reused.fmc_raster == FMC_KEY
    assert run.manifest.output.fmc_raster is None
    # only a run that calculates FMC reads its static inputs
    assert run.manifest.input.static_rasters == {}
