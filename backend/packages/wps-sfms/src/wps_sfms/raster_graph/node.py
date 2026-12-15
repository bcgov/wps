"""
What a node of a raster graph is: the rasters it reads and writes, how it checks it fits in its
graph, and how it runs in a step, checking its inputs exist and recording the seeds it reads.
"""

import enum
import logging
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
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


# the step a run's missing seeds are recorded under in its manifest, named when only FWI had seeds
SEED_CHECK_STEP = "fwi_seed_check"


class DerivedRaster(enum.Enum):
    """Rasters derived from static rasters and stations: not weather, FWI or FBP parameters."""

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

    context: SFMSRunContext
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
class StepRun:
    """The step of a run a graph is calculating, which each of its nodes runs in."""

    context: SFMSRunContext
    """The run, which tracks each node's jobs and records them in the run's manifest."""
    cadence: Cadence
    keys: "StepKeys"
    """The S3 keys of the step's seeds and outputs."""
    station_weather: Sequence[SFMSStationWeather]
    """The step's station observations."""
    reset: bool
    """Whether nodes reading their previous value are reset from ``station_weather`` instead."""


@dataclass(frozen=True)
class NodeResult:
    """What running a node did: the rasters it wrote, or why it was skipped."""

    outputs: RasterKeys
    """S3 key of each raster it wrote, none when it was skipped."""
    unproduced_inputs: tuple[Raster, ...] = ()
    """Same step inputs no earlier node produced."""
    missing_seeds: tuple[str, ...] = ()
    """``raster=key`` of each previous step or latest daily input that doesn't exist."""

    @property
    def skipped(self) -> bool:
        return bool(self.unproduced_inputs or self.missing_seeds)


@dataclass(frozen=True)
class NodeOutput:
    """A raster a node writes, as another node's input, e.g. ``weather.outputs(TEMP)``."""

    node: "Node"
    raster: Raster


# a node is compared by identity, so an input's node is that exact node, not one like it
@dataclass(frozen=True, kw_only=True, eq=False)
class Node(ABC):
    """Rasters a run produces: the inputs they depend on, and how they're produced."""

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

    async def run(self, step: StepRun, produced: RasterKeys) -> NodeResult:
        """
        Calculate the node if its inputs exist, recording the seeds it reads in the run's
        manifest, or skip it, recording any missing seeds as the run's failure.

        :param step: The step it's run in
        :param produced: The rasters the step's earlier nodes produced
        :return: The rasters it wrote, or why it was skipped
        """
        unproduced = self.unproduced_inputs(produced)
        if unproduced:
            logger.warning("Skipping %s: %s wasn't produced", self.name, raster_names(unproduced))
            return NodeResult({}, unproduced_inputs=tuple(unproduced))

        missing_seeds = await self.missing_seeds(step.keys, step.context.s3_client, step.reset)
        if missing_seeds:
            self._record_missing_seeds(step, missing_seeds)
            return NodeResult({}, missing_seeds=tuple(missing_seeds))

        inputs = NodeInputs(
            step.context,
            step.cadence,
            step.station_weather,
            step.reset,
            same_step_keys={raster: produced[raster] for raster in self.same_step_rasters},
            previous_step_keys={
                raster: step.keys.previous_step_key(raster)
                for raster in self.previous_step_inputs_for(step.reset)
            },
            latest_daily_keys={
                raster: step.keys.latest_daily_key(raster) for raster in self.latest_daily_rasters
            },
        )
        step.context.manifest.record_seed_rasters(
            {**inputs.previous_step_keys, **inputs.latest_daily_keys}
        )
        return NodeResult(await self.produce(inputs))

    def _record_missing_seeds(self, step: StepRun, missing_seeds: Sequence[str]) -> None:
        """Record missing seeds as the run's failure, so it isn't reported a success."""
        context = step.context
        message = (
            f"Missing {step.keys.seed_run_type.value} seed rasters for {self.name} in the "
            f"{step.cadence.name} run at {context.datetime_to_process.isoformat()}: "
            f"{', '.join(missing_seeds)}"
        )
        # the first failure is kept, so a node that failed earlier stays the run's failed step
        context.manifest.record_failure(SEED_CHECK_STEP, RuntimeError(message))
        logger.warning("Skipping %s: %s", self.name, message)

    @abstractmethod
    async def produce(self, inputs: NodeInputs) -> RasterKeys:
        """Produce the node's rasters, returning the S3 key of each it wrote."""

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
        # it reads only its own previous value, and only when it can be reset from stations
        # instead, for when there's none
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

    async def missing_seeds(
        self, step_keys: "StepKeys", s3_client: S3Client, reset: bool
    ) -> list[str]:
        """
        Its previous step and latest daily inputs that don't exist.

        :return: ``raster=key`` of each missing seed
        """
        seed_keys = {
            raster: step_keys.previous_step_key(raster)
            for raster in self.previous_step_inputs_for(reset)
        } | {raster: step_keys.latest_daily_key(raster) for raster in self.latest_daily_rasters}
        return [
            f"{raster.value}={key}"
            for raster, key in seed_keys.items()
            if not await s3_client.all_objects_exist(key)
        ]
