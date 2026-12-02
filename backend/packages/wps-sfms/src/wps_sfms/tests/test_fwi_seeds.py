"""Tests for the seeds an FWI graph starts a step from."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.fwi_graph import DAILY_FWI, HOURLY_FWI
from wps_sfms.fwi_seeds import missing_external_inputs, missing_seed_keys, seed_keys
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser


@pytest.mark.parametrize(
    "graph,when,expected",
    [
        (
            DAILY_FWI,
            datetime(2025, 7, 4, 20, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/2025/07/03/ffmc_20250703.tif",
                FWIParameter.DMC: "sfms_ng/actual/2025/07/03/dmc_20250703.tif",
                FWIParameter.DC: "sfms_ng/actual/2025/07/03/dc_20250703.tif",
            },
        ),
        (
            HOURLY_FWI,
            datetime(2025, 7, 4, 21, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/04/20/ffmc_2025070420.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/04/bui_20250704.tif",
            },
        ),
        (
            HOURLY_FWI,
            datetime(2025, 7, 4, 0, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/03/23/ffmc_2025070323.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/03/bui_20250703.tif",
            },
        ),
    ],
    ids=["daily", "hourly after 20 UTC", "hourly at midnight"],
)
def test_seeds_are_the_previous_steps_carried_forward_indices_and_the_daily_external_inputs(
    graph, when: datetime, expected
):
    keys = seed_keys(graph, when, SFMSNGRasterAddresser(), RunType.ACTUAL)

    assert keys == expected


@pytest.mark.anyio
@pytest.mark.parametrize("missing_param", [FWIParameter.FFMC, FWIParameter.DMC, FWIParameter.DC])
async def test_missing_seed_keys_returns_only_missing_keys(missing_param: FWIParameter):
    addresser = MagicMock()
    addresser.get_index_key.side_effect = lambda dt, param, run_type, cadence: (
        f"{run_type.value}_{param.value}_{dt:%Y%m%d}.tif"
    )
    missing_key = f"actual_{missing_param.value}_20240703.tif"
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda key: key != missing_key)
    datetime_to_process = datetime(2024, 7, 4, 20, tzinfo=timezone.utc)

    missing = await missing_seed_keys(
        DAILY_FWI, datetime_to_process, addresser, s3_client, RunType.ACTUAL
    )

    assert missing == [f"{missing_param.value}={missing_key}"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "graph,hour,expected",
    [
        (DAILY_FWI, 20, []),
        (HOURLY_FWI, 3, ["bui=sfms_ng/actual/2025/07/03/bui_20250703.tif"]),
        (HOURLY_FWI, 21, ["bui=sfms_ng/actual/2025/07/04/bui_20250704.tif"]),
    ],
    ids=["daily has none", "hourly before 20 UTC", "hourly after 20 UTC"],
)
async def test_missing_external_inputs_checks_only_what_the_graph_reads_from_outside(
    graph, hour: int, expected: list[str]
):
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=False)
    when = datetime(2025, 7, 4, hour, tzinfo=timezone.utc)

    missing = await missing_external_inputs(
        graph, when, SFMSNGRasterAddresser(), s3_client, RunType.ACTUAL
    )

    assert missing == expected
