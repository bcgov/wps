"""
FWI index calculators.

Each calculator declares the rasters it reads, so they can be loaded before it runs, and applies
its formula to them by name. The values a formula sees are only the pixels where every input has
data: the rest of the output is nodata.
"""

import logging
from abc import ABC, abstractmethod
from collections.abc import Mapping
from datetime import datetime
from time import perf_counter

import numpy as np
from cffdrs_vec.fwi import (
    vectorized_bui,
    vectorized_dc,
    vectorized_dmc,
    vectorized_ffmc,
    vectorized_fwi,
    vectorized_hourly_ffmc,
    vectorized_isi,
)
from wps_shared.geospatial.wps_dataset import WPSDataset
from wps_shared.sfms.raster_addresser import FWIParameter, SFMSInterpolatedWeatherParameter

from wps_sfms.interpolation.common import SFMS_NO_DATA

logger = logging.getLogger(__name__)

FFMC = FWIParameter.FFMC
DMC = FWIParameter.DMC
DC = FWIParameter.DC
ISI = FWIParameter.ISI
BUI = FWIParameter.BUI
TEMP = SFMSInterpolatedWeatherParameter.TEMP
RH = SFMSInterpolatedWeatherParameter.RH
PRECIP = SFMSInterpolatedWeatherParameter.PRECIP
WIND_SPEED = SFMSInterpolatedWeatherParameter.WIND_SPEED

FWIInput = FWIParameter | SFMSInterpolatedWeatherParameter
"""A raster an FWI calculation reads: an index, or a weather parameter."""


class ValidPixels:
    """A calculator's input values, at only the pixels where every input has data."""

    def __init__(
        self, datasets: Mapping[FWIInput, WPSDataset], reference: WPSDataset, when: datetime
    ):
        self._arrays = {param: ds.replace_nodata_with(np.nan)[0] for param, ds in datasets.items()}
        self.mask = ~np.logical_or.reduce([np.isnan(array) for array in self._arrays.values()])
        self._reference = reference
        self._when = when

    def __getitem__(self, param: FWIInput) -> np.ndarray:
        return self._arrays[param][self.mask]

    @property
    def latitude(self) -> np.ndarray:
        return self._reference.generate_latitude_array()[self.mask]

    @property
    def month(self) -> np.ndarray:
        return np.full(int(self.mask.sum()), self._when.month)


class FWICalculator(ABC):
    """One FWI index: the rasters it reads, and the formula it applies to them."""

    fwi_param: FWIParameter
    inputs: tuple[FWIInput, ...]
    """The same step's rasters the formula reads: ISI reads the FFMC just calculated."""
    previous_step_inputs: tuple[FWIParameter, ...] = ()
    """The previous step's rasters the formula reads: FFMC reads the previous step's FFMC."""

    @property
    def all_inputs(self) -> tuple[FWIInput, ...]:
        """Every raster the formula reads. The output is written on the grid of the first one."""
        return self.previous_step_inputs + self.inputs

    @abstractmethod
    def compute(self, values: ValidPixels) -> np.ndarray:
        """Apply the index formula to the valid pixels' values."""

    @property
    def required_index_params(self) -> tuple[FWIParameter, ...]:
        return tuple(param for param in self.all_inputs if isinstance(param, FWIParameter))

    @property
    def required_weather_params(self) -> tuple[SFMSInterpolatedWeatherParameter, ...]:
        return tuple(
            param
            for param in self.all_inputs
            if isinstance(param, SFMSInterpolatedWeatherParameter)
        )

    def calculate(self, datasets: Mapping[FWIInput, WPSDataset], when: datetime) -> np.ndarray:
        """
        Calculate the index for every pixel where all inputs have data, and nodata elsewhere.

        :param datasets: The calculator's input rasters, by parameter
        :param when: UTC datetime being calculated, which gives the month
        :return: The index values, on the grid of the first input
        """
        reference = datasets[self.all_inputs[0]]
        values = ValidPixels({param: datasets[param] for param in self.all_inputs}, reference, when)

        output = np.full(values.mask.shape, SFMS_NO_DATA, dtype=values[self.all_inputs[0]].dtype)
        start = perf_counter()
        output[values.mask] = self.compute(values)
        logger.info("%f seconds to calculate %s", perf_counter() - start, self.fwi_param.value)
        return output


class FFMCCalculator(FWICalculator):
    """Daily FFMC, from the previous day's FFMC."""

    fwi_param = FFMC
    previous_step_inputs = (FFMC,)
    inputs = (TEMP, RH, WIND_SPEED, PRECIP)

    def compute(self, values: ValidPixels) -> np.ndarray:
        return vectorized_ffmc(
            values[FFMC], values[TEMP], values[RH], values[WIND_SPEED], values[PRECIP]
        )


class HourlyFFMCCalculator(FWICalculator):
    """Hourly FFMC, from the previous hour's FFMC (Van Wagner's hourly method)."""

    fwi_param = FFMC
    previous_step_inputs = (FFMC,)
    inputs = (TEMP, RH, WIND_SPEED, PRECIP)

    def compute(self, values: ValidPixels) -> np.ndarray:
        hours_since_previous = 1.0
        ffmc = vectorized_hourly_ffmc(
            values[TEMP],
            values[RH],
            values[WIND_SPEED],
            values[PRECIP],
            values[FFMC],
            hours_since_previous,
        )
        # capped like daily FFMC: unlike it, cffdrs' hourly FFMC can exceed the scale's maximum,
        # and ISI rejects any FFMC above it
        return np.minimum(ffmc, 101.0)


class DMCCalculator(FWICalculator):
    """DMC, from the previous day's DMC."""

    fwi_param = DMC
    previous_step_inputs = (DMC,)
    inputs = (TEMP, RH, PRECIP)

    def compute(self, values: ValidPixels) -> np.ndarray:
        return vectorized_dmc(
            values[DMC],
            values[TEMP],
            values[RH],
            values[PRECIP],
            values.latitude,
            values.month,
            True,
        )


class DCCalculator(FWICalculator):
    """DC, from the previous day's DC."""

    fwi_param = DC
    previous_step_inputs = (DC,)
    inputs = (TEMP, RH, PRECIP)

    def compute(self, values: ValidPixels) -> np.ndarray:
        return vectorized_dc(
            values[DC],
            values[TEMP],
            values[RH],
            values[PRECIP],
            values.latitude,
            values.month,
            True,
        )


class ISICalculator(FWICalculator):
    """ISI, from the same step's FFMC and wind speed."""

    fwi_param = ISI
    inputs = (FFMC, WIND_SPEED)

    def compute(self, values: ValidPixels) -> np.ndarray:
        return vectorized_isi(values[FFMC], values[WIND_SPEED], False)


class BUICalculator(FWICalculator):
    """BUI, from the same day's DMC and DC."""

    fwi_param = BUI
    inputs = (DMC, DC)

    def compute(self, values: ValidPixels) -> np.ndarray:
        return vectorized_bui(values[DMC], values[DC])


class FWIFinalCalculator(FWICalculator):
    """FWI, from the same step's ISI and BUI."""

    fwi_param = FWIParameter.FWI
    inputs = (ISI, BUI)

    def compute(self, values: ValidPixels) -> np.ndarray:
        return vectorized_fwi(values[ISI], values[BUI])
