"""Model for tracking SFMS job runs."""

import enum

from sqlalchemy import ARRAY, CheckConstraint, Column, Date, Enum, ForeignKey, Integer, String

from wps_shared.db.models import Base
from wps_shared.db.models.auto_spatial_advisory import RunTypeEnum
from wps_shared.db.models.common import TZTimeStamp


class SFMSRunCadence(str, enum.Enum):
    """Time steps represented by an SFMS run."""

    DAILY = "daily"
    HOURLY = "hourly"


class SFMSRunLogJobName(str, enum.Enum):
    """Valid SFMS job names."""

    # weather
    TEMPERATURE_INTERPOLATION = "temperature_interpolation"
    HOURLY_TEMPERATURE_INTERPOLATION = "hourly_temperature_interpolation"
    PRECIPITATION_INTERPOLATION = "precipitation_interpolation"
    HOURLY_PRECIPITATION_INTERPOLATION = "hourly_precipitation_interpolation"
    RH_INTERPOLATION = "rh_interpolation"
    HOURLY_RH_INTERPOLATION = "hourly_rh_interpolation"
    WIND_SPEED_INTERPOLATION = "wind_speed_interpolation"
    HOURLY_WIND_SPEED_INTERPOLATION = "hourly_wind_speed_interpolation"
    WIND_DIRECTION_INTERPOLATION = "wind_direction_interpolation"
    HOURLY_WIND_DIRECTION_INTERPOLATION = "hourly_wind_direction_interpolation"

    # FWI
    FFMC_INTERPOLATION = "ffmc_interpolation"
    HOURLY_FFMC_INTERPOLATION = "hourly_ffmc_interpolation"
    DMC_INTERPOLATION = "dmc_interpolation"
    DC_INTERPOLATION = "dc_interpolation"
    DANGER_RATING_INTERPOLATION = "danger_rating_interpolation"
    FFMC_CALCULATION = "ffmc_calculation"
    HOURLY_FFMC_CALCULATION = "hourly_ffmc_calculation"
    DMC_CALCULATION = "dmc_calculation"
    DC_CALCULATION = "dc_calculation"
    ISI_CALCULATION = "isi_calculation"
    HOURLY_ISI_CALCULATION = "hourly_isi_calculation"
    BUI_CALCULATION = "bui_calculation"
    FWI_CALCULATION = "fwi_calculation"
    HOURLY_FWI_CALCULATION = "hourly_fwi_calculation"

    # FBP
    FOLIAR_MOISTURE_CONTENT = "foliar_moisture_content"
    TEMPORAL_FUEL = "temporal_fuel"
    PRIMARY_FBP_CALCULATION = "primary_fbp_calculation"


class SFMSRunLogStatus(str, enum.Enum):
    """Valid SFMS run log statuses."""

    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"


class SFMSRunLog(Base):
    """Log of SFMS job interpolations with run status and timing."""

    __tablename__ = "sfms_run_log"
    __table_args__ = {
        "comment": "Tracks SFMS interpolation runs with execution timestamps and status."
    }

    id = Column(Integer, primary_key=True, index=True)
    job_name = Column(String, nullable=False, index=True)
    completed_at = Column(TZTimeStamp, nullable=True)
    status = Column(String, nullable=False)
    sfms_run_id = Column(Integer, ForeignKey("sfms_run.id"), nullable=False)


class SFMSRun(Base):
    """A class representing actual and forecast runs of SFMS and the stations used."""

    __tablename__ = "sfms_run"
    __table_args__ = (
        CheckConstraint("cadence IN ('daily', 'hourly')", name="ck_sfms_run_cadence"),
        {"comment": "Tracks SFMS job runs and the stations used."},
    )

    id = Column(Integer, primary_key=True, index=True)
    run_type = Column(Enum(RunTypeEnum), nullable=False, index=True)
    target_date = Column(Date, nullable=False, index=True)
    run_datetime = Column(TZTimeStamp, nullable=False, index=True)
    stations = Column(ARRAY(Integer), nullable=False)
    # historical weather-only runs may lack logs that identify their cadence
    cadence = Column(String, nullable=True)
