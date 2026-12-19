"""Podcast episode, guest authorization and distribution export schema (S6-POD-033).

Conventions from the ticket's unified spec: every business table carries
id(UUID) / org_id / site_id / created_at / created_by / updated_at / deleted_at, and rows
are soft-deleted (`deleted_at`), never removed. Money is not part of this ticket.

The connection string is read only from the DATABASE_URL environment variable.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, create_engine, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

try:
    DATABASE_URL = os.environ["DATABASE_URL"]
except KeyError as exc:  # fail loudly, never fall back to a default DSN
    raise RuntimeError(
        "DATABASE_URL is not set (postgresql+psycopg://user:pw@host:port/db)"
    ) from exc

engine = create_engine(DATABASE_URL, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)

# An export may only run for an episode that is ready, scheduled or published.
READY_STATUSES = ("ready", "scheduled", "published")


class Base(DeclarativeBase):
    pass


class Episode(Base):
    __tablename__ = "pod_export_episode"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(index=True)
    title: Mapped[str] = mapped_column(String(300))
    subtitle: Mapped[str] = mapped_column(String(200), default="")
    intro_text: Mapped[str] = mapped_column(Text, default="")
    disclosure_text: Mapped[str] = mapped_column(Text, default="")
    chapters: Mapped[list] = mapped_column(JSONB, default=list)
    tags: Mapped[list] = mapped_column(JSONB, default=list)
    season: Mapped[int] = mapped_column(default=1)
    episode_no: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    publish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    audio_key: Mapped[str] = mapped_column(String(300))
    audio_bytes: Mapped[int] = mapped_column(default=0)
    cover_image_key: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Guest(Base):
    __tablename__ = "pod_export_guest"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    usage_channels: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EpisodeGuest(Base):
    __tablename__ = "pod_export_episode_guest"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(index=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pod_export_episode.id", ondelete="CASCADE"), index=True
    )
    guest_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pod_export_guest.id"), index=True)
    position: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DistributionExport(Base):
    __tablename__ = "distribution_exports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(index=True)
    episode_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pod_export_episode.id", ondelete="CASCADE"), index=True
    )
    platform: Mapped[str] = mapped_column(String(24), index=True)
    # queued -> processing -> completed | failed (the background packaging task).
    status: Mapped[str] = mapped_column(String(16), default="queued")
    file_key: Mapped[str | None] = mapped_column(String(400), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    truncated_fields: Mapped[int | None] = mapped_column(nullable=True)
    cover_placeholder: Mapped[bool | None] = mapped_column(nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[uuid.UUID | None] = mapped_column(nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


def create_all() -> None:
    Base.metadata.create_all(engine)
