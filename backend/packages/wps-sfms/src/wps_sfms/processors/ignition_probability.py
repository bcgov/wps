"""Calculate and publish the daily BC Wildfire Ignition Probability raster.

Ignition probability is a fixed-coefficient logistic model taken from the legacy SFMS ignition
probability calculator. Each fuel type has one equation, which gives an exponent (E) from the
pixel's same-day FWI indices:

      E = intercept + sum(coefficient * index)
      P = 100 / (1 + exp(E))

Every coefficient is negative, so the probability, P, rises as the indices rise.

The indices are the daily FWI rasters, so ISI is not the slope-adjusted ISI primary FBP derives
for itself. The legacy raster wrapper was found to calculate with an FFMC of zero, truncate the
other indices to whole numbers and not check them for nodata. None of that is reproduced: index
values are used as stored, and a pixel missing an index its equation reads is nodata.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Generator

import numpy as np
from wps_shared.geospatial.wps_dataset import WPSDataset
from wps_shared.sfms.raster_addresser import GDALPath
from wps_shared.utils.s3 import gdal_s3_context
from wps_shared.utils.s3_client import S3Client

from wps_sfms.fbp_fuel_types import NATIONAL_FUEL_TYPES
from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.raster_dependencies import GriddedRasterDependencies, MultiDatasetContext
from wps_sfms.raster_inputs import IgnitionProbabilityInputs
from wps_sfms.raster_output import RasterOutput, publish_masked_rasters


@dataclass(frozen=True)
class IgnitionProbabilityDatasets:
    """The opened fuel grid and the same-day FWI index rasters the equations read."""

    fuel: WPSDataset
    ffmc: WPSDataset
    dmc: WPSDataset
    dc: WPSDataset
    isi: WPSDataset
    bui: WPSDataset


@dataclass(frozen=True)
class IgnitionProbabilityIndices:
    """Same-day FWI index values, NaN where the raster has no value."""

    ffmc: np.ndarray
    dmc: np.ndarray
    dc: np.ndarray
    isi: np.ndarray
    bui: np.ndarray


@dataclass(frozen=True, kw_only=True)
class IgnitionProbabilityEquation:
    """A legacy SFMS equation, E = intercept + sum(coefficient * index), and its fuel types.

    An index the equation doesn't read has no coefficient, rather than a coefficient of zero, so
    that a missing value of it doesn't make the pixel nodata.
    """

    equation_id: str
    fuel_types: tuple[str, ...]
    intercept: float
    ffmc_coefficient: float | None = None
    dmc_coefficient: float | None = None
    dc_coefficient: float | None = None
    isi_coefficient: float | None = None
    bui_coefficient: float | None = None

    def probability_percent(self, indices: IgnitionProbabilityIndices) -> np.ndarray:
        """Percent probability of sustained flaming ignition. NaN where an index it reads is missing."""
        # Indices are never negative, so E is at most its intercept and exp cannot overflow
        return 100 / (1 + np.exp(self._exponent(indices)))

    def _exponent(self, indices: IgnitionProbabilityIndices) -> np.ndarray:
        """E, the exponent of P, for each pixel. NaN where an index this equation reads is missing."""
        exponent = np.full(indices.isi.shape, self.intercept)
        for coefficient, index_values in (
            (self.ffmc_coefficient, indices.ffmc),
            (self.dmc_coefficient, indices.dmc),
            (self.dc_coefficient, indices.dc),
            (self.isi_coefficient, indices.isi),
            (self.bui_coefficient, indices.bui),
        ):
            if coefficient is not None:
                exponent += coefficient * index_values
        return exponent


# BC's default equation for each combustible CFFDRS fuel type, by legacy SFMS equation ID.
BC_IGNITION_PROBABILITY_EQUATIONS = (
    IgnitionProbabilityEquation(
        equation_id="1B", fuel_types=("C1",), intercept=1.965, isi_coefficient=-0.704
    ),
    IgnitionProbabilityEquation(
        equation_id="9BC",
        fuel_types=("C2", "C5", "M2", "M3", "M4"),
        intercept=2.766,
        dc_coefficient=-0.005,
        isi_coefficient=-0.396,
    ),
    IgnitionProbabilityEquation(
        equation_id="BC Dry Pine",
        fuel_types=("C3", "C4", "C6"),
        intercept=2.107,
        isi_coefficient=-0.727,
    ),
    IgnitionProbabilityEquation(
        equation_id="4BC",
        fuel_types=("C7",),
        intercept=1.563,
        bui_coefficient=-0.005,
        isi_coefficient=-0.478,
    ),
    IgnitionProbabilityEquation(
        equation_id="8A",
        fuel_types=("D1",),
        intercept=3.503,
        dmc_coefficient=-0.044,
        isi_coefficient=-0.407,
    ),
    IgnitionProbabilityEquation(
        equation_id="8",
        fuel_types=("D2",),
        intercept=14.0,
        ffmc_coefficient=-0.121,
        dmc_coefficient=-0.010,
    ),
    IgnitionProbabilityEquation(
        equation_id="7A",
        fuel_types=("M1",),
        intercept=25.540,
        ffmc_coefficient=-0.264,
        dmc_coefficient=-0.036,
    ),
    IgnitionProbabilityEquation(
        equation_id="2A", fuel_types=("S1", "S2", "S3"), intercept=7.219, ffmc_coefficient=-0.107
    ),
    IgnitionProbabilityEquation(
        equation_id="SaA",
        fuel_types=("O1A", "O1B"),
        intercept=0.161,
        dmc_coefficient=-0.016,
        isi_coefficient=-0.240,
    ),
)


def calculate_ignition_probability(datasets: IgnitionProbabilityDatasets) -> np.ndarray:
    """Calculate ignition probability percentages on a national temporal fuel grid from its FWI
    index grids.

    The fuel and index rasters share one grid. Non-fuel and water pixels produce zero. A combustible pixel produces ``SFMS_NO_DATA`` when its fuel is missing, or when
    an index its equation reads is missing (an index the equation does not read has no effect).

    A ``ValueError`` is raised for a fuel classification that is neither non-fuel nor has an
    equation, rather than publishing it as nodata.
    """
    fuel, _ = datasets.fuel.replace_nodata_with(np.nan)
    ffmc, _ = datasets.ffmc.replace_nodata_with(np.nan)
    dmc, _ = datasets.dmc.replace_nodata_with(np.nan)
    dc, _ = datasets.dc.replace_nodata_with(np.nan)
    isi, _ = datasets.isi.replace_nodata_with(np.nan)
    bui, _ = datasets.bui.replace_nodata_with(np.nan)
    indices = IgnitionProbabilityIndices(ffmc=ffmc, dmc=dmc, dc=dc, isi=isi, bui=bui)

    output = np.full(fuel.shape, SFMS_NO_DATA, dtype=np.float32)
    classified = NATIONAL_FUEL_TYPES.non_combustible_mask(fuel)
    output[classified] = 0

    for equation in BC_IGNITION_PROBABILITY_EQUATIONS:
        has_fuel_type = np.isin(fuel, NATIONAL_FUEL_TYPES.grid_values(*equation.fuel_types))
        probability = equation.probability_percent(indices)
        # A missing index makes the probability NaN, which leaves the pixel as nodata
        valid = has_fuel_type & np.isfinite(probability)
        output[valid] = probability[valid]
        classified |= has_fuel_type

    unclassified = np.isfinite(fuel) & ~classified
    if np.any(unclassified):
        fuel_values = sorted(np.unique(fuel[unclassified]).tolist())
        raise ValueError(
            "Fuel raster contains classifications without an ignition probability equation: "
            f"{fuel_values}"
        )
    return output


class IgnitionProbabilityProcessor:
    """Validate ignition probability's inputs, calculate it on the fuel grid and publish it.

    The index grids its equations read must match the fuel grid. The BC mask is applied last, so
    every pixel outside BC is nodata.
    """

    def __init__(self):
        self._raster_dependencies = GriddedRasterDependencies()

    @staticmethod
    def _dependency_keys(inputs: IgnitionProbabilityInputs) -> tuple[GDALPath, ...]:
        return (
            inputs.fuel_key,
            inputs.ffmc_key,
            inputs.dmc_key,
            inputs.dc_key,
            inputs.isi_key,
            inputs.bui_key,
        )

    @contextmanager
    def _open_datasets(
        self,
        input_dataset_context: MultiDatasetContext,
        inputs: IgnitionProbabilityInputs,
    ) -> Generator[IgnitionProbabilityDatasets, None, None]:
        with self._raster_dependencies.open_by_key(
            input_dataset_context, self._dependency_keys(inputs)
        ) as datasets_by_key:
            yield IgnitionProbabilityDatasets(
                fuel=datasets_by_key[inputs.fuel_key],
                ffmc=datasets_by_key[inputs.ffmc_key],
                dmc=datasets_by_key[inputs.dmc_key],
                dc=datasets_by_key[inputs.dc_key],
                isi=datasets_by_key[inputs.isi_key],
                bui=datasets_by_key[inputs.bui_key],
            )

    def _validate_grids(self, datasets: IgnitionProbabilityDatasets) -> None:
        self._raster_dependencies.validate_grids(
            datasets.fuel,
            {
                "ffmc": datasets.ffmc,
                "dmc": datasets.dmc,
                "dc": datasets.dc,
                "isi": datasets.isi,
                "bui": datasets.bui,
            },
        )

    async def process(
        self,
        s3_client: S3Client,
        input_dataset_context: MultiDatasetContext,
        inputs: IgnitionProbabilityInputs,
    ) -> None:
        """Calculate and publish the ignition probability raster and its web COG."""
        with gdal_s3_context():
            await self._raster_dependencies.assert_keys_exist(
                s3_client, self._dependency_keys(inputs)
            )
            with self._open_datasets(input_dataset_context, inputs) as datasets:
                self._validate_grids(datasets)
                ignition_probability = calculate_ignition_probability(datasets)
                await publish_masked_rasters(
                    s3_client,
                    datasets.fuel,
                    [
                        RasterOutput(
                            values=ignition_probability,
                            output_key=inputs.output_key,
                            label=f"ignition probability {inputs.run_type.value}",
                            description="wildfire_ignition_probability",
                            unit="%",
                        )
                    ],
                )
