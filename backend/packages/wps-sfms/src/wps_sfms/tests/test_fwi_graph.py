"""Tests for the FWI graphs."""

import pytest
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.cadence import DAILY
from wps_sfms.fwi_graph import DAILY_FWI, HOURLY_FWI, FWIGraph, FWINode, StationReset
from wps_sfms.interpolation.field import build_ffmc_field
from wps_sfms.processors.fwi_calculators import (
    BUICalculator,
    FFMCCalculator,
    FWIFinalCalculator,
    ISICalculator,
)

FFMC_RESET = StationReset(SFMSRunLogJobName.FFMC_INTERPOLATION, build_ffmc_field)


@pytest.mark.parametrize(
    "graph,carried_forward",
    [
        (DAILY_FWI, (FWIParameter.FFMC, FWIParameter.DMC, FWIParameter.DC)),
        (HOURLY_FWI, (FWIParameter.FFMC,)),
    ],
    ids=["daily", "hourly"],
)
def test_graphs_carry_forward_the_indices_whose_equations_read_themselves(graph, carried_forward):
    assert graph.carried_forward == carried_forward


@pytest.mark.parametrize(
    "graph,external_inputs",
    [(DAILY_FWI, ()), (HOURLY_FWI, (FWIParameter.BUI,))],
    ids=["daily", "hourly"],
)
def test_inputs_no_equation_calculates_are_fed_from_outside_the_graph(graph, external_inputs):
    assert graph.external_inputs == external_inputs


@pytest.mark.parametrize("graph", [DAILY_FWI, HOURLY_FWI], ids=["daily", "hourly"])
def test_equations_run_after_the_equations_that_feed_them(graph: FWIGraph):
    position = {node.fwi_param: i for i, node in enumerate(graph.order)}

    assert set(position) == {node.fwi_param for node in graph.nodes}
    for node in graph.order:
        for param in node.equation.required_index_params:
            if param in position and param != node.fwi_param:
                assert position[param] < position[node.fwi_param]


def test_equations_are_ordered_by_their_inputs_not_by_how_they_are_listed():
    graph = FWIGraph(
        DAILY,
        (
            FWINode(FWIFinalCalculator(), SFMSRunLogJobName.FWI_CALCULATION),
            FWINode(BUICalculator(), SFMSRunLogJobName.BUI_CALCULATION),
            FWINode(ISICalculator(), SFMSRunLogJobName.ISI_CALCULATION),
            FWINode(FFMCCalculator(), SFMSRunLogJobName.FFMC_CALCULATION, FFMC_RESET),
        ),
    )

    order = [node.fwi_param for node in graph.order]

    assert order.index(FWIParameter.FFMC) < order.index(FWIParameter.ISI)
    assert order.index(FWIParameter.ISI) < order.index(FWIParameter.FWI)
    assert order.index(FWIParameter.BUI) < order.index(FWIParameter.FWI)
    # BUI's DMC and DC aren't calculated in this graph, so they're fed from outside it
    assert graph.external_inputs == (FWIParameter.DMC, FWIParameter.DC)


def test_an_index_calculated_forward_needs_a_station_reset():
    ffmc_without_reset = (FWINode(FFMCCalculator(), SFMSRunLogJobName.FFMC_CALCULATION),)

    with pytest.raises(ValueError, match="ffmc carries forward but has no station reset"):
        FWIGraph(DAILY, ffmc_without_reset)


def test_each_index_has_one_equation():
    isi = FWINode(ISICalculator(), SFMSRunLogJobName.ISI_CALCULATION)

    with pytest.raises(ValueError, match="exactly one equation"):
        FWIGraph(DAILY, (isi, isi))


@pytest.mark.parametrize("graph", [DAILY_FWI, HOURLY_FWI], ids=["daily", "hourly"])
def test_every_carried_forward_index_can_be_reset_from_stations(graph: FWIGraph):
    resets = {node.fwi_param for node in graph.nodes if node.reset is not None}

    assert resets == set(graph.carried_forward)
