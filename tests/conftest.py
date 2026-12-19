"""Fixtures: real PostgreSQL 16, a real S3-compatible server (moto), seed data, ASGI client."""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from moto.server import ThreadedMotoServer
from sqlalchemy import text

os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55741/qa_2741"
)

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.seed import seed_all, seed_storage  # noqa: E402
from app.storage import S3ObjectStorage  # noqa: E402

TEST_BUCKET = "podcast-exports-test"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="session", autouse=True)
def moto_server() -> Iterator[str]:
    """Run a real S3-compatible HTTP server and point the S3_* environment at it."""
    port = _free_port()
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
    server.start()
    os.environ["S3_ENDPOINT_URL"] = f"http://127.0.0.1:{port}"
    os.environ["S3_BUCKET"] = TEST_BUCKET
    os.environ["S3_ACCESS_KEY_ID"] = "test-access-key"
    os.environ["S3_SECRET_ACCESS_KEY"] = "test-secret-key"
    os.environ["S3_REGION"] = "us-east-1"
    try:
        yield os.environ["S3_ENDPOINT_URL"]
    finally:
        server.stop()


@pytest.fixture(scope="session", autouse=True)
def database_version() -> Iterator[None]:
    with engine.begin() as conn:
        version: str = conn.execute(text("show server_version")).scalar_one()
        assert version.startswith("16."), version
    yield


@pytest.fixture()
def storage(moto_server: str) -> Iterator[S3ObjectStorage]:
    store = S3ObjectStorage.from_env()
    store.ensure_bucket()
    for key in store.list_keys():
        store.delete(key)
    seed_storage(store)
    yield store


@pytest.fixture()
def session(storage: S3ObjectStorage) -> Iterator[object]:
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
def client(session: object, storage: S3ObjectStorage) -> Iterator[TestClient]:
    with TestClient(create_app(storage)) as test_client:
        yield test_client
