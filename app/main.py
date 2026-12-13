"""HTTP layer: export creation, signed download, export history (S6-POD-033).

Authentication/authorization for the admin console is provided by the platform gateway
(the `X-User-Id` header it injects); this service validates the header's shape and records
it as `created_by`. See README "integration points".
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import DistributionExport, Episode, SessionLocal
from app.export import ExportError, build_package, package_file_list
from app.storage import LinkExpired, LocalObjectStorage

PLATFORMS = ("xiaoyuzhou", "ximalaya", "generic")
LINK_TTL_SECONDS = 3600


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


def create_app(storage: LocalObjectStorage | None = None) -> FastAPI:
    app = FastAPI(title="S6-POD-033 external podcast export packages")
    store = storage

    def _store() -> LocalObjectStorage:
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
        session: Session = Depends(get_session),
        x_user_id: str | None = Header(default=None),
    ) -> dict:
        if body.platform not in PLATFORMS:
            raise HTTPException(status_code=422, detail={"code": "unknown_platform"})
        created_by = _user_id(x_user_id)
        episode = _episode_or_404(session, episode_id)
        try:
            result = build_package(session, episode, body.platform, _store(), created_by)
        except ExportError as exc:
            raise HTTPException(
                status_code=exc.status_code, detail={"code": exc.code, **exc.detail}
            ) from exc
        url = _store().signed_url(result.file_key, ttl_seconds=LINK_TTL_SECONDS)
        return {
            "export_id": str(result.export.id),
            "episode_id": str(episode.id),
            "platform": body.platform,
            "status": "packed",
            "download_url": url,
            "expires_in": LINK_TTL_SECONDS,
            "files": result.file_list,
            "truncated_fields": result.truncations,
            "cover_placeholder": result.cover_placeholder,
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
        payload["download_url"] = _store().signed_url(row.file_key, ttl_seconds=LINK_TTL_SECONDS)
        payload["expires_in"] = LINK_TTL_SECONDS
        return payload

    @app.get("/api/admin/podcast/episodes/{episode_id}/export-plan")
    def export_plan(episode_id: uuid.UUID, session: Session = Depends(get_session)) -> dict:
        episode = _episode_or_404(session, episode_id)
        return {"files": package_file_list(episode)}

    @app.get("/files/{file_key:path}")
    def download(
        file_key: str,
        expires: int = Query(...),
        signature: str = Query(...),
    ) -> FileResponse:
        store_ref = _store()
        try:
            store_ref.verify(file_key, expires, signature)
        except LinkExpired as exc:
            raise HTTPException(status_code=403, detail={"code": "link_expired"}) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail={"code": "bad_signature"}) from exc
        try:
            path = store_ref.path_for(file_key)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail={"code": "bad_signature"}) from exc
        if not path.is_file():
            raise HTTPException(status_code=404, detail={"code": "file_not_found"})
        return FileResponse(
            path,
            media_type="application/zip" if path.suffix == ".zip" else "application/octet-stream",
            filename=path.name,
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    return app


def _export_row(row: DistributionExport) -> dict:
    return {
        "id": str(row.id),
        "episode_id": str(row.episode_id),
        "platform": row.platform,
        "file_key": row.file_key,
        "created_by": str(row.created_by) if row.created_by else None,
        "created_at": row.created_at.isoformat(),
    }
