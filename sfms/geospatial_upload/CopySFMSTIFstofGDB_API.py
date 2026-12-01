from __future__ import print_function

import datetime
import os
import shutil
import tempfile

import arcpy
from sfms_api import DAILY_LAYERS, download_daily_rasters, load_config

arcpy.gp.logHistory = False

DispatchDir = "E:\\SFMS\\DailyFeatureClasses"
APIConfigFile = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")

arcpy.env.overwriteOutput = True

now = datetime.datetime.now()
YYYYMMDD = now.strftime("%Y%m%d")
HH = now.strftime("%H")

if arcpy.GetArgumentCount() > 0:
    YYYYMMDD = arcpy.GetParameterAsText(0)
    HH = arcpy.GetParameterAsText(1)
print("Processing date: ", YYYYMMDD, "Hour: ", HH)

DispatchGDBName = "SFMSDaily_" + YYYYMMDD + HH + ".gdb"
DispatchGDB = DispatchDir + "\\" + DispatchGDBName

config = load_config(APIConfigFile)
InputTIFDir = tempfile.mkdtemp(prefix="sfms_api_")
try:
    # a failed download must leave the previous GDB available
    downloaded_rasters = download_daily_rasters(YYYYMMDD, InputTIFDir, config)

    if arcpy.Exists(DispatchGDB):
        arcpy.Delete_management(DispatchGDB)

    print("Creating ", DispatchGDB)
    arcpy.CreateFileGDB_management(DispatchDir, DispatchGDBName)

    for layer in DAILY_LAYERS:
        TIF = layer.name
        if TIF not in downloaded_rasters:
            continue
        TIFInGrid = downloaded_rasters[TIF]
        print("Processing ", TIF, " for ", YYYYMMDD)
        OutGrid = DispatchGDB + "\\" + TIF + "_" + YYYYMMDD

        # keep the existing projection arguments to preserve the output grid
        arcpy.ProjectRaster_management(
            TIFInGrid,
            OutGrid,
            DispatchDir + "\\NAD_1983_BC_Environment_Albers.prj",
            "",
            "",
            "",
            "",
            "",
        )
finally:
    shutil.rmtree(InputTIFDir)

print("Copy Daily SFMS API TIFs to fGDB completed")
