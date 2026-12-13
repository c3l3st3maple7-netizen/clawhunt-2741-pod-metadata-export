"""Platform field mapping, plain-text normalization and sentence-boundary truncation.

Every limit comes from config/podcast_platform_mapping.yaml (operator-editable). A value
that exceeds a limit is cut inside the limit at the last sentence boundary and recorded in
the export's report.txt, never silently dropped. Text fields are reduced to plain text
before the length is measured, so HTML markup never eats a platform's character budget.
"""

from __future__ import annotations

import html
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import yaml

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "podcast_platform_mapping.yaml"
SENTENCE_END = "。！？!?；;…"

_TAG_RE = re.compile(r"<[^>]+>")
_BR_RE = re.compile(r"(?i)<br\s*/?>")
_BLOCK_END_RE = re.compile(r"(?i)</(?:p|div|li|h[1-6]|section|article|tr)>")
_INLINE_SPACE_RE = re.compile(r"[ \t\u00a0]+")
_MANY_NEWLINES_RE = re.compile(r"\n{3,}")
_CHAPTER_TIME_RE = re.compile(r"(\d{1,3}):([0-5]\d)(?::([0-5]\d))?")


@dataclass(frozen=True)
class PlatformRule:
    name: str
    title_max: int
    subtitle_max: int
    intro_max: int
    disclosure_max: int
    tag_max_count: int
    tag_max_len: int
    guest_max_count: int
    csv_headers: tuple[str, ...]


@dataclass
class Truncation:
    field: str
    original_length: int
    kept_length: int
    limit: int
    sample: str

    def line(self) -> str:
        return (
            f"{self.field}: {self.original_length} -> {self.kept_length} chars "
            f"(limit {self.limit}) \"{self.sample}\""
        )


@dataclass
class MappingResult:
    metadata: dict
    truncations: list[Truncation] = field(default_factory=list)


def config_path() -> Path:
    override = os.environ.get("PODCAST_MAPPING_CONFIG")
    return Path(override) if override else CONFIG_PATH


@lru_cache(maxsize=4)
def _load(path_str: str, mtime: float) -> dict:
    return yaml.safe_load(Path(path_str).read_text(encoding="utf-8")) or {}


def load_config() -> dict:
    path = config_path()
    return _load(str(path), path.stat().st_mtime)


def cover_sizes() -> list[int]:
    return [int(item["size"]) for item in load_config().get("covers", [])]


def platform_rule(platform: str) -> PlatformRule:
    platforms = load_config().get("platforms") or {}
    if platform not in platforms:
        raise KeyError(platform)
    raw = platforms[platform]
    return PlatformRule(
        name=platform,
        title_max=int(raw["title_max"]),
        subtitle_max=int(raw["subtitle_max"]),
        intro_max=int(raw["intro_max"]),
        disclosure_max=int(raw["disclosure_max"]),
        tag_max_count=int(raw["tag_max_count"]),
        tag_max_len=int(raw["tag_max_len"]),
        guest_max_count=int(raw["guest_max_count"]),
        csv_headers=tuple(raw["csv_headers"]),
    )


def plain_text(value: str | None) -> str:
    """Reduce rich text to the plain text a platform accepts, keeping sentence marks."""
    if not value:
        return ""
    text = _BR_RE.sub("\n", str(value))
    text = _BLOCK_END_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = [_INLINE_SPACE_RE.sub(" ", line).strip() for line in text.split("\n")]
    return _MANY_NEWLINES_RE.sub("\n\n", "\n".join(lines)).strip()


def truncate_at_sentence(text: str, limit: int) -> tuple[str, bool]:
    """Cut at the last sentence end inside the limit; fall back to a hard cut."""
    if limit <= 0:
        return "", bool(text)
    if len(text) <= limit:
        return text, False
    window = text[:limit]
    cut = max(window.rfind(ch) for ch in SENTENCE_END)
    if cut >= 0:
        return window[: cut + 1], True
    return window, True


def format_chapter_time(raw: object) -> str:
    """Normalize a chapter timestamp to the "MM:SS" form the platforms expect."""
    text = str(raw if raw is not None else "").strip()
    match = _CHAPTER_TIME_RE.fullmatch(text)
    if match is None:
        return text
    first, second, third = match.groups()
    if third is None:
        return f"{int(first):02d}:{second}"
    return f"{int(first) * 60 + int(second):02d}:{third}"


def chapters_as_text(chapters: list | None) -> str:
    """"MM:SS title" lines; rows without a timestamp or a title cannot be placed (skipped)."""
    lines: list[str] = []
    for item in chapters or []:
        if not isinstance(item, dict):
            continue
        title = plain_text(str(item.get("title", "")))
        timestamp = format_chapter_time(item.get("time", ""))
        if not title or not timestamp:
            continue
        lines.append(f"{timestamp} {title}")
    return "\n".join(lines)


def _limit(value: str, name: str, limit: int, truncations: list[Truncation]) -> str:
    kept, truncated = truncate_at_sentence(value, limit)
    if truncated:
        truncations.append(
            Truncation(
                field=name,
                original_length=len(value),
                kept_length=len(kept),
                limit=limit,
                sample=kept[-30:] if kept else "",
            )
        )
    return kept


def map_metadata(episode: object, guests: list[str], platform: str) -> MappingResult:
    rule = platform_rule(platform)
    truncations: list[Truncation] = []
    title = _limit(plain_text(episode.title), "title", rule.title_max, truncations)  # type: ignore[attr-defined]
    subtitle = _limit(
        plain_text(episode.subtitle or ""), "subtitle", rule.subtitle_max, truncations  # type: ignore[attr-defined]
    )
    intro = _limit(
        plain_text(episode.intro_text or ""), "intro", rule.intro_max, truncations  # type: ignore[attr-defined]
    )
    disclosure = _limit(
        plain_text(episode.disclosure_text or ""),  # type: ignore[attr-defined]
        "disclosure",
        rule.disclosure_max,
        truncations,
    )
    # Tags are cut to the platform's count first, then each tag to the platform's length.
    source_tags = [str(tag) for tag in (episode.tags or [])]  # type: ignore[attr-defined]
    kept_source = source_tags[: max(rule.tag_max_count, 0)]
    if len(source_tags) > len(kept_source):
        truncations.append(
            Truncation("tags", len(source_tags), len(kept_source), rule.tag_max_count, "")
        )
    tags: list[str] = []
    for index, raw_tag in enumerate(kept_source):
        tags.append(_limit(plain_text(raw_tag), f"tags[{index}]", rule.tag_max_len, truncations))
    guest_names = list(guests[: max(rule.guest_max_count, 0)])
    if len(guests) > len(guest_names):
        truncations.append(
            Truncation("guests", len(guests), len(guest_names), rule.guest_max_count, "")
        )
    metadata = {
        "platform": platform,
        "title": title,
        "subtitle": subtitle,
        "intro": intro,
        "disclosure_text": disclosure,
        "chapters": chapters_as_text(episode.chapters or []),  # type: ignore[attr-defined]
        "guests": guest_names,
        "tags": tags,
        "season": episode.season,  # type: ignore[attr-defined]
        "episode_no": episode.episode_no,  # type: ignore[attr-defined]
        "publish_time": _publish_time(episode.publish_at),  # type: ignore[attr-defined]
    }
    return MappingResult(metadata=metadata, truncations=truncations)


def _publish_time(value: object) -> str:
    """Platforms get one unambiguous time: ISO 8601 in UTC, whatever the session timezone."""
    if value is None:
        return ""
    moment = value if isinstance(value, datetime) else None
    if moment is None:
        return str(value)
    if moment.tzinfo is None:
        return moment.isoformat()
    return moment.astimezone(UTC).isoformat()
