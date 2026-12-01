"""Tests for the FWI graphs."""

import pytest
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.cadence import DAILY
from wps_sfms.fwi_graph import DAILY_FWI, HOURLY_FWI, FWIGraph
from wps_sfms.processors.fwi_calculators import (
    BUICalculator,
    FFMCCalculator,
    FWIFinalCalculator,
    ISICalculator,
)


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
    position = {equation.fwi_param: i for i, equation in enumerate(graph.order)}

    assert set(position) == {e.fwi_param for e in graph.equations}
    for equation in graph.order:
        for param in equation.required_index_params:
            if param in position and param != equation.fwi_param:
                assert position[param] < position[equation.fwi_param]


def test_equations_are_ordered_by_their_inputs_not_by_how_they_are_listed():
    graph = FWIGraph(
        cadence=DAILY,
        equations=(FWIFinalCalculator(), BUICalculator(), ISICalculator(), FFMCCalculator()),
        job_names={},
        interpolation_job_names={},
    )

    order = [equation.fwi_param for equation in graph.order]

    assert order.index(FWIParameter.FFMC) < order.index(FWIParameter.ISI)
    assert order.index(FWIParameter.ISI) < order.index(FWIParameter.FWI)
    assert order.index(FWIParameter.BUI) < order.index(FWIParameter.FWI)
    # BUI's DMC and DC aren't calculated in this graph, so they're fed from outside it
    assert graph.external_inputs == (FWIParameter.DMC, FWIParameter.DC)
