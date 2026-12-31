"""scheduled-run consumer (PRFC phase 4c): arming, idling, env fallback, cadence math, override grouping, registry re-arm, coverage drift."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from progress.cli.outcome import RunOutcome
from progress.config.root import CoreConfig
from progress.errors import ConfigException, ProgressException
from progress.integrations.feed.config import FeedIntegrationConfig
from progress.kernel import Entry, boot
from progress.runtime.catalog import RegistryChangedPayload
from progress.runtime.scheduled_run import (
    KUMA_PUSH_MAX_RETENTION,
    KUMA_PUSH_URL_ENV,
    SCHEDULE_CRON_ENV,
    ScheduleGroup,
    build_kuma_push_url,
    expected_max_gap_seconds,
    kuma_push_retention_seconds,
    make_scheduled_run_entry,
    resolve_schedule_groups,
    resolve_schedule_overrides,
)


class _FakeIntegration:
    """Integration stand-in; ``config_schema`` declaring ``schedule_cron`` is the capability."""

    def __init__(self, name: str, config_schema: type | None = None) -> None:
        self.name = name
        self.config_schema = config_schema


class _FakeRegistry:
    """Registry whose ``names`` reflects live instance membership."""

    def __init__(self, instances: list[Any]) -> None:
        self.instances = instances

    @property
    def names(self) -> list[str]:
        return [i.name for i in self.instances]


def _tree(cfg: CoreConfig, instances: list[Any] | None = None, run: Any = None) -> list[Entry]:
    mounted = instances if instances is not None else []

    async def config_entry(ctx: Any, config: Any) -> None:
        ctx.provide("config", cfg)

    async def integrations_entry(ctx: Any, config: Any) -> None:
        ctx.provide("integrations", _FakeRegistry(mounted))

    async def runner_entry(ctx: Any, config: Any) -> None:
        handle = type("Handle", (), {"run_once": staticmethod(run or _noop_run)})()
        ctx.provide("runner", handle)

    async def scheduler_entry(ctx: Any, config: Any) -> None:
        from progress.runtime.scheduler import SchedulerHandle  # noqa: PLC0415

        ctx.provide("scheduler", SchedulerHandle())

    config_entry.name = "config"
    integrations_entry.name = "integrations"
    runner_entry.name = "runner"
    scheduler_entry.name = "scheduler"
    return [
        Entry(id="config", plugin=config_entry),
        Entry(id="integrations", plugin=integrations_entry),
        Entry(id="runner", plugin=runner_entry),
        Entry(id="scheduler", plugin=scheduler_entry),
    ]


async def _noop_run(**kwargs: Any) -> RunOutcome:
    return RunOutcome()


async def _drain_emit() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


async def test_empty_cron_leaves_row_idle(tmp_state_home: str):
    cfg = CoreConfig(state_home=tmp_state_home)
    async with boot(_tree(cfg) + [make_scheduled_run_entry()]) as ctx:  # noqa: RUF005
        scheduler = ctx.scheduler
        assert scheduler.entries() == []  # armed nothing


async def test_cron_arms_scheduled_run(tmp_state_home: str):
    cfg = CoreConfig(state_home=tmp_state_home)
    cfg.schedule = type(cfg.schedule)(cron="*/5 * * * *")
    async with boot(_tree(cfg) + [make_scheduled_run_entry()]) as ctx:  # noqa: RUF005
        entries = ctx.scheduler.entries()
        assert len(entries) == 1
        assert entries[0]["name"] == "scheduled-run"
        assert entries[0]["cron"] == "*/5 * * * *"


async def test_env_fallback_arms_when_config_empty(tmp_state_home: str, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(SCHEDULE_CRON_ENV, "0 6 * * *")
    cfg = CoreConfig(state_home=tmp_state_home)
    async with boot(_tree(cfg) + [make_scheduled_run_entry()]) as ctx:  # noqa: RUF005
        entries = ctx.scheduler.entries()
        assert entries == [{"name": "scheduled-run", "cron": "0 6 * * *", "running": "False"}]


async def test_override_arms_separate_group_and_leaves_global(
    tmp_state_home: str,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fake_get_config(section: str) -> dict[str, Any]:
        return {"feed": {"schedule_cron": "0 */4 * * *"}}.get(section, {})

    monkeypatch.setattr("progress.db.get_config", fake_get_config)
    cfg = CoreConfig(state_home=tmp_state_home)
    cfg.schedule = type(cfg.schedule)(cron="0 6 * * *")
    instances = [
        _FakeIntegration("feed", FeedIntegrationConfig),
        _FakeIntegration("repo"),
    ]
    async with boot(_tree(cfg, instances) + [make_scheduled_run_entry()]) as ctx:  # noqa: RUF005
        entries = {e["name"]: e["cron"] for e in ctx.scheduler.entries()}
        assert entries == {
            "scheduled-run": "0 6 * * *",
            "scheduled-run[0 */4 * * *]": "0 */4 * * *",
        }


async def test_override_equal_to_global_joins_global_group(
    tmp_state_home: str,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fake_get_config(section: str) -> dict[str, Any]:
        return {"feed": {"schedule_cron": "0 6 * * *"}}.get(section, {})

    monkeypatch.setattr("progress.db.get_config", fake_get_config)
    cfg = CoreConfig(state_home=tmp_state_home)
    cfg.schedule = type(cfg.schedule)(cron="0 6 * * *")
    instances = [_FakeIntegration("feed", FeedIntegrationConfig)]
    async with boot(_tree(cfg, instances) + [make_scheduled_run_entry()]) as ctx:  # noqa: RUF005
        entries = ctx.scheduler.entries()
        assert [(e["name"], e["cron"]) for e in entries] == [("scheduled-run", "0 6 * * *")]


async def test_global_empty_with_override_arms_override_only(
    tmp_state_home: str,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fake_get_config(section: str) -> dict[str, Any]:
        return {"feed": {"schedule_cron": "0 */4 * * *"}}.get(section, {})

    monkeypatch.setattr("progress.db.get_config", fake_get_config)
    cfg = CoreConfig(state_home=tmp_state_home)
    instances = [_FakeIntegration("feed", FeedIntegrationConfig)]
    async with boot(_tree(cfg, instances) + [make_scheduled_run_entry()]) as ctx:  # noqa: RUF005
        entries = ctx.scheduler.entries()
        assert [(e["name"], e["cron"]) for e in entries] == [("scheduled-run[0 */4 * * *]", "0 */4 * * *")]


async def test_invalid_stored_override_degrades_to_global(
    tmp_state_home: str,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fake_get_config(section: str) -> dict[str, Any]:
        return {"feed": {"schedule_cron": "not a cron"}}.get(section, {})

    monkeypatch.setattr("progress.db.get_config", fake_get_config)
    cfg = CoreConfig(state_home=tmp_state_home)
    cfg.schedule = type(cfg.schedule)(cron="0 6 * * *")
    instances = [_FakeIntegration("feed", FeedIntegrationConfig)]
    async with boot(_tree(cfg, instances) + [make_scheduled_run_entry()]) as ctx:  # noqa: RUF005
        entries = ctx.scheduler.entries()
        assert [(e["name"], e["cron"]) for e in entries] == [("scheduled-run", "0 6 * * *")]


async def test_resolve_schedule_overrides_reads_only_capable_schemas(
    tmp_state_home: str,
    monkeypatch: pytest.MonkeyPatch,
):
    async def fake_get_config(section: str) -> dict[str, Any]:
        return {
            "feed": {"schedule_cron": "0 */4 * * *"},
            "repo": {"schedule_cron": "0 */4 * * *"},
        }.get(section, {})

    monkeypatch.setattr("progress.db.get_config", fake_get_config)
    overrides = await resolve_schedule_overrides(
        [_FakeIntegration("feed", FeedIntegrationConfig), _FakeIntegration("repo"), _FakeIntegration("v2ex")]
    )
    assert overrides == {"feed": "0 */4 * * *"}


async def test_registry_changed_re_arms_with_new_members(tmp_state_home: str):
    cfg = CoreConfig(state_home=tmp_state_home)
    cfg.schedule = type(cfg.schedule)(cron="0 6 * * *")
    mounted: list[Any] = []
    subsets: list[frozenset[str]] = []

    async def recording_run(*, only: Any = None, **kwargs: Any) -> RunOutcome:
        subsets.append(frozenset(only or ()))
        return RunOutcome()

    async with boot(_tree(cfg, mounted, run=recording_run) + [make_scheduled_run_entry()]) as ctx:  # noqa: RUF005
        mounted.append(_FakeIntegration("repo"))
        await ctx.emit("integration/registry-changed", RegistryChangedPayload(names=["repo"]))
        await _drain_emit()
        await ctx.scheduler.schedules["scheduled-run"].callback()
    assert subsets[-1] == frozenset({"repo"})


async def test_registry_change_during_teardown_is_a_no_op(tmp_state_home: str, monkeypatch: pytest.MonkeyPatch):
    """A re-arm already awaiting the DB when its fiber starts unloading must stop there instead of
    reading services from an inactive context (which used to surface as a captured AttributeError)."""
    from progress.kernel.events import set_background_error_handler  # noqa: PLC0415
    from progress.runtime import scheduled_run as module  # noqa: PLC0415

    cfg = CoreConfig(state_home=tmp_state_home)
    cfg.schedule = type(cfg.schedule)(cron="0 6 * * *")
    instances = [_FakeIntegration("feed", FeedIntegrationConfig)]
    errors: list[BaseException] = []
    set_background_error_handler(lambda event, exc: errors.append(exc))
    reading = asyncio.Event()
    release = asyncio.Event()

    async def slow_overrides(_instances: Any) -> dict[str, str]:
        reading.set()
        await release.wait()
        return {}

    try:
        async with boot(_tree(cfg, instances) + [make_scheduled_run_entry()]) as ctx:  # noqa: RUF005
            fiber = next(fiber for fiber in ctx.fiber.walk() if fiber.name == "scheduled-run")
            monkeypatch.setattr(module, "resolve_schedule_overrides", slow_overrides)
            await ctx.emit("integration/registry-changed", RegistryChangedPayload(names=["feed"]))
            await reading.wait()

            await fiber.dispose()
            release.set()
            await _drain_emit()
    finally:
        set_background_error_handler(None)
    assert errors == []


async def _fire_once(
    tmp_state_home: str,
    monkeypatch: pytest.MonkeyPatch,
    *,
    mounted: list[Any],
    run: Any = None,
    mount_late: Any = None,
) -> tuple[list[bool], list[tuple[str, dict[str, str]]]]:
    """Fire the armed ``scheduled-run`` entry once: the pushed liveness flags and the business events."""
    monkeypatch.setenv(KUMA_PUSH_URL_ENV, "http://kuma/push/KEY")
    beats: list[bool] = []
    events: list[tuple[str, dict[str, str]]] = []

    async def fake_push(_url: str, *, alive: bool, message: str, retention: int) -> bool:
        beats.append(alive)
        return True

    monkeypatch.setattr("progress.runtime.scheduled_run.push_run_heartbeat", fake_push)
    monkeypatch.setattr(
        "progress.runtime.scheduled_run.record_business_event",
        lambda name, *, value=1, attributes=None: events.append((name, dict(attributes or {}))),
    )

    cfg = CoreConfig(state_home=tmp_state_home)
    cfg.schedule = type(cfg.schedule)(cron="0 6 * * *")
    async with boot(_tree(cfg, mounted, run=run) + [make_scheduled_run_entry()]) as ctx:  # noqa: RUF005
        if mount_late is not None:
            mounted.append(mount_late)
        await ctx.scheduler.schedules["scheduled-run"].callback()
    return beats, events


def _outcome(*errors: ProgressException) -> RunOutcome:
    outcome = RunOutcome()
    outcome.errors.extend(errors)
    return outcome


_COMPLETED = {"schedule": "0 6 * * *", "integrations": "repo", "exit_code": "0"}


async def test_fire_with_mounted_but_unscheduled_integration_reports_drift(
    tmp_state_home: str,
    monkeypatch: pytest.MonkeyPatch,
):
    beats, events = await _fire_once(tmp_state_home, monkeypatch, mounted=[], mount_late=_FakeIntegration("repo"))
    assert events == [
        ("progress.pipeline.run.completed", {**_COMPLETED, "integrations": ""}),
        ("progress.schedule.coverage_drift", {"integrations": "repo", "firing": "0 6 * * *"}),
    ]
    assert beats == [False]


async def test_fire_without_drift_pushes_alive(tmp_state_home: str, monkeypatch: pytest.MonkeyPatch):
    beats, events = await _fire_once(tmp_state_home, monkeypatch, mounted=[_FakeIntegration("repo")])
    assert events == [("progress.pipeline.run.completed", _COMPLETED)]
    assert beats == [True]


async def test_failed_run_is_counted_and_still_alive(tmp_state_home: str, monkeypatch: pytest.MonkeyPatch):
    async def failed_run(**kwargs: Any) -> RunOutcome:
        return _outcome(ProgressException("integration failed"))

    beats, events = await _fire_once(tmp_state_home, monkeypatch, mounted=[_FakeIntegration("repo")], run=failed_run)
    assert events == [("progress.pipeline.run.completed", {**_COMPLETED, "exit_code": "1"})]
    assert beats == [True]


async def test_configuration_error_is_not_alive(tmp_state_home: str, monkeypatch: pytest.MonkeyPatch):
    async def misconfigured_run(**kwargs: Any) -> RunOutcome:
        return _outcome(ConfigException("bad cron"))

    beats, events = await _fire_once(
        tmp_state_home, monkeypatch, mounted=[_FakeIntegration("repo")], run=misconfigured_run
    )
    assert events == [("progress.pipeline.run.completed", {**_COMPLETED, "exit_code": "2"})]
    assert beats == [False]


def test_resolve_schedule_groups_pure_function():
    groups = resolve_schedule_groups("0 6 * * *", ["feed", "repo", "v2ex"], {"feed": "0 */4 * * *"})
    assert [(g.expression, g.names) for g in groups] == [
        ("0 6 * * *", ["repo", "v2ex"]),
        ("0 */4 * * *", ["feed"]),
    ]
    assert groups[0].attributes() == {"schedule": "0 6 * * *", "integrations": "repo,v2ex"}
    assert groups[1].label == "feed"


def test_resolve_schedule_groups_same_expression_merges():
    groups = resolve_schedule_groups("0 6 * * *", ["feed", "repo"], {"feed": "0 6 * * *"})
    assert [(g.expression, g.names) for g in groups] == [("0 6 * * *", ["repo", "feed"])]


def test_resolve_schedule_groups_empty_global_returns_no_groups():
    assert resolve_schedule_groups("", ["feed", "repo"], {}) == []


def test_resolve_schedule_groups_empty_global_keeps_overrides():
    groups = resolve_schedule_groups("", ["feed"], {"feed": "0 */4 * * *"})
    assert [(g.expression, g.names) for g in groups] == [("0 */4 * * *", ["feed"])]


def test_schedule_group_default_factory_isolation():
    a, b = ScheduleGroup("x"), ScheduleGroup("x")
    a.names.append("feed")
    assert b.names == []


@pytest.mark.parametrize(
    ("expression", "expected_gap"),
    [
        ("30 8,22 * * *", 14 * 3600),
        ("*/5 * * * *", 300),
        ("0 6 * * *", 24 * 3600),
        ("0 0 * * 1", 7 * 24 * 3600),
    ],
)
def test_expected_max_gap_seconds(expression: str, expected_gap: float):
    assert expected_max_gap_seconds(expression) == expected_gap


def test_retention_is_twice_gap_plus_grace_capped():
    assert kuma_push_retention_seconds("*/5 * * * *") == 2_400
    assert kuma_push_retention_seconds("30 8,22 * * *") == KUMA_PUSH_MAX_RETENTION


def test_build_kuma_push_url_bare_and_suffixed():
    bare = build_kuma_push_url("http://kuma:3001/api/push/KEY", alive=True, message="run ok", retention=2400)
    assert bare == "http://kuma:3001/api/push/KEY?status=up&msg=run+ok&ping=2400"
    suffixed = build_kuma_push_url("http://kuma:3001/api/push/KEY?foo=1", alive=False, message="boom", retention=60)
    assert suffixed.startswith("http://kuma:3001/api/push/KEY?foo=1&")
    assert "status=down" in suffixed and "msg=boom" in suffixed and "ping=60" in suffixed


def test_build_kuma_push_url_truncates_long_messages():
    url = build_kuma_push_url("http://k/push/K", alive=True, message="x" * 900, retention=1)
    msg_value = url.split("msg=")[1].split("&")[0]
    assert msg_value == "x" * 500
