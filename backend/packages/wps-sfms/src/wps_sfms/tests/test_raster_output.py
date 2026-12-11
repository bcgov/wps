from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
import pytest
from pytest_mock import MockerFixture
from wps_shared.geospatial.wps_dataset import WPSDataset
from wps_shared.tests.geospatial.dataset_common import create_test_dataset

from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.raster_output import (
    RasterOutput,
    create_masked_output_dataset,
    publish_masked_rasters,
)

EXTENT = (-121.0, -119.0, 48.0, 50.0)


def make_dataset(values: np.ndarray, nodata_value: float = SFMS_NO_DATA) -> WPSDataset:
    rows, columns = values.shape
    dataset = create_test_dataset(
        "test.tif",
        columns,
        rows,
        EXTENT,
        4326,
        no_data_value=nodata_value,
    )
    dataset.GetRasterBand(1).WriteArray(values)
    return WPSDataset(ds_path=None, ds=dataset)


def test_applies_zero_and_nodata_mask_pixels_without_mutating_values():
    values = np.array([[7, 0], [3, 5]], dtype=np.float32)
    original_values = values.copy()
    reference = make_dataset(np.ones((2, 2), dtype=np.float32))
    mask = make_dataset(np.array([[1, 0], [SFMS_NO_DATA, 1]], dtype=np.float32))
    with create_masked_output_dataset(
        values,
        reference,
        mask,
        SFMS_NO_DATA,
    ) as output:
        output_values = output.as_gdal_ds().GetRasterBand(1).ReadAsArray()

    np.testing.assert_array_equal(
        output_values,
        np.array([[7, SFMS_NO_DATA], [SFMS_NO_DATA, 5]], dtype=np.float32),
    )
    np.testing.assert_array_equal(values, original_values)


def test_rejects_output_array_shape_that_does_not_match_reference():
    reference = make_dataset(np.ones((2, 2), dtype=np.float32))
    mask = make_dataset(np.ones((2, 2), dtype=np.float32))
    values = np.ones((1, 1), dtype=np.float32)
    with pytest.raises(ValueError, match="Output array shape does not match reference grid"):
        with create_masked_output_dataset(
            values,
            reference,
            mask,
            SFMS_NO_DATA,
        ):
            pass


def test_rejects_mask_grid_that_does_not_match_reference():
    reference = make_dataset(np.ones((2, 2), dtype=np.float32))
    mask = make_dataset(np.ones((1, 1), dtype=np.float32))
    values = np.ones((2, 2), dtype=np.float32)
    with pytest.raises(ValueError, match="Mask grid does not match reference grid"):
        with create_masked_output_dataset(
            values,
            reference,
            mask,
            SFMS_NO_DATA,
        ):
            pass


@pytest.mark.anyio
async def test_publish_masked_rasters_masks_each_output_and_sets_only_given_metadata(
    mocker: MockerFixture,
):
    reference = make_dataset(np.ones((1, 2), dtype=np.float32))
    mask = make_dataset(np.array([[1, 0]], dtype=np.float32))

    @contextmanager
    def mask_context():
        yield mask

    captured = []

    async def capture_publish(*, dataset, output_key, **_kwargs):
        band = dataset.as_gdal_ds().GetRasterBand(1)
        captured.append(
            (output_key, band.GetDescription(), band.GetUnitType(), band.ReadAsArray().tolist())
        )
        return SimpleNamespace(output_key=output_key, cog_key=f"{output_key}.cog")

    mocker.patch("wps_sfms.raster_output.open_bc_mask_dataset", side_effect=mask_context)
    mocker.patch("wps_sfms.raster_output.publish_dataset", side_effect=capture_publish)

    await publish_masked_rasters(
        SimpleNamespace(),
        reference,
        [
            RasterOutput(
                values=np.array([[1, 2]], dtype=np.float32),
                output_key="a.tif",
                label="A",
                description="a_description",
                unit="%",
            ),
            # without metadata, as FWI publishes
            RasterOutput(
                values=np.array([[3, 4]], dtype=np.float32), output_key="b.tif", label="B"
            ),
        ],
    )

    # the output band is float32, so nodata reads back at float32 precision
    nodata = float(np.float32(SFMS_NO_DATA))
    assert captured == [
        ("a.tif", "a_description", "%", [[1, nodata]]),
        ("b.tif", "", "", [[3, nodata]]),
    ]
