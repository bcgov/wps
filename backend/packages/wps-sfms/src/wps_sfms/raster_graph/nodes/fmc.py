"""The foliar moisture content node: FMC from static rasters, shared by every run on a date."""

from collections.abc import Sequence

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import S3Key

from wps_sfms.processors.foliar_moisture_content import FoliarMoistureContentProcessor
from wps_sfms.raster_graph.node import Node, Produced
from wps_sfms.raster_inputs import FoliarMoistureContentInputs
from wps_sfms.rasters import DerivedRaster, RasterKeys, RasterPaths
from wps_sfms.run_context import SFMSRunContext


class FoliarMoistureContent(Node):
    """Foliar moisture content, from static rasters on the base fuel grid."""

    name = "fmc"
    writes = (DerivedRaster.FMC,)
    job_names = (SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,)

    async def produce(
        self,
        run_context: SFMSRunContext,
        reads: RasterPaths,
        writes: RasterKeys,
        station_weather: Sequence[SFMSStationWeather],
    ) -> Produced:
        return await calculate_fmc(run_context, writes[DerivedRaster.FMC])


async def calculate_fmc(run_context: SFMSRunContext, output_key: S3Key) -> Produced:
    """
    Ensure the FMC raster for the run's date, from static rasters on the base fuel grid.

    :param run_context: The run's run_context
    :param output_key: Key the date's FMC raster is written to, unless it already exists
    :return: The FMC raster, written by this run or reused from the first run on the date
    """
    target_date = run_context.target.target_datetime.date()
    addresser = run_context.raster_addresser
    fmc_inputs = FoliarMoistureContentInputs(
        fuel_key=run_context.base_fuel_raster_path,
        elevation_key=addresser.gdal_path(addresser.get_elevation_key()),
        latitude_key=addresser.gdal_path(addresser.get_latitude_key()),
        longitude_key=addresser.gdal_path(addresser.get_longitude_key()),
        output_keys={target_date: output_key},
    )
    # each forecast date reopens the static rasters; batch dates in one processor call
    # if FMC time matters
    fmc_keys = await run_context.track(
        SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,
        lambda: FoliarMoistureContentProcessor(run_context.raster_addresser).process(
            run_context.s3_client, multi_wps_dataset_context, fmc_inputs
        ),
    )
    # only the first run to process a date calculates its FMC; later runs reuse it
    if target_date in fmc_keys.reused_keys:
        return Produced(reused={DerivedRaster.FMC: fmc_keys.reused_keys[target_date]})
    return Produced(written={DerivedRaster.FMC: fmc_keys.processed_keys[target_date]})
