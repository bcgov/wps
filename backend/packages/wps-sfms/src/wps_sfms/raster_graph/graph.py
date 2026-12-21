"""
A raster graph: one cadence's nodes in the order they run. Given a target, it walks the target's
step, with the S3 keys each node reads and writes, to describe it (``describe.py``), or plans it
against what exists in S3 so a run of the plan can be executed.
"""

import logging
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.cadence import Cadence
from wps_shared.sfms.raster_addresser import S3Key
from wps_shared.utils.s3_client import S3Client

from wps_sfms.raster_graph.node import Node, PlannedNode
from wps_sfms.raster_graph.target import (
    Target,
    latest_daily_key,
    output_key,
    previous_step_key,
)
from wps_sfms.raster_graph.trace import trace_node, trace_skipped
from wps_sfms.rasters import Raster, RasterKeys
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunPlan:
    """
    A target's step of a graph, planned against what exists in S3: the nodes that will run, each
    with every input it reads, and the nodes that won't. Executing it decides nothing more.
    """

    target: Target
    runnable: tuple[PlannedNode, ...]
    """The nodes to run, in order. Every seed they read exists, and every same step input is
    written by a node before them or provided."""
    provided: RasterKeys = field(default_factory=dict)
    """Rasters of the step that already exist, so the nodes that write them aren't run."""
    missing_seeds: tuple[str, ...] = ()
    """``raster=key`` of each seed that doesn't exist."""
    skipped_nodes: tuple[str, ...] = ()
    """Names of the nodes that won't run: they read a missing seed, or a raster a skipped node
    would have written."""


@dataclass(frozen=True)
class GraphResult:
    """What a step of a graph produced."""

    keys: RasterKeys
    """S3 key of every raster the step produced or was given."""

    def keys_of[R: Raster](self, kind: type[R]) -> dict[R, S3Key]:
        """The keys of the step's rasters of one kind, e.g. its FWI indices."""
        return {raster: key for raster, key in self.keys.items() if isinstance(raster, kind)}


@dataclass(frozen=True)
class RasterGraph:
    """The nodes one cadence's run produces, in the order they run."""

    cadence: Cadence
    nodes: tuple[Node, ...]
    daily_graph: "RasterGraph | None" = None
    """The daily graph, for a graph with latest daily inputs. It's only used to check those inputs
    are outputs of daily nodes: their keys are named by ``target.latest_daily_key``."""

    def __post_init__(self):
        daily_nodes = self.daily_graph.nodes if self.daily_graph else ()
        for position, node in enumerate(self.nodes):
            node.check(earlier=self.nodes[:position], daily_nodes=daily_nodes)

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
        cadence = self.cadence
        planned_keys: dict[Raster, S3Key | None] = {}
        for node in self.nodes:
            planned = PlannedNode(
                node,
                same_step_keys={raster: planned_keys[raster] for raster in node.same_step_rasters},
                previous_step_keys={
                    raster: previous_step_key(cadence, target, raster_addresser, raster)
                    for raster in node.previous_step_inputs_for(target.reset_from_stations)
                },
                latest_daily_keys={
                    raster: latest_daily_key(cadence, target, raster_addresser, raster)
                    for raster in node.latest_daily_rasters
                },
                output_keys={
                    raster: output_key(cadence, target, raster_addresser, raster)
                    for raster in node.writes
                },
            )
            planned_keys.update(planned.output_keys)
            yield planned

    async def plan(
        self,
        target: Target,
        raster_addresser: SFMSNGRasterAddresser,
        s3_client: S3Client,
        *,
        provided: RasterKeys | None = None,
    ) -> RunPlan:
        """
        Plan ``target``'s step against what exists in S3: a node runs when every seed it reads
        exists and no node before it that writes one of its inputs was skipped.

        :param target: The step to plan
        :param raster_addresser: Addresser naming the step's keys
        :param s3_client: Client the seeds are looked up with
        :param provided: Rasters of the step that already exist, so the nodes that write them
            aren't run, e.g. an hour's weather from an earlier run
        """
        provided = dict(provided or {})
        runnable: list[PlannedNode] = []
        missing_seeds: list[str] = []
        skipped_nodes: list[str] = []
        # what the skipped nodes would have written
        unavailable: set[Raster] = set()
        for planned in self.walk(target, raster_addresser):
            node = planned.node
            if all(raster in provided for raster in node.writes):
                continue
            node_missing_seeds = await planned.find_missing_seeds(s3_client)
            unavailable_inputs = [r for r in node.same_step_rasters if r in unavailable]
            if node_missing_seeds or unavailable_inputs:
                logger.warning(
                    "Skipping %s: missing seeds %s, unavailable inputs %s",
                    node.name,
                    ", ".join(node_missing_seeds) or "none",
                    ", ".join(raster.value for raster in unavailable_inputs) or "none",
                )
                missing_seeds += node_missing_seeds
                skipped_nodes.append(node.name)
                unavailable.update(node.writes)
            else:
                runnable.append(planned)
        return RunPlan(
            target,
            tuple(runnable),
            provided,
            missing_seeds=tuple(missing_seeds),
            skipped_nodes=tuple(skipped_nodes),
        )

    async def execute(
        self,
        run_context: SFMSRunContext,
        plan: RunPlan,
        station_weather: Sequence[SFMSStationWeather],
    ) -> GraphResult:
        """
        Run a plan's nodes in order, trace each in the run's manifest (``trace_node``), and write
        the manifest to this graph's cadence's folder, with the error if the run fails. The plan
        has already decided what runs, so a node failing is the only way a run stops early.

        :param run_context: The run of the plan's target, which tracks each node's jobs and
            records them in its manifest
        :param plan: What runs, from ``plan``
        :param station_weather: The step's station observations
        :return: The keys of the step's rasters
        """
        produced_keys: dict[Raster, S3Key] = dict(plan.provided)
        addresser = run_context.raster_addresser
        try:
            for planned in plan.runnable:
                node = planned.node
                # same step keys as they were produced: temporal fuel's is only known once it's run
                read_keys = {
                    **planned.seed_keys,
                    **{raster: produced_keys[raster] for raster in node.same_step_rasters},
                }
                reads = {raster: addresser.gdal_path(key) for raster, key in read_keys.items()}
                writes = {raster: key for raster, key in planned.output_keys.items() if key}
                produced = await node.produce(run_context, reads, writes, station_weather)
                trace_node(run_context, self.cadence, planned, produced)
                produced_keys.update(produced.keys)
        except Exception as error:
            # recorded under the run's name, e.g. daily_actuals, unless a node recorded it first
            failed_step = f"{self.cadence.name}_{run_context.target.run_type.value}s"
            await run_context.write_manifest(self.cadence, error, failed_step=failed_step)
            raise
        trace_skipped(run_context, self.cadence, plan.missing_seeds, plan.skipped_nodes)
        await run_context.write_manifest(self.cadence)
        return GraphResult(produced_keys)
