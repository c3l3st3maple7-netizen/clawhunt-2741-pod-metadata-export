"""Concurrent exports of the same episode keep separate packages and records."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi.testclient import TestClient

from app.db import DistributionExport
from app.seed import READY, USER


def test_parallel_exports_do_not_share_state(client: TestClient, session: object) -> None:
    def run(index: int) -> tuple[int, str]:
        response = client.post(
            f"/api/admin/podcast/episodes/{READY}/exports",
            json={"platform": "xiaoyuzhou" if index % 2 else "ximalaya"},
            headers={"X-User-Id": str(USER)},
        )
        body = response.json()
        return response.status_code, body.get("status_url", "")

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run, range(4)))

    assert [status for status, _ in results] == [202, 202, 202, 202]
    status_urls = [url for _, url in results]
    assert len(set(status_urls)) == 4
    details = []
    for url in status_urls:
        detail = client.get(url).json()
        assert detail["status"] == "completed", detail
        assert detail["download_url"]
        assert httpx.get(detail["download_url"], timeout=15).status_code == 200
        details.append(detail)
    assert len({detail["file_key"] for detail in details}) == 4

    session.expire_all()  # type: ignore[attr-defined]
    rows = list(session.query(DistributionExport).all())  # type: ignore[attr-defined]
    assert len(rows) == 4
    assert {row.status for row in rows} == {"completed"}
    assert len({row.file_key for row in rows}) == 4
    for row in rows:
        assert isinstance(row.id, uuid.UUID)
