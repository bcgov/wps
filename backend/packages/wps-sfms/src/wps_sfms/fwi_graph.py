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
from wps_shared.schemas.sfms import SFMSStationWeather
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


@dataclass(frozen=True)
class StationReset:
    """How an index is reset from station observations, instead of calculated forward."""

    job_name: SFMSRunLogJobName
    build_field: Callable[[Sequence[SFMSStationWeather]], ScalarField]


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
        # fails on equations that feed each other, which have no order to calculate them in
        TopologicalSorter(self._same_step_inputs).prepare()

    @cached_property
    def _same_step_inputs(self) -> dict[FWIParameter, list[FWIParameter]]:
        """
        Each index's inputs that the graph calculates in the same step. An equation reading its own
        index reads the previous step's value, a seed, so that input isn't one of them.
        """
        calculated = {node.fwi_param for node in self.nodes}
        return {
            node.fwi_param: [
                param
                for param in node.equation.required_index_params
                if param in calculated and param != node.fwi_param
            ]
            for node in self.nodes
        }

    @cached_property
    def order(self) -> tuple[FWINode, ...]:
        """The nodes, each after the nodes that calculate its inputs."""
        by_output = {node.fwi_param: node for node in self.nodes}
        return tuple(
            by_output[param] for param in TopologicalSorter(self._same_step_inputs).static_order()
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
