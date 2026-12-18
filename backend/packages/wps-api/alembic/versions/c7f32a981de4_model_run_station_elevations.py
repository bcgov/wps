"""Store model elevation intervals for Morecast stations."""

import sqlalchemy as sa
from alembic import op

revision = "c7f32a981de4"
down_revision = "8c1f4e9a2d70"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_station_elevations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "prediction_model_id",
            sa.Integer(),
            sa.ForeignKey("prediction_models.id"),
            nullable=False,
        ),
        sa.Column("station_code", sa.Integer(), nullable=False),
        sa.Column("elevation", sa.Float(), nullable=False),
        sa.Column("first_sampled_run_timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_sampled_run_timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("prediction_model_id", "station_code", "first_sampled_run_timestamp"),
        sa.CheckConstraint(
            "first_sampled_run_timestamp <= last_sampled_run_timestamp",
            name="ck_model_station_elevation_bounds",
        ),
    )
    op.create_index(
        "ix_model_station_elevation_coverage",
        "model_station_elevations",
        [
            "prediction_model_id",
            "station_code",
            "first_sampled_run_timestamp",
            "last_sampled_run_timestamp",
        ],
    )


def downgrade() -> None:
    op.drop_table("model_station_elevations")
