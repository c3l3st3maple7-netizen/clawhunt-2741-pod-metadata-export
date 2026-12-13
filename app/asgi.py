"""ASGI entry point: `uvicorn app.asgi:app` serves the real HTTP endpoints.

The object store root comes from EXPORT_STORAGE_ROOT (default var/objects); the signing
secret from EXPORT_LINK_SECRET; the database from DATABASE_URL. Nothing else is required.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI

from app.main import create_app
from app.storage import LocalObjectStorage


def make_app() -> FastAPI:
    root = Path(os.environ.get("EXPORT_STORAGE_ROOT", "var/objects"))
    return create_app(LocalObjectStorage(root))


app = make_app()
