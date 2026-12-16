"""Tests for the foliar moisture content node."""

from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName

from wps_sfms.processors.foliar_moisture_content import FoliarMoistureContentKeys
from wps_sfms.raster_graph.node import Produced
from wps_sfms.raster_graph.nodes.fmc import calculate_fmc
from wps_sfms.rasters import DerivedRaster
from wps_sfms.tests.run_test_utils import (
    a_run,
)

FMC_KEY = "sfms_ng/fmc/fmc_20250704.tif"

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")


@pytest.mark.anyio
async def test_calculating_fmc_records_its_failure(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch(
        "wps_sfms.raster_graph.nodes.fmc.FoliarMoistureContentProcessor"
    ).return_value
    processor.process = AsyncMock(side_effect=RuntimeError("fmc failed"))
    addresser = MagicMock()
    addresser.get_fmc_inputs.return_value = MagicMock(
        elevation_key="sfms_ng/static/bc_elevation.tif",
        latitude_key="sfms_ng/static/latitude.tif",
        longitude_key="sfms_ng/static/longitude.tif",
    )
    run = a_run(addresser=addresser)

    with pytest.raises(RuntimeError, match="fmc failed"):
        await calculate_fmc(run)

    assert run.manifest.failed_step == SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT.value
    # nothing is recorded until it's known whether it calculated or reused FMC
    assert run.manifest.input.static_rasters == {}
    assert run.manifest.input.fmc_raster is None
    assert run.manifest.output.fmc_raster is None
    assert run.manifest.reused.fmc_raster is None


def fmc_addresser() -> MagicMock:
    """An addresser giving FMC's static inputs."""
    addresser = MagicMock()
    addresser.get_fmc_inputs.return_value = MagicMock(
        elevation_key="sfms_ng/static/bc_elevation.tif",
        latitude_key="sfms_ng/static/latitude.tif",
        longitude_key="sfms_ng/static/longitude.tif",
    )
    return addresser


@pytest.mark.anyio
async def test_fmc_is_calculated_from_its_static_inputs(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch(
        "wps_sfms.raster_graph.nodes.fmc.FoliarMoistureContentProcessor"
    ).return_value
    processor.process = AsyncMock(
        return_value=FoliarMoistureContentKeys(
            processed_keys={date(2025, 7, 4): FMC_KEY}, reused_keys={}
        )
    )
    run = a_run(addresser=fmc_addresser())

    fmc = await calculate_fmc(run)

    assert fmc == Produced(written={DerivedRaster.FMC: FMC_KEY})
    run.raster_addresser.get_fmc_inputs.assert_called_once_with(
        [date(2025, 7, 4)], run.base_fuel_raster_path
    )
    # the calculation read the static inputs, and the raster graph traces the raster itself
    assert run.manifest.input.static_rasters == {
        "elevation": "sfms_ng/static/bc_elevation.tif",
        "latitude": "sfms_ng/static/latitude.tif",
        "longitude": "sfms_ng/static/longitude.tif",
    }


@pytest.mark.anyio
async def test_fmc_reuses_an_existing_raster(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch(
        "wps_sfms.raster_graph.nodes.fmc.FoliarMoistureContentProcessor"
    ).return_value
    # the raster already existed, so nothing was calculated
    processor.process = AsyncMock(
        return_value=FoliarMoistureContentKeys(
            processed_keys={}, reused_keys={date(2025, 7, 4): FMC_KEY}
        )
    )
    run = a_run(addresser=fmc_addresser())

    fmc = await calculate_fmc(run)

    assert fmc == Produced(reused={DerivedRaster.FMC: FMC_KEY})
    # a reused raster's static inputs weren't read by this run
    assert run.manifest.input.static_rasters == {}
