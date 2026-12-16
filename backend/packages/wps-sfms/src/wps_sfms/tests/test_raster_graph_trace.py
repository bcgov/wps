"""Tests for tracing a raster graph's run in its manifest."""

from unittest.mock import MagicMock

import pytest
from wps_shared.sfms.cadence import DAILY_CADENCE
from wps_shared.sfms.raster_addresser import FWIParameter, SFMSInterpolatedWeatherParameter

from wps_sfms.raster_graph import DAILY_GRAPH, SEED_CHECK_FAILURE, DerivedRaster, StepKeys
from wps_sfms.raster_graph.node import NodeResult, PlannedNode, Produced, StepContext
from wps_sfms.raster_graph.trace import trace_node
from wps_sfms.run_manifest import SFMSRunManifest
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.tests.run_test_utils import a_run

FMC_KEY = "sfms_ng/static/fmc/2025/07/04/fmc_20250704.tif"
FUEL_KEY = "sfms_ng/fuel/temporal/2025/07/04/2/fuel2025_07_04_2.tif"
YESTERDAYS_FFMC = "sfms_ng/actual/2025/07/03/ffmc_20250703.tif"


def a_step() -> StepContext:
    run = a_run(addresser=MagicMock(wraps=SFMSNGRasterAddresser()))
    return StepContext(run, DAILY_CADENCE, StepKeys.for_run(DAILY_GRAPH, run), (), reset=False)


def planned(step: StepContext, name: str) -> PlannedNode:
    return next(p for p in DAILY_GRAPH.walk(step.keys) if p.node.name == name)


def manifest(step: StepContext) -> SFMSRunManifest:
    return step.run_context.manifest


def test_a_node_that_ran_traces_its_seeds_and_outputs():
    step = a_step()
    ffmc_key = "sfms_ng/actual/2025/07/04/ffmc_20250704.tif"

    trace_node(
        step,
        planned(step, "ffmc"),
        NodeResult(Produced(written={FWIParameter.FFMC: ffmc_key})),
    )

    assert manifest(step).input.seed_rasters == {"ffmc": YESTERDAYS_FFMC}
    assert manifest(step).output.fwi == {"ffmc": ffmc_key}


def test_weather_is_traced_by_parameter():
    step = a_step()
    temperature_key = "sfms_ng/actual/2025/07/04/temperature_20250704.tif"

    trace_node(
        step,
        planned(step, "weather"),
        NodeResult(Produced(written={SFMSInterpolatedWeatherParameter.TEMP: temperature_key})),
    )

    assert manifest(step).output.weather == {"temperature": temperature_key}


def test_a_built_fmc_raster_is_an_input_and_an_output_read_from_static_rasters():
    step = a_step()

    trace_node(
        step, planned(step, "fmc"), NodeResult(Produced(written={DerivedRaster.FMC: FMC_KEY}))
    )

    traced = manifest(step)
    assert traced.input.fmc_raster == FMC_KEY
    assert traced.output.fmc_raster == FMC_KEY
    assert traced.reused.fmc_raster is None
    assert traced.input.static_rasters == {
        "elevation": "sfms_ng/static/bc_elevation.tif",
        "latitude": "sfms_ng/static/latitude.tif",
        "longitude": "sfms_ng/static/longitude.tif",
    }


def test_a_reused_fmc_raster_is_an_input_but_not_an_output():
    step = a_step()

    trace_node(
        step, planned(step, "fmc"), NodeResult(Produced(reused={DerivedRaster.FMC: FMC_KEY}))
    )

    traced = manifest(step)
    assert traced.input.fmc_raster == FMC_KEY
    assert traced.output.fmc_raster is None
    assert traced.reused.fmc_raster == FMC_KEY
    # only a run that calculates FMC reads its static inputs
    assert traced.input.static_rasters == {}


def test_a_built_fuel_grid_is_an_input_and_an_output():
    step = a_step()
    result = NodeResult(Produced(written={DerivedRaster.TEMPORAL_FUEL: FUEL_KEY}))

    trace_node(step, planned(step, "temporal_fuel"), result)

    traced = manifest(step)
    assert traced.input.fuel_raster.temporal == FUEL_KEY
    assert traced.output.fuel_raster == FUEL_KEY
    assert traced.reused.fuel_raster is None


def test_a_reused_fuel_grid_is_an_input_but_not_an_output():
    step = a_step()
    result = NodeResult(Produced(reused={DerivedRaster.TEMPORAL_FUEL: FUEL_KEY}))

    trace_node(step, planned(step, "temporal_fuel"), result)

    traced = manifest(step)
    assert traced.input.fuel_raster.temporal == FUEL_KEY
    assert traced.output.fuel_raster is None
    assert traced.reused.fuel_raster == FUEL_KEY


def test_only_fmc_and_temporal_fuel_can_be_reused():
    step = a_step()
    result = NodeResult(Produced(reused={FWIParameter.FFMC: "ffmc.tif"}))

    with pytest.raises(ValueError, match="ffmc reused ffmc, which isn't reusable"):
        trace_node(step, planned(step, "ffmc"), result)


def test_missing_seeds_are_the_runs_failure_and_nothing_is_read_or_written():
    step = a_step()
    missing = (f"ffmc={YESTERDAYS_FFMC}",)

    trace_node(step, planned(step, "ffmc"), NodeResult(missing_seeds=missing))

    traced = manifest(step)
    assert traced.status == "failed"
    assert traced.failed_step == SEED_CHECK_FAILURE
    assert f"ffmc={YESTERDAYS_FFMC}" in traced.failure_message
    assert traced.input.seed_rasters == {}
    assert traced.output.fwi == {}


def test_a_node_skipped_for_an_unproduced_input_traces_nothing():
    step = a_step()

    trace_node(step, planned(step, "isi"), NodeResult(unproduced_inputs=(FWIParameter.FFMC,)))

    traced = manifest(step)
    assert traced.status == "running"
    assert traced.output.fwi == {}
