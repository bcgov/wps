"""
The kinds of node the raster graphs are made of, one module each, holding everything the node does:
what it reads and writes, and how it produces its rasters. A node names the keys it writes with
the addresser, the same functions the graph's walk plans them with (``target.output_key``), so
a run writes where ``describe`` says it will.
"""

from wps_sfms.raster_graph.nodes.danger_rating import DangerRating
from wps_sfms.raster_graph.nodes.fbp import PrimaryFBP
from wps_sfms.raster_graph.nodes.fmc import FoliarMoistureContent
from wps_sfms.raster_graph.nodes.fwi import FWIEquation, StationReset
from wps_sfms.raster_graph.nodes.ignition_probability import IgnitionProbability
from wps_sfms.raster_graph.nodes.temporal_fuel import TemporalFuel
from wps_sfms.raster_graph.nodes.weather import Weather

__all__ = [
    "DangerRating",
    "FWIEquation",
    "FoliarMoistureContent",
    "IgnitionProbability",
    "PrimaryFBP",
    "StationReset",
    "TemporalFuel",
    "Weather",
]
