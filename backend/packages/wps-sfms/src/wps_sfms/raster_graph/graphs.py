"""
The SFMS raster graphs: the daily graph, and the hourly graph that reads the latest daily BUI.
"""

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE
from wps_shared.sfms.raster_addresser import FWIParameter
from wps_shared.sfms.raster_addresser import SFMSInterpolatedWeatherParameter as WeatherParameter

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
from wps_sfms.raster_graph.nodes import (
    DangerRating,
    FoliarMoistureContent,
    FWIEquation,
    IgnitionProbability,
    PrimaryFBP,
    StationReset,
    TemporalFuel,
    Weather,
)
from wps_sfms.rasters import DerivedRaster

# the daily graph's nodes

# no inputs: made from static rasters only
fmc = FoliarMoistureContent()
# no inputs: interpolated from the day's station observations
weather = Weather(
    interpolation_jobs={
        WeatherParameter.TEMP: SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
        WeatherParameter.RH: SFMSRunLogJobName.RH_INTERPOLATION,
        WeatherParameter.WIND_SPEED: SFMSRunLogJobName.WIND_SPEED_INTERPOLATION,
        WeatherParameter.WIND_DIRECTION: SFMSRunLogJobName.WIND_DIRECTION_INTERPOLATION,
        WeatherParameter.PRECIP: SFMSRunLogJobName.PRECIPITATION_INTERPOLATION,
    }
)
# no inputs: interpolated from the day's station observations
danger_rating = DangerRating()
ffmc = FWIEquation(
    calculator=FFMCCalculator(),
    calculation_job=SFMSRunLogJobName.FFMC_CALCULATION,
    previous_step_inputs=(FWIParameter.FFMC,),
    same_step_inputs=weather.outputs(
        WeatherParameter.TEMP,
        WeatherParameter.RH,
        WeatherParameter.WIND_SPEED,
        WeatherParameter.PRECIP,
    ),
    station_reset=StationReset(SFMSRunLogJobName.FFMC_INTERPOLATION, build_ffmc_field),
)
dmc = FWIEquation(
    calculator=DMCCalculator(),
    calculation_job=SFMSRunLogJobName.DMC_CALCULATION,
    previous_step_inputs=(FWIParameter.DMC,),
    same_step_inputs=weather.outputs(
        WeatherParameter.TEMP, WeatherParameter.RH, WeatherParameter.PRECIP
    ),
    station_reset=StationReset(SFMSRunLogJobName.DMC_INTERPOLATION, build_dmc_field),
)
dc = FWIEquation(
    calculator=DCCalculator(),
    calculation_job=SFMSRunLogJobName.DC_CALCULATION,
    previous_step_inputs=(FWIParameter.DC,),
    same_step_inputs=weather.outputs(
        WeatherParameter.TEMP, WeatherParameter.RH, WeatherParameter.PRECIP
    ),
    station_reset=StationReset(SFMSRunLogJobName.DC_INTERPOLATION, build_dc_field),
)
isi = FWIEquation(
    calculator=ISICalculator(),
    calculation_job=SFMSRunLogJobName.ISI_CALCULATION,
    same_step_inputs=(
        *ffmc.outputs(FWIParameter.FFMC),
        *weather.outputs(WeatherParameter.WIND_SPEED),
    ),
)
bui = FWIEquation(
    calculator=BUICalculator(),
    calculation_job=SFMSRunLogJobName.BUI_CALCULATION,
    same_step_inputs=(*dmc.outputs(FWIParameter.DMC), *dc.outputs(FWIParameter.DC)),
)
fwi = FWIEquation(
    calculator=FWIFinalCalculator(),
    calculation_job=SFMSRunLogJobName.FWI_CALCULATION,
    same_step_inputs=(*isi.outputs(FWIParameter.ISI), *bui.outputs(FWIParameter.BUI)),
)
# no inputs: made from static rasters only
temporal_fuel = TemporalFuel()
primary_fbp = PrimaryFBP(
    same_step_inputs=(
        *temporal_fuel.outputs(DerivedRaster.TEMPORAL_FUEL),
        *fmc.outputs(DerivedRaster.FMC),
        *ffmc.outputs(FWIParameter.FFMC),
        *bui.outputs(FWIParameter.BUI),
        *weather.outputs(WeatherParameter.WIND_SPEED, WeatherParameter.WIND_DIRECTION),
    )
)

ignition_probability = IgnitionProbability(
    same_step_inputs=(
        *temporal_fuel.outputs(DerivedRaster.TEMPORAL_FUEL),
        *ffmc.outputs(FWIParameter.FFMC),
        *dmc.outputs(FWIParameter.DMC),
        *dc.outputs(FWIParameter.DC),
        *isi.outputs(FWIParameter.ISI),
        *bui.outputs(FWIParameter.BUI),
    )
)

DAILY_GRAPH = RasterGraph(
    DAILY_CADENCE,
    (
        fmc,
        weather,
        danger_rating,
        ffmc,
        dmc,
        dc,
        isi,
        bui,
        fwi,
        temporal_fuel,
        primary_fbp,
        ignition_probability,
    ),
)

# the hourly graph's nodes

# no inputs: interpolated from the hour's station observations
hourly_weather = Weather(
    interpolation_jobs={
        WeatherParameter.TEMP: SFMSRunLogJobName.HOURLY_TEMPERATURE_INTERPOLATION,
        WeatherParameter.RH: SFMSRunLogJobName.HOURLY_RH_INTERPOLATION,
        WeatherParameter.WIND_SPEED: SFMSRunLogJobName.HOURLY_WIND_SPEED_INTERPOLATION,
        WeatherParameter.WIND_DIRECTION: SFMSRunLogJobName.HOURLY_WIND_DIRECTION_INTERPOLATION,
        WeatherParameter.PRECIP: SFMSRunLogJobName.HOURLY_PRECIPITATION_INTERPOLATION,
    }
)
hourly_ffmc = FWIEquation(
    calculator=HourlyFFMCCalculator(),
    calculation_job=SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
    previous_step_inputs=(FWIParameter.FFMC,),
    same_step_inputs=hourly_weather.outputs(
        WeatherParameter.TEMP,
        WeatherParameter.RH,
        WeatherParameter.WIND_SPEED,
        WeatherParameter.PRECIP,
    ),
    station_reset=StationReset(SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION, build_ffmc_field),
)
hourly_isi = FWIEquation(
    calculator=ISICalculator(),
    calculation_job=SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
    same_step_inputs=(
        *hourly_ffmc.outputs(FWIParameter.FFMC),
        *hourly_weather.outputs(WeatherParameter.WIND_SPEED),
    ),
)
# there's no hourly FWIParameter.BUI, so FWI reads the latest daily one
hourly_fwi = FWIEquation(
    calculator=FWIFinalCalculator(),
    calculation_job=SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
    same_step_inputs=hourly_isi.outputs(FWIParameter.ISI),
    latest_daily_inputs=bui.outputs(FWIParameter.BUI),
)

HOURLY_GRAPH = RasterGraph(
    HOURLY_CADENCE, (hourly_weather, hourly_ffmc, hourly_isi, hourly_fwi), daily_graph=DAILY_GRAPH
)
