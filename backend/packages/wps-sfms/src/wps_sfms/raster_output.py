"""Shared construction and publication of final masked SFMS calculation rasters."""

import logging
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Generator

import numpy as np
from wps_shared.geospatial.wps_dataset import WPSDataset
from wps_shared.sfms.raster_addresser import S3Key
from wps_shared.utils.s3_client import S3Client

from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.publish import publish_dataset
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RasterOutput:
    """A calculated array to publish, with its key and optional band metadata."""

    values: np.ndarray
    output_key: S3Key
    label: str
    """Names the raster in the log line, e.g. ``SFC actual``."""
    description: str | None = None
    unit: str | None = None


@contextmanager
def open_bc_mask_dataset() -> Generator[WPSDataset, None, None]:
    """Open the configured BC mask used to constrain calculated SFMS outputs."""
    mask_path = SFMSNGRasterAddresser().get_mask_key()
    with WPSDataset(mask_path) as mask:
        yield mask


@contextmanager
def create_masked_output_dataset(
    values: np.ndarray,
    reference: WPSDataset,
    mask: WPSDataset,
    nodata_value: float,
) -> Generator[WPSDataset, None, None]:
    """Create an output dataset with the BC mask enforced as the final value boundary."""
    valid_mask = reference.apply_mask(mask)
    if values.shape != valid_mask.shape:
        raise ValueError(
            "Output array shape does not match reference grid: "
            f"{values.shape} vs {valid_mask.shape}"
        )

    # cast before masking so GDAL does not convert Float64 nodata to Float32 inconsistently
    masked_values = values.astype(np.float32, copy=True)
    masked_values[~valid_mask] = nodata_value

    with WPSDataset.from_array(
        masked_values,
        reference,
        nodata_value,
    ) as output_ds:
        yield output_ds


async def publish_masked_rasters(
    s3_client: S3Client,
    reference: WPSDataset,
    outputs: Iterable[RasterOutput],
    nodata_value: float = SFMS_NO_DATA,
) -> None:
    """
    Mask each output to BC on the reference grid, set its band metadata, and publish its GeoTIFF
    and web COG.

    :param s3_client: Client the rasters are published with
    :param reference: Grid every output is on, normally the run's fuel grid
    :param outputs: The arrays to publish
    :param nodata_value: Value written outside BC and wherever an output has no value
    """
    with open_bc_mask_dataset() as mask:
        for output in outputs:
            with create_masked_output_dataset(
                output.values, reference, mask, nodata_value
            ) as output_ds:
                band = output_ds.as_gdal_ds().GetRasterBand(1)
                if output.description is not None:
                    band.SetDescription(output.description)
                if output.unit is not None:
                    band.SetUnitType(output.unit)
                published = await publish_dataset(
                    s3_client=s3_client, dataset=output_ds, output_key=output.output_key
                )
            logger.info(
                "Stored %s: %s (COG: %s)", output.label, published.output_key, published.cog_key
            )
