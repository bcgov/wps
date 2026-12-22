"""
The FWI System's indices, one function each. FFMC, DMC and DC are calculated forward from their own
value at the previous step, or interpolated from station observations when they're reset. ISI, BUI
and FWI are calculated from the indices at the same step. Hourly FFMC has its own equation, and the
hourly indices are tracked as their own jobs, so they have their own functions.
"""

import logging
from collections.abc import Callable, Mapping, Sequence

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import FWIParameter, S3Key, SFMSInterpolatedWeatherParameter

from wps_sfms.interpolation.field import (
    ScalarField,
    build_dc_field,
    build_dmc_field,
    build_ffmc_field,
)
from wps_sfms.processors.fwi import FWIProcessor
from wps_sfms.processors.fwi_calculators import (
    BUICalculator,
    DCCalculator,
    DMCCalculator,
    FFMCCalculator,
    FWICalculator,
    FWIFinalCalculator,
    HourlyFFMCCalculator,
    ISICalculator,
)
from wps_sfms.processors.idw import Interpolator
from wps_sfms.raster_inputs import FWIInputs
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.steps.weather import WeatherKeys, interpolate_raster

logger = logging.getLogger(__name__)


# calculated forward from their previous value


async def calculate_ffmc(
    run_context: SFMSRunContext, weather_keys: WeatherKeys, previous_ffmc: S3Key
) -> S3Key:
    """Daily FFMC, from the day's weather and the day before's FFMC."""
    run_context.manifest.record_seed_rasters({FWIParameter.FFMC: previous_ffmc})
    return await _calculate(
        run_context,
        FFMCCalculator(),
        SFMSRunLogJobName.FFMC_CALCULATION,
        weather_keys=_weather_keys_ffmc_reads(weather_keys),
        index_keys={FWIParameter.FFMC: previous_ffmc},
    )


async def calculate_hourly_ffmc(
    run_context: SFMSRunContext, weather_keys: WeatherKeys, previous_ffmc: S3Key
) -> S3Key:
    """Hourly FFMC, from the hour's weather and the hour before's FFMC."""
    run_context.manifest.record_seed_rasters({FWIParameter.FFMC: previous_ffmc})
    return await _calculate(
        run_context,
        HourlyFFMCCalculator(),
        SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
        weather_keys=_weather_keys_ffmc_reads(weather_keys),
        index_keys={FWIParameter.FFMC: previous_ffmc},
    )


async def calculate_dmc(
    run_context: SFMSRunContext, weather_keys: WeatherKeys, previous_dmc: S3Key
) -> S3Key:
    """DMC, from the day's weather and the day before's DMC."""
    run_context.manifest.record_seed_rasters({FWIParameter.DMC: previous_dmc})
    return await _calculate(
        run_context,
        DMCCalculator(),
        SFMSRunLogJobName.DMC_CALCULATION,
        weather_keys=_weather_keys_dmc_and_dc_read(weather_keys),
        index_keys={FWIParameter.DMC: previous_dmc},
    )


async def calculate_dc(
    run_context: SFMSRunContext, weather_keys: WeatherKeys, previous_dc: S3Key
) -> S3Key:
    """DC, from the day's weather and the day before's DC."""
    run_context.manifest.record_seed_rasters({FWIParameter.DC: previous_dc})
    return await _calculate(
        run_context,
        DCCalculator(),
        SFMSRunLogJobName.DC_CALCULATION,
        weather_keys=_weather_keys_dmc_and_dc_read(weather_keys),
        index_keys={FWIParameter.DC: previous_dc},
    )


# calculated from the indices at the same step


async def calculate_isi(run_context: SFMSRunContext, ffmc: S3Key, wind_speed: S3Key) -> S3Key:
    """Daily ISI, from the day's FFMC and wind speed."""
    return await _calculate(
        run_context,
        ISICalculator(),
        SFMSRunLogJobName.ISI_CALCULATION,
        weather_keys={SFMSInterpolatedWeatherParameter.WIND_SPEED: wind_speed},
        index_keys={FWIParameter.FFMC: ffmc},
    )


async def calculate_hourly_isi(
    run_context: SFMSRunContext, ffmc: S3Key, wind_speed: S3Key
) -> S3Key:
    """Hourly ISI, from the hour's FFMC and wind speed."""
    return await _calculate(
        run_context,
        ISICalculator(),
        SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
        weather_keys={SFMSInterpolatedWeatherParameter.WIND_SPEED: wind_speed},
        index_keys={FWIParameter.FFMC: ffmc},
    )


async def calculate_bui(run_context: SFMSRunContext, dmc: S3Key, dc: S3Key) -> S3Key:
    """BUI, from the day's DMC and DC."""
    return await _calculate(
        run_context,
        BUICalculator(),
        SFMSRunLogJobName.BUI_CALCULATION,
        weather_keys={},
        index_keys={FWIParameter.DMC: dmc, FWIParameter.DC: dc},
    )


async def calculate_fwi(run_context: SFMSRunContext, isi: S3Key, bui: S3Key) -> S3Key:
    """Daily FWI, from the day's ISI and BUI."""
    return await _calculate(
        run_context,
        FWIFinalCalculator(),
        SFMSRunLogJobName.FWI_CALCULATION,
        weather_keys={},
        index_keys={FWIParameter.ISI: isi, FWIParameter.BUI: bui},
    )


async def calculate_hourly_fwi(run_context: SFMSRunContext, isi: S3Key, daily_bui: S3Key) -> S3Key:
    """
    Hourly FWI, from the hour's ISI and the latest daily BUI: there's no hourly BUI, so it reads
    today's daily BUI from 20:00 UTC and yesterday's before.
    """
    run_context.manifest.record_seed_rasters({FWIParameter.BUI: daily_bui})
    return await _calculate(
        run_context,
        FWIFinalCalculator(),
        SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
        weather_keys={},
        index_keys={FWIParameter.ISI: isi, FWIParameter.BUI: daily_bui},
    )


# interpolated from station observations, when they're reset


async def interpolate_ffmc_from_stations(
    run_context: SFMSRunContext, station_weather: Sequence[SFMSStationWeather]
) -> S3Key:
    """Daily FFMC, interpolated from the stations' FFMC instead of calculated forward."""
    return await _interpolate_from_stations(
        run_context,
        FWIParameter.FFMC,
        SFMSRunLogJobName.FFMC_INTERPOLATION,
        build_ffmc_field,
        station_weather,
    )


async def interpolate_hourly_ffmc_from_stations(
    run_context: SFMSRunContext, station_weather: Sequence[SFMSStationWeather]
) -> S3Key:
    """Hourly FFMC, interpolated from the stations' FFMC instead of calculated forward."""
    return await _interpolate_from_stations(
        run_context,
        FWIParameter.FFMC,
        SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION,
        build_ffmc_field,
        station_weather,
    )


async def interpolate_dmc_from_stations(
    run_context: SFMSRunContext, station_weather: Sequence[SFMSStationWeather]
) -> S3Key:
    """DMC, interpolated from the stations' DMC instead of calculated forward."""
    return await _interpolate_from_stations(
        run_context,
        FWIParameter.DMC,
        SFMSRunLogJobName.DMC_INTERPOLATION,
        build_dmc_field,
        station_weather,
    )


async def interpolate_dc_from_stations(
    run_context: SFMSRunContext, station_weather: Sequence[SFMSStationWeather]
) -> S3Key:
    """DC, interpolated from the stations' DC instead of calculated forward."""
    return await _interpolate_from_stations(
        run_context,
        FWIParameter.DC,
        SFMSRunLogJobName.DC_INTERPOLATION,
        build_dc_field,
        station_weather,
    )


def _weather_keys_ffmc_reads(
    weather_keys: WeatherKeys,
) -> dict[SFMSInterpolatedWeatherParameter, S3Key]:
    return {
        SFMSInterpolatedWeatherParameter.TEMP: weather_keys.temperature,
        SFMSInterpolatedWeatherParameter.RH: weather_keys.relative_humidity,
        SFMSInterpolatedWeatherParameter.WIND_SPEED: weather_keys.wind_speed,
        SFMSInterpolatedWeatherParameter.PRECIP: weather_keys.precipitation,
    }


def _weather_keys_dmc_and_dc_read(
    weather_keys: WeatherKeys,
) -> dict[SFMSInterpolatedWeatherParameter, S3Key]:
    return {
        SFMSInterpolatedWeatherParameter.TEMP: weather_keys.temperature,
        SFMSInterpolatedWeatherParameter.RH: weather_keys.relative_humidity,
        SFMSInterpolatedWeatherParameter.PRECIP: weather_keys.precipitation,
    }


async def _calculate(
    run_context: SFMSRunContext,
    calculator: FWICalculator,
    calculation_job: SFMSRunLogJobName,
    *,
    weather_keys: Mapping[SFMSInterpolatedWeatherParameter, S3Key],
    index_keys: Mapping[FWIParameter, S3Key],
) -> S3Key:
    """Calculate one index with its equation as a tracked job, and record it once it's written."""
    addresser = run_context.raster_addresser
    index = calculator.fwi_param
    inputs = FWIInputs(
        weather_keys={
            parameter: addresser.gdal_path(key) for parameter, key in weather_keys.items()
        },
        index_keys={parameter: addresser.gdal_path(key) for parameter, key in index_keys.items()},
        output_key=addresser.get_index_key(
            run_context.target_datetime, index, run_context.run_type, run_context.cadence
        ),
        run_type=run_context.run_type,
    )
    await run_context.track(
        calculation_job,
        lambda: FWIProcessor(run_context.target_datetime).calculate_index(
            run_context.s3_client, multi_wps_dataset_context, calculator, inputs
        ),
    )
    run_context.manifest.record_raster_output(index, inputs.output_key)
    return inputs.output_key


async def _interpolate_from_stations(
    run_context: SFMSRunContext,
    index: FWIParameter,
    interpolation_job: SFMSRunLogJobName,
    build_field: Callable[[Sequence[SFMSStationWeather]], ScalarField],
    station_weather: Sequence[SFMSStationWeather],
) -> S3Key:
    addresser = run_context.raster_addresser
    output_key = addresser.get_index_key(
        run_context.target_datetime, index, run_context.run_type, run_context.cadence
    )
    logger.info("Interpolating %s from station observations: %s", index.value, output_key)
    mask_path = addresser.get_mask_key()
    run_context.manifest.record_static_rasters({"mask": mask_path})
    await interpolate_raster(
        run_context,
        interpolation_job,
        index,
        output_key,
        Interpolator(mask_path, build_field(station_weather)),
    )
    return output_key
