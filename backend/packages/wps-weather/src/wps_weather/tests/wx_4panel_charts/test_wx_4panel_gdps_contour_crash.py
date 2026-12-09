"""
Reproduces the crash that stopped GDPS 4-panel charts on 2026-12-07 (issue #5337).

The fixture is a 67x67 crop of the real ECCC file
20261207T00Z_MSC_GDPS_GeopotentialHeight_IsbL-0700_LatLon0.15_PT090H.grib2, around 145-155E,
65-55S, with the values unchanged. There, the global minimum of the field is exactly 2520 m
(252 dam), which is one of the 700 hPa contour levels, at three neighbouring grid points
(in dam, latitude rows -60.00, -59.85, -59.70; longitudes 150.00-150.60E):

    252.200  252.125  252.050  252.050  252.100
    252.050  252.000  252.000  252.000  252.050
    252.050  252.025  252.025  252.100  252.200

The only "252 dam line" matplotlib can trace is a zero-area loop along those three points. Cartopy
discards zero-area polygons, is left with an empty geometry for the whole level, and then fails to
project it: GEOSException "getX called on empty Point". In production that exception escapes the
chart job, which restarts from the same run every hour, so no later GDPS run is ever drawn.

The test runs on both the crop and the full global file, to show the crop alone is enough to
reproduce it. It fails on main with that exception, the same stack as production.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import cartopy.crs as ccrs
import matplotlib.pyplot as plt
import pytest
import xarray as xr

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    "grib",
    [
        "20261207T00Z_MSC_GDPS_GeopotentialHeight_IsbL-0700_PT090H_crop.grib2",
        "20261207T00Z_MSC_GDPS_GeopotentialHeight_IsbL-0700_LatLon0.15_PT090H.grib2",
    ],
    ids=["crop", "full"],
)
def test_plot_700hpa_survives_gdps_20261207t00z_f090(tmp_path, grib):
    # Imported here, not at module level: importing the real plotter at collection time binds it
    # onto the package and breaks test_plotter_factory's mocks, which run later.
    from wps_weather.wx_4panel_charts.plot_700mb import CFG_700, plot_700hpa

    ds_z700 = xr.open_dataset(FIXTURES / grib, engine="cfgrib", backend_kwargs={"indexpath": ""})
    # Relative humidity doesn't matter for the crash; a constant field keeps the test to one GRIB.
    ds_rh = xr.full_like(ds_z700, 50.0)
    # The same projection the chart runner gives its axes.
    ax = plt.figure().add_subplot(
        projection=ccrs.LambertConformal(central_longitude=-130.0, central_latitude=50.0)
    )
    try:
        plot_700hpa(
            {**CFG_700, "output_dir": str(tmp_path)},
            ax=ax,
            ds_z700=ds_z700,
            ds_rh850=ds_rh,
            ds_rh700=ds_rh,
            ds_rh500=ds_rh,
        )
    finally:
        plt.close("all")
        ds_z700.close()
