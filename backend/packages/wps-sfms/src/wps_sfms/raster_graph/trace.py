"""
Tracing a raster graph's run in its manifest. ``RasterGraph.execute`` traces each node once it's
run, so graph-level facts are recorded in one place: the seeds each node read, the rasters it
wrote or reused from an earlier run, and the seeds a skipped node was missing. What only a node's
step knows, such as the static and Julian date rasters it read, is recorded by that step.
"""

from wps_sfms.raster_graph.node import (
    DerivedRaster,
    NodeResult,
    PlannedNode,
    StepRun,
)

# the step a run's missing seeds are recorded under in its manifest, named when only FWI had seeds
SEED_CHECK_STEP = "fwi_seed_check"


def trace_node(step: StepRun, planned: PlannedNode, result: NodeResult) -> None:
    """
    Record what running a node read and wrote in the run's manifest: the seeds it read and the
    rasters it wrote, or the seeds it was missing as the run's failure.

    :param step: The step it ran in
    :param planned: The node, with the keys the graph's walk planned for it
    :param result: What running it produced, or why it was skipped
    """
    manifest = step.context.manifest
    if result.missing_seeds:
        message = (
            f"Missing {step.keys.seed_run_type.value} seed rasters for {planned.node.name} in the "
            f"{step.cadence.name} run at {step.context.datetime_to_process.isoformat()}: "
            f"{', '.join(result.missing_seeds)}"
        )
        # the first failure is kept, so a node that failed earlier stays the run's failed step
        manifest.record_failure(SEED_CHECK_STEP, RuntimeError(message))
    if result.skipped:
        return
    manifest.record_seed_rasters(planned.seed_keys)
    for raster, key in result.produced.written.items():
        match raster:
            case DerivedRaster.FMC:
                manifest.record_fmc_raster(key)
            case DerivedRaster.TEMPORAL_FUEL:
                manifest.record_temporal_fuel_raster(key)
            case DerivedRaster.DANGER_RATING:
                manifest.record_danger_rating_raster(key)
            case _:
                manifest.record_raster_output(raster, key)
    for raster, key in result.produced.reused.items():
        match raster:
            case DerivedRaster.FMC:
                manifest.record_reused_fmc_raster(key)
            case DerivedRaster.TEMPORAL_FUEL:
                manifest.record_reused_temporal_fuel_raster(key)
            case _:
                raise ValueError(f"{planned.node.name} reused {raster.value}, which isn't reusable")
