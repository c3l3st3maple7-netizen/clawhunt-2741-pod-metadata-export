#!/bin/sh
# Real-HTTP smoke test against real processes, not TestClient:
#   moto S3-compatible server (upload + pre-signed URL download)
#   uvicorn app.asgi:app      (background export job)
# POST 202 queued -> poll GET .../exports/{id} -> completed -> HTTP GET the pre-signed URL
# -> verify zip entries/bytes against the stored object -> stop both servers.
set -eu
cd "$(dirname "$0")/.."
PYTHON=${PYTHON:-python3}
PORT=${SMOKE_PORT:-8089}
MOTO_PORT=${MOTO_PORT:-5055}
: "${DATABASE_URL:?DATABASE_URL must be set}"

export S3_ENDPOINT_URL=${S3_ENDPOINT_URL:-http://127.0.0.1:$MOTO_PORT}
export S3_BUCKET=${S3_BUCKET:-podcast-exports}
export S3_ACCESS_KEY_ID=${S3_ACCESS_KEY_ID:-smoke-access-key}
export S3_SECRET_ACCESS_KEY=${S3_SECRET_ACCESS_KEY:-smoke-secret-key}
export S3_REGION=${S3_REGION:-us-east-1}

MOTO_LOG=/tmp/moto-smoke.$$.log
SERVER_LOG=/tmp/uvicorn-smoke.$$.log
SERVER_PID=""
cleanup() {
  [ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null || true
  kill "$MOTO_PID" 2>/dev/null || true
  wait 2>/dev/null || true
  rm -f "$MOTO_LOG" "$SERVER_LOG"
}
trap cleanup EXIT INT TERM

"$PYTHON" -m moto.server -H 127.0.0.1 -p "$MOTO_PORT" >"$MOTO_LOG" 2>&1 &
MOTO_PID=$!

# Start from an empty schema so the smoke is independent of whatever ran before it.
"$PYTHON" - <<'PY'
from sqlalchemy import text

from app.db import Base, engine

Base.metadata.drop_all(engine)
with engine.begin() as conn:
    conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
PY

"$PYTHON" -m alembic upgrade head >/dev/null

"$PYTHON" - <<'PY'
import time

from app.db import SessionLocal
from app.seed import seed_all, seed_storage
from app.storage import S3ObjectStorage

storage = S3ObjectStorage.from_env()
for _ in range(80):
    try:
        storage.ensure_bucket()
        break
    except Exception:
        time.sleep(0.25)
else:
    raise SystemExit("moto S3 server did not come up")
for key in storage.list_keys():
    storage.delete(key)
seed_storage(storage)
session = SessionLocal()
seed_all(session)
session.close()
print("seeded object storage:", storage.endpoint_url, "bucket:", storage.bucket)
PY

"$PYTHON" -m uvicorn app.asgi:app --host 127.0.0.1 --port "$PORT" --log-level warning \
  >"$SERVER_LOG" 2>&1 &
SERVER_PID=$!

"$PYTHON" - "$PORT" <<'PY'
import hashlib
import io
import json
import sys
import time
import urllib.error
import urllib.request
import zipfile

from app.storage import S3ObjectStorage

port = sys.argv[1]
base = f"http://127.0.0.1:{port}"
for _ in range(60):
    try:
        if urllib.request.urlopen(base + "/healthz", timeout=1).status == 200:
            break
    except OSError:
        time.sleep(0.5)
else:
    raise SystemExit("server did not come up")


def call(method, path, payload=None, headers=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read()), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read()), dict(exc.headers)


EP = "/api/admin/podcast/episodes/cccccccc-0000-0000-0000-000000000001"
USER = "44444444-4444-4444-4444-444444444444"

started = time.monotonic()
status, body, headers = call("POST", EP + "/exports", {"platform": "xiaoyuzhou"}, {"X-User-Id": USER})
elapsed_ms = (time.monotonic() - started) * 1000
print(f"POST {status} ({elapsed_ms:.1f} ms)")
print("202 body:", json.dumps({key: body[key] for key in (
    "export_id", "task_id", "episode_id", "platform", "status", "status_url")}, ensure_ascii=False))
print("Location:", headers.get("location") or headers.get("Location"))
assert status == 202 and body["status"] == "queued"
assert body["task_id"] == body["export_id"] and "download_url" not in body

statuses = [body["status"]]
for _ in range(300):
    code, detail, _ = call("GET", body["status_url"])
    assert code == 200, detail
    if detail["status"] != statuses[-1]:
        statuses.append(detail["status"])
    if detail["status"] in ("completed", "failed"):
        break
    time.sleep(0.05)
else:
    raise SystemExit("export did not finish in time")
print("observed statuses:", " -> ".join(statuses))
assert detail["status"] == "completed", detail
assert detail["truncated_fields"] == 2

url = detail["download_url"]
print("download_url:", url)
query = dict(part.split("=", 1) for part in url.split("?", 1)[1].split("&"))
assert query["X-Amz-Algorithm"] == "AWS4-HMAC-SHA256"
assert query["X-Amz-Expires"] == "3600"
assert query["X-Amz-SignedHeaders"] == "host"
assert len(query["X-Amz-Signature"]) == 64
assert "smoke-secret-key" not in url
print("presign params:", json.dumps({key: value for key, value in sorted(query.items())
                                     if key != "X-Amz-Signature"}, ensure_ascii=False),
      "X-Amz-Signature=<64 hex>")

with urllib.request.urlopen(url, timeout=30) as response:
    blob = response.read()
    content_type = response.headers["content-type"]
    print("DOWNLOAD", response.status, content_type, len(blob),
          "sha256", hashlib.sha256(blob).hexdigest()[:16])
assert content_type == "application/zip"
archive = zipfile.ZipFile(io.BytesIO(blob))
names = sorted(archive.namelist())
print("zip entries", names)
assert names == ["audio/ep-201.mp3", "covers/cover-1400.jpg", "covers/cover-3000.jpg",
                 "metadata.csv", "metadata.json", "report.txt"]
assert archive.testzip() is None
assert archive.read("audio/ep-201.mp3") == b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 2048
report = archive.read("report.txt").decode()
assert "- title: 39 -> 25 chars (limit 30)" in report
print("report:", report.splitlines()[0], "|", report.splitlines()[8])

status, error, _ = call(
    "POST",
    "/api/admin/podcast/episodes/cccccccc-0000-0000-0000-000000000002/exports",
    {"platform": "xiaoyuzhou"},
    {"X-User-Id": USER},
)
print("UNAUTHORIZED", status, json.dumps(error["detail"], ensure_ascii=False))
assert status == 422 and error["detail"]["code"] == "guest_channel_not_authorized"

_, listing, _ = call("GET", EP + "/exports")
items = listing["items"]
print("export records:", [(item["status"], item["file_key"]) for item in items])
assert [item["status"] for item in items] == ["completed"]

storage = S3ObjectStorage.from_env()
keys = storage.list_keys("exports/")
print("bucket exports/ keys:", keys)
assert keys == [detail["file_key"]]
assert storage.get_bytes(detail["file_key"]) == blob
print("stored object == downloaded bytes:", True)
PY
echo "smoke: OK"
