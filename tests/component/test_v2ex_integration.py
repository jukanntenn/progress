"""Component tests for the v2ex integration tracker.

Drives the Integration Protocol boundary with pytest-httpserver (V2EX HTML) +
monkeypatched AI (``run_extraction`` / ``build_model_string``). Real SQLite +
real aiohttp session. Asserts observable behaviour only: ``RunResult`` shape,
``ReportSection`` payload, ``NotificationEvent`` contract, persisted water marks.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import re
from typing import Any

import aiohttp
from jinja2 import StrictUndefined, UndefinedError
import pytest

from progress.cli.notifications.status import status_label
from progress.cli.reports.pipeline import (
    IntegrationReport,
    _commit_count_for,
    _report_type_for,
)
from progress.config.root import CoreConfig
from progress.db import close_db, init_db, set_config
from progress.errors import ProgressException
from progress.integrations.base import Components, ReportSection, RunResult
from progress.integrations.v2ex.config import V2exIntegrationConfig
from progress.integrations.v2ex.models import V2exTracker
from progress.integrations.v2ex.tracker import (
    V2exClassificationResult,
    V2exIntegration,
    V2exPostClassification,
    V2exPostSummary,
    V2exSummaryResult,
)
from progress.utils.i18n import gettext as _, ngettext, npgettext, pgettext
from progress.utils.templating import create_environment

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "v2ex"

_TEMPLATE_DIRS = [
    "src/progress/cli/reports/templates/reports",
    "src/progress/integrations/repo/templates",
    "src/progress/integrations/changelog/templates",
    "src/progress/integrations/feed/templates",
    "src/progress/integrations/proposal/templates",
    "src/progress/integrations/v2ex/templates",
]


# --- API fixtures -------------------------------------------------------------


def _item(
    topic_id: int,
    title: str,
    *,
    node_slug: str = "jobs",
    node_name: str = "酷工作",
    replies: int = 0,
    body: str = "",
) -> dict[str, Any]:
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
        "node": {"name": node_slug, "title": node_name},
        "deleted": 0,
    }


def _list(*items: dict[str, Any]) -> str:
    return json.dumps(list(items))


def _serve_jobs(httpserver, *items: dict[str, Any]) -> None:
    httpserver.expect_request("/api/topics/show.json").respond_with_data(_list(*items), content_type="application/json")


def _classification(*verdicts: tuple[int, bool, int]) -> V2exClassificationResult:
    """Build a classify result: (index, interested, score) per input topic."""
    return V2exClassificationResult(
        posts=[
            V2exPostClassification(post_index=i, interested=intr, score=score, reason=f"reason-{i}")
            for i, intr, score in verdicts
        ]
    )


def _summary(*takeaways: tuple[int, str]) -> V2exSummaryResult:
    return V2exSummaryResult(posts=[V2exPostSummary(post_index=i, takeaway=t) for i, t in takeaways])


# --- fixtures + helpers ------------------------------------------------------


@pytest.fixture
async def db(tmp_state_home: str):
    await init_db(tmp_state_home)
    yield tmp_state_home
    await close_db()


@pytest.fixture
async def session():
    async with aiohttp.ClientSession() as s:
        yield s


def _patch_ai(
    monkeypatch: pytest.MonkeyPatch,
    *,
    classify: V2exClassificationResult | None = None,
    summarize: V2exSummaryResult | None = None,
    classify_error: Exception | None = None,
    summarize_error: Exception | None = None,
) -> dict[str, Any]:
    state: dict[str, Any] = {"n": 0, "prompts": []}
    monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")

    async def _run(_agent, prompt, **_kw):
        state["n"] += 1
        state["prompts"].append(prompt)
        if state["n"] == 1:
            if classify_error is not None:
                raise classify_error
            return classify
        if summarize_error is not None:
            raise summarize_error
        return summarize

    monkeypatch.setattr("progress.integrations.v2ex.tracker.run_extraction", _run)
    return state


async def _make(
    db: str,
    session: aiohttp.ClientSession,
    *,
    plugin_cfg: V2exIntegrationConfig | None = None,
) -> V2exIntegration:
    cfg = CoreConfig(state_home=db)
    if plugin_cfg is not None:
        await set_config("v2ex", plugin_cfg.model_dump(mode="json"))
    integration = V2exIntegration()
    await integration.setup(Components(cfg=cfg, session=session))
    return integration


def _configured(httpserver, *, base_url: str | None = None, **kw) -> V2exIntegrationConfig:
    return V2exIntegrationConfig(
        base_url=base_url or httpserver.url_for("").rstrip("/"),
        interest_profile="rust remote backend",
        tabs=kw.pop("tabs", ["jobs"]),
        max_summaries=kw.pop("max_summaries", 8),
    )


# --- setup / disable ---------------------------------------------------------


class TestSetup:
    async def test_disabled_when_profile_empty(
        self, db: str, session: aiohttp.ClientSession, monkeypatch, httpserver
    ) -> None:
        monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")
        integration = await _make(db, session, plugin_cfg=V2exIntegrationConfig(interest_profile=""))
        assert integration._client is None

    async def test_disabled_when_ai_unconfigured(
        self, db: str, session: aiohttp.ClientSession, monkeypatch, httpserver
    ) -> None:
        monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: None)
        integration = await _make(db, session, plugin_cfg=_configured(httpserver))
        assert integration._client is None

    async def test_disabled_when_no_session(self, db: str, monkeypatch, httpserver) -> None:
        monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")
        integration = V2exIntegration()
        await set_config("v2ex", _configured(httpserver).model_dump(mode="json"))
        await integration.setup(Components(cfg=CoreConfig(state_home=db), session=None))
        assert integration._client is None


class TestRunDegrade:
    async def test_client_none_returns_empty(
        self, db: str, session: aiohttp.ClientSession, monkeypatch, httpserver
    ) -> None:
        monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")
        integration = await _make(db, session, plugin_cfg=V2exIntegrationConfig(interest_profile=""))
        result = await integration.run()
        assert result.name == "v2ex"
        assert result.reports == []
        assert result.status == "success"

    async def test_forbidden_tab_fetch_reaches_bugsink_once(
        self, db: str, session: aiohttp.ClientSession, monkeypatch, httpserver, caplog
    ) -> None:
        """PROGRESS-1 and PROGRESS-2 were one failure: the captured exception
        plus an ERROR log record that the logging integration captured again."""
        reported: list[Exception] = []
        monkeypatch.setattr("progress.integrations.v2ex.tracker.report_severe", reported.append)
        monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")
        httpserver.expect_request("/api/topics/show.json").respond_with_data(
            "<!DOCTYPE html><html><head><title>Just a moment...</title></head></html>",
            status=403,
            content_type="text/html; charset=UTF-8",
            headers={"Cf-Mitigated": "challenge", "Server": "cloudflare"},
        )
        integration = await _make(db, session, plugin_cfg=_configured(httpserver))
        with caplog.at_level(logging.INFO, logger="progress.integrations.v2ex.tracker"):
            result = await integration.run()

        assert result.status == "failed"
        assert reported == result.errors
        assert str(reported[0]) == "v2ex fetch tab jobs failed: HTTP 403 (cloudflare challenge)"
        error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert error_records == []
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        assert "v2ex fetch forbidden for tab jobs (possible ban)" in warnings[0].getMessage()


# --- sync --------------------------------------------------------------------


class TestSync:
    async def test_creates_rows_for_configured_tabs(
        self, db: str, session: aiohttp.ClientSession, monkeypatch, httpserver
    ) -> None:
        monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")
        integration = await _make(db, session, plugin_cfg=_configured(httpserver, tabs=["jobs", "create"]))
        result = await integration.sync()
        assert result.created == 2
        sources = {t.source async for t in V2exTracker.all()}
        assert sources == {"tab:jobs", "tab:create"}

    async def test_retired_tab_gets_no_row_and_loses_its_old_one(
        self, db: str, session: aiohttp.ClientSession, monkeypatch, httpserver, caplog
    ) -> None:
        """`creative` aggregates several nodes and has no API: the config keeps
        it, setup says so once, sync neither creates nor keeps its row."""
        monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")
        await V2exTracker.create(source="tab:creative", last_topic_id=7)
        with caplog.at_level(logging.WARNING):
            integration = await _make(db, session, plugin_cfg=_configured(httpserver, tabs=["creative", "jobs"]))
        assert "v2ex tabs without an API, skipped: creative" in caplog.text
        assert integration._client is not None

        result = await integration.sync()
        sources = {t.source async for t in V2exTracker.all()}
        assert sources == {"tab:jobs"}
        assert result.deleted == 1

        _serve_jobs(httpserver)
        run_result = await integration.run()
        assert run_result.errors == []
        assert run_result.status == "success"

    async def test_removes_rows_for_dropped_tabs(
        self, db: str, session: aiohttp.ClientSession, monkeypatch, httpserver
    ) -> None:
        monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")
        integration = await _make(db, session, plugin_cfg=_configured(httpserver, tabs=["jobs", "create"]))
        await integration.sync()
        integration._plugin_cfg = _configured(httpserver, tabs=["create"])
        result = await integration.sync()
        assert result.deleted == 1
        sources = {t.source async for t in V2exTracker.all()}
        assert sources == {"tab:create"}


# --- run happy path ----------------------------------------------------------


class TestRunHappyPath:
    async def test_full_pipeline_selects_top_k_advances_water_mark(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        state = _patch_ai(
            monkeypatch,
            classify=_classification((0, True, 9), (1, True, 8), (2, True, 7)),
            summarize=_summary((0, "takeaway-0"), (1, "takeaway-1")),
        )
        _serve_jobs(
            httpserver,
            _item(100, "Rust backend", body="rust <b>body</b> with <script>alert(1)</script>"),
            _item(101, "Go backend", body="go body"),
            _item(102, "Java backend"),
        )

        integration = await _make(db, session, plugin_cfg=_configured(httpserver, max_summaries=2))
        result = await integration.run()

        assert result.status == "success"
        assert len(result.reports) == 1
        section = result.reports[0]
        assert section.payload["tab_title"] == "酷工作"
        assert section.payload["tab_url"].endswith("/go/jobs")
        posts = section.payload["posts"]
        assert [p["title"] for p in posts] == ["Rust backend", "Go backend"]  # score desc
        assert posts[0]["score"] == 9 and posts[1]["score"] == 8
        assert posts[0]["takeaway"] == "takeaway-0"
        assert posts[0]["reason"] == "reason-0"
        # sanitised markdown original wired into the payload (not raw HTML);
        # <script> content is dropped entirely, <b> becomes bold markdown
        assert posts[0]["content"] == "rust **body** with"
        assert posts[0]["content_truncated"] is False
        assert posts[1]["content"] == "go body"
        # the summarize AI sees the same markdown, never the raw HTML
        summarize_prompt = state["prompts"][1]
        assert "rust **body** with" in summarize_prompt
        assert "<script>" not in summarize_prompt
        assert "<b>" not in summarize_prompt
        # water mark advanced to max of ALL new topics (102), not just winners
        tracker = await V2exTracker.get(source="tab:jobs")
        assert tracker.last_topic_id == 102
        assert tracker.last_check_time is not None

    async def test_body_over_budget_truncates_and_flags(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        state = _patch_ai(
            monkeypatch,
            classify=_classification((0, True, 9)),
            summarize=_summary((0, "takeaway-0")),
        )
        # budget 30 over 2 posts → limit 15 (floor 10): a 100-char body must cap
        monkeypatch.setattr("progress.integrations.v2ex.fetcher.V2EX_AI_TOKEN_BUDGET", 30)
        monkeypatch.setattr("progress.integrations.v2ex.fetcher.V2EX_MIN_CONTENT_LIMIT", 10)
        body = "x" * 100
        _serve_jobs(httpserver, _item(100, "Rust backend", body=body))

        integration = await _make(db, session, plugin_cfg=_configured(httpserver, max_summaries=2))
        result = await integration.run()

        post = result.reports[0].payload["posts"][0]
        assert post["content"] == "x" * 15
        assert post["content_truncated"] is True
        # the AI gets the same capped markdown, not the full body
        assert "x" * 15 in state["prompts"][1]
        assert "x" * 16 not in state["prompts"][1]

    async def test_classify_is_sharded_into_batches_and_merged(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        # Force tiny batches so a 5-topic input shards into multiple classify calls.
        monkeypatch.setattr("progress.integrations.v2ex.tracker.V2EX_CLASSIFY_BATCH_SIZE", 2)
        calls = {"classify": 0, "summarize": 0}

        async def _run(_agent, prompt, **_kw):
            # "Title: topic <n>" carries a globally-unique score (10 - n) so the
            # cross-shard top-K is deterministic regardless of shard boundaries.
            if "interest profile" in prompt:
                calls["classify"] += 1
                pairs = re.findall(r"Index: (\d+)\n\s+Title: topic (\d+)", prompt)
                return V2exClassificationResult(
                    posts=[
                        V2exPostClassification(
                            post_index=int(idx), interested=True, score=10 - int(num), reason=f"r{num}"
                        )
                        for idx, num in pairs
                    ]
                )
            calls["summarize"] += 1
            size = prompt.count("Index:")
            return V2exSummaryResult(posts=[V2exPostSummary(post_index=i, takeaway=f"t{i}") for i in range(size)])

        monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")
        monkeypatch.setattr("progress.integrations.v2ex.tracker.run_extraction", _run)

        _serve_jobs(httpserver, *[_item(100 + i, f"topic {i}", body=f"body {i}") for i in range(5)])

        integration = await _make(db, session, plugin_cfg=_configured(httpserver, max_summaries=3))
        result = await integration.run()

        # 5 topics / batch=2 → 3 classify shards; 3 winners → 1 summarize call.
        assert calls == {"classify": 3, "summarize": 1}
        assert result.status == "success"
        # water mark covers ALL classified topics across every shard, not just winners.
        assert (await V2exTracker.get(source="tab:jobs")).last_topic_id == 104
        # global top-K across shards picked the 3 highest-scoring topics.
        posts = result.reports[0].payload["posts"]
        assert [p["title"] for p in posts] == ["topic 0", "topic 1", "topic 2"]

    async def test_non_topk_interested_post_not_reported(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        _patch_ai(
            monkeypatch,
            classify=_classification((0, True, 9), (1, True, 8), (2, True, 7)),
            summarize=_summary((0, "t0")),
        )
        _serve_jobs(
            httpserver, _item(100, "A", body="a body"), _item(101, "B", body="b body"), _item(102, "C", body="c body")
        )

        integration = await _make(db, session, plugin_cfg=_configured(httpserver, max_summaries=1))
        result = await integration.run()

        assert result.status == "success"
        assert len(result.reports[0].payload["posts"]) == 1
        assert result.reports[0].payload["posts"][0]["title"] == "A"
        assert result.reports[0].payload["posts"][0]["content"] == "a body"
        # water mark still covers all new topics
        assert (await V2exTracker.get(source="tab:jobs")).last_topic_id == 102

    async def test_first_run_no_water_mark_processes_all(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        _patch_ai(
            monkeypatch,
            classify=_classification((0, True, 9), (1, False, 0)),
            summarize=_summary((0, "t0")),
        )
        _serve_jobs(httpserver, _item(50, "X", body="x body"), _item(51, "Y", body="y body"))

        integration = await _make(db, session, plugin_cfg=_configured(httpserver, max_summaries=3))
        result = await integration.run()

        assert len(result.reports[0].payload["posts"]) == 1
        assert (await V2exTracker.get(source="tab:jobs")).last_topic_id == 51


class TestRunIncremental:
    async def test_water_mark_filters_old_topics(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        _patch_ai(
            monkeypatch,
            classify=_classification((0, True, 9)),
            summarize=_summary((0, "t0")),
        )
        await V2exTracker.create(source="tab:jobs", last_topic_id=100)
        _serve_jobs(httpserver, _item(100, "OLD", body="old body"), _item(101, "NEW", body="new body"))

        integration = await _make(db, session, plugin_cfg=_configured(httpserver))
        result = await integration.run()

        assert result.status == "success"
        assert len(result.reports[0].payload["posts"]) == 1
        assert result.reports[0].payload["posts"][0]["title"] == "NEW"
        assert (await V2exTracker.get(source="tab:jobs")).last_topic_id == 101

    @pytest.mark.parametrize(
        ("tabs", "path", "water_mark", "ids"),
        [
            (["jobs"], "/api/topics/show.json", 100, [101, 102, 103]),
            (["programmer"], "/api/topics/show.json", None, [7, 8]),
            (["hot"], "/api/topics/hot.json", 100, [101, 102, 103]),
            (["all"], "/api/topics/latest.json", 100, [101, 102, 103]),
        ],
        ids=["node", "first-run", "hot", "all"],
    )
    async def test_window_gap_is_reported_only_for_a_cut_node_list(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
        caplog,
        tabs: list[str],
        path: str,
        water_mark: int | None,
        ids: list[int],
    ) -> None:
        """A node lists a fixed number of recent topics. When the whole list is
        newer than the water mark, older new topics may have been cut above it;
        the ranked hot list, the latest list and a first run say nothing."""
        _patch_ai(monkeypatch, classify=_classification(*[(i, False, 0) for i in range(len(ids))]))
        if water_mark is not None:
            await V2exTracker.create(source=f"tab:{tabs[0]}", last_topic_id=water_mark)
        httpserver.expect_request(path).respond_with_data(
            _list(*[_item(i, f"t{i}", body="b") for i in ids]), content_type="application/json"
        )
        events: list[tuple[str, dict[str, Any]]] = []
        monkeypatch.setattr(
            "progress.integrations.v2ex.tracker.record_business_event",
            lambda name, **kw: events.append((name, kw)),
        )

        with caplog.at_level(logging.WARNING):
            integration = await _make(db, session, plugin_cfg=_configured(httpserver, tabs=tabs))
            await integration.run()

        gaps = [kw for name, kw in events if name == "progress.v2ex.window_gap"]
        if tabs == ["jobs"]:
            assert gaps == [{"attributes": {"tab": "jobs", "new": "3"}}]
            assert "v2ex node jobs: all 3 listed topics are newer than the water mark" in caplog.text
        else:
            assert gaps == []
            assert "newer than the water mark" not in caplog.text


class TestRunZeroNew:
    async def test_zero_new_skips_ai_and_stamps_check_time(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        state = _patch_ai(monkeypatch)  # AI must NOT be called
        await V2exTracker.create(source="tab:jobs", last_topic_id=200)
        _serve_jobs(httpserver, _item(100, "old"), _item(150, "older"))

        integration = await _make(db, session, plugin_cfg=_configured(httpserver))
        result = await integration.run()

        assert result.status == "success"
        assert result.reports == []
        assert state["n"] == 0
        tracker = await V2exTracker.get(source="tab:jobs")
        assert tracker.last_topic_id == 200  # unchanged
        assert tracker.last_check_time is not None


# --- AI / body failure -------------------------------------------------------


class TestClassifyFailure:
    async def test_classify_failure_skips_round_and_keeps_water_mark(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        _patch_ai(monkeypatch, classify_error=ProgressException("ai down"))
        _serve_jobs(httpserver, _item(100, "A", body="a body"), _item(101, "B", body="b body"))

        integration = await _make(db, session, plugin_cfg=_configured(httpserver))
        result = await integration.run()

        assert result.status == "partial"
        assert result.reports == []
        assert result.errors  # classify failure recorded
        # no V2exTracker row created → water mark not advanced
        assert await V2exTracker.filter(source="tab:jobs").count() == 0


class TestSummarizeFailure:
    async def test_summarize_failure_degrades_takeaway_to_reason(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        _patch_ai(
            monkeypatch,
            classify=_classification((0, True, 9)),
            summarize_error=ProgressException("ai down"),
        )
        _serve_jobs(httpserver, _item(100, "A", body="body"))

        integration = await _make(db, session, plugin_cfg=_configured(httpserver))
        result = await integration.run()

        assert len(result.reports) == 1
        post = result.reports[0].payload["posts"][0]
        assert post["takeaway"] == post["reason"] == "reason-0"
        # water mark still advanced (classify succeeded)
        assert (await V2exTracker.get(source="tab:jobs")).last_topic_id == 100


class TestEmptyBody:
    async def test_empty_body_post_keeps_report_with_degraded_takeaway(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        _patch_ai(
            monkeypatch,
            classify=_classification((0, True, 9), (1, True, 8)),
            summarize=_summary((0, "t0"), (1, "t1")),
        )
        _serve_jobs(httpserver, _item(100, "A"), _item(101, "B", body="b body"))

        integration = await _make(db, session, plugin_cfg=_configured(httpserver, max_summaries=2))
        result = await integration.run()

        assert result.status == "success"  # a topic without text is not an error
        assert len(result.reports) == 1
        posts = {p["title"]: p for p in result.reports[0].payload["posts"]}
        assert posts["A"]["takeaway"] == "t0"
        assert posts["B"]["takeaway"] == "t1"
        assert posts["A"]["content"] == ""
        assert posts["A"]["content_truncated"] is False
        assert posts["B"]["content"] == "b body"


# --- tracker payload → report template seam ----------------------------------


class TestReportTemplateSeam:
    """Render the payload the tracker actually builds through the real report
    template under the production Jinja environment (StrictUndefined). This is
    the seam the empty 'View original post' bug slipped through: template tests
    used hand-built payloads while the tracker built others."""

    @pytest.fixture(scope="class")
    def env(self):
        env = create_environment(
            _TEMPLATE_DIRS,
            autoescape=False,
            undefined=StrictUndefined,
        )
        env.globals.update({"_": _, "ngettext": ngettext, "npgettext": npgettext, "pgettext": pgettext})  # type: ignore
        env.globals.update({"status_label": status_label})  # type: ignore
        return env

    @staticmethod
    def _render(env, payload: dict[str, object]) -> str:
        return env.get_template("v2ex_report.j2").render(
            tab_title=payload["tab_title"],
            tab_url=payload["tab_url"],
            posts=payload["posts"],
        )

    async def test_tracker_payload_renders_original_body(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
        env,
    ) -> None:
        _patch_ai(
            monkeypatch,
            classify=_classification((0, True, 9)),
            summarize=_summary((0, "takeaway-0")),
        )
        _serve_jobs(httpserver, _item(100, "Rust backend", body="rust body"))

        integration = await _make(db, session, plugin_cfg=_configured(httpserver))
        result = await integration.run()

        rendered = self._render(env, result.reports[0].payload)
        assert "View original post" in rendered
        assert "rust body" in rendered
        assert "No post body" not in rendered

    def test_empty_body_renders_fallback_line(self, env) -> None:
        post = {
            "title": "t",
            "url": "https://v2ex.com/t/1",
            "node": "jobs",
            "author": "a",
            "replies": 0,
            "score": 5,
            "reason": "r",
            "takeaway": "k",
            "content": "",
            "content_truncated": False,
            "created_at": "2026-08-16T00:00:00+00:00",
        }
        rendered = self._render(env, {"tab_title": "jobs", "tab_url": "https://v2ex.com/?tab=jobs", "posts": [post]})
        assert "No post body — open the title link to view the original." in rendered

    def test_missing_content_key_raises_under_strict_undefined(self, env) -> None:
        post = {
            "title": "t",
            "url": "https://v2ex.com/t/1",
            "node": "jobs",
            "author": "a",
            "replies": 0,
            "score": 5,
            "reason": "r",
            "takeaway": "k",
            "created_at": "2026-08-16T00:00:00+00:00",
        }
        with pytest.raises(UndefinedError):
            self._render(env, {"tab_title": "jobs", "tab_url": "https://v2ex.com/?tab=jobs", "posts": [post]})


# --- build_notification ------------------------------------------------------


class TestBuildNotification:
    async def test_no_reports_returns_empty(
        self, db: str, session: aiohttp.ClientSession, monkeypatch, httpserver
    ) -> None:
        monkeypatch.setattr("progress.integrations.v2ex.tracker.build_model_string", lambda _cfg: "stub:model")
        integration = await _make(db, session, plugin_cfg=_configured(httpserver))
        events = await integration.build_notification(result=RunResult(name="v2ex"), reports=[])
        assert events == []

    async def test_aggregated_event_contract(
        self,
        db: str,
        session: aiohttp.ClientSession,
        monkeypatch,
        httpserver,
    ) -> None:
        _patch_ai(
            monkeypatch,
            classify=_classification((0, True, 9), (1, True, 8)),
            summarize=_summary((0, "t0"), (1, "t1")),
        )
        _serve_jobs(httpserver, _item(100, "A", body="a"), _item(101, "B", body="b"))

        integration = await _make(db, session, plugin_cfg=_configured(httpserver, max_summaries=2))
        run_result = await integration.run()
        reports = [
            IntegrationReport(
                integration_name="v2ex",
                report_type="v2ex",
                report_id=1,
                title="V2EX Digest",
                summary="two picks",
                markpost_url="https://mp/1",
                total_batches=1,
            )
        ]
        events = await integration.build_notification(result=run_result, reports=reports)

        assert len(events) == 1
        event = events[0]
        assert event.kind == "v2ex"
        assert event.title == "V2EX Digest"
        assert event.summary == "two picks"
        assert event.markpost_url == "https://mp/1"
        assert event.data["selected_count"] == 2
        tab = event.data["tabs"][0]
        assert tab["tab_title"] == "酷工作"
        assert tab["count"] == 2
        top = event.data["top_posts"]
        assert len(top) == 2
        # high-density one-liner contract: bare titles (score/replies stay
        # internal), no takeaway/reason (they stay in the report); payload
        # order equals the report's section order (score, then replies).
        assert set(top[0]) == {"title", "url"}
        assert [p["title"] for p in top] == ["A", "B"]


# --- pipeline touchpoints ----------------------------------------------------


class TestPipelineCommitCount:
    def test_commit_count_for_v2ex_sums_posts(self) -> None:
        sections = [
            ReportSection(title="jobs", payload={"posts": [{"t": 1}, {"t": 2}, {"t": 3}]}),
            ReportSection(title="creative", payload={"posts": [{"t": 4}, {"t": 5}]}),
        ]
        assert _commit_count_for("v2ex", "v2ex", sections) == 5

    def test_report_type_map_has_v2ex(self) -> None:
        assert _report_type_for("v2ex") == "v2ex"
