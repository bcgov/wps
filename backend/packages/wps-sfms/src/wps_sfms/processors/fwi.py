"""
FWI processor: calculates one FWI index raster from the rasters its calculator reads.

The calculators, in fwi_calculators, declare which rasters each index reads and apply its formula.
The processor does the rest: it checks those rasters exist and share a grid, runs the calculator,
masks the result to BC and publishes it.
"""

import logging
from datetime import datetime

from wps_shared.sfms.raster_addresser import GDALPath
from wps_shared.utils.s3 import gdal_s3_context
from wps_shared.utils.s3_client import S3Client

from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.processors.fwi_calculators import FWICalculator, FWIInput
from wps_sfms.publish import publish_dataset
from wps_sfms.raster_dependencies import GriddedRasterDependencies, MultiDatasetContext
from wps_sfms.raster_inputs import FWIInputs
from wps_sfms.raster_output import create_masked_output_dataset, open_bc_mask_dataset

logger = logging.getLogger(__name__)


class FWIProcessor:
    """Calculates one FWI index raster and publishes it."""

    def __init__(self, datetime_to_process: datetime):
        self.datetime_to_process = datetime_to_process
        self._dependencies = GriddedRasterDependencies()

    async def calculate_index(
        self,
        s3_client: S3Client,
        input_dataset_context: MultiDatasetContext,
        calculator: FWICalculator,
        fwi_inputs: FWIInputs,
    ) -> None:
        """
        Calculate a calculator's index and publish it to the inputs' output key.

        :param s3_client: Client the inputs are checked and the output written with
        :param input_dataset_context: Opens the input rasters
        :param calculator: The index to calculate
        :param fwi_inputs: Where the calculator's input rasters are, and where to write its output
        """
        paths = _input_paths(calculator, fwi_inputs)
        await self._dependencies.assert_keys_exist(s3_client, paths.values())
        logger.info(
            "Calculating %s %s for %s",
            calculator.fwi_param.value,
            fwi_inputs.run_type.value,
            self.datetime_to_process,
        )

        with (
            gdal_s3_context(),
            self._dependencies.open_by_key(input_dataset_context, paths.values()) as by_path,
        ):
            datasets = {param: by_path[path] for param, path in paths.items()}

            # the output is written on the first input's grid, so every other input must match it
            reference_param = calculator.all_inputs[0]
            reference = datasets[reference_param]
            self._dependencies.validate_grids(
                reference,
                {
                    param.value: dataset
                    for param, dataset in datasets.items()
                    if param != reference_param
                },
            )

            values = calculator.calculate(datasets, self.datetime_to_process)

            with (
                open_bc_mask_dataset() as mask,
                create_masked_output_dataset(values, reference, mask, SFMS_NO_DATA) as output,
            ):
                published = await publish_dataset(
                    s3_client=s3_client, dataset=output, output_key=fwi_inputs.output_key
                )

        logger.info(
            "Stored %s %s: %s (COG: %s)",
            calculator.fwi_param.value,
            fwi_inputs.run_type.value,
            published.output_key,
            published.cog_key,
        )


def _input_paths(calculator: FWICalculator, fwi_inputs: FWIInputs) -> dict[FWIInput, GDALPath]:
    """The path of each raster the calculator reads, failing if the inputs don't provide one."""
    available: dict[FWIInput, GDALPath] = {**fwi_inputs.weather_keys, **fwi_inputs.index_keys}
    missing = [param.value for param in calculator.all_inputs if param not in available]
    if missing:
        raise ValueError(
            f"No input raster given for {calculator.fwi_param.value}: {', '.join(missing)}"
        )
    return {param: available[param] for param in calculator.all_inputs}
