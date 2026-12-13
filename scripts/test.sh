#!/bin/sh
# QA gate: real PostgreSQL 16.4 (TCP + SCRAM) + ruff + mypy + pytest.
set -eu
cd "$(dirname "$0")/.."
PYTHON=${PYTHON:-python3}
export PG_DB=${PG_DB:-qa_2741}
export DATABASE_URL=${DATABASE_URL:-postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55741/qa_2741}
export EXPORT_LINK_SECRET=${EXPORT_LINK_SECRET:-poc-export-secret}
sh scripts/pg_start.sh
trap 'sh scripts/pg_stop.sh >/dev/null 2>&1 || true' EXIT INT TERM
"$PYTHON" -m ruff check --force-exclude .
"$PYTHON" -m mypy app tests
"$PYTHON" -m pytest -q "$@"
