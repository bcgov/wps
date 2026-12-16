"""Tests for walking a raster graph's target."""

from datetime import datetime, timezone

from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.raster_graph import DAILY_GRAPH, HOURLY_GRAPH, DerivedRaster, Target
from wps_sfms.raster_graph.describe import describe
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

ADDRESSER = SFMSNGRasterAddresser()
DAILY_TARGET = Target(datetime(2025, 7, 4, 20, tzinfo=timezone.utc), RunType.ACTUAL)
HOURLY_TARGET = Target(datetime(2025, 7, 4, 21, tzinfo=timezone.utc), RunType.ACTUAL)


def planned(graph, target, name):
    return next(p for p in graph.walk(target, ADDRESSER) if p.node.name == name)


def test_a_node_reads_the_keys_the_earlier_nodes_are_planned_to_write():
    ffmc = planned(DAILY_GRAPH, DAILY_TARGET, "ffmc")
    fbp = planned(DAILY_GRAPH, DAILY_TARGET, "primary_fbp")

    assert fbp.planned_same_step_keys[FWIParameter.FFMC] == ffmc.output_keys[FWIParameter.FFMC]
    # temporal fuel's version is only decided when it runs
    assert fbp.planned_same_step_keys[DerivedRaster.TEMPORAL_FUEL] is None


def test_a_reset_node_reads_no_previous_value():
    target = Target(HOURLY_TARGET.target_datetime, RunType.ACTUAL, reset=True)

    assert planned(HOURLY_GRAPH, target, "ffmc").previous_step_keys == {}


def test_a_description_lists_each_node_with_its_reads_and_writes():
    description = describe(HOURLY_GRAPH, HOURLY_TARGET, ADDRESSER)

    assert description.splitlines()[0] == (
        "hourly actual for 2025-07-04 21:00 UTC, seeded from actuals"
    )
    fwi = description.split("\n\n")[-1]
    assert fwi.splitlines() == [
        "fwi",
        "  reads  isi                same step (isi)            "
        "sfms_ng/actual/hourly/2025/07/04/21/isi_2025070421.tif",
        "         bui                latest daily               "
        "sfms_ng/actual/2025/07/04/bui_20250704.tif",
        "  writes fwi                                           "
        "sfms_ng/actual/hourly/2025/07/04/21/fwi_2025070421.tif",
    ]
