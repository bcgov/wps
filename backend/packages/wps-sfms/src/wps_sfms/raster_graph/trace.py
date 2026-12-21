"""
Tracing a raster graph's run in its manifest. ``RasterGraph.execute`` traces each node once it's
run: the seeds it read and the rasters it wrote or reused from an earlier run, and the static
rasters FMC is calculated from. Once every node has run, it records the plan's missing seeds as
the run's failure. Other nodes record what only they know, such as the static and Julian date
rasters they read.
"""

from wps_shared.sfms.cadence import Cadence

from wps_sfms.raster_graph.node import PlannedNode, Produced
from wps_sfms.raster_graph.target import seed_run_type
from wps_sfms.rasters import DerivedRaster
from wps_sfms.run_context import SFMSRunContext

# the manifest step missing seeds are recorded under; the name dates from when only FWI had seeds
SEED_CHECK_FAILURE = "fwi_seed_check"


def trace_node(
    run_context: SFMSRunContext, cadence: Cadence, planned: PlannedNode, produced: Produced
) -> None:
    """
    Record a node's run in the run's manifest: the seeds it read and the rasters it wrote or
    reused.

    :param run_context: The run it's part of, whose manifest it's recorded in
    :param cadence: The cadence of the graph it ran in
    :param planned: The node, with the keys the graph's plan gave it
    :param produced: The rasters it wrote or reused
    """
    manifest = run_context.manifest
    manifest.record_seed_rasters(planned.seed_keys)
    for raster, key in produced.written.items():
        match raster:
            case DerivedRaster.FMC:
                manifest.record_fmc_raster(key)
                # only a run that calculates FMC reads its static inputs
                addresser = run_context.raster_addresser
                manifest.record_fmc_static_inputs(
                    addresser.get_elevation_key(),
                    addresser.get_latitude_key(),
                    addresser.get_longitude_key(),
                )
            case DerivedRaster.TEMPORAL_FUEL:
                manifest.record_temporal_fuel_raster(key)
            case DerivedRaster.DANGER_RATING:
                manifest.record_danger_rating_raster(key)
            case _:
                manifest.record_raster_output(raster, key)
    for raster, key in produced.reused.items():
        match raster:
            case DerivedRaster.FMC:
                manifest.record_reused_fmc_raster(key)
            case DerivedRaster.TEMPORAL_FUEL:
                manifest.record_reused_temporal_fuel_raster(key)
            case _:
                raise ValueError(f"{planned.node.name} reused {raster.value}, which isn't reusable")


def trace_skipped(
    run_context: SFMSRunContext,
    cadence: Cadence,
    missing_seeds: tuple[str, ...],
    skipped_nodes: tuple[str, ...],
) -> None:
    """
    Record a plan's missing seeds as the run's failure, naming the nodes they skipped. Nothing is
    recorded when every seed exists.

    :param run_context: The run, whose manifest it's recorded in
    :param cadence: The cadence of the graph it ran in
    :param missing_seeds: ``raster=key`` of each seed that doesn't exist
    :param skipped_nodes: Names of the nodes that didn't run
    """
    if not missing_seeds:
        return
    target = run_context.target
    message = (
        f"Missing {seed_run_type(cadence, target).value} seed rasters in the {cadence.name} run "
        f"at {target.target_datetime.isoformat()}: {', '.join(missing_seeds)}. "
        f"Skipped {', '.join(skipped_nodes)}"
    )
    run_context.manifest.record_failure(SEED_CHECK_FAILURE, RuntimeError(message))
