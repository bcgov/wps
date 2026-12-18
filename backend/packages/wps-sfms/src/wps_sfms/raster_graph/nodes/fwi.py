"""
The FWI nodes: each index calculated by its equation, or for FFMC, DMC and DC, interpolated from
station observations on a reset.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import FWIParameter, SFMSInterpolatedWeatherParameter
from wps_shared.sfms.cadence import Cadence

from wps_sfms.interpolation.field import ScalarField
from wps_sfms.processors.fwi import FWIProcessor
from wps_sfms.processors.fwi_calculators import FWICalculator
from wps_sfms.processors.idw import Interpolator
from wps_sfms.raster_graph.node import Node, NodeInputs, Produced, raster_names
from wps_sfms.raster_graph.nodes.weather import interpolate_raster
from wps_sfms.raster_inputs import FWIInputs
from wps_sfms.rasters import Raster, RasterKeys
from wps_sfms.run_context import SFMSRunContext

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StationReset:
    """How an FWI code is interpolated from station observations, instead of by its equation."""

    interpolation_job: SFMSRunLogJobName
    build_field: Callable[[Sequence[SFMSStationWeather]], ScalarField]


@dataclass(frozen=True, kw_only=True, eq=False)
class FWIEquation(Node):
    """
    An FWI index, calculated by its equation from its inputs. FFMC, DMC and DC, which read their
    own previous value, are interpolated from station observations instead on a reset.
    """

    calculator: FWICalculator
    calculation_job: SFMSRunLogJobName
    """Job the calculation is tracked as."""
    station_reset: StationReset | None = None
    """How it's interpolated from stations on a reset."""

    @property
    def fwi_param(self) -> FWIParameter:
        return self.calculator.fwi_param

    @property
    def name(self) -> str:
        return self.fwi_param.value

    @property
    def writes(self) -> tuple[Raster, ...]:
        return (self.fwi_param,)

    @property
    def job_names(self) -> tuple[SFMSRunLogJobName, ...]:
        if self.station_reset is None:
            return (self.calculation_job,)
        return (self.calculation_job, self.station_reset.interpolation_job)

    @property
    def can_reset_from_stations(self) -> bool:
        return self.station_reset is not None

    def check(self, *, earlier: Sequence[Node] = (), daily_nodes: Sequence[Node] = ()) -> None:
        """
        Check its inputs are the ones its equation reads, from the steps it reads them, then check
        how it fits with the earlier nodes.
        """
        if set(self.previous_step_inputs) != set(self.calculator.previous_step_inputs):
            raise ValueError(
                f"{self.name}'s previous step inputs are "
                f"{raster_names(self.previous_step_inputs)}, not its equation's: "
                f"{raster_names(self.calculator.previous_step_inputs)}"
            )
        declared_inputs = set(self.same_step_rasters) | set(self.latest_daily_rasters)
        if declared_inputs != set(self.calculator.inputs):
            raise ValueError(
                f"{self.name}'s same step and latest daily inputs are "
                f"{raster_names(declared_inputs)}, not its equation's: "
                f"{raster_names(self.calculator.inputs)}"
            )
        super().check(earlier=earlier, daily_nodes=daily_nodes)

    async def produce(
        self, run_context: SFMSRunContext, cadence: Cadence, inputs: NodeInputs
    ) -> Produced:
        if inputs.reset_from_stations:
            return Produced(
                written=await self.interpolate_from_stations(
                    run_context, cadence, inputs.station_weather
                )
            )
        return Produced(written=await self.calculate(run_context, cadence, inputs))

    async def calculate(
        self, run_context: SFMSRunContext, cadence: Cadence, inputs: NodeInputs
    ) -> RasterKeys:
        """Calculate the index with its equation, from its inputs."""
        target = run_context.target
        weather_keys = {
            raster: inputs.same_step(raster)
            for raster in self.same_step_rasters
            if isinstance(raster, SFMSInterpolatedWeatherParameter)
        }
        index_keys = {
            **{
                raster: inputs.same_step(raster)
                for raster in self.same_step_rasters
                if isinstance(raster, FWIParameter)
            },
            **{raster: inputs.previous_step(raster) for raster in self.previous_step_inputs},
            **{raster: inputs.latest_daily(raster) for raster in self.latest_daily_rasters},
        }

        async def _calculate_index() -> FWIInputs:
            fwi_inputs = run_context.raster_addresser.get_fwi_inputs(
                target.target_datetime,
                self.fwi_param,
                target.run_type,
                weather_keys,
                index_keys,
                cadence,
            )
            await FWIProcessor(target.target_datetime).calculate_index(
                run_context.s3_client, multi_wps_dataset_context, self.calculator, fwi_inputs
            )
            return fwi_inputs

        fwi_inputs = await run_context.track(self.calculation_job, _calculate_index)
        return {self.fwi_param: fwi_inputs.output_key}

    async def interpolate_from_stations(
        self,
        run_context: SFMSRunContext,
        cadence: Cadence,
        station_weather: Sequence[SFMSStationWeather],
    ) -> RasterKeys:
        """Interpolate the index from the step's station observations, instead of calculating it."""
        if self.station_reset is None:
            raise ValueError(f"{self.name} has no station reset")
        target = run_context.target
        logger.info(
            "Interpolating %s %s from station observations for %s",
            cadence.name,
            self.name,
            target.target_datetime.isoformat(),
        )
        mask_path = run_context.raster_addresser.get_mask_key()
        run_context.manifest.record_static_rasters({"mask": mask_path})
        key = await interpolate_raster(
            run_context,
            self.station_reset.interpolation_job,
            self.fwi_param,
            run_context.raster_addresser.get_index_key(
                target.target_datetime,
                self.fwi_param,
                target.run_type,
                cadence,
            ),
            Interpolator(mask_path, self.station_reset.build_field(station_weather)),
        )
        return {self.fwi_param: key}
