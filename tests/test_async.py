"""Background packaging: 202 before the work, queued -> processing -> completed/failed."""

from __future__ import annotations

import io
import threading
import zipfile
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import DistributionExport
from app.main import create_app
from app.seed import DRAFT, NO_AUDIO, READY, UNAUTHORIZED, USER
from app.storage import S3ObjectStorage

ZIP_FILES = [
    "audio/ep-201.mp3",
    "covers/cover-1400.jpg",
    "covers/cover-3000.jpg",
    "metadata.csv",
    "metadata.json",
    "report.txt",
]


class RecordingRunner:
    """Task runner that holds the queued background jobs until the test runs them."""

    def __init__(self) -> None:
        self.jobs: list[Callable[[], None]] = []

    def __call__(self, job: Callable[[], None]) -> None:
        self.jobs.append(job)


class DelegatingStorage:
    """Pass-through wrapper so a test can delay or break a single storage call."""

    def __init__(self, inner: S3ObjectStorage) -> None:
        self.inner = inner

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        return self.inner.put(key, data, content_type)

    def get_bytes(self, key: str) -> bytes:
        return self.inner.get_bytes(key)

    def exists(self, key: str) -> bool:
        return self.inner.exists(key)

    def delete(self, key: str) -> None:
        self.inner.delete(key)

    def signed_url(self, key: str, ttl_seconds: int = 3600) -> str:
        return self.inner.signed_url(key, ttl_seconds=ttl_seconds)


class GatedStorage(DelegatingStorage):
    """Blocks inside put() until the test releases it, to observe the processing state."""

    def __init__(self, inner: S3ObjectStorage, started: threading.Event, release: threading.Event):
        super().__init__(inner)
        self.started = started
        self.release = release

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self.started.set()
        assert self.release.wait(timeout=15), "test did not release the storage gate"
        return super().put(key, data, content_type)


class FailingStorage(DelegatingStorage):
    """Simulates the object store being unreachable when the zip is uploaded."""

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        raise RuntimeError("simulated object store outage")


class UnreachableStorage(DelegatingStorage):
    """Simulates the object store being unreachable during the synchronous pre-check."""

    def exists(self, key: str) -> bool:
        raise RuntimeError("simulated object store outage")


@pytest.fixture()
def tasks() -> RecordingRunner:
    return RecordingRunner()


@pytest.fixture()
def deferred_client(
    session: object, storage: S3ObjectStorage, tasks: RecordingRunner
) -> Iterator[TestClient]:
    with TestClient(create_app(storage, task_runner=tasks)) as test_client:
        yield test_client


def _post(
    client: TestClient,
    episode: object = READY,
    platform: str = "xiaoyuzhou",
    user: str = str(USER),
) -> Any:
    return client.post(
        f"/api/admin/podcast/episodes/{episode}/exports",
        json={"platform": platform},
        headers={"X-User-Id": user},
    )


def _rows(session: object) -> list[DistributionExport]:
    session.expire_all()  # type: ignore[attr-defined]
    return list(session.query(DistributionExport).all())  # type: ignore[attr-defined]


def test_post_returns_queued_202_before_any_packaging(
    deferred_client: TestClient,
    session: object,
    storage: S3ObjectStorage,
    tasks: RecordingRunner,
) -> None:
    response = _post(deferred_client)
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["status"] == "queued"
    assert accepted["task_id"] == accepted["export_id"]
    assert "download_url" not in accepted
    assert response.headers["location"] == accepted["status_url"]
    assert len(tasks.jobs) == 1  # enqueued, not executed

    rows = _rows(session)
    assert len(rows) == 1
    record = rows[0]
    assert record.status == "queued"
    assert record.file_key is None
    assert record.started_at is None and record.completed_at is None
    assert storage.list_keys("exports/") == []  # nothing packaged or uploaded yet

    detail = deferred_client.get(accepted["status_url"])
    assert detail.status_code == 200
    assert detail.json()["status"] == "queued"
    assert detail.json()["download_url"] is None
    assert detail.json()["expires_in"] is None
    assert detail.json()["files"] is None
    assert detail.json()["error_code"] is None


def test_running_the_queued_job_completes_the_export(
    deferred_client: TestClient,
    session: object,
    storage: S3ObjectStorage,
    tasks: RecordingRunner,
) -> None:
    accepted = _post(deferred_client).json()
    tasks.jobs.pop()()
    assert tasks.jobs == []

    detail = deferred_client.get(accepted["status_url"]).json()
    assert detail["status"] == "completed"
    assert detail["error_code"] is None
    assert detail["files"] == ZIP_FILES
    assert detail["truncated_fields"] == 2
    assert detail["cover_placeholder"] is False
    assert detail["expires_in"] == 3600
    assert detail["file_key"] == f"exports/xiaoyuzhou/{READY}/{accepted['export_id']}.zip"
    assert storage.list_keys("exports/") == [detail["file_key"]]

    download = httpx.get(detail["download_url"], timeout=15)
    assert download.status_code == 200, download.text
    assert download.content == storage.get_bytes(detail["file_key"])
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    assert sorted(archive.namelist()) == ZIP_FILES
    assert archive.testzip() is None
    assert archive.read("audio/ep-201.mp3") == storage.get_bytes("audio/ep-201.mp3")

    rows = _rows(session)
    assert len(rows) == 1
    assert rows[0].status == "completed"
    assert rows[0].file_key == detail["file_key"]
    assert rows[0].started_at is not None and rows[0].completed_at is not None


def test_processing_state_is_reported_while_the_job_runs(
    session: object, storage: S3ObjectStorage, tasks: RecordingRunner
) -> None:
    started = threading.Event()
    release = threading.Event()
    gated = GatedStorage(storage, started, release)
    with TestClient(create_app(gated, task_runner=tasks)) as client:
        accepted = _post(client).json()
        assert client.get(accepted["status_url"]).json()["status"] == "queued"

        jobs = tasks.jobs[:]
        tasks.jobs.clear()
        worker = threading.Thread(target=jobs[0])
        worker.start()
        try:
            assert started.wait(timeout=10), "job never reached the upload step"
            processing = client.get(accepted["status_url"]).json()
            assert processing["status"] == "processing"
            assert processing["download_url"] is None
            assert processing["files"] is None
            assert processing["started_at"] is not None
            assert processing["completed_at"] is None
            assert _rows(session)[0].status == "processing"
        finally:
            release.set()
            worker.join(timeout=15)
        assert not worker.is_alive()

        completed = client.get(accepted["status_url"]).json()
        assert completed["status"] == "completed"
        assert completed["download_url"]
        assert completed["file_key"] == f"exports/xiaoyuzhou/{READY}/{accepted['export_id']}.zip"


def test_storage_failure_marks_the_export_failed_and_uploads_nothing(
    session: object, storage: S3ObjectStorage, tasks: RecordingRunner
) -> None:
    with TestClient(create_app(FailingStorage(storage), task_runner=tasks)) as client:
        accepted = _post(client).json()
        tasks.jobs.pop()()
        detail = client.get(accepted["status_url"]).json()
        assert detail["status"] == "failed"
        assert detail["error_code"] == "storage_error"
        assert detail["download_url"] is None
        assert detail["expires_in"] is None
        assert detail["files"] is None
        assert detail["file_key"] is None

    rows = _rows(session)
    assert [row.status for row in rows] == ["failed"]
    assert rows[0].error_code == "storage_error"
    assert rows[0].file_key is None
    assert storage.list_keys("exports/") == []


def test_audio_disappearing_after_enqueue_fails_the_job(
    deferred_client: TestClient,
    session: object,
    storage: S3ObjectStorage,
    tasks: RecordingRunner,
) -> None:
    accepted = _post(deferred_client).json()
    storage.delete("audio/ep-201.mp3")
    tasks.jobs.pop()()
    detail = deferred_client.get(accepted["status_url"]).json()
    assert detail["status"] == "failed"
    assert detail["error_code"] == "audio_missing"
    assert detail["download_url"] is None
    assert detail["file_key"] is None
    assert _rows(session)[0].status == "failed"
    assert storage.list_keys("exports/") == []


def test_storage_outage_during_precheck_is_503_and_leaves_no_record(
    session: object, storage: S3ObjectStorage, tasks: RecordingRunner
) -> None:
    with TestClient(create_app(UnreachableStorage(storage), task_runner=tasks)) as client:
        response = _post(client)
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "storage_unavailable"
    assert tasks.jobs == []
    assert _rows(session) == []
    assert storage.list_keys("exports/") == []


@pytest.mark.parametrize(
    ("episode", "status", "code"),
    [
        (UNAUTHORIZED, 422, "guest_channel_not_authorized"),
        (DRAFT, 409, "episode_not_ready"),
        (NO_AUDIO, 409, "audio_missing"),
    ],
)
def test_refused_requests_are_never_queued_or_uploaded(
    deferred_client: TestClient,
    session: object,
    storage: S3ObjectStorage,
    tasks: RecordingRunner,
    episode: object,
    status: int,
    code: str,
) -> None:
    response = _post(deferred_client, episode=episode)
    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert tasks.jobs == []
    assert _rows(session) == []
    assert storage.list_keys("exports/") == []
