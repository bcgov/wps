"""
A node of a raster graph: the rasters it reads and writes, how it checks it fits in its graph,
and how it runs in a step once its inputs exist.
"""

import enum
import logging
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.cadence import Cadence
from wps_shared.sfms.raster_addresser import (
    FBPParameter,
    FWIParameter,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)
from wps_shared.utils.s3_client import S3Client

from wps_sfms.run_context import SFMSRunContext

if TYPE_CHECKING:
    from wps_sfms.raster_graph.graph import StepKeys

logger = logging.getLogger(__name__)


class DerivedRaster(enum.Enum):
    """Derived rasters that aren't weather, FWI or FBP parameters, such as FMC and danger rating."""

    FMC = "fmc"
    TEMPORAL_FUEL = "temporal_fuel"
    DANGER_RATING = "danger_rating"


Raster = SFMSInterpolatedWeatherParameter | FWIParameter | FBPParameter | DerivedRaster

RasterKeys = Mapping[Raster, S3Key]
"""S3 key of each of a step's rasters."""


def raster_names(rasters: Iterable[Raster]) -> str:
    return ", ".join(raster.value for raster in rasters)


@dataclass(frozen=True)
class NodeInputs:
    """What a node is produced from: the S3 keys of its inputs, by the step they're from."""

    run_context: SFMSRunContext
    """The run the step is part of, which tracks the node's jobs and records them."""
    cadence: Cadence
    station_weather: Sequence[SFMSStationWeather]
    """The step's station observations."""
    reset: bool
    """Whether a node reading its previous value is reset from ``station_weather`` instead."""
    same_step_keys: RasterKeys
    previous_step_keys: RasterKeys
    latest_daily_keys: RasterKeys

    def same_step(self, raster: Raster) -> S3Key:
        """The S3 key of a same step input, as an earlier node wrote it."""
        if raster not in self.same_step_keys:
            raise KeyError(
                f"{raster.value} isn't a same step input: "
                f"{raster_names(self.same_step_keys) or 'there are none'}"
            )
        return self.same_step_keys[raster]

    def previous_step(self, raster: Raster) -> S3Key:
        """The S3 key of a previous step input."""
        if raster not in self.previous_step_keys:
            reason = (
                "the node is reset from stations instead"
                if self.reset
                else raster_names(self.previous_step_keys) or "there are none"
            )
            raise KeyError(f"{raster.value} isn't a previous step input: {reason}")
        return self.previous_step_keys[raster]

    def latest_daily(self, raster: Raster) -> S3Key:
        """The S3 key of a latest daily input."""
        if raster not in self.latest_daily_keys:
            raise KeyError(
                f"{raster.value} isn't a latest daily input: "
                f"{raster_names(self.latest_daily_keys) or 'there are none'}"
            )
        return self.latest_daily_keys[raster]


@dataclass(frozen=True)
class StepContext:
    """What every node of a step shares while a run calculates it."""

    run_context: SFMSRunContext
    """The run the step is part of, which tracks each node's jobs and records them."""
    cadence: Cadence
    keys: "StepKeys"
    """The S3 keys of the step's seeds and outputs."""
    station_weather: Sequence[SFMSStationWeather]
    """The step's station observations."""
    reset: bool
    """Whether nodes reading their previous value are reset from ``station_weather`` instead."""


@dataclass(frozen=True)
class Produced:
    """The rasters a node produced: those it wrote, and those it reused from an earlier run."""

    written: RasterKeys = field(default_factory=dict)
    reused: RasterKeys = field(default_factory=dict)

    @property
    def outputs(self) -> RasterKeys:
        """S3 key of every raster it produced, for the nodes that read them."""
        return {**self.written, **self.reused}


@dataclass(frozen=True)
class NodeResult:
    """What running a node did: the rasters it produced, or why it was skipped."""

    produced: Produced = Produced()
    """Nothing when it was skipped."""
    unproduced_inputs: tuple[Raster, ...] = ()
    """Same step inputs no earlier node produced."""
    missing_seeds: tuple[str, ...] = ()
    """``raster=key`` of each previous step or latest daily input that doesn't exist."""

    @property
    def skipped(self) -> bool:
        return bool(self.unproduced_inputs or self.missing_seeds)

    @property
    def outputs(self) -> RasterKeys:
        return self.produced.outputs


@dataclass(frozen=True)
class NodeOutput:
    """A raster a node writes, as another node's input, e.g. ``ffmc.outputs(FWIParameter.FFMC)``."""

    node: "Node"
    raster: Raster


# nodes compare by identity, so an input's node is the exact node that writes it
@dataclass(frozen=True, kw_only=True, eq=False)
class Node(ABC):
    """Rasters a run produces together, with the inputs they depend on and how they're produced."""

    same_step_inputs: tuple[NodeOutput, ...] = ()
    """Outputs of earlier nodes in the step being calculated."""
    previous_step_inputs: tuple[Raster, ...] = ()
    """Its own rasters at the previous step."""
    latest_daily_inputs: tuple[NodeOutput, ...] = ()
    """Outputs of daily graph nodes at the latest daily step, for a raster only it produces."""

    def outputs(self, *rasters: Raster) -> tuple[NodeOutput, ...]:
        """``rasters`` it writes, as another node's inputs."""
        for raster in rasters:
            if raster not in self.writes:
                raise ValueError(f"{self.name} doesn't write {raster.value}")
        return tuple(NodeOutput(self, raster) for raster in rasters)

    @property
    def same_step_rasters(self) -> tuple[Raster, ...]:
        return tuple(node_output.raster for node_output in self.same_step_inputs)

    @property
    def latest_daily_rasters(self) -> tuple[Raster, ...]:
        return tuple(node_output.raster for node_output in self.latest_daily_inputs)

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def writes(self) -> tuple[Raster, ...]: ...

    @property
    @abstractmethod
    def job_names(self) -> tuple[SFMSRunLogJobName, ...]:
        """Every job the node is tracked as."""

    @abstractmethod
    async def produce(self, inputs: NodeInputs) -> Produced:
        """Produce the node's rasters, giving the S3 key of each it wrote or reused."""

    @property
    def resets_from_stations(self) -> bool:
        """Whether it can be calculated from station observations instead of its previous value."""
        return False

    def previous_step_inputs_for(self, reset: bool) -> tuple[Raster, ...]:
        """Its previous step inputs, none when it's reset from stations instead."""
        return () if reset and self.resets_from_stations else self.previous_step_inputs

    def check(self, *, earlier: Sequence["Node"] = (), daily_nodes: Sequence["Node"] = ()) -> None:
        """
        Check the node is one a graph can run after ``earlier``: its inputs are ones it can have,
        they're written by the earlier nodes or the daily graph, and it's distinct from the
        earlier nodes. Raises a ``ValueError`` saying what's wrong.

        :param earlier: The nodes listed before it in its graph, which run before it
        :param daily_nodes: The daily graph's nodes, which its latest daily inputs are outputs of
        """
        # a node can read only its own previous value, and only if it can be reset from stations
        # when there's no previous value to read
        previous_step_others = [
            raster for raster in self.previous_step_inputs if raster not in self.writes
        ]
        if previous_step_others:
            raise ValueError(
                f"{self.name} can only read its own previous value, not "
                f"{raster_names(previous_step_others)}"
            )
        if self.previous_step_inputs and not self.resets_from_stations:
            raise ValueError(f"{self.name} reads its previous value but has no station reset")
        if self.resets_from_stations and not self.previous_step_inputs:
            raise ValueError(f"{self.name} has a station reset but doesn't read its previous value")

        for node_output in self.same_step_inputs:
            if node_output.node not in earlier:
                raise ValueError(
                    f"{self.name} reads {node_output.raster.value} from {node_output.node.name}, "
                    "which isn't listed before it"
                )
        for node_output in self.latest_daily_inputs:
            if node_output.node not in daily_nodes:
                raise ValueError(
                    f"{self.name} reads the latest daily {node_output.raster.value} from "
                    f"{node_output.node.name}, which isn't in the daily graph"
                )

        for other in earlier:
            if other.name == self.name:
                raise ValueError(f"Each node needs a unique name: {self.name} is used twice")
            shared_jobs = [job_name for job_name in self.job_names if job_name in other.job_names]
            if shared_jobs:
                raise ValueError(
                    f"Each job is tracked by one node: {other.name} and {self.name} both track "
                    f"{', '.join(job_name.value for job_name in shared_jobs)}"
                )
            shared_writes = [raster for raster in self.writes if raster in other.writes]
            if shared_writes:
                raise ValueError(
                    f"Each raster needs exactly one node: {other.name} and {self.name} both "
                    f"write {raster_names(shared_writes)}"
                )

    def unproduced_inputs(self, produced: RasterKeys) -> list[Raster]:
        """Its same step inputs that no earlier node of the step produced."""
        return [raster for raster in self.same_step_rasters if raster not in produced]

    def planned_output_key(self, raster: Raster, step_keys: "StepKeys") -> S3Key | None:
        """
        The key a step will write ``raster`` to, or None when that's only decided when the node
        runs.
        """
        return step_keys.output_key(raster)


PlannedKeys = Mapping[Raster, S3Key | None]
"""S3 key of each raster, None when it's only decided when the node writing it runs."""


@dataclass(frozen=True)
class PlannedNode:
    """A node of a step, with the S3 keys the graph's walk planned for it to read and write."""

    node: Node
    same_step_keys: PlannedKeys
    """Its same step inputs, at the keys the earlier nodes writing them are planned to write."""
    previous_step_keys: RasterKeys
    """Its previous step inputs, none when it's reset from stations."""
    latest_daily_keys: RasterKeys
    output_keys: PlannedKeys

    @property
    def seed_keys(self) -> RasterKeys:
        """The inputs it reads from other steps, which must exist before it runs."""
        return {**self.previous_step_keys, **self.latest_daily_keys}

    async def missing_seeds(self, s3_client: S3Client) -> list[str]:
        """``raster=key`` of each seed that doesn't exist."""
        return [
            f"{raster.value}={key}"
            for raster, key in self.seed_keys.items()
            if not await s3_client.all_objects_exist(key)
        ]

    async def run(self, step: StepContext, produced: RasterKeys) -> NodeResult:
        """
        Produce the node from its planned keys if its inputs exist, or skip it.

        :param step: The step it's run in
        :param produced: The rasters the step's earlier nodes produced
        :return: The rasters it wrote, or why it was skipped
        """
        node = self.node
        unproduced = node.unproduced_inputs(produced)
        if unproduced:
            logger.warning("Skipping %s: %s wasn't produced", node.name, raster_names(unproduced))
            return NodeResult(unproduced_inputs=tuple(unproduced))

        missing_seeds = await self.missing_seeds(step.run_context.s3_client)
        if missing_seeds:
            logger.warning("Skipping %s: missing seeds %s", node.name, ", ".join(missing_seeds))
            return NodeResult(missing_seeds=tuple(missing_seeds))

        inputs = NodeInputs(
            step.run_context,
            step.cadence,
            step.station_weather,
            step.reset,
            # what earlier nodes wrote, which for temporal fuel is only known once it's run
            same_step_keys={raster: produced[raster] for raster in node.same_step_rasters},
            previous_step_keys=self.previous_step_keys,
            latest_daily_keys=self.latest_daily_keys,
        )
        return NodeResult(await node.produce(inputs))
