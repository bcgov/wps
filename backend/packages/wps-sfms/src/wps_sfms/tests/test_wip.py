"""Tests for BC Wildfire Ignition Probability (WIP) equations and raster publication."""

import math
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.processors.wip import calculate_wip, publish_wip
from wps_sfms.tests.raster_test_utils import create_test_wps_dataset


@pytest.mark.parametrize(
    "fuel_values,expression",
    [
        ([1], 1.965 - 0.704 * 5.5),
        ([2, 5, 50, 70, 80], 2.766 - 0.005 * 300.5 - 0.396 * 5.5),
        ([3, 4, 6], 2.107 - 0.727 * 5.5),
        ([7], 1.563 - 0.005 * 60.5 - 0.478 * 5.5),
        ([11], 3.503 - 0.044 * 42.5 - 0.407 * 5.5),
        ([12], 14.0 - 0.121 * 92.5 - 0.010 * 42.5),
        ([40], 25.540 - 0.264 * 92.5 - 0.036 * 42.5),
        ([21, 22, 23], 7.219 - 0.107 * 92.5),
        ([31, 32], 0.161 - 0.016 * 42.5 - 0.240 * 5.5),
    ],
)
def test_bc_equations_for_every_temporal_fuel(fuel_values, expression):
    fuel = np.array([fuel_values], dtype=np.float32)
    indices = {
        parameter: np.full(fuel.shape, value, dtype=np.float32)
        for parameter, value in (
            (FWIParameter.FFMC, 92.5),
            (FWIParameter.DMC, 42.5),
            (FWIParameter.DC, 300.5),
            (FWIParameter.ISI, 5.5),
            (FWIParameter.BUI, 60.5),
        )
    }
    np.testing.assert_allclose(
        calculate_wip(fuel, indices), 100 / (1 + math.exp(expression)), rtol=1e-6
    )


def test_nodata_only_affects_equations_that_need_the_missing_index():
    fuel = np.array([[1, 2, 12, 21, 101, 102, np.nan]])
    indices = {parameter: np.full(fuel.shape, 5.5) for parameter in FWIParameter}
    indices[FWIParameter.DC][:] = np.nan
    indices[FWIParameter.FFMC][:] = np.nan

    result = calculate_wip(fuel, indices)

    assert result[0, 0] == pytest.approx(100 / (1 + math.exp(1.965 - 0.704 * 5.5)))
    np.testing.assert_array_equal(result[0, 1:4], SFMS_NO_DATA)
    np.testing.assert_array_equal(result[0, 4:6], 0)
    assert result[0, 6] == SFMS_NO_DATA


def test_unknown_fuel_is_rejected():
    fuel = np.array([[999]])
    indices = {parameter: np.ones(fuel.shape) for parameter in FWIParameter}
    with pytest.raises(ValueError, match="unsupported classifications"):
        calculate_wip(fuel, indices)


@pytest.mark.anyio
async def test_publishes_masked_probability_and_metadata(mocker, output_mask):
    fuel_key = "/vsis3/test/fuel.tif"
    index_keys = {
        parameter: f"/vsis3/test/{parameter.value}.tif"
        for parameter in FWIParameter
        if parameter != FWIParameter.FWI
    }
    values = {fuel_key: np.array([[2]], dtype=np.float32)}
    values.update({key: np.array([[5.5]], dtype=np.float32) for key in index_keys.values()})
    output_mask.as_gdal_ds().GetRasterBand(1).WriteArray(np.array([[1]], dtype=np.float32))

    @contextmanager
    def dataset_context(keys):
        yield [create_test_wps_dataset(key, values[key]) for key in reversed(keys)]

    async def capture_publish(_client, dataset, output_key):
        band = dataset.as_gdal_ds().GetRasterBand(1)
        assert band.GetDescription() == "wildfire_ignition_probability"
        assert band.GetUnitType() == "%"
        assert band.ReadAsArray()[0, 0] == pytest.approx(
            100 / (1 + math.exp(2.766 - 0.005 * 5.5 - 0.396 * 5.5))
        )
        return SimpleNamespace(output_key=output_key, cog_key="wip_cog.tif")

    mocker.patch("wps_shared.utils.s3.gdal.VSICurlClearCache")
    publish = mocker.patch("wps_sfms.processors.wip.publish_dataset", side_effect=capture_publish)
    client = SimpleNamespace(all_objects_exist=AsyncMock(return_value=True))

    await publish_wip(client, dataset_context, fuel_key, index_keys, "wip.tif")

    publish.assert_awaited_once()
