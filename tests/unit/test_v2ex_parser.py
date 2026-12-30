"""Unit tests for the V2EX API list parser.

Pure-function: ``parse_topic_list`` turns a topic-list response into ``RawTopic``
records. Uses a sanitized capture of the real ``jobs`` node response for field
realism, plus crafted items for the deleted / malformed edges.
"""

from __future__ import annotations

from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Any

from progress.integrations.v2ex.parser import html_to_markdown, parse_topic_list

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "v2ex"


def _jobs_items() -> list[dict[str, Any]]:
    return json.loads((FIXTURES / "topics_jobs.json").read_text(encoding="utf-8"))


class TestRealFixture:
    def test_parses_ten_topics(self) -> None:
        topics = parse_topic_list(_jobs_items(), source="tab:jobs")
        assert len(topics) == 10

    def test_first_topic_fields(self) -> None:
        first = parse_topic_list(_jobs_items(), source="tab:jobs")[0]
        assert first.source == "tab:jobs"
        assert first.topic_id == 1268557
        assert first.title == "产品数据分析师 远程"
        assert first.node_slug == "jobs"
        assert first.node_name == "酷工作"
        assert first.author.startswith("user_")
        assert first.replies == 1
        assert first.last_replier.startswith("user_")
        assert first.url == "https://www.v2ex.com/t/1268557"
        assert first.body_html.startswith("<p>岗位职责</p>")
        assert first.created_at == datetime(2026, 12, 29, 9, 53, 15, tzinfo=UTC)

    def test_timestamps_are_utc_aware(self) -> None:
        for t in parse_topic_list(_jobs_items(), source="tab:jobs"):
            assert t.created_at.tzinfo == UTC

    def test_zero_reply_has_empty_last_replier(self) -> None:
        topics = parse_topic_list(_jobs_items(), source="tab:jobs")
        assert [t.last_replier for t in topics if t.replies == 0] == [""] * 6
        assert all(t.last_replier.startswith("user_") for t in topics if t.replies > 0)

    def test_body_converts_to_the_same_markdown_as_the_topic_page(self) -> None:
        topics = parse_topic_list(_jobs_items(), source="tab:jobs")
        markdown = html_to_markdown(topics[0].body_html)
        assert markdown.startswith("岗位职责\n\n1. 与产品")
        assert "<p>" not in markdown


SYNTHETIC_ITEMS = [
    {
        "id": 1000001,
        "title": "零回复的帖子",
        "content_rendered": "",
        "replies": 0,
        "created": 1786000000,
        "node": {"name": "jobs", "title": "酷工作"},
        "member": {"username": "user_010"},
        "deleted": 0,
    },
    {
        "id": "1000002",
        "title": "  有回复的帖子  ",
        "content_rendered": "<p>body</p>",
        "replies": "3",
        "created": 1786000300,
        "last_reply_by": "user_012",
        "node": {"name": "career", "title": "职场话题"},
        "member": {"username": "user_011"},
        "deleted": 0,
    },
    {
        "id": 1000003,
        "title": "已删除",
        "content_rendered": "<p>x</p>",
        "replies": 0,
        "created": 1786000300,
        "node": {},
        "member": {},
        "deleted": 1,
    },
]


class TestSyntheticEdges:
    def test_numeric_fields_accept_strings_and_strip_text(self) -> None:
        topics = parse_topic_list(SYNTHETIC_ITEMS, source="tab:jobs")
        assert [t.topic_id for t in topics] == [1000001, 1000002]
        replied = topics[1]
        assert replied.title == "有回复的帖子"
        assert replied.replies == 3
        assert replied.last_replier == "user_012"
        assert replied.body_html == "<p>body</p>"

    def test_deleted_topics_are_dropped(self) -> None:
        assert len(parse_topic_list(SYNTHETIC_ITEMS, source="tab:jobs")) == 2

    def test_zero_reply_has_empty_last_replier_and_body(self) -> None:
        zero = parse_topic_list(SYNTHETIC_ITEMS, source="tab:jobs")[0]
        assert zero.replies == 0
        assert zero.last_replier == ""
        assert zero.author == "user_010"
        assert zero.body_html == ""

    def test_custom_base_url_used_in_url(self) -> None:
        topics = parse_topic_list(SYNTHETIC_ITEMS, source="tab:jobs", base_url="http://httpserver:1234")
        assert topics[0].url == "http://httpserver:1234/t/1000001"

    def test_empty_list_returns_empty(self) -> None:
        assert parse_topic_list([], source="tab:jobs") == []

    def test_item_without_topic_id_or_title_is_skipped(self) -> None:
        items = [
            {"id": "abc", "title": "no id"},
            {"id": 55, "title": "  "},
            {"title": "no id either"},
            "not an object",
            None,
        ]
        assert parse_topic_list(items, source="tab:jobs") == []

    def test_missing_node_member_and_fields_default_to_empty(self) -> None:
        topics = parse_topic_list([{"id": 7, "title": "bare"}], source="tab:jobs")
        assert topics[0].node_slug == ""
        assert topics[0].node_name == ""
        assert topics[0].author == ""
        assert topics[0].replies == 0
        assert topics[0].body_html == ""

    def test_timestamp_parse_failure_falls_back_to_now(self) -> None:
        topics = parse_topic_list([{"id": 55, "title": "t", "created": "not-a-timestamp"}], source="tab:jobs")
        assert topics[0].created_at.tzinfo == UTC
        assert (datetime.now(UTC) - topics[0].created_at).total_seconds() < 5
