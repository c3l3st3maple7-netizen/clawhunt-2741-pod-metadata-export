"""Fixtures: real PostgreSQL 16, a local object store, seeded data and the ASGI client."""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55741/qa_2741"
)
os.environ.setdefault("EXPORT_LINK_SECRET", "poc-export-secret-for-local-tests")

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.seed import seed_all, seed_storage  # noqa: E402
from app.storage import LocalObjectStorage  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session", autouse=True)
def database_version() -> Iterator[None]:
    with engine.begin() as conn:
        version: str = conn.execute(text("show server_version")).scalar_one()
        assert version.startswith("16."), version
    yield


@pytest.fixture()
def storage(tmp_path: Path) -> Iterator[LocalObjectStorage]:
    root = tmp_path / "objects"
    store = LocalObjectStorage(root)
    seed_storage(store)
    yield store
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def session(storage: LocalObjectStorage) -> Iterator[object]:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    seed_all(db)
    try:
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.fixture()
def client(session: object, storage: LocalObjectStorage) -> Iterator[TestClient]:
    with TestClient(create_app(storage)) as test_client:
        yield test_client
