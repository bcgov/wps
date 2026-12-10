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
        UPDATE sfms_run
        SET cadence = CASE
            -- hourly processing was deployed to production on December 8, 2026
            -- introduced by https://github.com/bcgov/wps/pull/6106
            WHEN run_datetime < TIMESTAMPTZ '2026-12-08 00:00:00+00' THEN 'daily'
            -- daily jobs log FMC before weather and danger rating before FWI, even in winter
            -- either log identifies daily processing regardless of job status
            WHEN id IN (
                SELECT sfms_run_id
                FROM sfms_run_log
                WHERE job_name IN ('foliar_moisture_content', 'danger_rating_interpolation')
            ) THEN 'daily'
            -- hourly runs have neither daily marker and may skip all FWI jobs in winter
            ELSE 'hourly'
        END
        """
    )


def downgrade():
    op.drop_constraint("ck_sfms_run_cadence", "sfms_run", type_="check")
    op.drop_column("sfms_run", "cadence")
