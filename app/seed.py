"""Fictional seed data: episodes, guests with usage channels, and their storage objects.

Every name, title and file here is invented for the demo; no real person or company data.
The seed covers the states the export gate must tell apart: exportable episodes, a guest
whose authorization does not cover podcast platforms, a draft, a soft-deleted episode, a
missing audio object, a corrupted cover and a guest that belongs to another organization.
"""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime
from typing import Any

from PIL import Image
from sqlalchemy.orm import Session

from app.db import Episode, EpisodeGuest, Guest
from app.storage import ObjectStore

ORG = uuid.UUID("11111111-1111-1111-1111-111111111111")
SITE = uuid.UUID("22222222-2222-2222-2222-222222222222")
OTHER_ORG = uuid.UUID("33333333-3333-3333-3333-333333333333")
OTHER_SITE = uuid.UUID("55555555-5555-5555-5555-555555555555")
USER = uuid.UUID("44444444-4444-4444-4444-444444444444")

READY = uuid.UUID("cccccccc-0000-0000-0000-000000000001")
UNAUTHORIZED = uuid.UUID("cccccccc-0000-0000-0000-000000000002")
DRAFT = uuid.UUID("cccccccc-0000-0000-0000-000000000003")
DELETED = uuid.UUID("cccccccc-0000-0000-0000-000000000004")
NO_AUDIO = uuid.UUID("cccccccc-0000-0000-0000-000000000005")
UNAUTHORIZED_NO_AUDIO = uuid.UUID("cccccccc-0000-0000-0000-000000000006")
PUBLISHED = uuid.UUID("cccccccc-0000-0000-0000-000000000007")
MANY_GUESTS = uuid.UUID("cccccccc-0000-0000-0000-000000000008")
BAD_COVER = uuid.UUID("cccccccc-0000-0000-0000-000000000009")

LONG_TITLE = "把会员空间做成产业连接器：从场地到生意的三次转身。会员企业如何共用一套增长方法"
INTRO_HTML = (
    "<p>本期请到两位创始人聊会员空间的第二增长曲线。</p>"
    "<p>第一段谈场地运营的天花板。第二段谈资源对接如何定价。第三段谈组织如何跟上。</p>"
)


def _episode(episode_id: uuid.UUID, **values: Any) -> Episode:
    defaults: dict[str, Any] = dict(
        org_id=ORG,
        site_id=SITE,
        subtitle="",
        intro_text="",
        disclosure_text="",
        chapters=[],
        tags=[],
        season=2,
        episode_no=1,
        status="ready",
        audio_key="audio/ep-201.mp3",
        audio_bytes=2058,
        cover_image_key="",
        created_by=USER,
    )
    defaults.update(values)
    return Episode(id=episode_id, **defaults)


def _guest(name: str, channels: list[str], **values: Any) -> Guest:
    defaults: dict[str, Any] = dict(org_id=ORG, site_id=SITE, usage_channels=channels)
    defaults.update(values)
    return Guest(display_name=name, **defaults)


def _link(episode: Episode, guest: Guest, position: int, **values: Any) -> EpisodeGuest:
    return EpisodeGuest(
        org_id=values.get("org_id", ORG),
        site_id=values.get("site_id", SITE),
        episode_id=episode.id,
        guest_id=guest.id,
        position=position,
    )


def seed_storage(storage: ObjectStore) -> None:
    storage.put(
        "audio/ep-201.mp3",
        b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 2048,
        content_type="audio/mpeg",
    )
    storage.put(
        "audio/ep-202.mp3",
        b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 1024,
        content_type="audio/mpeg",
    )
    buffer = io.BytesIO()
    Image.new("RGB", (2000, 1000), (20, 80, 140)).save(buffer, format="JPEG", quality=85)
    storage.put("covers/original-wide.jpg", buffer.getvalue(), content_type="image/jpeg")
    storage.put("covers/broken.jpg", b"not really an image", content_type="image/jpeg")


def seed_all(session: Session) -> None:
    host = _guest("林 蔚", ["official_site", "podcast_platforms", "wechat_mini"])
    guest2 = _guest("周 予安", ["podcast_platforms"])
    guest3 = _guest("陈 未", ["official_site"])
    guest4 = _guest("外部 嘉宾", [], org_id=OTHER_ORG, site_id=OTHER_SITE)
    guest5 = _guest("已删除 嘉宾", [], deleted_at=datetime(2026, 1, 2, tzinfo=UTC))
    many = [_guest(f"嘉宾 {index}", ["podcast_platforms"]) for index in range(1, 8)]
    session.add_all([host, guest2, guest3, guest4, guest5, *many])
    session.flush()

    ready = _episode(
        READY,
        title=LONG_TITLE,
        subtitle="创始人访谈 第 12 期",
        intro_text=INTRO_HTML,
        disclosure_text="本期节目与示例科技合作制作。",
        chapters=[
            {"time": "00:00", "title": "开场"},
            {"time": "12:30", "title": "场地的天花板"},
            {"time": "48:05", "title": "组织与节奏"},
        ],
        tags=["会员空间", "产业连接", "创始人访谈", "增长", "组织"],
        episode_no=12,
        publish_at=datetime(2026, 6, 1, 1, 0, tzinfo=UTC),
        cover_image_key="covers/original-wide.jpg",
    )
    unauthorized = _episode(
        UNAUTHORIZED,
        title="授权未覆盖播客平台的一期",
        intro_text="该期嘉宾只授权了官网渠道。",
        episode_no=13,
        status="scheduled",
        publish_at=datetime(2026, 6, 8, 1, 0, tzinfo=UTC),
        audio_key="audio/ep-202.mp3",
        audio_bytes=1026,
        cover_image_key="covers/original-wide.jpg",
    )
    draft = _episode(DRAFT, title="草稿状态不应可导出", episode_no=14, status="draft")
    deleted = _episode(
        DELETED,
        title="已软删除的一期",
        episode_no=15,
        status="published",
        deleted_at=datetime(2026, 5, 1, tzinfo=UTC),
    )
    no_audio = _episode(
        NO_AUDIO,
        title="音频对象缺失的一期",
        season=3,
        audio_key="audio/missing.mp3",
        audio_bytes=0,
    )
    unauthorized_no_audio = _episode(
        UNAUTHORIZED_NO_AUDIO,
        title="授权未覆盖且音频缺失",
        season=3,
        episode_no=2,
        status="scheduled",
        audio_key="audio/missing.mp3",
        audio_bytes=0,
    )
    published = _episode(
        PUBLISHED,
        title="已发布的一期也可以重新导出",
        subtitle="短副标题",
        intro_text="纯文本介绍，没有标记。",
        chapters=[
            {"time": "1:05", "title": "开场"},
            {"title": "没有时间的章节"},
            {"time": "01:00:30", "title": "第二段"},
            "not-a-chapter",
        ],
        tags=["单集"],
        season=1,
        episode_no=3,
        status="published",
        publish_at=datetime(2026, 6, 15, 1, 0, tzinfo=UTC),
        cover_image_key="covers/original-wide.jpg",
    )
    many_guests = _episode(
        MANY_GUESTS, title="嘉宾超过平台上限的一期", season=3, episode_no=4
    )
    bad_cover = _episode(
        BAD_COVER, title="封面文件损坏的一期", season=3, episode_no=5,
        cover_image_key="covers/broken.jpg",
    )
    episodes = [
        ready,
        unauthorized,
        draft,
        deleted,
        no_audio,
        unauthorized_no_audio,
        published,
        many_guests,
        bad_cover,
    ]
    session.add_all(episodes)
    session.flush()

    session.add_all(
        [
            _link(ready, host, 0),
            _link(ready, guest2, 1),
            # Soft-deleted and foreign-organization links must never reach the export.
            _link(ready, guest5, 2),
            _link(ready, guest4, 3, org_id=OTHER_ORG, site_id=OTHER_SITE),
            _link(unauthorized, guest3, 0),
            _link(unauthorized_no_audio, guest3, 0),
            _link(published, guest2, 0),
            *[_link(many_guests, guest, index) for index, guest in enumerate(many)],
        ]
    )
    session.commit()
