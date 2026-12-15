"""
The SFMS raster graphs: every raster one cadence's run produces, the order the nodes run in, and
the inputs each node depends on.

A node declares its inputs by the step they come from:

- ``same_step_inputs``: written by an earlier node in the step being calculated, named as that
  node's outputs, so ISI reads ``ffmc.outputs(FFMC)``, the FFMC just calculated
- ``previous_step_inputs``: its own rasters at the cadence's previous step, so daily FFMC reads
  yesterday's FFMC and hourly FFMC the last hour's (``StepKeys.previous_step_key``)
- ``latest_daily_inputs``: outputs of a node of the daily graph, whatever the graph's cadence, so
  hourly FWI reads ``bui.outputs(BUI)``, today's daily BUI from 20:00 UTC and yesterday's before
  (``StepKeys.latest_daily_key``)

A node with none of these depends on no other node or step: it's made from station observations
and static rasters only. Previous step and latest daily inputs are the step's seeds. They're
actuals, or forecasts for a forecast past its first day (``StepKeys.for_run``). A node that reads
its previous value can instead be reset from station observations, when there's no previous value
or it needs correcting; it then has no previous step inputs.

Each node checks itself: when its graph is defined, that its inputs are ones it can have and are
written by the nodes before it (``Node.check``), and when a step runs, that its inputs exist
(``Node.run``). It records the seeds it reads in the run's manifest, or the seeds it's missing as
the run's failure. A node whose inputs don't exist is skipped, and so are the nodes that read it.

A graph is a definition with no time in it. ``raster_keys_for`` gives the keys a step at a given
time reads and writes, so a job can check what exists before running anything. ``walk`` goes down
a step's nodes in order with the keys each reads and writes, and a step is walked to run it
(``execute``) or to print what it would read and write, to debug (``describe``). What a run did
read and write is traced in its manifest (``SFMSRunManifest``). Which steps to run is the job's:
the hourly catch-up window, the forecast days in order.
"""

from wps_sfms.raster_graph.graph import GraphResult, RasterGraph, StepKeys
from wps_sfms.raster_graph.graphs import DAILY_GRAPH, HOURLY_GRAPH
from wps_sfms.raster_graph.node import DerivedRaster, Raster, RasterKeys
from wps_sfms.raster_graph.trace import SEED_CHECK_STEP

__all__ = [
    "DAILY_GRAPH",
    "HOURLY_GRAPH",
    "SEED_CHECK_STEP",
    "DerivedRaster",
    "GraphResult",
    "Raster",
    "RasterGraph",
    "RasterKeys",
    "StepKeys",
]
