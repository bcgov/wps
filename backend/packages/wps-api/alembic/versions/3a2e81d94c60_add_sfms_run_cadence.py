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
    # shared weather jobs cannot classify a run, and conflicting evidence stays unknown
    op.execute(
        """
        WITH evidence AS (
            SELECT r.id,
                r.run_type = 'forecast' OR EXISTS (
                    SELECT 1 FROM sfms_run_log l
                    WHERE l.sfms_run_id = r.id AND l.job_name IN (
                        'ffmc_interpolation', 'dmc_interpolation', 'dc_interpolation',
                        'danger_rating_interpolation', 'ffmc_calculation', 'dmc_calculation',
                        'dc_calculation', 'isi_calculation', 'bui_calculation', 'fwi_calculation',
                        'foliar_moisture_content', 'temporal_fuel', 'primary_fbp_calculation'
                    )
                ) AS daily,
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
        WHERE r.id = e.id AND e.daily <> e.hourly
        """
    )


def downgrade():
    op.drop_constraint("ck_sfms_run_cadence", "sfms_run", type_="check")
    op.drop_column("sfms_run", "cadence")
