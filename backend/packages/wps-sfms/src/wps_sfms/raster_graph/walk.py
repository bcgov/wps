"""
One walk over a raster graph's step, and the three things done with it: tracing what each node
would read and write, executing the step, and printing it to debug.

The walk goes down the graph's nodes in the order they're listed, which the graph checks is an
order every node's same step inputs are written in before it reads them. For each node it gives
the S3 keys it's planned to read, by the step they come from, and to write. Nothing is looked up
in S3 or calculated, so a trace or a debug print of any step, past or future, is free.

Planned keys are what a step would read and write, not what a run did: temporal fuel's key is
decided when it runs, a node whose inputs don't exist writes nothing, and danger rating writes
nothing when no station has one. A run's manifest records what it did.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import S3Key

from wps_sfms.raster_graph.graph import GraphResult, RasterGraph, StepKeys
from wps_sfms.raster_graph.node import DerivedRaster, Node, Raster, RasterKeys, StepRun
from wps_sfms.run_context import SFMSRunContext

PlannedKeys = Mapping[Raster, S3Key | None]
"""S3 key of each raster, None when it's only decided when the node writing it runs."""


@dataclass(frozen=True)
class PlannedNode:
    """A node of a step, with the S3 keys it's planned to read and write."""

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


def walk(graph: RasterGraph, step_keys: StepKeys, reset: bool = False) -> Iterator[PlannedNode]:
    """
    Each node of one step of ``graph``, in the order it runs, with the keys it reads and writes.

    :param graph: The graph the step is of
    :param step_keys: The step's keys, from ``graph.raster_keys_for`` or ``StepKeys.for_run``
    :param reset: Whether nodes reading their previous value are reset from stations instead
    """
    planned_outputs: dict[Raster, S3Key | None] = {}
    for node in graph.nodes:
        planned = PlannedNode(
            node,
            same_step_keys={raster: planned_outputs[raster] for raster in node.same_step_rasters},
            previous_step_keys={
                raster: step_keys.previous_step_key(raster)
                for raster in node.previous_step_inputs_for(reset)
            },
            latest_daily_keys={
                raster: step_keys.latest_daily_key(raster) for raster in node.latest_daily_rasters
            },
            output_keys={raster: _planned_output_key(raster, step_keys) for raster in node.writes},
        )
        planned_outputs.update(planned.output_keys)
        yield planned


def _planned_output_key(raster: Raster, step_keys: StepKeys) -> S3Key | None:
    match raster:
        case DerivedRaster.FMC:
            # FMC depends on the date alone, so it's shared by every run on the date
            return step_keys.raster_addresser.get_fmc_key(step_keys.target_datetime.date())
        case DerivedRaster.TEMPORAL_FUEL:
            # a version of the date's fuel grid is reused, or the next version built
            return None
        case _:
            return step_keys.output_key(raster)


# tracing


def trace(graph: RasterGraph, step_keys: StepKeys, reset: bool = False) -> list[dict]:
    """
    What each node of a step would read and write, as JSON, e.g. to compare with a run's manifest.
    """
    return [
        {
            "node": planned.node.name,
            "reads": {
                "same_step": _values(planned.same_step_keys),
                "previous_step": _values(planned.previous_step_keys),
                "latest_daily": _values(planned.latest_daily_keys),
            },
            "writes": _values(planned.output_keys),
        }
        for planned in walk(graph, step_keys, reset)
    ]


def _values(keys: PlannedKeys) -> dict[str, S3Key | None]:
    return {raster.value: key for raster, key in keys.items()}


# executing


async def execute(
    graph: RasterGraph,
    context: SFMSRunContext,
    station_weather: Sequence[SFMSStationWeather],
    *,
    reset: bool = False,
    provided: RasterKeys | None = None,
) -> GraphResult:
    """
    Run one step of ``graph``: each node in turn, skipping a node whose rasters were provided.
    Each node checks its inputs exist and records what it reads (``Node.run``).

    :param graph: The graph the step is of
    :param context: The run, at the step's datetime
    :param station_weather: The step's station observations
    :param reset: Whether nodes reading their previous value are reset from stations instead
    :param provided: Rasters of the step that already exist, e.g. an hour's weather from an
        earlier run
    :return: The step's outputs, and what was skipped
    """
    step = StepRun(context, graph.cadence, StepKeys.for_run(graph, context), station_weather, reset)
    outputs: dict[Raster, S3Key] = dict(provided or {})
    missing_seeds: list[str] = []
    skipped: list[str] = []

    for planned in walk(graph, step.keys, reset):
        node = planned.node
        if all(raster in outputs for raster in node.writes):
            continue
        result = await node.run(step, outputs)
        if result.skipped:
            skipped.append(node.name)
            missing_seeds += result.missing_seeds
        outputs.update(result.outputs)

    return GraphResult(outputs, missing_seeds=tuple(missing_seeds), skipped=tuple(skipped))


# debug printing


def describe(graph: RasterGraph, step_keys: StepKeys, reset: bool = False) -> str:
    """
    A step's nodes in the order they run, each with what it reads, from which step and, for the
    same step, which node writes it, and what it writes:

        isi
          reads  ffmc               same step (ffmc)           .../ffmc_20250704.tif
                 wind_speed         same step (weather)        .../wind_speed_20250704.tif
          writes isi                                           .../isi_20250704.tif
    """
    when = step_keys.target_datetime.strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"{graph.cadence.name} {step_keys.run_type.value} step at {when}, "
        f"seeded from {step_keys.seed_run_type.value}s" + (", reset from stations" if reset else "")
    ]
    for planned in walk(graph, step_keys, reset):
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


_DECIDED_WHEN_IT_RUNS = "decided when it runs"


def _rows(step: str, keys: PlannedKeys) -> list[tuple[str, str, str]]:
    return [(raster.value, step, key or _DECIDED_WHEN_IT_RUNS) for raster, key in keys.items()]


def _line(label: str, row: tuple[str, str, str]) -> str:
    raster, step, key = row
    return f"  {label:<6} {raster:<18} {step:<26} {key}"
