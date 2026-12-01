"""
The FWI graphs: the FWI equations each cadence calculates, each output feeding the inputs that
read it.

An input is fed from one of three places:

- the same step, when an equation in the graph calculates it: ISI reads this step's FFMC
- the previous step, when an equation reads its own output: FFMC reads the last FFMC
- outside the graph, when no equation in it calculates it: hourly FWI reads the daily BUI

The equations run in dependency order. The inputs fed from the previous step or from outside the
graph are its seeds, in fwi_seeds. An index fed from its own previous value can instead be reset
from station observations, when there's no previous value or it needs correcting.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cached_property
from graphlib import TopologicalSorter

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.schemas.sfms import SFMSDaily, SFMSHourly
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.cadence import DAILY, HOURLY, Cadence
from wps_sfms.interpolation.field import (
    ScalarField,
    build_dc_field,
    build_dmc_field,
    build_ffmc_field,
)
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

StationObservations = Sequence[SFMSDaily] | Sequence[SFMSHourly]


@dataclass(frozen=True)
class StationReset:
    """How an index is reset from station observations, instead of calculated forward."""

    job_name: SFMSRunLogJobName
    build_field: Callable[[StationObservations], ScalarField]


@dataclass(frozen=True)
class FWINode:
    """One equation in an FWI graph, and the job it's tracked as."""

    equation: FWICalculator
    job_name: SFMSRunLogJobName
    reset: StationReset | None = None
    """How the index is reset from stations: needed when it's calculated from its own previous
    value."""

    @property
    def fwi_param(self) -> FWIParameter:
        return self.equation.fwi_param

    @property
    def carries_forward(self) -> bool:
        """Whether the equation reads its own value at the previous step."""
        return self.fwi_param in self.equation.required_index_params


@dataclass(frozen=True)
class FWIGraph:
    """The FWI equations one cadence calculates."""

    cadence: Cadence
    nodes: tuple[FWINode, ...]

    def __post_init__(self):
        outputs = [node.fwi_param for node in self.nodes]
        if len(set(outputs)) != len(outputs):
            raise ValueError(f"Each index needs exactly one equation: {outputs}")
        for node in self.nodes:
            if node.carries_forward and node.reset is None:
                raise ValueError(f"{node.fwi_param.value} carries forward but has no station reset")
        self.order  # raises graphlib.CycleError on equations that feed each other

    @cached_property
    def order(self) -> tuple[FWINode, ...]:
        """The nodes, each after the nodes that calculate its inputs."""
        by_output = {node.fwi_param: node for node in self.nodes}
        same_step_inputs = {
            node.fwi_param: [
                param
                for param in node.equation.required_index_params
                if param in by_output and param != node.fwi_param
            ]
            for node in self.nodes
        }
        return tuple(
            by_output[param] for param in TopologicalSorter(same_step_inputs).static_order()
        )

    @property
    def carried_forward(self) -> tuple[FWIParameter, ...]:
        """Indices whose equation reads their own value at the previous step."""
        return tuple(node.fwi_param for node in self.nodes if node.carries_forward)

    @property
    def external_inputs(self) -> tuple[FWIParameter, ...]:
        """Indices the equations read that no equation in the graph calculates."""
        calculated = {node.fwi_param for node in self.nodes}
        return tuple(
            dict.fromkeys(
                param
                for node in self.nodes
                for param in node.equation.required_index_params
                if param not in calculated
            )
        )


DAILY_FWI = FWIGraph(
    DAILY,
    (
        FWINode(
            FFMCCalculator(),
            SFMSRunLogJobName.FFMC_CALCULATION,
            StationReset(SFMSRunLogJobName.FFMC_INTERPOLATION, build_ffmc_field),
        ),
        FWINode(
            DMCCalculator(),
            SFMSRunLogJobName.DMC_CALCULATION,
            StationReset(SFMSRunLogJobName.DMC_INTERPOLATION, build_dmc_field),
        ),
        FWINode(
            DCCalculator(),
            SFMSRunLogJobName.DC_CALCULATION,
            StationReset(SFMSRunLogJobName.DC_INTERPOLATION, build_dc_field),
        ),
        FWINode(ISICalculator(), SFMSRunLogJobName.ISI_CALCULATION),
        FWINode(BUICalculator(), SFMSRunLogJobName.BUI_CALCULATION),
        FWINode(FWIFinalCalculator(), SFMSRunLogJobName.FWI_CALCULATION),
    ),
)

# BUI is fed from outside the graph: the daily run's
HOURLY_FWI = FWIGraph(
    HOURLY,
    (
        FWINode(
            HourlyFFMCCalculator(),
            SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
            StationReset(SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION, build_ffmc_field),
        ),
        FWINode(ISICalculator(), SFMSRunLogJobName.HOURLY_ISI_CALCULATION),
        FWINode(FWIFinalCalculator(), SFMSRunLogJobName.HOURLY_FWI_CALCULATION),
    ),
)
