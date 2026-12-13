"""Local object store: key confinement, signing, expiry boundary."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from app.storage import LinkExpired, LocalObjectStorage


def test_keys_cannot_escape_the_storage_root(tmp_path: Path) -> None:
    store = LocalObjectStorage(tmp_path / "root", secret="s" * 32)
    for key in ("../escape.bin", "/etc/passwd", "a/../../b.bin", ""):
        with pytest.raises(PermissionError):
            store.path_for(key)
        with pytest.raises(PermissionError):
            store.put(key, b"x")
    assert not (tmp_path / "escape.bin").exists()


def test_put_and_read_round_trip(tmp_path: Path) -> None:
    store = LocalObjectStorage(tmp_path / "root", secret="s" * 32)
    store.put("exports/x/y.zip", b"payload")
    assert store.path_for("exports/x/y.zip").read_bytes() == b"payload"
    assert store.head("exports/x/y.zip")["size"] == 7


def test_a_missing_secret_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EXPORT_LINK_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        LocalObjectStorage(tmp_path / "root")


def test_signed_url_verifies_inside_the_window(tmp_path: Path) -> None:
    store = LocalObjectStorage(tmp_path / "root", secret="s" * 32)
    url = store.signed_url("exports/a.zip", ttl_seconds=3600)
    query = dict(part.split("=", 1) for part in url.split("?", 1)[1].split("&"))
    assert query["signature"]
    store.verify("exports/a.zip", int(query["expires"]), query["signature"])


def test_expiry_boundary_is_exclusive(tmp_path: Path) -> None:
    store = LocalObjectStorage(tmp_path / "root", secret="s" * 32)
    url = store.signed_url("exports/a.zip", ttl_seconds=60)
    query = dict(part.split("=", 1) for part in url.split("?", 1)[1].split("&"))
    expires = int(query["expires"])
    with pytest.raises(LinkExpired):
        store.verify("exports/a.zip", expires, query["signature"], now=expires)


def test_tampered_signature_and_key_are_rejected(tmp_path: Path) -> None:
    store = LocalObjectStorage(tmp_path / "root", secret="s" * 32)
    expires = int(time.time()) + 600
    signature = store._sign("exports/a.zip", expires)
    with pytest.raises(PermissionError):
        store.verify("exports/a.zip", expires, signature + "0")
    with pytest.raises(PermissionError):
        store.verify("exports/b.zip", expires, signature)


def test_non_positive_ttl_is_a_programming_error(tmp_path: Path) -> None:
    store = LocalObjectStorage(tmp_path / "root", secret="s" * 32)
    with pytest.raises(ValueError):
        store.signed_url("exports/a.zip", ttl_seconds=0)
