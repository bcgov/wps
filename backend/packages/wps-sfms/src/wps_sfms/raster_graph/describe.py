"""
Describing a raster graph's target, for developers: each node in the order it runs, with the S3 keys
it's planned to read and write. Nothing is looked up in S3 or calculated.

    python -m wps_sfms.raster_graph.describe hourly 2026-08-17T21
    python -m wps_sfms.raster_graph.describe daily 2026-08-17 --reset
"""

import argparse
from datetime import UTC, datetime

from wps_shared.run_type import RunType

from wps_sfms.raster_graph.graph import RasterGraph
from wps_sfms.raster_graph.target import Target, seed_run_type
from wps_sfms.raster_graph.graphs import DAILY_GRAPH, HOURLY_GRAPH
from wps_sfms.raster_graph.node import PlannedKeys
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

DECIDED_WHEN_IT_RUNS = "decided when it runs"


def describe(graph: RasterGraph, target: Target, raster_addresser: SFMSNGRasterAddresser) -> str:
    """
    Walk ``target``'s step of ``graph``, listing each node with what it reads, from which step
    and, for the same step, which node writes it, and what it writes:

        isi
          reads  ffmc               same step (ffmc)           .../ffmc_20250704.tif
                 wind_speed         same step (weather)        .../wind_speed_20250704.tif
          writes isi                                           .../isi_20250704.tif
    """
    when = target.target_datetime.strftime("%Y-%m-%d %H:%M UTC")
    seeded_from = seed_run_type(graph.cadence, target)
    lines = [
        f"{graph.cadence.name} {target.run_type.value} for {when}, "
        f"seeded from {seeded_from.value}s"
        + (", reset from stations" if target.reset_from_stations else "")
    ]
    for planned in graph.walk(target, raster_addresser):
        lines.append("")
        lines.append(planned.node.name)
        reads = [
            *[
                (
                    node_output.raster.value,
                    f"same step ({node_output.node.name})",
                    planned.same_step_keys[node_output.raster] or DECIDED_WHEN_IT_RUNS,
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


def _rows(step: str, keys: PlannedKeys) -> list[tuple[str, str, str]]:
    return [(raster.value, step, key or DECIDED_WHEN_IT_RUNS) for raster, key in keys.items()]


def _line(label: str, row: tuple[str, str, str]) -> str:
    raster, step, key = row
    return f"  {label:<6} {raster:<18} {step:<26} {key}"


GRAPHS = {"daily": DAILY_GRAPH, "hourly": HOURLY_GRAPH}


def parse_target_datetime(value: str) -> datetime:
    """Parse a YYYY-MM-DD day or a YYYY-MM-DDTHH hour, in UTC."""
    for step_format in ("%Y-%m-%d", "%Y-%m-%dT%H"):
        try:
            return datetime.strptime(value, step_format).replace(tzinfo=UTC)
        except ValueError:
            pass
    raise argparse.ArgumentTypeError("step must use YYYY-MM-DD or YYYY-MM-DDTHH, in UTC")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Print the nodes a raster graph's step runs, in order, with the S3 keys "
        "each reads and writes."
    )
    parser.add_argument("graph", choices=GRAPHS)
    parser.add_argument(
        "step",
        type=parse_target_datetime,
        help="Day for the daily graph (YYYY-MM-DD, its 20:00 UTC step), hour for the hourly "
        "graph (YYYY-MM-DDTHH, in UTC)",
    )
    parser.add_argument(
        "--run-type",
        type=RunType,
        choices=list(RunType),
        default=RunType.ACTUAL,
        metavar="{actual,forecast}",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Reset the nodes that read their previous value from station observations",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    graph = GRAPHS[args.graph]
    target_datetime = (
        graph.cadence.step_for(args.step.date()) if graph is DAILY_GRAPH else args.step
    )
    target = Target(target_datetime, args.run_type, reset_from_stations=args.reset)
    print(describe(graph, target, SFMSNGRasterAddresser()))


if __name__ == "__main__":
    main()
