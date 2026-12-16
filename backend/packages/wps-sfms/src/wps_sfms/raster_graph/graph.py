"""
A raster graph: one cadence's nodes in the order they run. Given a target, it walks the target's
step, with the S3 keys each node reads and writes, to describe it (``describe.py``) or to execute
a run of it.
"""

import logging
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from wps_shared.run_type import RunType
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.cadence import DAILY_CADENCE, Cadence
from wps_shared.sfms.raster_addresser import (
    FBPParameter,
    FWIParameter,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)
from wps_shared.utils.s3_client import S3Client

from wps_sfms.raster_graph.node import Node, PlannedNode
from wps_sfms.raster_graph.trace import trace_node
from wps_sfms.rasters import DerivedRaster, Raster, RasterKeys
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GraphResult:
    """What a step of a graph produced, and why anything wasn't."""

    keys: RasterKeys
    """S3 key of every raster the step produced or was given."""
    missing_seeds: tuple[str, ...] = ()
    """``raster=key`` of each seed that didn't exist."""
    skipped: tuple[str, ...] = ()
    """Names of the nodes that didn't run because an input didn't exist."""

    def keys_of[R: Raster](self, kind: type[R]) -> dict[R, S3Key]:
        """The keys of the step's rasters of one kind, e.g. its FWI indices."""
        return {raster: key for raster, key in self.keys.items() if isinstance(raster, kind)}


@dataclass(frozen=True)
class Target:
    """
    What a graph is asked to produce: the step at ``target_datetime``, of one run type, how
    it's seeded and whether it's reset. It names no graph: a graph is given one to walk it or
    execute a run of it.
    """

    target_datetime: datetime
    """UTC datetime of the step."""
    run_type: RunType
    """Run type of the rasters it writes."""
    seed_actual_date: date | None = None
    """For a forecast, the latest actual date it's calculated forward from."""
    reset: bool = False
    """Whether the nodes reading their previous value are calculated from the step's station
    observations instead."""


@dataclass(frozen=True)
class TargetKeys:
    """
    How a target's rasters are named at a cadence: the S3 key of each raster it writes, or reads
    from the previous or latest daily step. Naming them doesn't calculate anything, so jobs use
    them to check what exists before starting a run, e.g. which hours are already complete.
    """

    cadence: Cadence
    """The cadence of the graph the target's step is of."""
    target: Target
    raster_addresser: SFMSNGRasterAddresser

    @property
    def seed_run_type(self) -> RunType:
        """
        Run type of its seeds. Actuals seed from actuals. A forecast seeds from actuals when its
        previous step falls on its ``seed_actual_date``, so a forecast batch's first date starts
        from actuals and later dates from the forecast before them.
        """
        target = self.target
        previous_date = self.cadence.previous(target.target_datetime).date()
        if target.run_type == RunType.ACTUAL or previous_date == target.seed_actual_date:
            return RunType.ACTUAL
        return RunType.FORECAST

    def previous_step_key(self, raster: Raster) -> S3Key:
        """
        The key of ``raster`` at the graph cadence's previous step: yesterday's for the daily
        graph, the last hour's for the hourly graph.
        """
        previous = self.cadence.previous(self.target.target_datetime)
        return self.raster_addresser.get_raster_key(
            previous, self.seed_run_type, raster.value, self.cadence
        )

    def latest_daily_key(self, raster: Raster) -> S3Key:
        """
        The key of the latest daily ``raster`` at the step, whatever the graph's cadence:
        today's from 20:00 UTC, yesterday's before.
        """
        latest_daily = DAILY_CADENCE.step_at(self.target.target_datetime)
        return self.raster_addresser.get_raster_key(
            latest_daily, self.seed_run_type, raster.value, DAILY_CADENCE
        )

    def output_key(self, raster: Raster) -> S3Key:
        """
        The key the step writes ``raster`` to, from the addresser function its node writes with, so
        the plan and the run name it the same way.
        """
        addresser, target_datetime = self.raster_addresser, self.target.target_datetime
        run_type, cadence = self.target.run_type, self.cadence
        match raster:
            case SFMSInterpolatedWeatherParameter():
                return addresser.get_weather_key(target_datetime, raster, run_type, cadence)
            case FWIParameter():
                return addresser.get_index_key(target_datetime, raster, run_type, cadence)
            case FBPParameter():
                return addresser.get_fbp_key(target_datetime, raster, run_type)
            case DerivedRaster.DANGER_RATING:
                return addresser.get_danger_rating_key(target_datetime, run_type)
            case DerivedRaster.FMC:
                # FMC depends on the date alone, so it's shared by every run on the date
                return addresser.get_fmc_key(target_datetime.date())
            case DerivedRaster.TEMPORAL_FUEL:
                raise ValueError("temporal fuel's key is decided when it runs")

    def output_keys_for(self, rasters: Iterable[Raster]) -> dict[Raster, S3Key]:
        """The keys the step writes ``rasters`` to, e.g. ``graph.writes_of(FWIParameter)``."""
        return {raster: self.output_key(raster) for raster in rasters}

    async def is_complete(self, s3_client: S3Client, rasters: Iterable[Raster]) -> bool:
        """Whether every one of ``rasters`` the step writes exists."""
        return await s3_client.all_objects_exist(*self.output_keys_for(rasters).values())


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

    def walk(
        self, target: Target, raster_addresser: SFMSNGRasterAddresser
    ) -> Iterator[PlannedNode]:
        """
        Walk ``target``'s step of this graph: each node in the order it runs, with the S3 keys
        it's planned to read, by the step they come from, and to write. It looks nothing up in S3
        and calculates nothing.

        A run can differ from its plan: temporal fuel's key is decided when it runs, a node whose
        inputs don't exist writes nothing, and danger rating writes nothing when no station has
        one. The run's manifest records what it did.
        """
        keys = TargetKeys(self.cadence, target, raster_addresser)
        planned_keys: dict[Raster, S3Key | None] = {}
        for node in self.nodes:
            planned = PlannedNode(
                node,
                planned_same_step_keys={
                    raster: planned_keys[raster] for raster in node.same_step_rasters
                },
                previous_step_keys={
                    raster: keys.previous_step_key(raster)
                    for raster in node.previous_step_inputs_for(target.reset)
                },
                latest_daily_keys={
                    raster: keys.latest_daily_key(raster) for raster in node.latest_daily_rasters
                },
                output_keys={
                    raster: node.planned_output_key(raster, keys) for raster in node.writes
                },
                reset_from_stations=target.reset and node.resets_from_stations,
            )
            planned_keys.update(planned.output_keys)
            yield planned

    async def execute(
        self,
        context: SFMSRunContext,
        station_weather: Sequence[SFMSStationWeather],
        *,
        provided: RasterKeys | None = None,
    ) -> GraphResult:
        """
        Produce the run's target with this graph: walk it, produce each node whose inputs exist,
        trace each node in the run's manifest (``trace_node``), and write the manifest to this
        graph's cadence's folder, with the error if the run fails.

        :param context: The run, which tracks each node's jobs and records them in its manifest
        :param station_weather: The step's station observations
        :param provided: Rasters of the step that already exist, so the nodes that write them
            aren't run, e.g. an hour's weather from an earlier run
        :return: The keys of the step's rasters, and what was skipped
        """
        keys = TargetKeys(self.cadence, context.target, context.raster_addresser)
        produced_keys: dict[Raster, S3Key] = dict(provided or {})
        missing_seeds: list[str] = []
        skipped: list[str] = []
        try:
            for planned in self.walk(context.target, context.raster_addresser):
                node = planned.node
                if all(raster in produced_keys for raster in node.writes):
                    logger.info("Skipping %s: its rasters already exist", node.name)
                    continue
                result = await planned.run(context, self.cadence, station_weather, produced_keys)
                trace_node(context, keys, planned, result)
                if result.skipped:
                    skipped.append(node.name)
                    missing_seeds += result.missing_seeds
                produced_keys.update(result.keys)
        except Exception as error:
            # recorded under the run's name, e.g. daily_actuals, unless a node recorded it first
            step = f"{self.cadence.name}_{context.target.run_type.value}s"
            await context.write_manifest(self.cadence, error, step=step)
            raise
        await context.write_manifest(self.cadence)

        return GraphResult(
            produced_keys, missing_seeds=tuple(missing_seeds), skipped=tuple(skipped)
        )
