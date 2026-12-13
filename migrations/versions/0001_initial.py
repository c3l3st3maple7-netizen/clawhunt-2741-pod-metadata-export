"""Episode, guest authorization tables and distribution_exports.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-13

Mirrors app/db.py: UUID primary keys, org_id/site_id, created_at/created_by/updated_at and
the deleted_at soft-delete column on every business table.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

TZ = sa.DateTime(timezone=True)
NOW = sa.text("now()")
JSON = postgresql.JSONB(astext_type=sa.Text())


def _standard_columns() -> list[sa.Column]:
    return [
        sa.Column("created_at", TZ, server_default=NOW, nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", TZ, server_default=NOW, nullable=False),
        sa.Column("deleted_at", TZ, nullable=True),
    ]


def _index(table: str, *columns: str) -> None:
    op.create_index(f"ix_{table}_{'_'.join(columns)}", table, list(columns))


def upgrade() -> None:
    op.create_table(
        "pod_export_episode",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("subtitle", sa.String(length=200), nullable=False),
        sa.Column("intro_text", sa.Text(), nullable=False),
        sa.Column("disclosure_text", sa.Text(), nullable=False),
        sa.Column("chapters", JSON, nullable=False),
        sa.Column("tags", JSON, nullable=False),
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("episode_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("publish_at", TZ, nullable=True),
        sa.Column("audio_key", sa.String(length=300), nullable=False),
        sa.Column("audio_bytes", sa.Integer(), nullable=False),
        sa.Column("cover_image_key", sa.String(length=300), nullable=False),
        *_standard_columns(),
        sa.PrimaryKeyConstraint("id"),
    )
    _index("pod_export_episode", "org_id")
    _index("pod_export_episode", "site_id")
    _index("pod_export_episode", "status")

    op.create_table(
        "pod_export_guest",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("usage_channels", JSON, nullable=False),
        *_standard_columns(),
        sa.PrimaryKeyConstraint("id"),
    )
    _index("pod_export_guest", "org_id")
    _index("pod_export_guest", "site_id")

    op.create_table(
        "pod_export_episode_guest",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("guest_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        *_standard_columns(),
        sa.ForeignKeyConstraint(["episode_id"], ["pod_export_episode.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["guest_id"], ["pod_export_guest.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    _index("pod_export_episode_guest", "org_id")
    _index("pod_export_episode_guest", "site_id")
    _index("pod_export_episode_guest", "episode_id")
    _index("pod_export_episode_guest", "guest_id")

    op.create_table(
        "distribution_exports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("episode_id", sa.Uuid(), nullable=False),
        sa.Column("platform", sa.String(length=24), nullable=False),
        sa.Column("file_key", sa.String(length=400), nullable=False),
        *_standard_columns(),
        sa.ForeignKeyConstraint(["episode_id"], ["pod_export_episode.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    _index("distribution_exports", "org_id")
    _index("distribution_exports", "site_id")
    _index("distribution_exports", "episode_id")
    _index("distribution_exports", "platform")


def downgrade() -> None:
    op.drop_table("distribution_exports")
    op.drop_table("pod_export_episode_guest")
    op.drop_table("pod_export_guest")
    op.drop_table("pod_export_episode")
