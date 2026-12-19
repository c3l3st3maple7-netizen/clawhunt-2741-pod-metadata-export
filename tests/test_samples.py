"""The two sample packages committed to the repository are reproducible from the code."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("platform", ["xiaoyuzhou", "ximalaya"])
def test_committed_sample_matches_a_fresh_export(client: TestClient, platform: str) -> None:
    response = client.post(
        "/api/admin/podcast/episodes/cccccccc-0000-0000-0000-000000000001/exports",
        json={"platform": platform},
    )
    assert response.status_code == 202, response.text
    detail = client.get(response.json()["status_url"]).json()
    assert detail["status"] == "completed", detail
    fresh = httpx.get(detail["download_url"], timeout=15).content
    committed = (ROOT / "samples" / f"{platform}.zip").read_bytes()
    assert fresh == committed, "samples/*.zip must be regenerated with scripts/make_samples.py"


def test_file_lists_describe_both_samples() -> None:
    listing = json.loads((ROOT / "samples" / "file-lists.json").read_text(encoding="utf-8"))
    by_platform = {item["platform"]: item for item in listing}
    assert by_platform["xiaoyuzhou"]["path"] == "samples/xiaoyuzhou.zip"
    assert by_platform["ximalaya"]["path"] == "samples/ximalaya.zip"
    for item in listing:
        assert item["sha256"]
        assert (ROOT / item["path"]).is_file()
