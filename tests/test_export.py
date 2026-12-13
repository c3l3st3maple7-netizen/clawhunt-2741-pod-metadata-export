"""Export contract: authorization, status gate, package layout, mapping, links, records."""

from __future__ import annotations

import io
import json
import time
import uuid
import zipfile
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.db import DistributionExport
from app.seed import (
    BAD_COVER,
    DELETED,
    DRAFT,
    MANY_GUESTS,
    NO_AUDIO,
    ORG,
    PUBLISHED,
    READY,
    SITE,
    UNAUTHORIZED,
    UNAUTHORIZED_NO_AUDIO,
    USER,
)
from app.storage import LocalObjectStorage

ZIP_FILES = [
    "audio/ep-201.mp3",
    "covers/cover-1400.jpg",
    "covers/cover-3000.jpg",
    "metadata.csv",
    "metadata.json",
    "report.txt",
]


def _export(
    client: TestClient,
    episode: uuid.UUID | str = READY,
    platform: str = "xiaoyuzhou",
    user: str = str(USER),
) -> Any:
    return client.post(
        f"/api/admin/podcast/episodes/{episode}/exports",
        json={"platform": platform},
        headers={"X-User-Id": user},
    )


def _download(client: TestClient, url: str) -> Any:
    path, _, query = url.partition("?")
    return client.get(f"{path}?{query}")


def _zip(client: TestClient, url: str) -> zipfile.ZipFile:
    response = _download(client, url)
    assert response.status_code == 200, response.text
    return zipfile.ZipFile(io.BytesIO(response.content))


def _rows(session: object) -> list[DistributionExport]:
    return list(session.query(DistributionExport).all())  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("platform", "csv_prefix"),
    [
        ("xiaoyuzhou", "title,subtitle,intro"),
        ("ximalaya", "album_title,title,summary"),
        ("generic", "title,subtitle,intro"),
    ],
)
def test_package_contents_match_the_scope(
    client: TestClient, platform: str, csv_prefix: str
) -> None:
    response = _export(client, platform=platform)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "packed"
    assert body["expires_in"] == 3600
    assert body["files"] == ZIP_FILES

    archive = _zip(client, body["download_url"])
    assert sorted(archive.namelist()) == ZIP_FILES

    metadata = json.loads(archive.read("metadata.json"))
    assert metadata["platform"] == platform
    assert metadata["chapters"].splitlines()[0] == "00:00 开场"
    assert metadata["guests"] == ["林 蔚", "周 予安"]
    assert metadata["season"] == 2 and metadata["episode_no"] == 12
    assert metadata["publish_time"].startswith("2026-06-01T01:00:00")

    csv_text = archive.read("metadata.csv").decode("utf-8-sig")
    assert csv_text.splitlines()[0].startswith(csv_prefix)

    report = archive.read("report.txt").decode()
    assert f"platform: {platform}" in report
    assert "truncated fields:" in report
    assert "episode id:" in report


def test_metadata_json_has_exactly_the_promised_fields(client: TestClient) -> None:
    archive = _zip(client, _export(client).json()["download_url"])
    metadata = json.loads(archive.read("metadata.json"))
    assert set(metadata) == {
        "platform",
        "title",
        "subtitle",
        "intro",
        "disclosure_text",
        "chapters",
        "guests",
        "tags",
        "season",
        "episode_no",
        "publish_time",
    }
    assert "<p>" not in metadata["intro"]
    assert metadata["intro"].startswith("本期请到两位创始人")


def test_covers_are_square_jpegs_at_both_sizes(client: TestClient) -> None:
    from PIL import Image

    from app.images import image_format, image_size

    archive = _zip(client, _export(client).json()["download_url"])
    for size in (3000, 1400):
        blob = archive.read(f"covers/cover-{size}.jpg")
        # Dimension check straight from the JPEG header, independent of Pillow.
        assert image_format(blob) == "JPEG"
        assert image_size(blob) == (size, size)
        image = Image.open(io.BytesIO(blob))
        assert image.size == (size, size)
        assert image.format == "JPEG"


def test_audio_is_packaged_byte_for_byte(client: TestClient, storage: LocalObjectStorage) -> None:
    archive = _zip(client, _export(client).json()["download_url"])
    assert archive.read("audio/ep-201.mp3") == storage.path_for("audio/ep-201.mp3").read_bytes()


def test_guest_without_podcast_platforms_gets_422_and_the_guest_name(
    client: TestClient, session: object
) -> None:
    response = _export(client, episode=UNAUTHORIZED)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "guest_channel_not_authorized"
    assert detail["guests"] == ["陈 未"]
    assert detail["platform_channel"] == "podcast_platforms"
    assert _rows(session) == []


def test_authorization_is_checked_before_the_audio_object(
    client: TestClient, session: object
) -> None:
    """An unauthorized guest must yield 422 even when the audio object is missing."""
    response = _export(client, episode=UNAUTHORIZED_NO_AUDIO)
    assert response.status_code == 422
    assert response.json()["detail"]["guests"] == ["陈 未"]
    assert _rows(session) == []


def test_missing_audio_object_is_reported_as_409(client: TestClient, session: object) -> None:
    response = _export(client, episode=NO_AUDIO)
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "audio_missing", "key": "audio/missing.mp3"}
    assert _rows(session) == []


def test_draft_episode_is_refused(client: TestClient, session: object) -> None:
    response = _export(client, episode=DRAFT)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "episode_not_ready"
    assert _rows(session) == []


def test_soft_deleted_episode_is_not_exportable(client: TestClient) -> None:
    response = _export(client, episode=DELETED)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "episode_not_found"
    assert client.get(f"/api/admin/podcast/episodes/{DELETED}/export-plan").status_code == 404


def test_unknown_episode_is_404(client: TestClient) -> None:
    response = _export(client, episode=uuid.uuid4())
    assert response.status_code == 404


def test_published_episode_is_exportable(client: TestClient) -> None:
    response = _export(client, episode=PUBLISHED)
    assert response.status_code == 202, response.text
    archive = _zip(client, response.json()["download_url"])
    metadata = json.loads(archive.read("metadata.json"))
    assert metadata["chapters"] == "01:05 开场\n60:30 第二段"


def test_unknown_platform_is_refused(client: TestClient, session: object) -> None:
    response = _export(client, platform="douyin")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_platform"
    assert _rows(session) == []


def test_malformed_user_header_is_400_not_500(client: TestClient) -> None:
    response = _export(client, user="not-a-uuid")
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_user_id"


def test_export_record_keeps_episode_platform_key_and_author(
    client: TestClient, session: object
) -> None:
    body = _export(client).json()
    rows = _rows(session)
    assert len(rows) == 1
    row = rows[0]
    assert row.platform == "xiaoyuzhou"
    assert row.file_key == body["download_url"].split("?")[0].removeprefix("/files/")
    assert row.created_by == USER
    assert row.org_id == ORG and row.site_id == SITE
    assert row.deleted_at is None


def test_repeated_exports_get_their_own_keys(client: TestClient, session: object) -> None:
    first = _export(client).json()
    second = _export(client).json()
    assert first["download_url"] != second["download_url"]
    assert len(_rows(session)) == 2


def test_export_history_can_be_listed_and_filtered(client: TestClient) -> None:
    body = _export(client).json()
    _export(client, platform="generic")
    listing = client.get(f"/api/admin/podcast/episodes/{READY}/exports")
    assert listing.status_code == 200
    assert len(listing.json()["items"]) == 2
    only_xiaoyuzhou = client.get(
        f"/api/admin/podcast/episodes/{READY}/exports", params={"platform": "xiaoyuzhou"}
    ).json()["items"]
    assert [item["platform"] for item in only_xiaoyuzhou] == ["xiaoyuzhou"]
    detail = client.get(f"/api/admin/podcast/episodes/{READY}/exports/{body['export_id']}")
    assert detail.status_code == 200
    assert detail.json()["download_url"].startswith("/files/exports/xiaoyuzhou/")
    assert _download(client, detail.json()["download_url"]).status_code == 200


def test_export_detail_rejects_a_mismatched_episode(client: TestClient) -> None:
    body = _export(client).json()
    response = client.get(f"/api/admin/podcast/episodes/{PUBLISHED}/exports/{body['export_id']}")
    assert response.status_code == 404


def test_export_plan_lists_the_zip_contents(client: TestClient) -> None:
    response = client.get(f"/api/admin/podcast/episodes/{READY}/export-plan")
    assert response.status_code == 200
    assert response.json()["files"] == ZIP_FILES


def test_link_expires_after_an_hour(client: TestClient, storage: LocalObjectStorage) -> None:
    body = _export(client).json()
    key = body["download_url"].split("?")[0].removeprefix("/files/")
    expires = int(time.time()) - 1
    expired = f"/files/{key}?expires={expires}&signature={storage._sign(key, expires)}"
    response = _download(client, expired)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "link_expired"


def test_bad_signature_is_rejected(client: TestClient) -> None:
    body = _export(client).json()
    path, _, query = body["download_url"].partition("?")
    response = client.get(f"{path}?{query.replace('signature=', 'signature=dead')}")
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "bad_signature"


def test_signature_is_bound_to_the_file_key(
    client: TestClient, storage: LocalObjectStorage
) -> None:
    first = _export(client).json()
    first_key = first["download_url"].split("?")[0].removeprefix("/files/")
    expires = int(time.time()) + 600
    other_key = first_key.replace("xiaoyuzhou", "generic")
    signature = storage._sign(first_key, expires)
    response = _download(client, f"/files/{other_key}?expires={expires}&signature={signature}")
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "bad_signature"


def test_missing_object_behind_a_valid_link_is_404(
    client: TestClient, storage: LocalObjectStorage
) -> None:
    body = _export(client).json()
    key = body["download_url"].split("?")[0].removeprefix("/files/")
    storage.path_for(key).unlink()
    response = _download(client, body["download_url"])
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "file_not_found"


def test_corrupted_cover_falls_back_to_a_placeholder_and_says_so(client: TestClient) -> None:
    response = _export(client, episode=BAD_COVER)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["cover_placeholder"] is True
    archive = _zip(client, body["download_url"])
    report = archive.read("report.txt").decode()
    assert "placeholder used for 3000x3000, 1400x1400" in report
    from PIL import Image

    image = Image.open(io.BytesIO(archive.read("covers/cover-3000.jpg")))
    assert image.size == (3000, 3000)


def test_guest_list_is_capped_per_platform_and_reported(client: TestClient) -> None:
    body = _export(client, episode=MANY_GUESTS, platform="ximalaya").json()
    archive = _zip(client, body["download_url"])
    metadata = json.loads(archive.read("metadata.json"))
    assert len(metadata["guests"]) == 6  # ximalaya guest_max_count
    report = archive.read("report.txt").decode()
    assert "guests: 7 -> 6 chars (limit 6)" in report


def test_soft_deleted_and_foreign_guests_stay_out_of_the_package(client: TestClient) -> None:
    archive = _zip(client, _export(client).json()["download_url"])
    metadata = json.loads(archive.read("metadata.json"))
    assert metadata["guests"] == ["林 蔚", "周 予安"]


def test_download_is_marked_no_store(client: TestClient) -> None:
    body = _export(client).json()
    response = _download(client, body["download_url"])
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_health_endpoint(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}


def test_overlong_title_is_cut_and_listed_in_the_report(client: TestClient) -> None:
    """AC3 at the API level: the title hits the 30-char limit and report.txt says so."""
    body = _export(client, platform="xiaoyuzhou").json()
    archive = _zip(client, body["download_url"])
    metadata = json.loads(archive.read("metadata.json"))
    assert metadata["title"] == "把会员空间做成产业连接器：从场地到生意的三次转身。"
    assert len(metadata["title"]) <= 30
    report = archive.read("report.txt").decode()
    assert "- title: 39 -> 25 chars (limit 30)" in report
    assert body["truncated_fields"] == 2  # title + tag count


def test_csv_is_one_physical_line_per_record(client: TestClient) -> None:
    archive = _zip(client, _export(client, platform="ximalaya").json()["download_url"])
    text = archive.read("metadata.csv").decode("utf-8-sig")
    rows = text.splitlines()
    assert rows[0] == (
        "album_title,title,summary,description,guests,tags,season,episode_no,publish_at"
    )
    assert len(rows) == 2  # header + the episode row, no embedded newline
    assert '"林 蔚,周 予安"' in rows[1]
    assert "2026-06-01T01:00:00+00:00" in rows[1]


def test_csv_quotes_separators_inside_values() -> None:
    from app.export import csv_bytes

    data = csv_bytes({"title": '标题,带逗号"和引号"', "tags": ["甲", "乙"]}, ("title", "tags"))
    text = data.decode("utf-8-sig")
    assert text.splitlines()[0] == "title,tags"
    assert '"标题,带逗号""和引号"""' in text
