"""Calculate and publish the daily BC Wildfire Ignition Probability raster.

Ignition probability is a fixed-coefficient logistic model taken from the legacy SFMS ignition
probability calculator. Each fuel type has one equation, which gives an expression (E) from the
pixel's same-day FWI indices:

      E = intercept + sum(coefficient * index)
      P = 100 / (1 + exp(E))

Every coefficient is negative, so the probability, P, rises as the indices rise.

The indices are the daily FWI rasters, so ISI is not the slope-adjusted ISI primary FBP derives
for itself. The legacy raster wrapper was found to calculate with an FFMC of zero, truncate the
other indices to whole numbers and not check them for nodata. None of that is reproduced: index
values are used as stored, and a pixel missing an index its equation reads is nodata.
"""

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from wps_shared.geospatial.wps_dataset import WPSDataset
from wps_shared.sfms.raster_addresser import FWIParameter
from wps_shared.utils.s3 import gdal_s3_context
from wps_shared.utils.s3_client import S3Client

from wps_sfms.fbp_fuel_types import NATIONAL_FUEL_TYPES
from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.raster_dependencies import GriddedRasterDependencies, MultiDatasetContext
from wps_sfms.raster_inputs import IgnitionProbabilityInputs
from wps_sfms.raster_output import RasterOutput, publish_masked_rasters

FFMC = FWIParameter.FFMC
DMC = FWIParameter.DMC
DC = FWIParameter.DC
ISI = FWIParameter.ISI
BUI = FWIParameter.BUI

# The same-day FWI index rasters the equations read
IGNITION_PROBABILITY_INDEX_PARAMETERS = (FFMC, DMC, DC, ISI, BUI)


@dataclass(frozen=True)
class IgnitionProbabilityEquation:
    """A legacy SFMS equation, E = intercept + sum(coefficient * index), and its fuel types."""

    equation_id: str
    fuel_types: tuple[str, ...]
    intercept: float
    coefficients: Mapping[FWIParameter, float]


# BC's default equation for each combustible CFFDRS fuel type, by legacy SFMS equation ID.
BC_IGNITION_PROBABILITY_EQUATIONS = (
    IgnitionProbabilityEquation("1B", ("C1",), 1.965, {ISI: -0.704}),
    IgnitionProbabilityEquation(
        "9BC", ("C2", "C5", "M2", "M3", "M4"), 2.766, {DC: -0.005, ISI: -0.396}
    ),
    IgnitionProbabilityEquation("BC Dry Pine", ("C3", "C4", "C6"), 2.107, {ISI: -0.727}),
    IgnitionProbabilityEquation("4BC", ("C7",), 1.563, {BUI: -0.005, ISI: -0.478}),
    IgnitionProbabilityEquation("8A", ("D1",), 3.503, {DMC: -0.044, ISI: -0.407}),
    IgnitionProbabilityEquation("8", ("D2",), 14.0, {FFMC: -0.121, DMC: -0.010}),
    IgnitionProbabilityEquation("7A", ("M1",), 25.540, {FFMC: -0.264, DMC: -0.036}),
    IgnitionProbabilityEquation("2A", ("S1", "S2", "S3"), 7.219, {FFMC: -0.107}),
    IgnitionProbabilityEquation("SaA", ("O1A", "O1B"), 0.161, {DMC: -0.016, ISI: -0.240}),
)


def calculate_ignition_probability_values(
    fuel: WPSDataset, indices: Mapping[FWIParameter, WPSDataset]
) -> np.ndarray:
    """Calculate ignition probability percentages on a national temporal fuel grid from its FWI
    index grids.

    ``fuel`` and every dataset of ``indices`` share one grid. Non-fuel and water pixels produce
    zero. A combustible pixel produces ``SFMS_NO_DATA`` when its fuel is nodata, or when an index
    its equation reads is nodata (an index the equation does not read has no effect).

    A ``ValueError`` is raised for a fuel classification that is neither non-fuel nor has an
    equation, rather than publishing it as nodata.
    """
    fuel_values, _ = fuel.replace_nodata_with(np.nan)
    index_values = {
        parameter: dataset.replace_nodata_with(np.nan)[0] for parameter, dataset in indices.items()
    }

    output = np.full(fuel_values.shape, SFMS_NO_DATA, dtype=np.float32)
    classified = NATIONAL_FUEL_TYPES.non_combustible_mask(fuel_values)
    output[classified] = 0

    for equation in BC_IGNITION_PROBABILITY_EQUATIONS:
        has_fuel_type = np.isin(fuel_values, NATIONAL_FUEL_TYPES.grid_values(*equation.fuel_types))
        expression = equation.intercept + sum(
            coefficient * index_values[parameter]
            for parameter, coefficient in equation.coefficients.items()
        )
        # A missing index makes the expression NaN, which leaves the pixel as nodata
        valid = has_fuel_type & np.isfinite(expression)
        # Indices are never negative, so E is at most its intercept and exp cannot overflow
        output[valid] = 100 / (1 + np.exp(expression[valid]))
        classified |= has_fuel_type

    unclassified = np.isfinite(fuel_values) & ~classified
    if np.any(unclassified):
        values = sorted(np.unique(fuel_values[unclassified]).tolist())
        raise ValueError(
            "Fuel raster contains classifications without an ignition probability equation: "
            f"{values}"
        )
    return output


class IgnitionProbabilityProcessor:
    """Validate ignition probability's inputs, calculate it on the fuel grid and publish it.

    The index grids its equations read must match the fuel grid. The BC mask is applied last, so
    every pixel outside BC is nodata.
    """

    def __init__(self):
        self._raster_dependencies = GriddedRasterDependencies()

    async def process(
        self,
        s3_client: S3Client,
        input_dataset_context: MultiDatasetContext,
        inputs: IgnitionProbabilityInputs,
    ) -> None:
        """Calculate and publish the ignition probability raster and its web COG."""
        index_keys = {
            parameter: inputs.index_keys[parameter]
            for parameter in IGNITION_PROBABILITY_INDEX_PARAMETERS
        }
        dependency_keys = (inputs.fuel_key, *index_keys.values())
        with gdal_s3_context():
            await self._raster_dependencies.assert_keys_exist(s3_client, dependency_keys)
            with self._raster_dependencies.open_by_key(
                input_dataset_context, dependency_keys
            ) as datasets:
                fuel_dataset = datasets[inputs.fuel_key]
                index_datasets = {parameter: datasets[key] for parameter, key in index_keys.items()}
                self._raster_dependencies.validate_grids(
                    fuel_dataset,
                    {parameter.value: dataset for parameter, dataset in index_datasets.items()},
                )
                values = calculate_ignition_probability_values(fuel_dataset, index_datasets)
                await publish_masked_rasters(
                    s3_client,
                    fuel_dataset,
                    [
                        RasterOutput(
                            values=values,
                            output_key=inputs.output_key,
                            label=f"ignition probability {inputs.run_type.value}",
                            description="wildfire_ignition_probability",
                            unit="%",
                        )
                    ],
                )
