"""S3-compatible object store: env-only config, round trip, signing, key confinement.

Every test here talks to the real S3-compatible HTTP server (moto ThreadedMotoServer)
started by conftest; downloads go through the pre-signed URL over HTTP.
"""

from __future__ import annotations

import urllib.parse
import urllib.request

import pytest

from app.storage import REQUIRED_ENV, S3ObjectStorage


def _query(url: str) -> dict[str, str]:
    return dict(part.split("=", 1) for part in url.split("?", 1)[1].split("&"))


def test_from_env_requires_every_s3_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError) as error:
        S3ObjectStorage.from_env()
    for name in REQUIRED_ENV:
        assert name in str(error.value)


@pytest.mark.parametrize("missing", REQUIRED_ENV)
def test_from_env_names_the_missing_variable(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.delenv(missing, raising=False)
    with pytest.raises(RuntimeError, match=missing):
        S3ObjectStorage.from_env()


def test_from_env_rejects_a_blank_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "   ")
    with pytest.raises(RuntimeError, match="S3_SECRET_ACCESS_KEY"):
        S3ObjectStorage.from_env()


def test_put_get_exists_delete_round_trip(storage: S3ObjectStorage) -> None:
    key = "audio/round-trip.bin"
    assert storage.exists(key) is False
    with pytest.raises(FileNotFoundError):
        storage.get_bytes(key)
    assert storage.put(key, b"payload-bytes", content_type="audio/mpeg") == key
    assert storage.exists(key) is True
    assert storage.get_bytes(key) == b"payload-bytes"
    storage.delete(key)
    assert storage.exists(key) is False


def test_signed_url_is_a_sigv4_presigned_get_for_one_hour(storage: S3ObjectStorage) -> None:
    key = "exports/xiaoyuzhou/ep/sample.zip"
    payload = b"PK\x03\x04 pretend zip bytes"
    storage.put(key, payload, content_type="application/zip")
    url = storage.signed_url(key, ttl_seconds=3600)
    assert url.startswith("http://127.0.0.1:")
    assert f"/{storage.bucket}/{key}?" in url
    query = _query(url)
    assert query["X-Amz-Algorithm"] == "AWS4-HMAC-SHA256"
    assert query["X-Amz-Expires"] == "3600"
    assert query["X-Amz-SignedHeaders"] == "host"
    assert len(query["X-Amz-Signature"]) == 64
    credential = urllib.parse.unquote(query["X-Amz-Credential"])
    assert credential.startswith("test-access-key/")
    assert credential.endswith("/us-east-1/s3/aws4_request")
    assert "test-secret-key" not in url
    with urllib.request.urlopen(url, timeout=10) as response:
        assert response.status == 200
        assert response.headers["content-type"] == "application/zip"
        assert response.read() == payload


def test_default_ttl_is_one_hour(storage: S3ObjectStorage) -> None:
    storage.put("exports/default-ttl.zip", b"x")
    assert _query(storage.signed_url("exports/default-ttl.zip"))["X-Amz-Expires"] == "3600"


def test_non_positive_ttl_is_a_programming_error(storage: S3ObjectStorage) -> None:
    storage.put("exports/ttl.zip", b"x")
    for ttl in (0, -60):
        with pytest.raises(ValueError):
            storage.signed_url("exports/ttl.zip", ttl_seconds=ttl)


@pytest.mark.parametrize(
    "key", ["../escape.bin", "/etc/passwd", "a/../../b.bin", "", "a//b.bin", "a/./b.bin", "a\\b"]
)
def test_keys_cannot_escape_the_bucket_root(storage: S3ObjectStorage, key: str) -> None:
    with pytest.raises(PermissionError):
        storage.put(key, b"x")
    with pytest.raises(PermissionError):
        storage.get_bytes(key)
    with pytest.raises(PermissionError):
        storage.exists(key)
    with pytest.raises(PermissionError):
        storage.signed_url(key)
    with pytest.raises(PermissionError):
        storage.delete(key)


def test_ensure_bucket_is_idempotent(storage: S3ObjectStorage) -> None:
    storage.ensure_bucket()
    storage.ensure_bucket()


def test_unknown_key_is_not_found(storage: S3ObjectStorage) -> None:
    assert storage.exists("exports/never-uploaded.zip") is False
    with pytest.raises(FileNotFoundError):
        storage.get_bytes("exports/never-uploaded.zip")
