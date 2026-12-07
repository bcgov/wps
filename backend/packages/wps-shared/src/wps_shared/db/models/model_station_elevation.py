"""Model elevation intervals at station locations."""

from sqlalchemy import CheckConstraint, Column, Float, ForeignKey, Index, Integer, UniqueConstraint

from wps_shared.db.models import Base
from wps_shared.db.models.common import TZTimeStamp


class ModelStationElevation(Base):
    """Store one elevation across matching model run initializations.

    Matching samples infer coverage between them. No coverage is assumed beyond either bound.
    """

    __tablename__ = "model_station_elevations"
    __table_args__ = (
        UniqueConstraint("prediction_model_id", "station_code", "first_sampled_run_timestamp"),
        CheckConstraint(
            "first_sampled_run_timestamp <= last_sampled_run_timestamp",
            name="ck_model_station_elevation_bounds",
        ),
        Index(
            "ix_model_station_elevation_coverage",
            "prediction_model_id",
            "station_code",
            "first_sampled_run_timestamp",
            "last_sampled_run_timestamp",
        ),
    )
    id = Column(Integer, primary_key=True)
    prediction_model_id = Column(Integer, ForeignKey("prediction_models.id"), nullable=False)
    station_code = Column(Integer, nullable=False)
    elevation = Column(Float, nullable=False)
    # bounds use model initialization times, not forecast valid times or processing times
    first_sampled_run_timestamp = Column(TZTimeStamp, nullable=False)
    last_sampled_run_timestamp = Column(TZTimeStamp, nullable=False)
