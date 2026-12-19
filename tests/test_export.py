"""Export contract: authorization, status gate, package layout, mapping, links, records."""

from __future__ import annotations

import io
import json
import os
import urllib.parse
import uuid
import zipfile
from typing import Any

import httpx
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
from app.storage import S3ObjectStorage

ZIP_FILES = [
    "audio/ep-201.mp3",
    "covers/cover-1400.jpg",
    "covers/cover-3000.jpg",
    "metadata.csv",
    "metadata.json",
    "report.txt",
]


def _post(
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


def _create(
    client: TestClient,
    episode: uuid.UUID | str = READY,
    platform: str = "xiaoyuzhou",
    user: str = str(USER),
) -> dict:
    """POST an export, follow the 202 to GET .../exports/{id}, return the completed detail."""
    response = _post(client, episode=episode, platform=platform, user=user)
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["status"] == "queued"
    assert accepted["task_id"] == accepted["export_id"]
    assert "download_url" not in accepted
    assert response.headers["location"] == accepted["status_url"]
    detail_response = client.get(accepted["status_url"])
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert detail["status"] == "completed", detail
    return detail


def _download(client: TestClient, url: str) -> Any:
    # The pre-signed URL points at the S3-compatible server, not at this app's ASGI router.
    return httpx.get(url, timeout=15)


def _zip(client: TestClient, url: str) -> zipfile.ZipFile:
    response = _download(client, url)
    assert response.status_code == 200, response.text
    return zipfile.ZipFile(io.BytesIO(response.content))


def _rows(session: object) -> list[DistributionExport]:
    session.expire_all()  # type: ignore[attr-defined]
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
    detail = _create(client, platform=platform)
    assert detail["expires_in"] == 3600
    assert detail["files"] == ZIP_FILES
    assert detail["file_key"].startswith(f"exports/{platform}/{READY}/")
    assert detail["file_key"].endswith(".zip")

    archive = _zip(client, detail["download_url"])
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


def test_post_returns_202_with_the_export_and_task_identifier(
    client: TestClient, storage: S3ObjectStorage
) -> None:
    response = _post(client)
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert set(accepted) == {
        "export_id",
        "task_id",
        "episode_id",
        "platform",
        "status",
        "status_url",
    }
    assert accepted["status"] == "queued"
    assert accepted["task_id"] == accepted["export_id"]
    assert accepted["episode_id"] == str(READY)
    assert accepted["platform"] == "xiaoyuzhou"
    assert accepted["status_url"] == (
        f"/api/admin/podcast/episodes/{READY}/exports/{accepted['export_id']}"
    )
    assert response.headers["location"] == accepted["status_url"]
    assert len(storage.list_keys("exports/")) == 1


def test_export_goes_through_the_background_task_and_ends_completed(
    client: TestClient,
) -> None:
    accepted = _post(client).json()
    detail = client.get(accepted["status_url"]).json()
    assert detail["status"] == "completed"
    assert detail["started_at"] is not None and detail["completed_at"] is not None
    assert detail["error_code"] is None
    assert detail["download_url"]
    assert detail["file_key"] == f"exports/xiaoyuzhou/{READY}/{accepted['export_id']}.zip"


def test_metadata_json_has_exactly_the_promised_fields(client: TestClient) -> None:
    archive = _zip(client, _create(client)["download_url"])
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

    archive = _zip(client, _create(client)["download_url"])
    for size in (3000, 1400):
        blob = archive.read(f"covers/cover-{size}.jpg")
        # Dimension check straight from the JPEG header, independent of Pillow.
        assert image_format(blob) == "JPEG"
        assert image_size(blob) == (size, size)
        image = Image.open(io.BytesIO(blob))
        assert image.size == (size, size)
        assert image.format == "JPEG"


def test_audio_is_packaged_byte_for_byte(client: TestClient, storage: S3ObjectStorage) -> None:
    archive = _zip(client, _create(client)["download_url"])
    assert archive.read("audio/ep-201.mp3") == storage.get_bytes("audio/ep-201.mp3")


def test_guest_without_podcast_platforms_gets_422_and_the_guest_name(
    client: TestClient, session: object, storage: S3ObjectStorage
) -> None:
    response = _post(client, episode=UNAUTHORIZED)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "guest_channel_not_authorized"
    assert detail["guests"] == ["陈 未"]
    assert detail["platform_channel"] == "podcast_platforms"
    assert _rows(session) == []
    assert storage.list_keys("exports/") == []


def test_authorization_is_checked_before_the_audio_object(
    client: TestClient, session: object, storage: S3ObjectStorage
) -> None:
    """An unauthorized guest must yield 422 even when the audio object is missing."""
    response = _post(client, episode=UNAUTHORIZED_NO_AUDIO)
    assert response.status_code == 422
    assert response.json()["detail"]["guests"] == ["陈 未"]
    assert _rows(session) == []
    assert storage.list_keys("exports/") == []


def test_missing_audio_object_is_reported_as_409(
    client: TestClient, session: object, storage: S3ObjectStorage
) -> None:
    response = _post(client, episode=NO_AUDIO)
    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "audio_missing", "key": "audio/missing.mp3"}
    assert _rows(session) == []
    assert storage.list_keys("exports/") == []


def test_draft_episode_is_refused(
    client: TestClient, session: object, storage: S3ObjectStorage
) -> None:
    response = _post(client, episode=DRAFT)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "episode_not_ready"
    assert _rows(session) == []
    assert storage.list_keys("exports/") == []


def test_soft_deleted_episode_is_not_exportable(client: TestClient) -> None:
    response = _post(client, episode=DELETED)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "episode_not_found"
    assert client.get(f"/api/admin/podcast/episodes/{DELETED}/export-plan").status_code == 404


def test_unknown_episode_is_404(client: TestClient) -> None:
    response = _post(client, episode=uuid.uuid4())
    assert response.status_code == 404


def test_published_episode_is_exportable(client: TestClient) -> None:
    detail = _create(client, episode=PUBLISHED)
    archive = _zip(client, detail["download_url"])
    metadata = json.loads(archive.read("metadata.json"))
    assert metadata["chapters"] == "01:05 开场\n60:30 第二段"


def test_unknown_platform_is_refused(client: TestClient, session: object) -> None:
    response = _post(client, platform="douyin")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unknown_platform"
    assert _rows(session) == []


def test_malformed_user_header_is_400_not_500(client: TestClient) -> None:
    response = _post(client, user="not-a-uuid")
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_user_id"


def test_export_record_keeps_episode_platform_key_and_author(
    client: TestClient, session: object
) -> None:
    detail = _create(client)
    rows = _rows(session)
    assert len(rows) == 1
    row = rows[0]
    assert row.platform == "xiaoyuzhou"
    assert row.status == "completed"
    assert row.file_key == detail["file_key"]
    assert row.created_by == USER
    assert row.org_id == ORG and row.site_id == SITE
    assert row.error_code is None
    assert row.truncated_fields == 2
    assert row.cover_placeholder is False
    assert row.started_at is not None and row.completed_at is not None
    assert row.deleted_at is None


def test_repeated_exports_get_their_own_keys(client: TestClient, session: object) -> None:
    first = _create(client)
    second = _create(client)
    assert first["file_key"] != second["file_key"]
    assert first["download_url"] != second["download_url"]
    assert len(_rows(session)) == 2


def test_export_history_can_be_listed_and_filtered(client: TestClient) -> None:
    detail = _create(client)
    _create(client, platform="generic")
    listing = client.get(f"/api/admin/podcast/episodes/{READY}/exports")
    assert listing.status_code == 200
    assert len(listing.json()["items"]) == 2
    assert [item["status"] for item in listing.json()["items"]] == ["completed", "completed"]
    only_xiaoyuzhou = client.get(
        f"/api/admin/podcast/episodes/{READY}/exports", params={"platform": "xiaoyuzhou"}
    ).json()["items"]
    assert [item["platform"] for item in only_xiaoyuzhou] == ["xiaoyuzhou"]
    fetched = client.get(f"/api/admin/podcast/episodes/{READY}/exports/{detail['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "completed"
    assert fetched.json()["file_key"] == detail["file_key"]
    assert _download(client, fetched.json()["download_url"]).status_code == 200


def test_export_detail_rejects_a_mismatched_episode(client: TestClient) -> None:
    detail = _create(client)
    response = client.get(f"/api/admin/podcast/episodes/{PUBLISHED}/exports/{detail['id']}")
    assert response.status_code == 404


def test_export_plan_lists_the_zip_contents(client: TestClient) -> None:
    response = client.get(f"/api/admin/podcast/episodes/{READY}/export-plan")
    assert response.status_code == 200
    assert response.json()["files"] == ZIP_FILES


def test_download_link_is_a_presigned_s3_url_for_one_hour(client: TestClient) -> None:
    detail = _create(client)
    url = detail["download_url"]
    parsed = urllib.parse.urlparse(url)
    endpoint = urllib.parse.urlparse(os.environ["S3_ENDPOINT_URL"])
    assert parsed.netloc == endpoint.netloc
    assert parsed.path == f"/{os.environ['S3_BUCKET']}/{detail['file_key']}"
    query = dict(part.split("=", 1) for part in parsed.query.split("&"))
    assert query["X-Amz-Algorithm"] == "AWS4-HMAC-SHA256"
    assert query["X-Amz-Expires"] == "3600"
    assert query["X-Amz-SignedHeaders"] == "host"
    assert len(query["X-Amz-Signature"]) == 64
    assert urllib.parse.unquote(query["X-Amz-Credential"]).startswith("test-access-key/")
    assert "test-secret-key" not in url
    assert detail["expires_in"] == 3600


def test_missing_object_behind_a_valid_link_is_404(
    client: TestClient, storage: S3ObjectStorage
) -> None:
    detail = _create(client)
    storage.delete(detail["file_key"])
    response = _download(client, detail["download_url"])
    assert response.status_code == 404


def test_corrupted_cover_falls_back_to_a_placeholder_and_says_so(client: TestClient) -> None:
    detail = _create(client, episode=BAD_COVER)
    assert detail["cover_placeholder"] is True
    archive = _zip(client, detail["download_url"])
    report = archive.read("report.txt").decode()
    assert "placeholder used for 3000x3000, 1400x1400" in report
    from PIL import Image

    image = Image.open(io.BytesIO(archive.read("covers/cover-3000.jpg")))
    assert image.size == (3000, 3000)


def test_guest_list_is_capped_per_platform_and_reported(client: TestClient) -> None:
    detail = _create(client, episode=MANY_GUESTS, platform="ximalaya")
    archive = _zip(client, detail["download_url"])
    metadata = json.loads(archive.read("metadata.json"))
    assert len(metadata["guests"]) == 6  # ximalaya guest_max_count
    report = archive.read("report.txt").decode()
    assert "guests: 7 -> 6 chars (limit 6)" in report


def test_soft_deleted_and_foreign_guests_stay_out_of_the_package(client: TestClient) -> None:
    archive = _zip(client, _create(client)["download_url"])
    metadata = json.loads(archive.read("metadata.json"))
    assert metadata["guests"] == ["林 蔚", "周 予安"]


def test_download_is_served_by_the_object_store_as_application_zip(client: TestClient) -> None:
    detail = _create(client)
    response = _download(client, detail["download_url"])
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert zipfile.ZipFile(io.BytesIO(response.content)).testzip() is None


def test_health_endpoint(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}


def test_overlong_title_is_cut_and_listed_in_the_report(client: TestClient) -> None:
    """AC3 at the API level: the title hits the 30-char limit and report.txt says so."""
    detail = _create(client, platform="xiaoyuzhou")
    archive = _zip(client, detail["download_url"])
    metadata = json.loads(archive.read("metadata.json"))
    assert metadata["title"] == "把会员空间做成产业连接器：从场地到生意的三次转身。"
    assert len(metadata["title"]) <= 30
    report = archive.read("report.txt").decode()
    assert "- title: 39 -> 25 chars (limit 30)" in report
    assert detail["truncated_fields"] == 2  # title + tag count


def test_csv_is_one_physical_line_per_record(client: TestClient) -> None:
    detail = _create(client, platform="ximalaya")
    archive = _zip(client, detail["download_url"])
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
