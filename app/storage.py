"""S3-compatible object storage with 1-hour pre-signed download links.

The bucket and credentials come from the environment only (no defaults in code):

    S3_ENDPOINT_URL · S3_BUCKET · S3_ACCESS_KEY_ID · S3_SECRET_ACCESS_KEY · S3_REGION

`S3ObjectStorage` talks to the configured S3-compatible service (MinIO, moto, AWS S3, ...)
through boto3 with AWS Signature Version 4 and path-style addressing. `put()` uploads the
export zip into the bucket and `signed_url()` asks the storage service to sign a GET URL
that expires after `ttl_seconds` (3600 = one hour). The download goes straight from the
object store to the client; this service never proxies or re-signs the bytes itself.

Keys are relative, POSIX-style object keys: an empty key, an absolute path or a key with a
``..`` / ``.`` / empty segment is rejected before it reaches the storage service.
"""

from __future__ import annotations

import os
from typing import Any, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

REQUIRED_ENV = (
    "S3_ENDPOINT_URL",
    "S3_BUCKET",
    "S3_ACCESS_KEY_ID",
    "S3_SECRET_ACCESS_KEY",
    "S3_REGION",
)
LINK_TTL_SECONDS = 3600


class ObjectStore(Protocol):
    """The calls the export pipeline makes on the object store."""

    def put(
        self, key: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> str: ...

    def get_bytes(self, key: str) -> bytes: ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...

    def signed_url(self, key: str, ttl_seconds: int = LINK_TTL_SECONDS) -> str: ...


def checked_key(key: str) -> str:
    """Reject keys that are empty, absolute or contain traversal segments."""
    if not key or key.startswith("/") or "\\" in key:
        raise PermissionError(key)
    if any(part in ("", ".", "..") for part in key.split("/")):
        raise PermissionError(key)
    return key


def _is_missing(exc: ClientError) -> bool:
    code = str(exc.response.get("Error", {}).get("Code", ""))
    status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in {"NoSuchKey", "NoSuchBucket", "NotFound", "404"} or status == 404


class S3ObjectStorage:
    """S3-compatible object storage; endpoint, bucket and keys come from the environment."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region: str,
    ) -> None:
        if not endpoint_url or not bucket or not access_key_id or not secret_access_key:
            raise ValueError("S3 endpoint, bucket and credentials must all be set")
        if not region:
            raise ValueError("S3 region must be set")
        self.endpoint_url = endpoint_url.rstrip("/")
        self.bucket = bucket
        self.region = region
        self._client: Any = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    @classmethod
    def from_env(cls) -> S3ObjectStorage:
        missing = [name for name in REQUIRED_ENV if not os.environ.get(name, "").strip()]
        if missing:
            raise RuntimeError(
                "missing required S3 environment variables: " + ", ".join(missing)
            )
        return cls(
            endpoint_url=os.environ["S3_ENDPOINT_URL"].strip(),
            bucket=os.environ["S3_BUCKET"].strip(),
            access_key_id=os.environ["S3_ACCESS_KEY_ID"].strip(),
            secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"].strip(),
            region=os.environ["S3_REGION"].strip(),
        )

    def ensure_bucket(self) -> None:
        """Create the configured bucket when it does not exist yet (setup/tests only)."""
        try:
            self._client.head_bucket(Bucket=self.bucket)
            return
        except ClientError as exc:
            if not _is_missing(exc):
                raise
        params: dict[str, Any] = {"Bucket": self.bucket}
        if self.region != "us-east-1":
            params["CreateBucketConfiguration"] = {"LocationConstraint": self.region}
        try:
            self._client.create_bucket(**params)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code not in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                raise

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        key = checked_key(key)
        self._client.put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type
        )
        return key

    def get_bytes(self, key: str) -> bytes:
        key = checked_key(key)
        try:
            response = self._client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if _is_missing(exc):
                raise FileNotFoundError(key) from exc
            raise
        data: bytes = response["Body"].read()
        return data

    def exists(self, key: str) -> bool:
        key = checked_key(key)
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if _is_missing(exc):
                return False
            raise
        return True

    def delete(self, key: str) -> None:
        key = checked_key(key)
        self._client.delete_object(Bucket=self.bucket, Key=key)

    def list_keys(self, prefix: str = "") -> list[str]:
        keys: list[str] = []
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            response = self._client.list_objects_v2(**kwargs)
            keys.extend(str(item["Key"]) for item in response.get("Contents", []))
            if not response.get("IsTruncated"):
                break
            token = response.get("NextContinuationToken")
        return keys

    def signed_url(self, key: str, ttl_seconds: int = LINK_TTL_SECONDS) -> str:
        """A pre-signed GET URL signed by the object storage service ('ExpiresIn=ttl')."""
        key = checked_key(key)
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        url = self._client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=ttl_seconds,
        )
        return str(url)
