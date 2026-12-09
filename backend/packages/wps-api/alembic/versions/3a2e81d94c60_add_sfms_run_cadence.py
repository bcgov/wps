"""Record SFMS run cadence and classify historical runs with cadence-specific logs.

Revision ID: 3a2e81d94c60
Revises: c7f32a981de4
"""

import sqlalchemy as sa
from alembic import op

revision = "3a2e81d94c60"
down_revision = "c7f32a981de4"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sfms_run", sa.Column("cadence", sa.String(), nullable=True))
    op.create_check_constraint("ck_sfms_run_cadence", "sfms_run", "cadence IN ('daily', 'hourly')")

    op.execute(
        """
        -- jobs linked through sfms_run_id identify the pipeline, even if the job failed
        -- shared weather jobs alone cannot distinguish daily from hourly processing
        WITH evidence AS (
            SELECT r.id,
                -- forecasts and the daily specific jobs identify daily processing
                r.run_type = 'forecast' OR EXISTS (
                    SELECT 1 FROM sfms_run_log l
                    WHERE l.sfms_run_id = r.id AND l.job_name IN (
                        'ffmc_interpolation', 'dmc_interpolation', 'dc_interpolation',
                        'danger_rating_interpolation', 'ffmc_calculation', 'dmc_calculation',
                        'dc_calculation', 'isi_calculation', 'bui_calculation', 'fwi_calculation',
                        'foliar_moisture_content', 'temporal_fuel', 'primary_fbp_calculation'
                    )
                ) AS daily,
                -- these job names are unique to hourly processing
                EXISTS (
                    SELECT 1 FROM sfms_run_log l
                    WHERE l.sfms_run_id = r.id AND l.job_name IN (
                        'hourly_ffmc_interpolation', 'hourly_ffmc_calculation',
                        'hourly_isi_calculation', 'hourly_fwi_calculation'
                    )
                ) AS hourly
            FROM sfms_run r
        )
        UPDATE sfms_run r
        SET cadence = CASE WHEN e.daily THEN 'daily' ELSE 'hourly' END
        FROM evidence e
        -- classify only when one pipeline matches; missing or conflicting evidence stays NULL here
        WHERE r.id = e.id AND e.daily <> e.hourly
        """
    )
    op.execute(
        """
        -- earlier SFMS runs only produced daily weather data
        -- remaining unclassified runs executed before December 1, 2026 UTC are therefore daily
        UPDATE sfms_run
        SET cadence = 'daily'
        WHERE cadence IS NULL
          AND run_datetime < TIMESTAMPTZ '2026-12-01 00:00:00+00'
        """
    )
    unresolved_count = (
        op.get_bind()
        .execute(sa.text("SELECT COUNT(*) FROM sfms_run WHERE cadence IS NULL"))
        .scalar_one()
    )
    if unresolved_count:
        raise RuntimeError(
            f"Cannot require SFMS cadence: {unresolved_count} runs remain unclassified"
        )
    op.alter_column("sfms_run", "cadence", existing_type=sa.String(), nullable=False)


def downgrade():
    op.drop_constraint("ck_sfms_run_cadence", "sfms_run", type_="check")
    op.drop_column("sfms_run", "cadence")
