"""
The kinds of node the raster graphs are made of, each knowing how it produces its rasters.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import (
    FBPParameter,
    FWIParameter,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)

from wps_sfms.danger_rating_step import interpolate_danger_rating
from wps_sfms.fbp_step import calculate_primary_fbp
from wps_sfms.fmc_step import calculate_fmc
from wps_sfms.interpolation.field import (
    ScalarField,
)
from wps_sfms.processors.fwi import FWIProcessor
from wps_sfms.processors.fwi_calculators import (
    FWICalculator,
)
from wps_sfms.processors.idw import Interpolator
from wps_sfms.raster_graph.graph import StepKeys
from wps_sfms.raster_graph.node import (
    DerivedRaster,
    Node,
    NodeInputs,
    Produced,
    Raster,
    RasterKeys,
    raster_names,
)
from wps_sfms.raster_inputs import FWIInputs
from wps_sfms.run_context import ResolvedRaster
from wps_sfms.temporal_fuel_step import resolve_temporal_fuel
from wps_sfms.weather_step import interpolate_raster, interpolate_weather

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StationReset:
    """How an FWI code is interpolated from station observations, instead of by its equation."""

    job_name: SFMSRunLogJobName
    build_field: Callable[[Sequence[SFMSStationWeather]], ScalarField]


@dataclass(frozen=True, kw_only=True, eq=False)
class FWIEquation(Node):
    """
    An FWI index, calculated by its equation from its inputs. FFMC, DMC and DC, which read their
    own previous value, are interpolated from station observations instead on a reset.
    """

    calculator: FWICalculator
    job_name: SFMSRunLogJobName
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
            return (self.job_name,)
        return (self.job_name, self.station_reset.job_name)

    @property
    def resets_from_stations(self) -> bool:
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

    async def produce(self, inputs: NodeInputs) -> Produced:
        if inputs.reset and self.station_reset is not None:
            return Produced(written=await self.interpolate_from_stations(inputs))
        return Produced(written=await self.calculate(inputs))

    async def calculate(self, inputs: NodeInputs) -> RasterKeys:
        """Calculate the index with its equation, from its inputs."""
        context = inputs.run_context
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
            fwi_inputs = context.raster_addresser.get_fwi_inputs(
                context.datetime_to_process,
                self.fwi_param,
                context.run_type,
                weather_keys,
                index_keys,
                inputs.cadence,
            )
            await FWIProcessor(context.datetime_to_process).calculate_index(
                context.s3_client, multi_wps_dataset_context, self.calculator, fwi_inputs
            )
            return fwi_inputs

        fwi_inputs = await context.track(self.job_name, _calculate_index)
        return {self.fwi_param: fwi_inputs.output_key}

    async def interpolate_from_stations(self, inputs: NodeInputs) -> RasterKeys:
        """Interpolate the index from the step's station observations, instead of calculating it."""
        context = inputs.run_context
        logger.info(
            "Interpolating %s %s from station observations for %s",
            inputs.cadence.name,
            self.name,
            context.datetime_to_process.isoformat(),
        )
        mask_path = context.raster_addresser.get_mask_key()
        context.manifest.record_static_rasters({"mask": mask_path})
        output_key = context.raster_addresser.get_index_key(
            context.datetime_to_process, self.fwi_param, context.run_type, inputs.cadence
        )
        key = await interpolate_raster(
            context,
            self.station_reset.job_name,
            self.fwi_param,
            output_key,
            Interpolator(mask_path, self.station_reset.build_field(inputs.station_weather)),
        )
        return {self.fwi_param: key}


@dataclass(frozen=True, kw_only=True, eq=False)
class Weather(Node):
    """Weather interpolated from station observations, at the graph's cadence."""

    interpolation_jobs: tuple[SFMSRunLogJobName, ...]
    """The job each weather parameter's interpolation is tracked as."""
    name = "weather"
    writes = tuple(SFMSInterpolatedWeatherParameter)

    @property
    def job_names(self) -> tuple[SFMSRunLogJobName, ...]:
        return self.interpolation_jobs

    async def produce(self, inputs: NodeInputs) -> Produced:
        return Produced(
            written=await interpolate_weather(
                inputs.run_context, inputs.station_weather, inputs.cadence
            )
        )


class FoliarMoistureContent(Node):
    """Foliar moisture content, from static rasters on the base fuel grid."""

    name = "fmc"
    writes = (DerivedRaster.FMC,)
    job_names = (SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,)

    def planned_output_key(self, raster: Raster, step_keys: StepKeys) -> S3Key | None:
        # FMC depends on the date alone, so it's shared by every run on the date
        return step_keys.raster_addresser.get_fmc_key(step_keys.target_datetime.date())

    async def produce(self, inputs: NodeInputs) -> Produced:
        return _produced(DerivedRaster.FMC, await calculate_fmc(inputs.run_context))


class DangerRating(Node):
    """Danger rating interpolated from the stations that have one."""

    name = "danger_rating"
    writes = (DerivedRaster.DANGER_RATING,)
    job_names = (SFMSRunLogJobName.DANGER_RATING_INTERPOLATION,)

    async def produce(self, inputs: NodeInputs) -> Produced:
        key = await interpolate_danger_rating(inputs.run_context, inputs.station_weather)
        # None when no station has a danger rating, which the step has already reported
        return Produced(written={} if key is None else {DerivedRaster.DANGER_RATING: key})


class TemporalFuel(Node):
    """The date's fuel types, with grass and deciduous fuels set by green-up and curing."""

    name = "temporal_fuel"
    writes = (DerivedRaster.TEMPORAL_FUEL,)
    job_names = (SFMSRunLogJobName.TEMPORAL_FUEL,)

    def planned_output_key(self, raster: Raster, step_keys: StepKeys) -> S3Key | None:
        # a version of the date's fuel grid is reused, or the next version built
        return None

    async def produce(self, inputs: NodeInputs) -> Produced:
        return _produced(
            DerivedRaster.TEMPORAL_FUEL, await resolve_temporal_fuel(inputs.run_context)
        )


class PrimaryFBP(Node):
    """Primary fire behaviour on the date's temporal fuel."""

    name = "primary_fbp"
    writes = tuple(FBPParameter)
    job_names = (SFMSRunLogJobName.PRIMARY_FBP_CALCULATION,)

    async def produce(self, inputs: NodeInputs) -> Produced:
        wind = (
            SFMSInterpolatedWeatherParameter.WIND_SPEED,
            SFMSInterpolatedWeatherParameter.WIND_DIRECTION,
        )
        fbp_keys = await calculate_primary_fbp(
            inputs.run_context,
            inputs.same_step(DerivedRaster.TEMPORAL_FUEL),
            inputs.same_step(DerivedRaster.FMC),
            {raster: inputs.same_step(raster) for raster in wind},
            {raster: inputs.same_step(raster) for raster in (FWIParameter.FFMC, FWIParameter.BUI)},
        )
        return Produced(written=fbp_keys)


def _produced(raster: Raster, resolved: ResolvedRaster) -> Produced:
    """A raster a node built, or reused from an earlier run."""
    if resolved.reused:
        return Produced(reused={raster: resolved.key})
    return Produced(written={raster: resolved.key})
