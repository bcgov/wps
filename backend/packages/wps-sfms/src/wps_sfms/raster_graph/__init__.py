"""
The SFMS raster graphs: every raster one cadence's run produces, the order the nodes run in, and
the inputs each node depends on.

A node declares its inputs by the step they come from:

- ``same_step_inputs``: written by an earlier node in the step being calculated, named as that
  node's outputs, so ISI reads ``ffmc.outputs(FWIParameter.FFMC)``, the FFMC just calculated
- ``previous_step_inputs``: its own rasters at the cadence's previous step, so daily FFMC reads
  yesterday's FFMC and hourly FFMC the last hour's (``target.previous_step_key``)
- ``latest_daily_inputs``: outputs of a node of the daily graph, whatever the graph's cadence, so
  hourly FWI reads ``bui.outputs(FWIParameter.BUI)``, today's daily BUI from 20:00 UTC and
  yesterday's before (``target.latest_daily_key``)

A node with none of these depends on no other node or step: it's made from station observations
and static rasters only. Previous step and latest daily inputs are the step's seeds. They're
actuals, or forecasts for a forecast past its first day (``target.seed_run_type``). A node
that reads its previous value can instead be reset from station observations, when there's no
previous value or it needs correcting; it then has no previous step inputs.

A node checks it fits in its graph when the graph is defined: its inputs are ones it can have,
written by the nodes before it (``Node.check``). Before a step runs it's planned against what
exists in S3 (``RasterGraph.plan``): a node with a missing seed is skipped, and so are the nodes
that read it. Executing the plan runs the rest, with nothing left to decide.

A graph has no time in it. A ``Target`` names a step and how it's run: its datetime, run type,
the actual date a forecast is calculated forward from, and whether it's reset. ``RasterGraph.walk``
goes through a target's nodes in order with the keys each reads and writes, so a job can check
which rasters exist before running anything. ``RasterGraph.execute`` runs a plan for a run
(``SFMSRunContext``) of its target, tracing what each node read and wrote in the run's manifest
(``SFMSRunManifest``) and writing it to the graph's cadence's folder. ``describe.py`` walks a target to print what it would read and write, for developers to
check a graph's order. The job decides which targets to run, such as the hourly catch-up window or
the forecast days in order.
"""

from wps_sfms.raster_graph.graph import GraphResult, RasterGraph, RunPlan
from wps_sfms.raster_graph.graphs import DAILY_GRAPH, HOURLY_GRAPH
from wps_sfms.raster_graph.target import Target
from wps_sfms.raster_graph.trace import SEED_CHECK_FAILURE
from wps_sfms.rasters import DerivedRaster, Raster, RasterKeys

__all__ = [
    "DAILY_GRAPH",
    "HOURLY_GRAPH",
    "SEED_CHECK_FAILURE",
    "DerivedRaster",
    "GraphResult",
    "Raster",
    "RasterGraph",
    "RasterKeys",
    "RunPlan",
    "Target",
]
