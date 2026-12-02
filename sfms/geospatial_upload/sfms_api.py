from __future__ import print_function

import datetime
import os
import shutil
from collections import namedtuple

try:
    from ConfigParser import Error as ConfigError
    from ConfigParser import RawConfigParser
except ImportError:
    from configparser import Error as ConfigError
    from configparser import RawConfigParser

try:
    from urllib2 import HTTPError, Request, URLError, urlopen
except ImportError:
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen


Layer = namedtuple("Layer", ["name", "family", "parameter", "sde_name"])


# uncomment a layer here to enable it in both API scripts
# entries contain the legacy name, API family, parameter and SDE suffix
DAILY_LAYERS = (
    Layer("TEMP", "weather", "temperature", "TEMPERATURE"),
    Layer("RH", "weather", "relative_humidity", "RELATIVE_HUMIDITY"),
    Layer("PCP", "weather", "precipitation", "PRECIPITATION"),
    Layer("WD", "weather", "wind_direction", "WIND_DIRECTION"),
    Layer("WS", "weather", "wind_speed", "WIND_SPEED"),
    # Layer("PC", "weather", "grass_curing", "PERCENT_CURING"),
    # Layer("BUI", "fwi", "bui", "BUILDUP_INDEX"),
    # Layer("DC", "fwi", "dc", "DROUGHT_CODE"),
    # Layer("DMC", "fwi", "dmc", "DUFF_MOISTURE_CODE"),
    # Layer("FFMC", "fwi", "ffmc", "FINE_FUEL_MOISTURE_CODE"),
    # Layer("FWI", "fwi", "fwi", "FIRE_WEATHER_INDEX"),
    # Layer("ISI", "fwi", "isi", "INITIAL_SPREAD_INDEX"),
    # Layer("DR", "fwi", "danger_rating", "DANGER_RATING"),
    # Layer("WIPP", "fwi", "wipp", "WILDFIRE_IGNITION_PROBABILITY"),
    # Layer("CFB", "fbp", "cfb", "CROWN_FRACTION_BURNED"),
    # Layer("FMC", "fbp", "fmc", "FOLIAR_MOISTURE_CONTENT"),
    # Layer("FS", "fbp", "fire_area_30min", "FIRE_SIZE_30_MINUTES"),
    # Layer("HFI", "fbp", "hfi", "HEAD_FIRE_INTENSITY"),
    # Layer("ROS", "fbp", "ros", "RATE_OF_SPREAD"),
    # Layer("SFC", "fbp", "sfc", "SURFACE_FUEL_CONSUMPTION"),
    # Layer("TFC", "fbp", "tfc", "TOTAL_FUEL_CONSUMPTION"),
)
DOWNLOAD_TIMEOUT = 60


def load_config(path):
    """read required API and SDE settings from the sfms section of an INI file."""
    parser = RawConfigParser()
    invalid_config = False
    try:
        if not parser.read(path):
            raise IOError("Could not read SFMS configuration file")
        config = {
            "SFMS_API_URL": parser.get("sfms", "api_url").strip(),
            "SFMS_API_KEY": parser.get("sfms", "api_key").strip(),
            "SDE_FEATURE_CLASS_PREFIX": parser.get("sfms", "sde_feature_class_prefix").strip(),
        }
    except ConfigError:
        invalid_config = True

    # raise outside the handler so parser errors cannot expose credentials in tracebacks
    if invalid_config:
        raise ValueError(
            "Invalid SFMS configuration: check [sfms], api_url, api_key and sde_feature_class_prefix"
        )

    for key in ("SFMS_API_URL", "SFMS_API_KEY", "SDE_FEATURE_CLASS_PREFIX"):
        if not config.get(key):
            raise ValueError("Missing required configuration: %s" % key)
    config["SFMS_API_URL"] = config["SFMS_API_URL"].rstrip("/")
    return config


def api_date(for_date):
    """translate the legacy date without changing its calendar day."""
    if len(for_date) != 8 or not for_date.isdigit():
        raise ValueError("Expected a date in YYYYMMDD format")
    return datetime.datetime.strptime(for_date, "%Y%m%d").strftime("%Y-%m-%d")


def download_daily_raster(layer, for_date, output_dir, config):
    """download one daily actuals raster using its legacy layer name."""
    layers = dict((entry.name, entry) for entry in DAILY_LAYERS)
    selected = layers[layer]
    url = "%s/api/sfms/v1/daily/%s/%s/%s?run_type=actual" % (
        config["SFMS_API_URL"],
        selected.family,
        api_date(for_date),
        selected.parameter,
    )
    request = Request(url, headers={"X-API-Key": config["SFMS_API_KEY"]})
    destination = os.path.join(output_dir, "%s%s.tif" % (layer, for_date))

    try:
        response = urlopen(request, timeout=DOWNLOAD_TIMEOUT)
    except HTTPError as error:
        if error.fp is not None:
            error.close()
        if error.code == 404:
            print("Raster missing, skipping", layer, "for", for_date)
            return None
        raise RuntimeError("Download failed for %s: HTTP %s" % (layer, error.code))
    except URLError:
        raise RuntimeError("Could not connect to the SFMS API for %s" % layer)

    try:
        if response.getcode() != 200:
            raise ValueError("Expected a complete raster response for %s" % layer)
        with open(destination, "wb") as output:
            shutil.copyfileobj(response, output)
    finally:
        response.close()
    return destination


def download_daily_rasters(for_date, output_dir, config):
    """download available daily actuals before the caller changes the GDB."""
    api_date(for_date)
    downloaded_rasters = {}
    for layer in DAILY_LAYERS:
        print("Downloading", layer.name, "for", for_date)
        raster = download_daily_raster(layer.name, for_date, output_dir, config)
        if raster is not None:
            downloaded_rasters[layer.name] = raster
    return downloaded_rasters
