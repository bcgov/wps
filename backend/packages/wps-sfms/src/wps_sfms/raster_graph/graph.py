"""
A raster graph: one cadence's nodes in the order they run, and the S3 keys a step of it reads and
writes. A step is walked to execute or describe it.
"""

import logging
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime

from wps_shared.run_type import RunType
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.cadence import DAILY_CADENCE, Cadence
from wps_shared.sfms.raster_addresser import (
    S3Key,
)
from wps_shared.utils.s3_client import S3Client

from wps_sfms.raster_graph.node import (
    Node,
    PlannedKeys,
    PlannedNode,
    Raster,
    RasterKeys,
    StepRun,
)
from wps_sfms.raster_graph.trace import trace_node
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GraphResult:
    """What a step of a graph produced, and why anything wasn't."""

    outputs: RasterKeys
    """S3 key of every raster the step produced or was given."""
    missing_seeds: tuple[str, ...] = ()
    """``raster=key`` of each seed that didn't exist."""
    skipped: tuple[str, ...] = ()
    """Names of the nodes that didn't run because an input didn't exist."""

    def outputs_of[R: Raster](self, kind: type[R]) -> dict[R, S3Key]:
        """The step's outputs of one kind, e.g. its FWI indices."""
        return {raster: key for raster, key in self.outputs.items() if isinstance(raster, kind)}


@dataclass(frozen=True)
class StepKeys:
    """
    The S3 keys of the rasters one step of a graph reads from other steps (its seeds) and writes.
    Building it doesn't calculate anything, so jobs use it to check what exists before starting
    a run, e.g. which hours are already complete, or whether the daily BUI is there yet.
    """

    graph: "RasterGraph"
    target_datetime: datetime
    """UTC datetime of the step."""
    run_type: RunType
    """Run type of the rasters the step writes."""
    raster_addresser: SFMSNGRasterAddresser
    seed_run_type: RunType
    """Run type of its seeds: a forecast's first day reads actuals."""

    @classmethod
    def for_run(cls, graph: "RasterGraph", context: SFMSRunContext) -> "StepKeys":
        """
        The keys a run's step of ``graph`` reads and writes. Its seeds are actuals when the
        previous step falls on the run's ``seed_actual_date``, and forecasts otherwise: an actual
        run and the first forecast date start from actuals, later forecast dates from the
        forecast before them.
        """
        target_datetime = context.datetime_to_process
        previous_datetime = graph.cadence.previous(target_datetime)
        seed_run_type = (
            RunType.ACTUAL
            if previous_datetime.date() == context.seed_actual_date
            else RunType.FORECAST
        )
        return cls(
            graph, target_datetime, context.run_type, context.raster_addresser, seed_run_type
        )

    def previous_step_key(self, raster: Raster) -> S3Key:
        """
        The key of ``raster`` at the graph cadence's previous step: yesterday's for the daily
        graph, the last hour's for the hourly graph.
        """
        previous = self.graph.cadence.previous(self.target_datetime)
        return self.raster_addresser.get_raster_key(
            previous, self.seed_run_type, raster.value, self.graph.cadence
        )

    def latest_daily_key(self, raster: Raster) -> S3Key:
        """
        The key of the latest daily ``raster`` at the step, whatever the graph's cadence:
        today's from 20:00 UTC, yesterday's before.
        """
        latest_daily = DAILY_CADENCE.step_at(self.target_datetime)
        return self.raster_addresser.get_raster_key(
            latest_daily, self.seed_run_type, raster.value, DAILY_CADENCE
        )

    def previous_step_keys(self) -> dict[Raster, S3Key]:
        """The keys of every node's previous step inputs."""
        return {
            raster: self.previous_step_key(raster) for raster in self.graph.previous_step_inputs
        }

    def latest_daily_keys(self) -> dict[Raster, S3Key]:
        """The keys of every node's latest daily inputs, e.g. the daily BUI hourly FWI reads."""
        return {raster: self.latest_daily_key(raster) for raster in self.graph.latest_daily_inputs}

    def seed_keys(self) -> dict[Raster, S3Key]:
        """The keys of every node's seeds: its previous step and latest daily inputs."""
        return self.previous_step_keys() | self.latest_daily_keys()

    async def missing_seeds(self, s3_client: S3Client) -> list[str]:
        """
        The seeds that don't exist.

        :param s3_client: Client the seeds are looked up with
        :return: ``raster=key`` for each missing seed, empty when all exist
        """
        return [
            f"{raster.value}={key}"
            for raster, key in self.seed_keys().items()
            if not await s3_client.all_objects_exist(key)
        ]

    def output_key(self, raster: Raster) -> S3Key:
        """The key the step writes ``raster`` to."""
        return self.raster_addresser.get_raster_key(
            self.target_datetime, self.run_type, raster.value, self.graph.cadence
        )

    def output_keys(self, rasters: Iterable[Raster]) -> dict[Raster, S3Key]:
        """The keys the step writes ``rasters`` to, e.g. ``graph.writes_of(FWIParameter)``."""
        return {raster: self.output_key(raster) for raster in rasters}

    async def is_complete(self, s3_client: S3Client, rasters: Iterable[Raster]) -> bool:
        """Whether every one of ``rasters`` the step writes exists."""
        return await s3_client.all_objects_exist(*self.output_keys(rasters).values())


@dataclass(frozen=True)
class RasterGraph:
    """The nodes one cadence's run produces, in the order they run."""

    cadence: Cadence
    nodes: tuple[Node, ...]
    daily: "RasterGraph | None" = None
    """The daily graph, for a graph with latest daily inputs."""

    def __post_init__(self):
        daily_nodes = self.daily.nodes if self.daily else ()
        for position, node in enumerate(self.nodes):
            node.check(earlier=self.nodes[:position], daily_nodes=daily_nodes)

    def node(self, name: str) -> Node:
        for node in self.nodes:
            if node.name == name:
                return node
        raise KeyError(name)

    def writes_of[R: Raster](self, kind: type[R]) -> tuple[R, ...]:
        """The rasters of one kind the graph writes, e.g. its FWI indices."""
        return tuple(
            raster for node in self.nodes for raster in node.writes if isinstance(raster, kind)
        )

    @property
    def previous_step_inputs(self) -> tuple[Raster, ...]:
        """Every node's previous step inputs, e.g. the daily FFMC, DMC and DC."""
        return tuple(raster for node in self.nodes for raster in node.previous_step_inputs)

    @property
    def latest_daily_inputs(self) -> tuple[Raster, ...]:
        """Every node's latest daily inputs, e.g. the daily BUI hourly FWI reads."""
        return tuple(
            dict.fromkeys(raster for node in self.nodes for raster in node.latest_daily_rasters)
        )

    def raster_keys_for(
        self,
        target_datetime: datetime,
        run_type: RunType,
        raster_addresser: SFMSNGRasterAddresser,
        seed_run_type: RunType | None = None,
    ) -> StepKeys:
        """
        The keys of the rasters this graph reads from other steps (seeds) and writes for one step
        at ``target_datetime``. Building it doesn't calculate anything, so jobs use it to check
        what exists before starting a run.

        :param target_datetime: UTC datetime of the step
        :param run_type: Run type of the rasters the step writes
        :param raster_addresser: Addresser naming the step's keys
        :param seed_run_type: Run type of the seeds, when not ``run_type``
        :return: The step's raster keys
        """
        return StepKeys(
            self, target_datetime, run_type, raster_addresser, seed_run_type or run_type
        )

    def walk(self, step_keys: StepKeys, reset: bool = False) -> Iterator[PlannedNode]:
        """
        Walk one step of the graph: each node in the order it runs, with the S3 keys it's planned
        to read, by the step they come from, and to write. Nothing is looked up in S3 or
        calculated. Executing and describing a step are each a walk.

        Planned keys are what a step would read and write, not what a run did: temporal fuel's
        key is decided when it runs, a node whose inputs don't exist writes nothing, and danger
        rating writes nothing when no station has one. A run's manifest records what it did.

        :param step_keys: The step's keys, from ``raster_keys_for`` or ``StepKeys.for_run``
        :param reset: Whether nodes reading their previous value are reset from stations instead
        """
        planned_outputs: dict[Raster, S3Key | None] = {}
        for node in self.nodes:
            planned = PlannedNode(
                node,
                same_step_keys={
                    raster: planned_outputs[raster] for raster in node.same_step_rasters
                },
                previous_step_keys={
                    raster: step_keys.previous_step_key(raster)
                    for raster in node.previous_step_inputs_for(reset)
                },
                latest_daily_keys={
                    raster: step_keys.latest_daily_key(raster)
                    for raster in node.latest_daily_rasters
                },
                output_keys={
                    raster: node.planned_output_key(raster, step_keys) for raster in node.writes
                },
            )
            planned_outputs.update(planned.output_keys)
            yield planned

    async def execute(
        self,
        context: SFMSRunContext,
        station_weather: Sequence[SFMSStationWeather],
        *,
        reset: bool = False,
        provided: RasterKeys | None = None,
    ) -> GraphResult:
        """
        Run the run's step of the graph: walk it, producing each node whose inputs exist, and
        trace each node in the run's manifest: the seeds it read and the rasters it wrote, or the
        seeds it was missing as the run's failure.

        :param context: The run, which sets when the step is, tracks each node's jobs and
            records them in the run's manifest
        :param station_weather: The step's station observations
        :param reset: Reset the nodes that read their previous value from ``station_weather``
            instead. Daily runs reset FFMC, DMC and DC on April and May Mondays; hourly runs reset
            FFMC when there's no previous hour to calculate forward from.
        :param provided: Rasters of this step that already exist, so the nodes that write them
            aren't run, e.g. an hour's weather from an earlier run
        :return: The step's outputs, and what was skipped
        """
        step = StepRun(
            context, self.cadence, StepKeys.for_run(self, context), station_weather, reset
        )
        outputs: dict[Raster, S3Key] = dict(provided or {})
        missing_seeds: list[str] = []
        skipped: list[str] = []

        for planned in self.walk(step.keys, reset):
            node = planned.node
            if all(raster in outputs for raster in node.writes):
                logger.info("Skipping %s: its rasters already exist", node.name)
                continue
            result = await planned.run(step, outputs)
            trace_node(step, planned, result)
            if result.skipped:
                skipped.append(node.name)
                missing_seeds += result.missing_seeds
            outputs.update(result.outputs)

        return GraphResult(outputs, missing_seeds=tuple(missing_seeds), skipped=tuple(skipped))

    def describe(self, step_keys: StepKeys, reset: bool = False) -> str:
        """
        Walk one step, printing each node with what it reads, from which step and, for the same
        step, which node writes it, and what it writes:

            isi
              reads  ffmc               same step (ffmc)           .../ffmc_20250704.tif
                     wind_speed         same step (weather)        .../wind_speed_20250704.tif
              writes isi                                           .../isi_20250704.tif
        """
        when = step_keys.target_datetime.strftime("%Y-%m-%d %H:%M UTC")
        lines = [
            f"{self.cadence.name} {step_keys.run_type.value} step at {when}, "
            f"seeded from {step_keys.seed_run_type.value}s"
            + (", reset from stations" if reset else "")
        ]
        for planned in self.walk(step_keys, reset):
            lines.append("")
            lines.append(planned.node.name)
            reads = [
                *[
                    (
                        node_output.raster.value,
                        f"same step ({node_output.node.name})",
                        planned.same_step_keys[node_output.raster] or _DECIDED_WHEN_IT_RUNS,
                    )
                    for node_output in planned.node.same_step_inputs
                ],
                *_rows("previous step", planned.previous_step_keys),
                *_rows("latest daily", planned.latest_daily_keys),
            ]
            if not reads:
                lines.append("  reads  nothing")
            for index, row in enumerate(reads):
                lines.append(_line("reads" if index == 0 else "", row))
            for index, row in enumerate(_rows("", planned.output_keys)):
                lines.append(_line("writes" if index == 0 else "", row))
        return "\n".join(lines)


# formatting a walk

_DECIDED_WHEN_IT_RUNS = "decided when it runs"


def _rows(step: str, keys: PlannedKeys) -> list[tuple[str, str, str]]:
    return [(raster.value, step, key or _DECIDED_WHEN_IT_RUNS) for raster, key in keys.items()]


def _line(label: str, row: tuple[str, str, str]) -> str:
    raster, step, key = row
    return f"  {label:<6} {raster:<18} {step:<26} {key}"
