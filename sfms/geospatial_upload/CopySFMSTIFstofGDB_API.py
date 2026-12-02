from __future__ import print_function

import datetime
import os
import shutil
import tempfile

import arcpy
from sfms_api import DAILY_LAYERS, download_daily_rasters, load_config

DISPATCH_DIR = "E:\\SFMS\\DailyFeatureClasses"
API_CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.ini")

arcpy.gp.logHistory = False
arcpy.env.overwriteOutput = True

now = datetime.datetime.now()
raster_date = now.strftime("%Y%m%d")
processing_hour = now.strftime("%H")

if arcpy.GetArgumentCount() > 0:
    raster_date = arcpy.GetParameterAsText(0)
    processing_hour = arcpy.GetParameterAsText(1)
print("Processing date: ", raster_date, "Hour: ", processing_hour)

dispatch_gdb_name = "SFMSDaily_" + raster_date + processing_hour + ".gdb"
dispatch_gdb = DISPATCH_DIR + "\\" + dispatch_gdb_name

config = load_config(API_CONFIG_FILE)
download_dir = tempfile.mkdtemp(prefix="sfms_api_")
try:
    # a failed download must leave the previous GDB available
    downloaded_rasters = download_daily_rasters(raster_date, download_dir, config)

    if arcpy.Exists(dispatch_gdb):
        arcpy.Delete_management(dispatch_gdb)

    print("Creating ", dispatch_gdb)
    arcpy.CreateFileGDB_management(DISPATCH_DIR, dispatch_gdb_name)

    for layer in DAILY_LAYERS:
        layer_name = layer.name
        if layer_name not in downloaded_rasters:
            continue
        downloaded_raster_path = downloaded_rasters[layer_name]
        print("Processing ", layer_name, " for ", raster_date)
        projected_raster_path = dispatch_gdb + "\\" + layer_name + "_" + raster_date

        # keep the existing projection arguments to preserve the output grid
        arcpy.ProjectRaster_management(
            downloaded_raster_path,
            projected_raster_path,
            DISPATCH_DIR + "\\NAD_1983_BC_Environment_Albers.prj",
            "",
            "",
            "",
            "",
            "",
        )
finally:
    shutil.rmtree(download_dir)

print("Copy Daily SFMS API TIFs to fGDB completed")
