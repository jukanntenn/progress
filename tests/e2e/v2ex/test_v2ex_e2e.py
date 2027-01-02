"""E2E: v2ex integration via ``core.run()``.

Two cases:
- happy path: httpserver serves the node's topic list with its bodies; AI is
  mocked via ``override_agent`` for the two result types; asserts a ``v2ex``
  Report is persisted, the water mark advances, and the run succeeds.
- disabled: empty ``interest_profile`` → v2ex cleanly no-ops inside a full run.

AI is never called for real: ``build_model_string`` is monkeypatched so v2ex
enables without configured analysis, and each agent is overridden with a
``TestModel`` returning fixed JSON. ``ALLOW_MODEL_REQUESTS=False`` (autouse)
backstops any stray call. pytest-httpserver stands in for the v2ex API (no
real network).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from progress.cli.core import run
from progress.db.models.report import Report
from progress.integrations.v2ex.config import V2exIntegrationConfig
from progress.integrations.v2ex.models import V2exTracker
from progress.integrations.v2ex.tracker import (
    V2exClassificationResult,
    V2exSummaryResult,
)
from tests.e2e.conftest import db_view, override_agent, seed_config

pytestmark = pytest.mark.e2e


def _item(topic_id: int, title: str, *, replies: int = 0, body: str = "") -> dict[str, Any]:
    """One topic as ``/api/topics/show.json`` returns it, body included."""
    return {
        "id": topic_id,
        "title": title,
        "url": f"https://www.v2ex.com/t/{topic_id}",
        "content": body,
        "content_rendered": body,
        "replies": replies,
        "created": 1786000000 + topic_id,
        "last_reply_by": "" if replies == 0 else "user_002",
        "member": {"username": "user_001"},
        "node": {"name": "jobs", "title": "酷工作"},
        "deleted": 0,
    }


CLASSIFY_JSON = (
    '{"posts": ['
    '{"post_index": 0, "interested": true, "score": 9, "reason": "rust remote"},'
    '{"post_index": 1, "interested": true, "score": 8, "reason": "go remote"},'
    '{"post_index": 2, "interested": false, "score": 0, "reason": "off-topic"}'
    "]}"
)
SUMMARY_JSON = '{"posts": [{"post_index": 0, "takeaway": "rust role"}, {"post_index": 1, "takeaway": "go role"}]}'


def _patch_v2ex(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")


@pytest.mark.asyncio
async def test_v2ex_happy_path(test_cfg: Any, httpserver: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_v2ex(monkeypatch)
    httpserver.expect_request("/api/topics/show.json").respond_with_data(
        json.dumps(
            [
                _item(200, "Rust backend", body="rust body"),
                _item(201, "Go backend", body="go body"),
                _item(202, "Java backend"),
            ]
        ),
        content_type="application/json",
    )

    plugin_cfg = V2exIntegrationConfig(
        base_url=httpserver.url_for("").rstrip("/"),
        interest_profile="rust/go remote backend",
        tabs=["jobs"],
        max_summaries=2,
    )
    async with seed_config(test_cfg.state_home, "v2ex", plugin_cfg):
        with (
            override_agent(V2exClassificationResult, response_text=CLASSIFY_JSON),
            override_agent(V2exSummaryResult, response_text=SUMMARY_JSON),
        ):
            outcome = await run(test_cfg)

    v2ex_result = outcome.results["v2ex"]
    assert v2ex_result.status == "success"
    assert len(v2ex_result.reports) == 1
    posts = v2ex_result.reports[0].payload["posts"]
    assert {p["title"] for p in posts} == {"Rust backend", "Go backend"}

    async with db_view(test_cfg.state_home):
        reports = await Report.filter(report_type="v2ex")
        assert len(reports) == 1
        assert reports[0].commit_count == 2
        tracker = await V2exTracker.get(source="tab:jobs")
        assert tracker.last_topic_id == 202  # advanced past all new topics


@pytest.mark.asyncio
async def test_v2ex_disabled_when_profile_empty(
    test_cfg: Any, httpserver: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_v2ex(monkeypatch)
    plugin_cfg = V2exIntegrationConfig(
        base_url=httpserver.url_for("").rstrip("/"),
        interest_profile="",  # empty → disabled
        tabs=["jobs"],
    )
    async with seed_config(test_cfg.state_home, "v2ex", plugin_cfg):
        outcome = await run(test_cfg)

    v2ex_result = outcome.results["v2ex"]
    assert v2ex_result.status == "success"
    assert v2ex_result.reports == []
    assert v2ex_result.errors == []

    async with db_view(test_cfg.state_home):
        # sync() still runs (config-driven) and creates the tab row, but run()
        # is disabled so the water mark is never advanced.
        tracker = await V2exTracker.get(source="tab:jobs")
        assert tracker.last_topic_id is None
