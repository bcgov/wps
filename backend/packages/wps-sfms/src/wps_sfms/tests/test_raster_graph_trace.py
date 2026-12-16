"""Tests for tracing a raster graph's run in its manifest."""

from unittest.mock import MagicMock

import pytest
from wps_shared.sfms.raster_addresser import FWIParameter, SFMSInterpolatedWeatherParameter

from wps_sfms.raster_graph import DAILY_GRAPH, SEED_CHECK_FAILURE, DerivedRaster, TargetKeys
from wps_sfms.raster_graph.node import NodeResult, PlannedNode, Produced
from wps_sfms.raster_graph.trace import trace_node
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.tests.run_test_utils import a_run

FMC_KEY = "sfms_ng/static/fmc/2025/07/04/fmc_20250704.tif"
FUEL_KEY = "sfms_ng/fuel/temporal/2025/07/04/2/fuel2025_07_04_2.tif"
YESTERDAYS_FFMC = "sfms_ng/actual/2025/07/03/ffmc_20250703.tif"


def a_daily_run() -> SFMSRunContext:
    return a_run(addresser=MagicMock(wraps=SFMSNGRasterAddresser()))


def daily_keys(run: SFMSRunContext) -> TargetKeys:
    return TargetKeys(DAILY_GRAPH.cadence, run.target, run.raster_addresser)


def planned(run: SFMSRunContext, name: str) -> PlannedNode:
    walked = DAILY_GRAPH.walk(run.target, run.raster_addresser)
    return next(p for p in walked if p.node.name == name)


def test_a_node_that_ran_traces_its_seeds_and_outputs():
    run = a_daily_run()
    ffmc_key = "sfms_ng/actual/2025/07/04/ffmc_20250704.tif"

    trace_node(
        run,
        daily_keys(run),
        planned(run, "ffmc"),
        NodeResult(Produced(written={FWIParameter.FFMC: ffmc_key})),
    )

    assert run.manifest.input.seed_rasters == {"ffmc": YESTERDAYS_FFMC}
    assert run.manifest.output.fwi == {"ffmc": ffmc_key}


def test_weather_is_traced_by_parameter():
    run = a_daily_run()
    temperature_key = "sfms_ng/actual/2025/07/04/temperature_20250704.tif"

    trace_node(
        run,
        daily_keys(run),
        planned(run, "weather"),
        NodeResult(Produced(written={SFMSInterpolatedWeatherParameter.TEMP: temperature_key})),
    )

    assert run.manifest.output.weather == {"temperature": temperature_key}


def test_a_built_fmc_raster_is_an_input_and_an_output_read_from_static_rasters():
    run = a_daily_run()

    trace_node(
        run,
        daily_keys(run),
        planned(run, "fmc"),
        NodeResult(Produced(written={DerivedRaster.FMC: FMC_KEY})),
    )

    traced = run.manifest
    assert traced.input.fmc_raster == FMC_KEY
    assert traced.output.fmc_raster == FMC_KEY
    assert traced.reused.fmc_raster is None
    assert traced.input.static_rasters == {
        "elevation": "sfms_ng/static/bc_elevation.tif",
        "latitude": "sfms_ng/static/latitude.tif",
        "longitude": "sfms_ng/static/longitude.tif",
    }


def test_a_reused_fmc_raster_is_an_input_but_not_an_output():
    run = a_daily_run()

    trace_node(
        run,
        daily_keys(run),
        planned(run, "fmc"),
        NodeResult(Produced(reused={DerivedRaster.FMC: FMC_KEY})),
    )

    traced = run.manifest
    assert traced.input.fmc_raster == FMC_KEY
    assert traced.output.fmc_raster is None
    assert traced.reused.fmc_raster == FMC_KEY
    # only a run that calculates FMC reads its static inputs
    assert traced.input.static_rasters == {}


def test_a_built_fuel_grid_is_an_input_and_an_output():
    run = a_daily_run()
    result = NodeResult(Produced(written={DerivedRaster.TEMPORAL_FUEL: FUEL_KEY}))

    trace_node(run, daily_keys(run), planned(run, "temporal_fuel"), result)

    traced = run.manifest
    assert traced.input.fuel_raster.temporal == FUEL_KEY
    assert traced.output.fuel_raster == FUEL_KEY
    assert traced.reused.fuel_raster is None


def test_a_reused_fuel_grid_is_an_input_but_not_an_output():
    run = a_daily_run()
    result = NodeResult(Produced(reused={DerivedRaster.TEMPORAL_FUEL: FUEL_KEY}))

    trace_node(run, daily_keys(run), planned(run, "temporal_fuel"), result)

    traced = run.manifest
    assert traced.input.fuel_raster.temporal == FUEL_KEY
    assert traced.output.fuel_raster is None
    assert traced.reused.fuel_raster == FUEL_KEY


def test_only_fmc_and_temporal_fuel_can_be_reused():
    run = a_daily_run()
    result = NodeResult(Produced(reused={FWIParameter.FFMC: "ffmc.tif"}))

    with pytest.raises(ValueError, match="ffmc reused ffmc, which isn't reusable"):
        trace_node(run, daily_keys(run), planned(run, "ffmc"), result)


def test_missing_seeds_are_the_runs_failure_and_nothing_is_read_or_written():
    run = a_daily_run()
    missing = (f"ffmc={YESTERDAYS_FFMC}",)

    trace_node(run, daily_keys(run), planned(run, "ffmc"), NodeResult(missing_seeds=missing))

    traced = run.manifest
    assert traced.status == "failed"
    assert traced.failed_step == SEED_CHECK_FAILURE
    assert f"ffmc={YESTERDAYS_FFMC}" in traced.failure_message
    assert traced.input.seed_rasters == {}
    assert traced.output.fwi == {}


def test_a_node_skipped_for_an_unproduced_input_traces_nothing():
    run = a_daily_run()

    trace_node(
        run,
        daily_keys(run),
        planned(run, "isi"),
        NodeResult(unproduced_inputs=(FWIParameter.FFMC,)),
    )

    traced = run.manifest
    assert traced.status == "running"
    assert traced.output.fwi == {}
