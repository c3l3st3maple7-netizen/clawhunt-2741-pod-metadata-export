"""No real personal data, no third-party network calls: the safety statement in the README."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEXT_SUFFIXES = {".py", ".yaml", ".yml", ".md", ".txt", ".ini", ".json", ".sh", ".mako"}
SKIP_DIRS = {"__pycache__", "var", "samples", ".git"}
SKIP_HIDDEN = True

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_CN = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
NATIONAL_ID = re.compile(r"(?<!\d)\d{6}(?:19|20)\d{6}[0-9Xx](?!\d)")
CREDENTIALS = re.compile(
    r"(?:sk-[A-Za-z0-9]{20,}|gh[pous]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16})"
)
# The only network client allowed in app/ is boto3, and it talks solely to the S3-compatible
# object store configured through the S3_* environment variables (no endpoint in code).
FORBIDDEN_IMPORTS = {"requests", "httpx", "urllib", "urllib3", "socket", "http", "oss2"}
S3_VARS = ("S3_ENDPOINT_URL", "S3_BUCKET", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY", "S3_REGION")


def _text_files() -> list[Path]:
    files = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
            continue
        relative = path.relative_to(ROOT)
        if any(part in SKIP_DIRS for part in relative.parts):
            continue
        if SKIP_HIDDEN and any(part.startswith(".") for part in relative.parts):
            continue
        files.append(path)
    return files


@pytest.mark.parametrize("pattern", [EMAIL, PHONE_CN, NATIONAL_ID, CREDENTIALS])
def test_no_personal_data_or_credential_shapes(pattern: re.Pattern[str]) -> None:
    hits = [
        f"{path.relative_to(ROOT)}: {match.group(0)}"
        for path in _text_files()
        for match in pattern.finditer(path.read_text(encoding="utf-8", errors="ignore"))
    ]
    assert hits == []


def test_application_code_imports_no_third_party_network_clients() -> None:
    offenders: list[str] = []
    for path in (ROOT / "app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            offenders += [
                f"{path.name}: {name}"
                for name in names
                if name.split(".")[0] in FORBIDDEN_IMPORTS
            ]
    assert offenders == []


def test_s3_settings_come_from_the_environment_only() -> None:
    source = (ROOT / "app" / "storage.py").read_text(encoding="utf-8")
    for name in S3_VARS:
        assert f'"{name}"' in source, name
    assert "http://" not in source and "https://" not in source  # no baked-in endpoint
    assert "EXPORT_LINK_SECRET" not in source  # old local HMAC signing is gone


def test_sample_packages_are_fictional_and_complete() -> None:
    import json

    listing = json.loads((ROOT / "samples" / "file-lists.json").read_text(encoding="utf-8"))
    assert {item["platform"] for item in listing} == {"xiaoyuzhou", "ximalaya"}
    for item in listing:
        assert not item["path"].startswith("/")
        assert item["files"] == [
            "audio/ep-201.mp3",
            "covers/cover-1400.jpg",
            "covers/cover-3000.jpg",
            "metadata.csv",
            "metadata.json",
            "report.txt",
        ]
