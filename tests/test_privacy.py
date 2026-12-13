"""No real personal data, no outbound network calls: the safety statement in the README."""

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
FORBIDDEN_IMPORTS = {"requests", "httpx", "urllib", "urllib3", "socket", "http", "boto3", "oss2"}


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


def test_application_code_makes_no_outbound_calls() -> None:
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
