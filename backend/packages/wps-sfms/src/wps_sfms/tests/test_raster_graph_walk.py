"""Tests for walking a raster graph's step."""

from datetime import datetime, timezone

import pytest
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.raster_graph import DAILY_GRAPH, HOURLY_GRAPH, DerivedRaster
from wps_sfms.raster_graph.describe import describe
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

DAILY_STEP = DAILY_GRAPH.step_keys_for(
    datetime(2025, 7, 4, 20, tzinfo=timezone.utc), RunType.ACTUAL, SFMSNGRasterAddresser()
)
HOURLY_STEP = HOURLY_GRAPH.step_keys_for(
    datetime(2025, 7, 4, 21, tzinfo=timezone.utc), RunType.ACTUAL, SFMSNGRasterAddresser()
)


def planned(graph, step_keys, name, reset=False):
    return next(p for p in graph.walk(step_keys, reset) if p.node.name == name)


def test_a_node_reads_the_keys_the_earlier_nodes_are_planned_to_write():
    ffmc = planned(DAILY_GRAPH, DAILY_STEP, "ffmc")
    fbp = planned(DAILY_GRAPH, DAILY_STEP, "primary_fbp")

    assert fbp.planned_same_step_keys[FWIParameter.FFMC] == ffmc.output_keys[FWIParameter.FFMC]
    # temporal fuel's version is only decided when it runs
    assert fbp.planned_same_step_keys[DerivedRaster.TEMPORAL_FUEL] is None


@pytest.mark.parametrize(
    "graph,step_keys", [(DAILY_GRAPH, DAILY_STEP), (HOURLY_GRAPH, HOURLY_STEP)]
)
def test_the_walks_seeds_are_the_steps_seeds(graph, step_keys):
    seeds = {}
    for node in graph.walk(step_keys):
        seeds.update(node.seed_keys)

    assert seeds == step_keys.seed_keys()


def test_a_reset_node_reads_no_previous_value():
    assert planned(HOURLY_GRAPH, HOURLY_STEP, "ffmc", reset=True).previous_step_keys == {}


def test_a_description_lists_each_node_with_its_reads_and_writes():
    description = describe(HOURLY_GRAPH, HOURLY_STEP)

    assert description.splitlines()[0] == (
        "hourly actual step at 2025-07-04 21:00 UTC, seeded from actuals"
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
