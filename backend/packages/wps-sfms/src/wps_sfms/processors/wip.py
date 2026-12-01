"""BC Wildfire Ignition Probability (WIP) from daily FWI indices and temporal fuel."""

import logging
from collections.abc import Mapping

import numpy as np
from wps_shared.geospatial.wps_dataset import WPSDataset
from wps_shared.sfms.raster_addresser import FWIParameter, GDALPath, S3Key
from wps_shared.utils.s3 import gdal_s3_context
from wps_shared.utils.s3_client import S3Client

from wps_sfms.fbp_fuel_types import NATIONAL_FUEL_TYPES
from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.publish import publish_dataset
from wps_sfms.raster_dependencies import GriddedRasterDependencies, MultiDatasetContext
from wps_sfms.raster_output import create_masked_output_dataset, open_bc_mask_dataset

logger = logging.getLogger(__name__)


def calculate_wip(fuel: np.ndarray, indices: Mapping[FWIParameter, np.ndarray]) -> np.ndarray:
    """Calculate BC WIP equations as percentages on the national temporal fuel grid."""
    NATIONAL_FUEL_TYPES.cffdrs_codes(fuel)
    ffmc = indices[FWIParameter.FFMC]
    dmc = indices[FWIParameter.DMC]
    dc = indices[FWIParameter.DC]
    isi = indices[FWIParameter.ISI]
    bui = indices[FWIParameter.BUI]
    output = np.full(fuel.shape, SFMS_NO_DATA, dtype=np.float32)
    covered = NATIONAL_FUEL_TYPES.non_combustible_mask(fuel)
    output[covered] = 0

    def apply(fuel_types: tuple[str, ...], expression: np.ndarray) -> None:
        nonlocal covered
        mask = np.isin(fuel, NATIONAL_FUEL_TYPES.grid_values(*fuel_types))
        covered |= mask
        valid = mask & np.isfinite(expression)
        output[valid] = 100 * np.exp(-np.logaddexp(0, expression[valid]))

    apply(("C1",), 1.965 - 0.704 * isi)
    apply(("C2", "C5", "M2", "M3", "M4"), 2.766 - 0.005 * dc - 0.396 * isi)
    apply(("C3", "C4", "C6"), 2.107 - 0.727 * isi)
    apply(("C7",), 1.563 - 0.005 * bui - 0.478 * isi)
    apply(("D1",), 3.503 - 0.044 * dmc - 0.407 * isi)
    apply(("D2",), 14.0 - 0.121 * ffmc - 0.010 * dmc)
    apply(("M1",), 25.540 - 0.264 * ffmc - 0.036 * dmc)
    apply(("S1", "S2", "S3"), 7.219 - 0.107 * ffmc)
    apply(("O1A", "O1B"), 0.161 - 0.016 * dmc - 0.240 * isi)

    unsupported = np.isfinite(fuel) & ~covered
    if np.any(unsupported):
        raise ValueError(
            f"WIP has no BC equation for fuel classifications: {np.unique(fuel[unsupported])}"
        )
    return output


async def publish_wip(
    s3_client: S3Client,
    input_dataset_context: MultiDatasetContext,
    fuel_key: GDALPath,
    index_keys: Mapping[FWIParameter, GDALPath],
    output_key: S3Key,
) -> None:
    """Validate, calculate, mask and publish the WIP raster and its web COG."""
    dependencies = GriddedRasterDependencies()
    with gdal_s3_context():
        await dependencies.assert_keys_exist(s3_client, (fuel_key, *index_keys.values()))
        with dependencies.open_by_key(
            input_dataset_context, (fuel_key, *index_keys.values())
        ) as datasets:
            fuel_dataset = datasets[fuel_key]
            index_datasets: dict[FWIParameter, WPSDataset] = {
                parameter: datasets[key] for parameter, key in index_keys.items()
            }
            dependencies.validate_grids(
                fuel_dataset,
                {parameter.value: dataset for parameter, dataset in index_datasets.items()},
            )
            fuel, _ = fuel_dataset.replace_nodata_with(np.nan)
            indices = {
                parameter: dataset.replace_nodata_with(np.nan)[0]
                for parameter, dataset in index_datasets.items()
            }
            values = calculate_wip(fuel, indices)
            with open_bc_mask_dataset() as mask:
                with create_masked_output_dataset(
                    values, fuel_dataset, mask, SFMS_NO_DATA
                ) as output:
                    band = output.as_gdal_ds().GetRasterBand(1)
                    band.SetDescription("wildfire_ignition_probability")
                    band.SetUnitType("%")
                    published = await publish_dataset(s3_client, output, output_key)
            logger.info("Stored WIP: %s (COG: %s)", published.output_key, published.cog_key)
