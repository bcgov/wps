"""Tests for a step of an FWI graph: the rasters it reads and writes."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.fwi_graph import DAILY_FWI_GRAPH, HOURLY_FWI_GRAPH
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser


@pytest.mark.parametrize(
    "graph,when,expected",
    [
        (
            DAILY_FWI_GRAPH,
            datetime(2025, 7, 4, 20, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/2025/07/03/ffmc_20250703.tif",
                FWIParameter.DMC: "sfms_ng/actual/2025/07/03/dmc_20250703.tif",
                FWIParameter.DC: "sfms_ng/actual/2025/07/03/dc_20250703.tif",
            },
        ),
        (
            HOURLY_FWI_GRAPH,
            datetime(2025, 7, 4, 21, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/04/20/ffmc_2025070420.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/04/bui_20250704.tif",
            },
        ),
        (
            HOURLY_FWI_GRAPH,
            datetime(2025, 7, 4, 0, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/03/23/ffmc_2025070323.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/03/bui_20250703.tif",
            },
        ),
        (
            HOURLY_FWI_GRAPH,
            datetime(2025, 7, 4, 20, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/04/19/ffmc_2025070419.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/04/bui_20250704.tif",
            },
        ),
    ],
    ids=["daily", "hourly after 20 UTC", "hourly at midnight", "hourly at 20 UTC"],
)
def test_seed_keys_are_the_previous_steps_carried_forward_indices_and_the_daily_external_inputs(
    graph, when: datetime, expected
):
    keys = graph.rasters_at(when, RunType.ACTUAL, SFMSNGRasterAddresser()).seed_keys()

    assert keys == expected


@pytest.mark.anyio
@pytest.mark.parametrize("missing_param", [FWIParameter.FFMC, FWIParameter.DMC, FWIParameter.DC])
async def test_missing_seeds_are_only_the_ones_that_dont_exist(missing_param: FWIParameter):
    addresser = MagicMock()
    addresser.get_index_key.side_effect = lambda dt, param, run_type, cadence: (
        f"{run_type.value}_{param.value}_{dt:%Y%m%d}.tif"
    )
    missing_key = f"actual_{missing_param.value}_20240703.tif"
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda key: key != missing_key)
    datetime_to_process = datetime(2024, 7, 4, 20, tzinfo=timezone.utc)

    step = DAILY_FWI_GRAPH.rasters_at(datetime_to_process, RunType.ACTUAL, addresser)

    missing = await step.missing_seeds(s3_client)

    assert missing == [f"{missing_param.value}={missing_key}"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "graph,hour,expected",
    [
        (DAILY_FWI_GRAPH, 20, []),
        (HOURLY_FWI_GRAPH, 3, ["bui=sfms_ng/actual/2025/07/03/bui_20250703.tif"]),
        (HOURLY_FWI_GRAPH, 21, ["bui=sfms_ng/actual/2025/07/04/bui_20250704.tif"]),
    ],
    ids=["daily has none", "hourly before 20 UTC", "hourly after 20 UTC"],
)
async def test_missing_seeds_can_be_limited_to_what_the_graph_reads_from_outside(
    graph, hour: int, expected: list[str]
):
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=False)
    when = datetime(2025, 7, 4, hour, tzinfo=timezone.utc)

    step = graph.rasters_at(when, RunType.ACTUAL, SFMSNGRasterAddresser())

    missing = await step.missing_seeds(s3_client, graph.external_inputs)

    assert missing == expected


@pytest.mark.anyio
@pytest.mark.parametrize("existing", [3, 2], ids=["all three indices", "ISI missing"])
async def test_a_step_is_complete_when_all_its_indices_exist(existing: int):
    addresser = SFMSNGRasterAddresser()
    when = datetime(2025, 7, 4, 3, tzinfo=timezone.utc)
    present = {
        addresser.get_index_key(when, param, RunType.ACTUAL, HOURLY_FWI_GRAPH.cadence)
        for param in (FWIParameter.FFMC, FWIParameter.FWI, FWIParameter.ISI)[:existing]
    }
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda *keys: set(keys) <= present)

    complete = await HOURLY_FWI_GRAPH.rasters_at(when, RunType.ACTUAL, addresser).is_complete(
        s3_client
    )

    assert complete is (existing == 3)


def test_a_forecasts_first_day_writes_forecasts_from_actual_seeds():
    when = datetime(2025, 7, 5, 20, tzinfo=timezone.utc)
    step = DAILY_FWI_GRAPH.rasters_at(
        when, RunType.FORECAST, SFMSNGRasterAddresser(), seed_run_type=RunType.ACTUAL
    )

    assert step.seed_keys()[FWIParameter.FFMC] == "sfms_ng/actual/2025/07/04/ffmc_20250704.tif"
    assert step.output_keys()[FWIParameter.FFMC] == "sfms_ng/forecast/2025/07/05/ffmc_20250705.tif"


def test_a_step_reads_seeds_of_its_own_run_type_by_default():
    step = DAILY_FWI_GRAPH.rasters_at(
        datetime(2025, 7, 5, 20, tzinfo=timezone.utc), RunType.ACTUAL, None
    )

    assert step.seed_run_type == RunType.ACTUAL
