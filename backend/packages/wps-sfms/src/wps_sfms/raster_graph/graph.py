"""
A raster graph: one cadence's nodes in the order they run. Given a target, it walks the target's
step, with the S3 keys each node reads and writes, to describe it (``describe.py``) or to execute
a run of it.
"""

import logging
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.cadence import Cadence
from wps_shared.sfms.raster_addresser import S3Key

from wps_sfms.raster_graph.node import Node, PlannedNode
from wps_sfms.raster_graph.target import (
    Target,
    latest_daily_key,
    output_key,
    previous_step_key,
)
from wps_sfms.raster_graph.trace import trace_node
from wps_sfms.rasters import Raster, RasterKeys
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
class RasterGraph:
    """The nodes one cadence's run produces, in the order they run."""

    cadence: Cadence
    nodes: tuple[Node, ...]
    daily_graph: "RasterGraph | None" = None
    """The daily graph, for a graph with latest daily inputs."""

    def __post_init__(self):
        daily_nodes = self.daily_graph.nodes if self.daily_graph else ()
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
                reset_from_stations=target.reset_from_stations and node.can_reset_from_stations,
            )
            planned_keys.update(planned.output_keys)
            yield planned

    async def execute(
        self,
        run_context: SFMSRunContext,
        station_weather: Sequence[SFMSStationWeather],
        *,
        provided: RasterKeys | None = None,
    ) -> GraphResult:
        """
        Produce the run's target with this graph: walk it, produce each node whose inputs exist,
        trace each node in the run's manifest (``trace_node``), and write the manifest to this
        graph's cadence's folder, with the error if the run fails.

        :param run_context: The run, which tracks each node's jobs and records them in its manifest
        :param station_weather: The step's station observations
        :param provided: Rasters of the step that already exist, so the nodes that write them
            aren't run, e.g. an hour's weather from an earlier run
        :return: The keys of the step's rasters, and what was skipped
        """
        produced_keys: dict[Raster, S3Key] = dict(provided or {})
        missing_seeds: list[str] = []
        skipped: list[str] = []
        try:
            for planned in self.walk(run_context.target, run_context.raster_addresser):
                node = planned.node
                if all(raster in produced_keys for raster in node.writes):
                    logger.info("Skipping %s: its rasters already exist", node.name)
                    continue
                result = await planned.run(
                    run_context, self.cadence, station_weather, produced_keys
                )
                trace_node(run_context, self.cadence, planned, result)
                if result.skipped:
                    skipped.append(node.name)
                    missing_seeds += result.missing_seeds
                produced_keys.update(result.keys)
        except Exception as error:
            # recorded under the run's name, e.g. daily_actuals, unless a node recorded it first
            failed_step = f"{self.cadence.name}_{run_context.target.run_type.value}s"
            await run_context.write_manifest(self.cadence, error, failed_step=failed_step)
            raise
        await run_context.write_manifest(self.cadence)

        return GraphResult(
            produced_keys, missing_seeds=tuple(missing_seeds), skipped=tuple(skipped)
        )
