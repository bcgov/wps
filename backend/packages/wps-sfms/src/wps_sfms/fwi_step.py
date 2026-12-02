"""
One step of an FWI graph: the rasters it reads (its seeds) and writes. Needs no run, so a job can
check a step before starting one. ``FWIGraph.execute`` calculates them within a run.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import FWIParameter
from wps_shared.utils.s3_client import S3Client

from wps_sfms.run_context import FWIKeys
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

if TYPE_CHECKING:
    from wps_sfms.fwi_graph import FWIGraph


@dataclass(frozen=True)
class StepRasters:
    """
    The rasters one step of a graph reads (its seeds) and writes. Needs no run, so a job can
    check a step before starting one: which hours are complete, whether the daily BUI exists.
    """

    graph: "FWIGraph"
    when: datetime
    run_type: RunType
    """Run type of the rasters the step writes."""
    raster_addresser: SFMSNGRasterAddresser
    seed_run_type: RunType | None = None
    """Run type of what it reads, if not ``run_type``: a forecast's first day reads actuals."""

    def __post_init__(self):
        if self.seed_run_type is None:
            object.__setattr__(self, "seed_run_type", self.run_type)

    def seed_keys(self, params: Iterable[FWIParameter] | None = None) -> FWIKeys:
        """
        The keys of the rasters the step reads: each index carried forward at the previous step,
        and each input from outside the graph at its cadence's step in effect. An hour reads
        today's daily BUI from 20:00 UTC, and yesterday's before.

        :param params: Only these seeds, e.g. ``graph.external_inputs``, or all of them when None
        :return: Key of each seed raster
        """
        previous = self.graph.cadence.previous(self.when)
        sources = {
            **{param: (self.graph.cadence, previous) for param in self.graph.carried_forward},
            **{
                param: (cadence, cadence.step_at(self.when))
                for param, cadence in self.graph.inputs_from.items()
            },
        }
        wanted = sources.keys() if params is None else set(params)
        return {
            param: self.raster_addresser.get_index_key(step, param, self.seed_run_type, cadence)
            for param, (cadence, step) in sources.items()
            if param in wanted
        }

    async def missing_seeds(
        self, s3_client: S3Client, params: Iterable[FWIParameter] | None = None
    ) -> list[str]:
        """
        The seeds that don't exist.

        :param s3_client: Client the seeds are looked up with
        :param params: Only these seeds, or all of them when None
        :return: ``param=key`` for each missing seed, empty when all exist
        """
        return [
            f"{param.value}={key}"
            for param, key in self.seed_keys(params).items()
            if not await s3_client.all_objects_exist(key)
        ]

    def output_keys(self) -> FWIKeys:
        """The keys of the rasters the step writes: one per index the graph calculates."""
        return {
            node.fwi_param: self.raster_addresser.get_index_key(
                self.when, node.fwi_param, self.run_type, self.graph.cadence
            )
            for node in self.graph.nodes
        }

    async def is_complete(self, s3_client: S3Client) -> bool:
        """Whether every raster the step writes exists."""
        return await s3_client.all_objects_exist(*self.output_keys().values())
