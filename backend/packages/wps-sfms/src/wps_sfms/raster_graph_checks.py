"""
The rules a raster graph's nodes are checked against when it's defined. The nodes run in the order
they're listed, so the check walks down them, checking each node's own inputs and then the node
against the ones listed before it.
"""

from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from wps_sfms.raster_graph import Node


def check_nodes(nodes: Sequence["Node"], daily_nodes: Sequence["Node"]) -> None:
    """
    Check a graph's nodes, raising a ``ValueError`` naming the first node listed that's wrong.

    :param nodes: The graph's nodes, in the order they run
    :param daily_nodes: The daily graph's nodes, which latest daily inputs are outputs of
    """
    earlier: list[Node] = []
    for node in nodes:
        node.check_inputs()
        check_against_earlier_nodes(node, earlier, daily_nodes)
        earlier.append(node)


def check_against_earlier_nodes(
    node: "Node", earlier: Sequence["Node"], daily_nodes: Sequence["Node"]
) -> None:
    """
    Check a node is distinct from the nodes listed before it, and that it reads only what they
    write in the step being calculated, or what the daily graph writes.
    """
    for other in earlier:
        if other.name == node.name:
            raise ValueError(f"Each node needs a unique name: {node.name} is used twice")
        shared_jobs = [job_name for job_name in node.job_names if job_name in other.job_names]
        if shared_jobs:
            raise ValueError(
                f"Each job is tracked by one node: {other.name} and {node.name} both track "
                f"{', '.join(job_name.value for job_name in shared_jobs)}"
            )
        shared_writes = [raster for raster in node.writes if raster in other.writes]
        if shared_writes:
            raise ValueError(
                f"Each raster needs exactly one node: {other.name} and {node.name} both write "
                f"{', '.join(raster.value for raster in shared_writes)}"
            )

    for node_output in node.same_step_inputs:
        if node_output.node not in earlier:
            raise ValueError(
                f"{node.name} reads {node_output.raster.value} from {node_output.node.name}, "
                "which isn't listed before it"
            )

    for node_output in node.latest_daily_inputs:
        if node_output.node not in daily_nodes:
            raise ValueError(
                f"{node.name} reads the latest daily {node_output.raster.value} from "
                f"{node_output.node.name}, which isn't in the daily graph"
            )
