"""Field limits, plain-text normalization, chapter text and sentence-boundary truncation."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.mapping import (
    chapters_as_text,
    format_chapter_time,
    map_metadata,
    plain_text,
    platform_rule,
    truncate_at_sentence,
)


def test_truncation_cuts_at_the_last_sentence_end_inside_the_limit() -> None:
    text = "第一句很短。第二句也不长。第三句开始超长了。"
    kept, truncated = truncate_at_sentence(text, 16)
    assert truncated
    assert kept == "第一句很短。第二句也不长。"


def test_truncation_keeps_text_that_already_fits() -> None:
    assert truncate_at_sentence("短句。", 10) == ("短句。", False)
    assert truncate_at_sentence("正好十个字的句子长度", 10) == ("正好十个字的句子长度", False)


def test_truncation_falls_back_to_a_hard_cut_without_sentence_marks() -> None:
    assert truncate_at_sentence("没有句末标点的段落", 5) == ("没有句末标", True)


def test_truncation_handles_degenerate_limits() -> None:
    assert truncate_at_sentence("有内容", 0) == ("", True)
    assert truncate_at_sentence("", 0) == ("", False)
    assert truncate_at_sentence("。开头就是标点", 1) == ("。", True)


def test_plain_text_strips_markup_and_keeps_sentence_marks() -> None:
    raw = "<p>第一段 &amp; 说明。</p><p>第二段<br>换行。</p>"
    assert plain_text(raw) == "第一段 & 说明。\n第二段\n换行。"
    assert plain_text(None) == ""
    assert plain_text("  ") == ""


def test_chapter_time_is_normalized_to_mm_ss() -> None:
    assert format_chapter_time("00:00") == "00:00"
    assert format_chapter_time("1:05") == "01:05"
    assert format_chapter_time("01:00:30") == "60:30"
    assert format_chapter_time("") == ""
    assert format_chapter_time("不是时间") == "不是时间"


def test_chapter_text_skips_broken_rows_and_keeps_order() -> None:
    chapters = [
        {"time": "00:00", "title": "开场"},
        {"title": "没有时间"},
        {"time": "12:30", "title": "  场地  "},
        "not-a-chapter",
        {"time": "48:05"},
    ]
    assert chapters_as_text(chapters) == "00:00 开场\n12:30 场地"


def test_limits_come_from_the_yaml() -> None:
    assert platform_rule("xiaoyuzhou").title_max == 30
    assert platform_rule("ximalaya").tag_max_count == 5
    assert platform_rule("generic").title_max == 60
    with pytest.raises(KeyError):
        platform_rule("douyin")


def _episode(**overrides: object) -> SimpleNamespace:
    base = dict(
        title="标题",
        subtitle="",
        intro_text="",
        disclosure_text="",
        chapters=[],
        tags=[],
        season=1,
        episode_no=1,
        publish_at=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_metadata_carries_every_field_the_platform_needs() -> None:
    result = map_metadata(_episode(title="一期节目"), ["林 蔚"], "xiaoyuzhou")
    assert set(result.metadata) == {
        "platform",
        "title",
        "subtitle",
        "intro",
        "disclosure_text",
        "chapters",
        "guests",
        "tags",
        "season",
        "episode_no",
        "publish_time",
    }
    assert result.metadata["platform"] == "xiaoyuzhou"
    assert result.metadata["guests"] == ["林 蔚"]
    assert result.truncations == []


def test_tag_count_and_tag_length_are_both_enforced_and_reported() -> None:
    episode = _episode(tags=["一", "二", "三", "四", "五"])
    result = map_metadata(episode, [], "xiaoyuzhou")  # tag_max_count 3, tag_max_len 12
    assert result.metadata["tags"] == ["一", "二", "三"]
    assert [item.field for item in result.truncations] == ["tags"]

    long_tag = _episode(tags=["一个超过十二个字符的标签名称用来测试截断"])
    result = map_metadata(long_tag, [], "xiaoyuzhou")
    assert result.metadata["tags"] == ["一个超过十二个字符的标签"]
    assert result.truncations[0].field == "tags[0]"
    assert result.truncations[0].limit == 12


def test_guest_list_is_capped_and_reported() -> None:
    result = map_metadata(_episode(), [f"嘉宾{i}" for i in range(1, 8)], "ximalaya")
    assert result.metadata["guests"] == [f"嘉宾{i}" for i in range(1, 7)]
    assert [item.field for item in result.truncations] == ["guests"]
    assert result.truncations[0].original_length == 7


def test_html_is_not_counted_against_the_platform_limit() -> None:
    episode = _episode(intro_text="<p>" + "很长的介绍。" * 200 + "</p>")
    result = map_metadata(episode, [], "xiaoyuzhou")
    assert "<p>" not in result.metadata["intro"]
    assert len(result.metadata["intro"]) <= platform_rule("xiaoyuzhou").intro_max
    assert any(item.field == "intro" for item in result.truncations)


def test_truncation_line_mentions_field_limits_and_sample() -> None:
    episode = _episode(title="把会员空间做成产业连接器：从场地到生意的三次转身。另外还有更多内容")
    result = map_metadata(episode, [], "xiaoyuzhou")
    line = result.truncations[0].line()
    assert line.startswith("title: ")
    assert "(limit 30)" in line
    assert result.metadata["title"].endswith("。")
