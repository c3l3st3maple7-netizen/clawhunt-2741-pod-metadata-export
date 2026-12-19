"""ASGI entry point: `uvicorn app.asgi:app` serves the real HTTP endpoints.

The database comes from DATABASE_URL and the S3-compatible object store from
S3_ENDPOINT_URL / S3_BUCKET / S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY / S3_REGION.
Nothing else is required.
"""

from __future__ import annotations

from fastapi import FastAPI

from app.main import create_app
from app.storage import S3ObjectStorage


def make_app() -> FastAPI:
    return create_app(S3ObjectStorage.from_env())


app = make_app()
