"""
The FWI graphs: the FWI equations each cadence calculates, each output feeding the inputs that
read it.

An input is fed from one of three places:

- the same step, when an equation in the graph calculates it: ISI reads this step's FFMC
- the previous step, when an equation reads its own output: FFMC reads the last FFMC
- outside the graph, when no equation in it calculates it: hourly FWI reads the daily BUI

The equations run in dependency order. The inputs fed from the previous step or from outside the
graph are its seeds, in fwi_seeds.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from graphlib import TopologicalSorter

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.cadence import DAILY, HOURLY, Cadence
from wps_sfms.processors.fwi_calculators import (
    BUICalculator,
    DCCalculator,
    DMCCalculator,
    FFMCCalculator,
    FWICalculator,
    FWIFinalCalculator,
    HourlyFFMCCalculator,
    ISICalculator,
)

FFMC = FWIParameter.FFMC
DMC = FWIParameter.DMC
DC = FWIParameter.DC
ISI = FWIParameter.ISI
BUI = FWIParameter.BUI
FWI = FWIParameter.FWI


@dataclass(frozen=True)
class FWIGraph:
    """The FWI equations one cadence calculates, and the jobs they're tracked as."""

    cadence: Cadence
    equations: tuple[FWICalculator, ...]
    job_names: Mapping[FWIParameter, SFMSRunLogJobName]
    interpolation_job_names: Mapping[FWIParameter, SFMSRunLogJobName]
    """The job each carried-forward index is tracked as when interpolated from stations."""

    @cached_property
    def order(self) -> tuple[FWICalculator, ...]:
        """The equations, each after the equations that calculate its inputs."""
        by_output = {equation.fwi_param: equation for equation in self.equations}
        same_step_inputs = {
            equation.fwi_param: [
                param
                for param in equation.required_index_params
                if param in by_output and param != equation.fwi_param
            ]
            for equation in self.equations
        }
        return tuple(
            by_output[param] for param in TopologicalSorter(same_step_inputs).static_order()
        )

    @property
    def carried_forward(self) -> tuple[FWIParameter, ...]:
        """Indices whose equation reads their own value at the previous step."""
        return tuple(e.fwi_param for e in self.equations if e.fwi_param in e.required_index_params)

    @property
    def external_inputs(self) -> tuple[FWIParameter, ...]:
        """Indices the equations read that no equation in the graph calculates."""
        calculated = {equation.fwi_param for equation in self.equations}
        return tuple(
            dict.fromkeys(
                param
                for equation in self.equations
                for param in equation.required_index_params
                if param not in calculated
            )
        )


DAILY_FWI = FWIGraph(
    cadence=DAILY,
    equations=(
        FFMCCalculator(),
        DMCCalculator(),
        DCCalculator(),
        ISICalculator(),
        BUICalculator(),
        FWIFinalCalculator(),
    ),
    job_names={
        FFMC: SFMSRunLogJobName.FFMC_CALCULATION,
        DMC: SFMSRunLogJobName.DMC_CALCULATION,
        DC: SFMSRunLogJobName.DC_CALCULATION,
        ISI: SFMSRunLogJobName.ISI_CALCULATION,
        BUI: SFMSRunLogJobName.BUI_CALCULATION,
        FWI: SFMSRunLogJobName.FWI_CALCULATION,
    },
    interpolation_job_names={
        FFMC: SFMSRunLogJobName.FFMC_INTERPOLATION,
        DMC: SFMSRunLogJobName.DMC_INTERPOLATION,
        DC: SFMSRunLogJobName.DC_INTERPOLATION,
    },
)

HOURLY_FWI = FWIGraph(
    cadence=HOURLY,
    # BUI is fed from outside the graph: the daily run's
    equations=(HourlyFFMCCalculator(), ISICalculator(), FWIFinalCalculator()),
    job_names={
        FFMC: SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
        ISI: SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
        FWI: SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
    },
    interpolation_job_names={FFMC: SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION},
)
