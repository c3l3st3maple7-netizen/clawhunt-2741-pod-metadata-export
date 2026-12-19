"""HTTP layer: export creation, background packaging status, export history (S6-POD-033).

`POST .../exports` validates the request, stores a `queued` export record and returns 202
with the task/export identifier; the zip is assembled, uploaded to the S3-compatible
object store and the record finished by a background task. `GET .../exports/{export_id}`
reports `queued` / `processing` / `completed` / `failed`, and once completed carries a
1-hour pre-signed URL signed by the object storage service.

Authentication/authorization for the admin console is provided by the platform gateway
(the `X-User-Id` header it injects); this service validates the header's shape and records
it as `created_by`. See README "integration points".
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from functools import partial

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import DistributionExport, Episode, SessionLocal
from app.export import (
    ExportError,
    package_file_list,
    run_export_job,
    validate_export_request,
)
from app.storage import LINK_TTL_SECONDS, ObjectStore

PLATFORMS = ("xiaoyuzhou", "ximalaya", "generic")

TaskRunner = Callable[[Callable[[], None]], None]


class ExportIn(BaseModel):
    platform: str = Field(min_length=1, max_length=40)


def get_session() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _user_id(raw: str | None) -> uuid.UUID | None:
    if raw is None or raw == "":
        return None
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "invalid_user_id"}) from exc


def _episode_or_404(session: Session, episode_id: uuid.UUID) -> Episode:
    episode = session.get(Episode, episode_id)
    if episode is None or episode.deleted_at is not None:
        raise HTTPException(status_code=404, detail={"code": "episode_not_found"})
    return episode


def create_app(
    storage: ObjectStore | None = None,
    task_runner: TaskRunner | None = None,
) -> FastAPI:
    app = FastAPI(title="S6-POD-033 external podcast export packages")
    store = storage

    def _store() -> ObjectStore:
        if store is None:  # pragma: no cover - startup misconfiguration
            raise HTTPException(status_code=503, detail={"code": "storage_not_configured"})
        return store

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.post("/api/admin/podcast/episodes/{episode_id}/exports", status_code=202)
    def create_export(
        episode_id: uuid.UUID,
        body: ExportIn,
        response: Response,
        background: BackgroundTasks,
        session: Session = Depends(get_session),
        x_user_id: str | None = Header(default=None),
    ) -> dict:
        if body.platform not in PLATFORMS:
            raise HTTPException(status_code=422, detail={"code": "unknown_platform"})
        created_by = _user_id(x_user_id)
        episode = _episode_or_404(session, episode_id)
        store_ref = _store()
        try:
            validate_export_request(session, episode, body.platform, store_ref)
        except ExportError as exc:
            raise HTTPException(
                status_code=exc.status_code, detail={"code": exc.code, **exc.detail}
            ) from exc

        record = DistributionExport(
            org_id=episode.org_id,
            site_id=episode.site_id,
            episode_id=episode.id,
            platform=body.platform,
            status="queued",
            created_by=created_by,
        )
        session.add(record)
        session.commit()

        status_url = f"/api/admin/podcast/episodes/{episode.id}/exports/{record.id}"
        job: Callable[[], None] = partial(run_export_job, record.id, store_ref, SessionLocal)
        if task_runner is not None:
            task_runner(job)
        else:
            background.add_task(job)
        response.headers["Location"] = status_url
        return {
            "export_id": str(record.id),
            "task_id": str(record.id),
            "episode_id": str(episode.id),
            "platform": body.platform,
            "status": "queued",
            "status_url": status_url,
        }

    @app.get("/api/admin/podcast/episodes/{episode_id}/exports")
    def list_exports(
        episode_id: uuid.UUID,
        platform: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        session: Session = Depends(get_session),
    ) -> dict:
        _episode_or_404(session, episode_id)
        statement = (
            select(DistributionExport)
            .where(DistributionExport.episode_id == episode_id)
            .where(DistributionExport.deleted_at.is_(None))
            .order_by(DistributionExport.created_at.desc(), DistributionExport.id)
            .limit(limit)
            .offset(offset)
        )
        if platform:
            statement = statement.where(DistributionExport.platform == platform)
        rows = session.execute(statement).scalars()
        return {"items": [_export_row(row) for row in rows]}

    @app.get("/api/admin/podcast/episodes/{episode_id}/exports/{export_id}")
    def export_detail(
        episode_id: uuid.UUID,
        export_id: uuid.UUID,
        session: Session = Depends(get_session),
    ) -> dict:
        row = session.get(DistributionExport, export_id)
        if row is None or row.episode_id != episode_id or row.deleted_at is not None:
            raise HTTPException(status_code=404, detail={"code": "export_not_found"})
        payload = _export_row(row)
        if row.status == "completed" and row.file_key:
            episode = session.get(Episode, episode_id)
            payload["download_url"] = _store().signed_url(
                row.file_key, ttl_seconds=LINK_TTL_SECONDS
            )
            payload["expires_in"] = LINK_TTL_SECONDS
            payload["files"] = package_file_list(episode) if episode is not None else None
            payload["truncated_fields"] = row.truncated_fields
            payload["cover_placeholder"] = row.cover_placeholder
        else:
            payload["download_url"] = None
            payload["expires_in"] = None
            payload["files"] = None
            payload["truncated_fields"] = None
            payload["cover_placeholder"] = None
        return payload

    @app.get("/api/admin/podcast/episodes/{episode_id}/export-plan")
    def export_plan(episode_id: uuid.UUID, session: Session = Depends(get_session)) -> dict:
        episode = _episode_or_404(session, episode_id)
        return {"files": package_file_list(episode)}

    return app


def _export_row(row: DistributionExport) -> dict:
    return {
        "id": str(row.id),
        "episode_id": str(row.episode_id),
        "platform": row.platform,
        "status": row.status,
        "file_key": row.file_key,
        "error_code": row.error_code,
        "created_by": str(row.created_by) if row.created_by else None,
        "created_at": row.created_at.isoformat(),
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
    }
