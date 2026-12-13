"""Concurrent exports of the same episode keep separate packages and records."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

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
        return response.status_code, response.json().get("download_url", "")

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run, range(4)))

    assert [status for status, _ in results] == [202, 202, 202, 202]
    urls = [url for _, url in results]
    assert len(set(urls)) == 4
    rows = list(session.query(DistributionExport).all())  # type: ignore[attr-defined]
    assert len(rows) == 4
    assert len({row.file_key for row in rows}) == 4
    for row in rows:
        assert isinstance(row.id, uuid.UUID)
