"""Local object storage with 1-hour signed links (S3/OSS integration point).

`LocalObjectStorage` mirrors the object-store contract the ticket needs: `put()` stores a
file under a key, `signed_url()` returns an HMAC token valid for `ttl` seconds, `path_for()`
resolves a key to a local file. Swapping in boto3/oss2 keeps the same calls (see README,
"integration points").

Keys are relative, POSIX-style and must stay inside the storage root: both `put()` and
`path_for()` reject a key that escapes it (``..`` or an absolute path).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from pathlib import Path
from typing import Protocol


class LinkExpired(Exception):
    """The signed link's expiry time has passed."""


class ObjectStore(Protocol):
    """The two calls the export builder makes; satisfies S3/OSS adapters too."""

    def put(self, key: str, data: bytes) -> str: ...

    def path_for(self, key: str) -> Path: ...


class LocalObjectStorage:
    def __init__(self, root: Path, secret: str | None = None, base_url: str = "/files") -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        resolved = secret if secret is not None else os.environ.get("EXPORT_LINK_SECRET", "")
        if not resolved:
            raise RuntimeError("EXPORT_LINK_SECRET is not set")
        self.secret: bytes = resolved.encode()
        self.base_url = base_url.rstrip("/")

    def path_for(self, key: str) -> Path:
        if not key:
            raise PermissionError(key)
        root = self.root.resolve()
        target = (self.root / key).resolve()
        if target != root and root not in target.parents:
            raise PermissionError(key)
        if target == root:
            raise PermissionError(key)
        return target

    def put(self, key: str, data: bytes) -> str:
        target = self.path_for(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return key

    def head(self, key: str) -> dict:
        target = self.path_for(key)
        return {"key": key, "size": target.stat().st_size}

    def _sign(self, key: str, expires_at: int) -> str:
        payload = f"{key}:{expires_at}".encode()
        return hmac.new(self.secret, payload, hashlib.sha256).hexdigest()

    def signed_url(self, key: str, ttl_seconds: int = 3600) -> str:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        expires_at = int(time.time()) + ttl_seconds
        return f"{self.base_url}/{key}?expires={expires_at}&signature={self._sign(key, expires_at)}"

    def verify(self, key: str, expires_at: int, signature: str, now: int | None = None) -> None:
        current = int(time.time()) if now is None else now
        if current >= expires_at:
            raise LinkExpired(key)
        if not hmac.compare_digest(self._sign(key, expires_at), signature):
            raise PermissionError(key)
