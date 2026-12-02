"""
The FWI graphs: the FWI equations each cadence calculates, each output feeding the inputs that
read it.

An input is fed from one of three places:

- the same step, when an equation in the graph calculates it: ISI reads this step's FFMC
- the previous step, when an equation reads its own output: FFMC reads the last FFMC
- outside the graph, from another cadence's step in effect: hourly FWI reads the daily BUI

The equations run in dependency order. The inputs fed from the previous step or from outside the
graph are the step's seeds, which the graph dates (``FWIGraph.seeds``) and fwi_seeds looks up. An
index fed from its own previous value can instead be reset from station observations, when
there's no previous value or it needs correcting.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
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
class Seed:
    """A value a step starts from: an index's raster at one step of a cadence."""

    param: FWIParameter
    cadence: Cadence
    step: datetime


@dataclass(frozen=True)
class FWIGraph:
    """The FWI equations one cadence calculates, and where the inputs they don't calculate come from."""

    cadence: Cadence
    nodes: tuple[FWINode, ...]
    inputs_from: Mapping[FWIParameter, Cadence] = field(default_factory=dict)
    """The cadence each input fed from outside the graph comes from: hourly reads the daily BUI."""

    def __post_init__(self):
        outputs = [node.fwi_param for node in self.nodes]
        if len(set(outputs)) != len(outputs):
            raise ValueError(f"Each index needs exactly one equation: {outputs}")
        for node in self.nodes:
            if node.carries_forward and node.reset is None:
                raise ValueError(f"{node.fwi_param.value} carries forward but has no station reset")
        uncalculated = {
            param
            for node in self.nodes
            for param in node.equation.required_index_params
            if param not in outputs
        }
        if uncalculated != set(self.inputs_from):
            raise ValueError(
                "Every input no equation calculates needs a cadence to come from, and only those: "
                f"needs {sorted(param.value for param in uncalculated)}, "
                f"has {sorted(param.value for param in self.inputs_from)}"
            )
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
        return tuple(self.inputs_from)

    def seeds(self, when: datetime) -> tuple[Seed, ...]:
        """
        The rasters a step starts from: the previous step's value of each index carried forward,
        and each outside input at its cadence's step in effect at ``when``. The daily BUI an hour
        reads is today's from 20:00 UTC, and yesterday's before.

        :param when: UTC datetime of the step
        :return: The step's seeds
        """
        previous = self.cadence.previous(when)
        return (
            *(Seed(param, self.cadence, previous) for param in self.carried_forward),
            *(
                Seed(param, cadence, cadence.step_at(when))
                for param, cadence in self.inputs_from.items()
            ),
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
    # hourly FWI is the hour's ISI and the daily BUI
    inputs_from={FWIParameter.BUI: DAILY},
)
