#!/bin/sh
# Real-HTTP smoke test: alembic upgrade -> serve uvicorn -> POST an export -> download the zip
# over HTTP -> verify the six entries -> stop the server. Runs the same code path a client uses.
set -eu
cd "$(dirname "$0")/.."
PYTHON=${PYTHON:-python3}
PORT=${SMOKE_PORT:-8089}
: "${DATABASE_URL:?DATABASE_URL must be set}"

export EXPORT_LINK_SECRET=${EXPORT_LINK_SECRET:-poc-export-secret-for-local-tests}
export EXPORT_STORAGE_ROOT=${EXPORT_STORAGE_ROOT:-var/smoke-objects}

"$PYTHON" -m alembic upgrade head >/dev/null
EXPORT_ROOT="$EXPORT_STORAGE_ROOT" "$PYTHON" - <<'PY'
import os
from pathlib import Path

from app.db import Base, SessionLocal, engine
from app.seed import seed_all, seed_storage
from app.storage import LocalObjectStorage

Base.metadata.drop_all(engine)
Base.metadata.create_all(engine)
storage = LocalObjectStorage(Path(os.environ["EXPORT_ROOT"]))
seed_storage(storage)
session = SessionLocal()
seed_all(session)
session.close()
print("seeded")
PY

"$PYTHON" -m uvicorn app.asgi:app --host 127.0.0.1 --port "$PORT" --log-level warning &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null || true' EXIT INT TERM

"$PYTHON" - "$PORT" <<'PY'
import json
import sys
import time
import urllib.error
import urllib.request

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

payload = json.dumps({"platform": "xiaoyuzhou"}).encode()
request = urllib.request.Request(
    base + "/api/admin/podcast/episodes/cccccccc-0000-0000-0000-000000000001/exports",
    data=payload,
    method="POST",
    headers={"Content-Type": "application/json", "X-User-Id": "44444444-4444-4444-4444-444444444444"},
)
with urllib.request.urlopen(request, timeout=30) as response:
    print("POST", response.status)
    body = json.loads(response.read())
print("files", body["files"])
print("truncated_fields", body["truncated_fields"])

with urllib.request.urlopen(base + body["download_url"], timeout=30) as response:
    print("DOWNLOAD", response.status, response.headers["content-type"], len(response.read()))

bad = urllib.request.Request(base + body["download_url"].replace("signature=", "signature=x"))
try:
    urllib.request.urlopen(bad, timeout=10)
except urllib.error.HTTPError as exc:
    print("TAMPERED", exc.code, json.loads(exc.read())["detail"]["code"])
PY

"$PYTHON" - "$EXPORT_STORAGE_ROOT" <<'PY'
import sys
import zipfile
from pathlib import Path

root = Path(sys.argv[1])
archives = sorted(root.glob("exports/*/*/*.zip"))
assert archives, "no package written"
with zipfile.ZipFile(archives[-1]) as package:
    names = sorted(package.namelist())
    print("zip entries", names)
    assert names == [
        "audio/ep-201.mp3",
        "covers/cover-1400.jpg",
        "covers/cover-3000.jpg",
        "metadata.csv",
        "metadata.json",
        "report.txt",
    ]
    print(package.read("report.txt").decode()[:200])
PY
echo "smoke: OK"
