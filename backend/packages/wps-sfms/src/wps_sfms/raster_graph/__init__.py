"""
The SFMS raster graphs: every raster one cadence's run produces, the order the nodes run in, and
the inputs each node depends on.

A node declares its inputs by the step they come from:

- ``same_step_inputs``: written by an earlier node in the step being calculated, named as that
  node's outputs, so ISI reads ``ffmc.outputs(FWIParameter.FFMC)``, the FFMC just calculated
- ``previous_step_inputs``: its own rasters at the cadence's previous step, so daily FFMC reads
  yesterday's FFMC and hourly FFMC the last hour's (``StepKeys.previous_step_key``)
- ``latest_daily_inputs``: outputs of a node of the daily graph, whatever the graph's cadence, so
  hourly FWI reads ``bui.outputs(FWIParameter.BUI)``, today's daily BUI from 20:00 UTC and
  yesterday's before (``StepKeys.latest_daily_key``)

A node with none of these depends on no other node or step: it's made from station observations
and static rasters only. Previous step and latest daily inputs are the step's seeds. They're
actuals, or forecasts for a forecast past its first day (``StepKeys.for_run``). A node that reads
its previous value can instead be reset from station observations, when there's no previous value
or it needs correcting; it then has no previous step inputs.

A node checks it fits in its graph when the graph is defined: its inputs are ones it can have,
written by the nodes before it (``Node.check``). When a step runs, a node whose inputs don't exist
is skipped (``PlannedNode.run``), and so are the nodes that read it.

A graph has no time in it. ``raster_keys_for`` gives the keys a step at a given time reads and
writes, so a job can check what exists before running anything. ``walk`` goes through a step's
nodes in order with the keys each reads and writes. ``execute`` walks a step to run it, tracing
what each node read and wrote in the run's manifest (``SFMSRunManifest``). ``describe.py`` walks
a step to print what it would read and write, for developers to check a graph's order. The job
decides which steps to run, such as the hourly catch-up window or the forecast days in order.
"""

from wps_sfms.raster_graph.graph import GraphResult, RasterGraph, StepKeys
from wps_sfms.raster_graph.graphs import DAILY_GRAPH, HOURLY_GRAPH
from wps_sfms.raster_graph.node import DerivedRaster, Raster, RasterKeys
from wps_sfms.raster_graph.trace import SEED_CHECK_FAILURE

__all__ = [
    "DAILY_GRAPH",
    "HOURLY_GRAPH",
    "SEED_CHECK_FAILURE",
    "DerivedRaster",
    "GraphResult",
    "Raster",
    "RasterGraph",
    "RasterKeys",
    "StepKeys",
]
