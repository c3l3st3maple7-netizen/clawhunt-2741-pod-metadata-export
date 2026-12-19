#!/usr/bin/env python3
"""Build the fictional xiaoyuzhou and ximalaya export packages under samples/.

The packages are byte-reproducible (fixed zip timestamps), so re-running this script on the
same code must leave samples/*.zip unchanged; tests/test_samples.py checks exactly that.
Needs the S3_* environment variables pointing at an S3-compatible service (e.g. a local
`python -m moto.server` or MinIO) and DATABASE_URL for PostgreSQL.
"""

from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

from app.db import Base, Episode, SessionLocal, engine  # noqa: E402
from app.export import render_package  # noqa: E402
from app.seed import READY, seed_all, seed_storage  # noqa: E402
from app.storage import S3ObjectStorage  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "samples"


def main() -> int:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    storage = S3ObjectStorage.from_env()
    storage.ensure_bucket()
    seed_storage(storage)
    session = SessionLocal()
    seed_all(session)
    with engine.begin() as conn:
        version = conn.execute(text("show server_version")).scalar_one()
    print(f"postgres {version}")

    OUT.mkdir(exist_ok=True)
    episode = session.get(Episode, READY)
    assert episode is not None
    listing = []
    for platform in ("xiaoyuzhou", "ximalaya"):
        payload = render_package(session, episode, platform, storage)
        target = OUT / f"{platform}.zip"
        target.write_bytes(payload.zip_bytes)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        listing.append(
            {
                "platform": platform,
                "path": f"samples/{platform}.zip",
                "sha256": digest,
                "files": payload.file_list,
            }
        )
        with zipfile.ZipFile(target) as package:
            print(platform, sorted(package.namelist()), "sha256", digest[:16])
            print(package.read("report.txt").decode())
    (OUT / "file-lists.json").write_text(
        json.dumps(listing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
