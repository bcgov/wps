"""
The SFMS raster graphs: the daily graph, and the hourly graph that reads the latest daily BUI.
"""

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE
from wps_shared.sfms.raster_addresser import (
    FWIParameter,
    SFMSInterpolatedWeatherParameter,
)

from wps_sfms.interpolation.field import (
    build_dc_field,
    build_dmc_field,
    build_ffmc_field,
)
from wps_sfms.processors.fwi_calculators import (
    BUICalculator,
    DCCalculator,
    DMCCalculator,
    FFMCCalculator,
    FWIFinalCalculator,
    HourlyFFMCCalculator,
    ISICalculator,
)
from wps_sfms.raster_graph.graph import RasterGraph
from wps_sfms.raster_graph.node import DerivedRaster
from wps_sfms.raster_graph.nodes import (
    DangerRating,
    FoliarMoistureContent,
    FWIEquation,
    PrimaryFBP,
    StationReset,
    TemporalFuel,
    Weather,
)

TEMP = SFMSInterpolatedWeatherParameter.TEMP
RH = SFMSInterpolatedWeatherParameter.RH
WIND_SPEED = SFMSInterpolatedWeatherParameter.WIND_SPEED
WIND_DIRECTION = SFMSInterpolatedWeatherParameter.WIND_DIRECTION
PRECIP = SFMSInterpolatedWeatherParameter.PRECIP
FFMC = FWIParameter.FFMC
DMC = FWIParameter.DMC
DC = FWIParameter.DC
ISI = FWIParameter.ISI
BUI = FWIParameter.BUI
FMC = DerivedRaster.FMC
TEMPORAL_FUEL = DerivedRaster.TEMPORAL_FUEL

# the daily graph's nodes

# no inputs: made from static rasters only
fmc = FoliarMoistureContent()
# no inputs: interpolated from the day's station observations
weather = Weather(
    interpolation_jobs=(
        SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
        SFMSRunLogJobName.RH_INTERPOLATION,
        SFMSRunLogJobName.WIND_SPEED_INTERPOLATION,
        SFMSRunLogJobName.WIND_DIRECTION_INTERPOLATION,
        SFMSRunLogJobName.PRECIPITATION_INTERPOLATION,
    )
)
# no inputs: interpolated from the day's station observations
danger_rating = DangerRating()
ffmc = FWIEquation(
    calculator=FFMCCalculator(),
    job_name=SFMSRunLogJobName.FFMC_CALCULATION,
    previous_step_inputs=(FFMC,),
    same_step_inputs=weather.outputs(TEMP, RH, WIND_SPEED, PRECIP),
    station_reset=StationReset(SFMSRunLogJobName.FFMC_INTERPOLATION, build_ffmc_field),
)
dmc = FWIEquation(
    calculator=DMCCalculator(),
    job_name=SFMSRunLogJobName.DMC_CALCULATION,
    previous_step_inputs=(DMC,),
    same_step_inputs=weather.outputs(TEMP, RH, PRECIP),
    station_reset=StationReset(SFMSRunLogJobName.DMC_INTERPOLATION, build_dmc_field),
)
dc = FWIEquation(
    calculator=DCCalculator(),
    job_name=SFMSRunLogJobName.DC_CALCULATION,
    previous_step_inputs=(DC,),
    same_step_inputs=weather.outputs(TEMP, RH, PRECIP),
    station_reset=StationReset(SFMSRunLogJobName.DC_INTERPOLATION, build_dc_field),
)
isi = FWIEquation(
    calculator=ISICalculator(),
    job_name=SFMSRunLogJobName.ISI_CALCULATION,
    same_step_inputs=(*ffmc.outputs(FFMC), *weather.outputs(WIND_SPEED)),
)
bui = FWIEquation(
    calculator=BUICalculator(),
    job_name=SFMSRunLogJobName.BUI_CALCULATION,
    same_step_inputs=(*dmc.outputs(DMC), *dc.outputs(DC)),
)
fwi = FWIEquation(
    calculator=FWIFinalCalculator(),
    job_name=SFMSRunLogJobName.FWI_CALCULATION,
    same_step_inputs=(*isi.outputs(ISI), *bui.outputs(BUI)),
)
# no inputs: made from static rasters only
temporal_fuel = TemporalFuel()
primary_fbp = PrimaryFBP(
    same_step_inputs=(
        *temporal_fuel.outputs(TEMPORAL_FUEL),
        *fmc.outputs(FMC),
        *ffmc.outputs(FFMC),
        *bui.outputs(BUI),
        *weather.outputs(WIND_SPEED, WIND_DIRECTION),
    )
)

DAILY_GRAPH = RasterGraph(
    DAILY_CADENCE,
    (fmc, weather, danger_rating, ffmc, dmc, dc, isi, bui, fwi, temporal_fuel, primary_fbp),
)

# the hourly graph's nodes

# no inputs: interpolated from the hour's station observations
hourly_weather = Weather(
    interpolation_jobs=(
        SFMSRunLogJobName.HOURLY_TEMPERATURE_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_RH_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_WIND_SPEED_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_WIND_DIRECTION_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_PRECIPITATION_INTERPOLATION,
    )
)
hourly_ffmc = FWIEquation(
    calculator=HourlyFFMCCalculator(),
    job_name=SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
    previous_step_inputs=(FFMC,),
    same_step_inputs=hourly_weather.outputs(TEMP, RH, WIND_SPEED, PRECIP),
    station_reset=StationReset(SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION, build_ffmc_field),
)
hourly_isi = FWIEquation(
    calculator=ISICalculator(),
    job_name=SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
    same_step_inputs=(*hourly_ffmc.outputs(FFMC), *hourly_weather.outputs(WIND_SPEED)),
)
# there's no hourly BUI, so FWI reads the latest daily one
hourly_fwi = FWIEquation(
    calculator=FWIFinalCalculator(),
    job_name=SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
    same_step_inputs=hourly_isi.outputs(ISI),
    latest_daily_inputs=bui.outputs(BUI),
)

HOURLY_GRAPH = RasterGraph(
    HOURLY_CADENCE, (hourly_weather, hourly_ffmc, hourly_isi, hourly_fwi), daily=DAILY_GRAPH
)
