"""Background packaging state on distribution_exports.

Revision ID: 0002_export_status
Revises: 0001_initial
Create Date: 2026-12-20

The POST handler now creates a `queued` record and a background task fills it in:
status (queued/processing/completed/failed), error_code, truncated_fields,
cover_placeholder, started_at, completed_at. `file_key` is written when the zip has been
uploaded, so it becomes nullable. Rows written by the v1 synchronous flow already had a
package and are marked `completed`.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_export_status"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column(
        "distribution_exports",
        sa.Column("status", sa.String(length=16), nullable=False, server_default="queued"),
    )
    op.add_column(
        "distribution_exports", sa.Column("error_code", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "distribution_exports", sa.Column("truncated_fields", sa.Integer(), nullable=True)
    )
    op.add_column(
        "distribution_exports", sa.Column("cover_placeholder", sa.Boolean(), nullable=True)
    )
    op.add_column("distribution_exports", sa.Column("started_at", TZ, nullable=True))
    op.add_column("distribution_exports", sa.Column("completed_at", TZ, nullable=True))
    op.alter_column(
        "distribution_exports",
        "file_key",
        existing_type=sa.String(length=400),
        nullable=True,
    )
    op.execute("UPDATE distribution_exports SET status = 'completed' WHERE file_key IS NOT NULL")


def downgrade() -> None:
    op.execute(
        "UPDATE distribution_exports SET file_key = 'migrated/unavailable' WHERE file_key IS NULL"
    )
    op.alter_column(
        "distribution_exports",
        "file_key",
        existing_type=sa.String(length=400),
        nullable=False,
    )
    for column in (
        "completed_at",
        "started_at",
        "cover_placeholder",
        "truncated_fields",
        "error_code",
        "status",
    ):
        op.drop_column("distribution_exports", column)
