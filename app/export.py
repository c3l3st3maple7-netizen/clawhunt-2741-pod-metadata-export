"""Export package builder: authorization gate, zip layout, report.txt, background job.

Order of the pre-checks (mirrors the ticket): platform -> soft-delete -> episode status ->
guest authorization -> audio object. The POST handler runs them synchronously through
`validate_export_request()` before it creates a `queued` record, so a refused export leaves
no record and nothing in the object store. The zip itself is rendered and uploaded by
`run_export_job()` after the 202 response has gone out; the record then moves
queued -> processing -> completed (or failed with an `error_code`).
"""

from __future__ import annotations

import csv
import io
import json
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import READY_STATUSES, DistributionExport, Episode, EpisodeGuest, Guest, SessionLocal
from app.mapping import PlatformRule, cover_sizes, map_metadata, plain_text, platform_rule
from app.storage import ObjectStore

# Fixed entry timestamp so the same episode + platform always produce the same bytes.
ZIP_DATE_TIME = (2026, 1, 1, 0, 0, 0)
PLATFORM_CHANNEL = "podcast_platforms"


class ExportError(Exception):
    def __init__(self, code: str, status_code: int, detail: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.detail = detail or {}


@dataclass
class PackagePayload:
    """Everything the background job needs to finish an export."""

    zip_bytes: bytes
    file_list: list[str]
    truncations: int
    cover_placeholder: bool = False


def export_object_key(platform: str, episode_id: uuid.UUID, export_id: uuid.UUID) -> str:
    return f"exports/{platform}/{episode_id}/{export_id}.zip"


def episode_guests(
    session: Session, episode_id: uuid.UUID, org_id: uuid.UUID | None = None
) -> list[Guest]:
    """Guests linked to the episode, in display order, ignoring soft-deleted rows."""
    statement = (
        select(Guest)
        .join(EpisodeGuest, EpisodeGuest.guest_id == Guest.id)
        .where(EpisodeGuest.episode_id == episode_id)
        .where(EpisodeGuest.deleted_at.is_(None))
        .where(Guest.deleted_at.is_(None))
        .order_by(EpisodeGuest.position, Guest.display_name)
    )
    if org_id is not None:
        statement = statement.where(Guest.org_id == org_id)
    return list(session.execute(statement).scalars())


def assert_authorized(guests: list[Guest], platform_channels: str = PLATFORM_CHANNEL) -> None:
    missing = [g.display_name for g in guests if platform_channels not in (g.usage_channels or [])]
    if missing:
        raise ExportError(
            "guest_channel_not_authorized",
            422,
            {"platform_channel": platform_channels, "guests": missing},
        )


def zip_name_for_audio(key: str) -> str:
    """Place the original audio under audio/ and never let a key escape the zip tree."""
    parts = [
        part
        for part in PurePosixPath(str(key).replace("\\", "/")).parts
        if part not in ("", ".", "..", "/")
    ]
    name = parts[-1] if parts else "audio"
    if len(parts) >= 2 and parts[0] == "audio":
        return "/".join(parts)
    return f"audio/{name}"


def cover_bytes(cover_source: bytes | None, size: int) -> tuple[bytes, bool]:
    """Square JPEG cover; a broken upload falls back to a placeholder (reported, not silent)."""
    placeholder = False
    image: Image.Image
    if cover_source:
        try:
            image = Image.open(io.BytesIO(cover_source))
            image.load()
            image = ImageOps.fit(
                image.convert("RGB"), (size, size), method=Image.Resampling.LANCZOS
            )
        except (UnidentifiedImageError, OSError, ValueError):
            image = Image.new("RGB", (size, size), (24, 68, 112))
            placeholder = True
    else:
        image = Image.new("RGB", (size, size), (24, 68, 112))
        placeholder = True
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=88)
    return buffer.getvalue(), placeholder


def csv_bytes(metadata: dict, headers: tuple[str, ...]) -> bytes:
    """One-row CSV in the platform's column order; values are the mapped metadata."""
    aliases = {
        "album_title": "title",
        "summary": "subtitle",
        "description": "intro",
        "publish_at": "publish_time",
    }
    row: dict[str, str] = {}
    for header in headers:
        value = metadata.get(aliases.get(header, header), "")
        if isinstance(value, list):
            value = ",".join(str(item) for item in value)
        # One physical line per record: platform importers treat an embedded newline as a
        # new record. metadata.json keeps the paragraph breaks.
        row[header] = str(value).replace("\r", " ").replace("\n", " ").strip()
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(headers), lineterminator="\n")
    writer.writeheader()
    writer.writerow(row)
    return buffer.getvalue().encode("utf-8-sig")


def _read_audio(storage: ObjectStore, episode: Episode) -> bytes:
    try:
        return storage.get_bytes(episode.audio_key)
    except (FileNotFoundError, PermissionError) as exc:
        raise ExportError("audio_missing", 409, {"key": episode.audio_key}) from exc
    except Exception as exc:
        raise ExportError("storage_error", 502) from exc


def _read_cover(storage: ObjectStore, episode: Episode) -> bytes | None:
    if not episode.cover_image_key:
        return None
    try:
        return storage.get_bytes(episode.cover_image_key)
    except (FileNotFoundError, PermissionError):
        return None


def _add(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    info = zipfile.ZipInfo(name, date_time=ZIP_DATE_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    archive.writestr(info, data)


def _check_platform(platform: str) -> PlatformRule:
    try:
        return platform_rule(platform)
    except KeyError as exc:
        raise ExportError("unknown_platform", 422, {"platform": platform}) from exc


def _check_episode_state(episode: Episode) -> None:
    if episode.deleted_at is not None:
        raise ExportError("episode_not_found", 404, {"episode_id": str(episode.id)})
    if episode.status not in READY_STATUSES:
        raise ExportError("episode_not_ready", 409, {"status": episode.status})


def validate_export_request(
    session: Session, episode: Episode, platform: str, storage: ObjectStore
) -> None:
    """Synchronous gate for POST .../exports: pass before a background job is queued.

    platform -> soft-delete -> episode status -> guest authorization -> audio object.
    A refusal creates no record and uploads nothing.
    """
    _check_platform(platform)
    _check_episode_state(episode)
    guests = episode_guests(session, episode.id, org_id=episode.org_id)
    assert_authorized(guests)
    try:
        audio_present = storage.exists(episode.audio_key)
    except PermissionError as exc:
        raise ExportError("audio_missing", 409, {"key": episode.audio_key}) from exc
    except Exception as exc:
        raise ExportError("storage_unavailable", 503) from exc
    if not audio_present:
        raise ExportError("audio_missing", 409, {"key": episode.audio_key})


def render_package(
    session: Session,
    episode: Episode,
    platform: str,
    storage: ObjectStore,
) -> PackagePayload:
    """Build the deterministic zip in memory (reads audio and cover from the object store)."""
    rule = _check_platform(platform)
    _check_episode_state(episode)
    guests = episode_guests(session, episode.id, org_id=episode.org_id)
    assert_authorized(guests)

    audio_bytes = _read_audio(storage, episode)
    cover_source = _read_cover(storage, episode)
    names = [g.display_name for g in guests]
    mapping = map_metadata(episode, names, platform)

    files: dict[str, bytes] = {}
    files[zip_name_for_audio(episode.audio_key)] = audio_bytes
    placeholder_sizes: list[int] = []
    for size in cover_sizes():
        data, placeholder = cover_bytes(cover_source, size)
        files[f"covers/cover-{size}.jpg"] = data
        if placeholder:
            placeholder_sizes.append(size)
    files["metadata.json"] = json.dumps(mapping.metadata, ensure_ascii=False, indent=2).encode()
    files["metadata.csv"] = csv_bytes(mapping.metadata, rule.csv_headers)

    report_lines = [
        "export report",
        f"episode: {plain_text(episode.title)}",
        f"episode id: {episode.id}",
        f"platform: {platform}",
        f"episode status: {episode.status}",
        f"guests: {', '.join(mapping.metadata['guests']) or '-'}",
        f"chapters: {len(mapping.metadata['chapters'].splitlines())}",
        "",
        f"truncated fields: {len(mapping.truncations)}",
    ]
    report_lines += [f"- {item.line()}" for item in mapping.truncations]
    if placeholder_sizes:
        report_lines.append(
            "- cover: original image missing or unreadable; placeholder used for "
            + ", ".join(f"{size}x{size}" for size in placeholder_sizes)
        )
    files["report.txt"] = "\n".join(report_lines).encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in sorted(files):
            _add(archive, name, files[name])
    return PackagePayload(
        zip_bytes=buffer.getvalue(),
        file_list=sorted(files),
        truncations=len(mapping.truncations),
        cover_placeholder=bool(placeholder_sizes),
    )


def _mark_failed(session: Session, export_id: uuid.UUID, code: str) -> None:
    record = session.get(DistributionExport, export_id)
    if record is None:
        return
    record.status = "failed"
    record.error_code = code
    record.file_key = None
    record.completed_at = datetime.now(UTC)
    session.commit()


def run_export_job(
    export_id: uuid.UUID,
    storage: ObjectStore,
    session_factory: Callable[[], Session] = SessionLocal,
) -> None:
    """Background task: package the episode, upload the zip, finish the export record."""
    session = session_factory()
    try:
        record = session.get(DistributionExport, export_id)
        if record is None or record.deleted_at is not None:
            return
        record.status = "processing"
        record.started_at = datetime.now(UTC)
        session.commit()

        episode = session.get(Episode, record.episode_id)
        if episode is None:
            _mark_failed(session, export_id, "episode_not_found")
            return
        try:
            payload = render_package(session, episode, record.platform, storage)
        except ExportError as exc:
            _mark_failed(session, export_id, exc.code)
            return
        except Exception:
            session.rollback()
            _mark_failed(session, export_id, "packaging_failed")
            return

        file_key = export_object_key(record.platform, record.episode_id, export_id)
        try:
            storage.put(file_key, payload.zip_bytes, content_type="application/zip")
        except Exception:
            session.rollback()
            _mark_failed(session, export_id, "storage_error")
            return

        try:
            record = session.get(DistributionExport, export_id)
            if record is None:
                return
            record.file_key = file_key
            record.status = "completed"
            record.truncated_fields = payload.truncations
            record.cover_placeholder = payload.cover_placeholder
            record.completed_at = datetime.now(UTC)
            record.error_code = None
            session.commit()
        except Exception:
            session.rollback()
            try:
                storage.delete(file_key)
            except Exception:
                pass
            _mark_failed(session, export_id, "export_failed")
    finally:
        session.close()


def package_file_list(episode: Episode) -> list[str]:
    """The file list the export for this episode would produce (dry run, reads nothing)."""
    return sorted(
        [
            zip_name_for_audio(episode.audio_key),
            *[f"covers/cover-{size}.jpg" for size in cover_sizes()],
            "metadata.json",
            "metadata.csv",
            "report.txt",
        ]
    )
