"""
One day of SFMS rasters, calculated in order: each step is handed the rasters it reads as the
outputs of the steps before it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from wps_shared.run_type import RunType
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.cadence import DAILY_CADENCE
from wps_shared.sfms.raster_addresser import FBPParameter, FWIParameter, S3Key
from wps_shared.utils.s3_client import S3Client

from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

from wps_sfms.run_context import SFMSRunContext
from wps_sfms.steps.danger_rating import interpolate_danger_rating
from wps_sfms.steps.fbp import calculate_primary_fbp
from wps_sfms.steps.fmc import calculate_fmc
from wps_sfms.steps.fwi import (
    calculate_bui,
    calculate_dc,
    calculate_dmc,
    calculate_ffmc,
    calculate_fwi,
    calculate_isi,
    interpolate_dc_from_stations,
    interpolate_dmc_from_stations,
    interpolate_ffmc_from_stations,
)
from wps_sfms.steps.ignition_probability import calculate_ignition_probability
from wps_sfms.steps.temporal_fuel import resolve_temporal_fuel
from wps_sfms.steps.weather import DAILY_WEATHER_JOBS, WeatherKeys, interpolate_weather


@dataclass(frozen=True)
class DailySeedKeys:
    """The S3 keys of the FFMC, DMC and DC a day's run calculates forward from: the day
    before's."""

    ffmc: S3Key
    dmc: S3Key
    dc: S3Key

    @classmethod
    def from_actuals_before(
        cls, raster_addresser: SFMSNGRasterAddresser, day: datetime
    ) -> "DailySeedKeys":
        """
        The seeds of ``day``: the actual FFMC, DMC and DC of the day before it.

        :param raster_addresser: Addresser naming the keys
        :param day: The daily step being calculated, at 20:00 UTC
        """
        previous_day = DAILY_CADENCE.previous(day)

        def key(index: FWIParameter) -> S3Key:
            return raster_addresser.get_index_key(
                previous_day, index, RunType.ACTUAL, DAILY_CADENCE
            )

        return cls(ffmc=key(FWIParameter.FFMC), dmc=key(FWIParameter.DMC), dc=key(FWIParameter.DC))

    def by_index(self) -> dict[FWIParameter, S3Key]:
        return {FWIParameter.FFMC: self.ffmc, FWIParameter.DMC: self.dmc, FWIParameter.DC: self.dc}


@dataclass(frozen=True)
class DailyRasterKeys:
    """The S3 keys of the rasters one day's run wrote or reused."""

    fmc: S3Key
    weather: WeatherKeys
    danger_rating: S3Key | None
    """None when no station had a danger rating."""
    ffmc: S3Key
    dmc: S3Key
    dc: S3Key
    isi: S3Key
    bui: S3Key
    fwi: S3Key
    temporal_fuel: S3Key
    primary_fbp: Mapping[FBPParameter, S3Key]
    ignition_probability: S3Key

    def seeds_for_the_next_day(self) -> DailySeedKeys:
        """This day's FFMC, DMC and DC, which the next day calculates forward from."""
        return DailySeedKeys(ffmc=self.ffmc, dmc=self.dmc, dc=self.dc)


class MissingSeedsError(RuntimeError):
    """A run's seed rasters don't exist, so it can't be calculated."""


async def require_seeds(s3_client: S3Client, seeds: DailySeedKeys) -> None:
    """
    Check a run's seeds exist, so a missing seed fails it before anything is calculated from it.

    :raises MissingSeedsError: naming every seed that doesn't exist
    """
    missing = [
        f"{index.value}={key}"
        for index, key in seeds.by_index().items()
        if not await s3_client.all_objects_exist(key)
    ]
    if missing:
        raise MissingSeedsError(f"Missing seed rasters: {', '.join(missing)}")


async def run_daily(
    run_context: SFMSRunContext,
    station_weather: Sequence[SFMSStationWeather],
    *,
    seeds: DailySeedKeys | None,
) -> DailyRasterKeys:
    """
    Calculate one day's rasters and write the run's manifest, with the error if a step fails.

    A missing seed fails the run once FMC, weather and danger rating, which don't need one, are
    written. A day after a failed day still gets its weather, and the failure is reported every
    day until FFMC, DMC and DC are reset from the stations.

    :param run_context: The day's run
    :param station_weather: The day's station observations or forecasts
    :param seeds: The day before's FFMC, DMC and DC to calculate forward from, or None to
        interpolate them from the stations instead
    :return: The keys of the day's rasters
    """
    try:
        fmc = await calculate_fmc(run_context)
        weather_keys = await interpolate_weather(run_context, station_weather, DAILY_WEATHER_JOBS)
        danger_rating = await interpolate_danger_rating(run_context, station_weather)

        if seeds is None:
            ffmc = await interpolate_ffmc_from_stations(run_context, station_weather)
            dmc = await interpolate_dmc_from_stations(run_context, station_weather)
            dc = await interpolate_dc_from_stations(run_context, station_weather)
        else:
            await require_seeds(run_context.s3_client, seeds)
            ffmc = await calculate_ffmc(run_context, weather_keys, seeds.ffmc)
            dmc = await calculate_dmc(run_context, weather_keys, seeds.dmc)
            dc = await calculate_dc(run_context, weather_keys, seeds.dc)
        isi = await calculate_isi(run_context, ffmc, weather_keys.wind_speed)
        bui = await calculate_bui(run_context, dmc, dc)
        fwi = await calculate_fwi(run_context, isi, bui)

        temporal_fuel = await resolve_temporal_fuel(run_context)
        primary_fbp = await calculate_primary_fbp(
            run_context, temporal_fuel, fmc, ffmc, bui, weather_keys
        )
        ignition_probability = await calculate_ignition_probability(
            run_context, temporal_fuel, ffmc, dmc, dc, isi, bui
        )
    except Exception as error:
        await run_context.write_manifest(error)
        raise
    await run_context.write_manifest()
    return DailyRasterKeys(
        fmc=fmc,
        weather=weather_keys,
        danger_rating=danger_rating,
        ffmc=ffmc,
        dmc=dmc,
        dc=dc,
        isi=isi,
        bui=bui,
        fwi=fwi,
        temporal_fuel=temporal_fuel,
        primary_fbp=primary_fbp,
        ignition_probability=ignition_probability,
    )
