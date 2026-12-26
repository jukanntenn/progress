"""Component tests for the Grafana provisioning check in ``scripts/check_grafana_provisioning.py``.

The platform Grafana is shared between tenants and its file provisioning has no
dry run, so the check is what stands between a typo in the provisioning tree
and a Grafana that refuses to start. These tests pin its verdicts: green on the
committed tree, a named finding for each class of defect the files can carry,
and a live comparison that reports what Grafana loaded differently from what
the repo declares. The smoke container (``--smoke``) needs Docker and is not
exercised here.
"""

from __future__ import annotations

from pathlib import Path
import shutil
from typing import Any

import pytest
from pytest_httpserver import HTTPServer
from scripts import check_grafana_provisioning as check

FOLDER_UID = "ag6f80axdor28f"
RULES_FILE = "alerting/progress-rules.yaml"
DASHBOARDS_FILE = "dashboards/progress.yml"
HEALTH_RULES = "/api/prometheus/grafana/api/v1/rules"

DEFECTS: list[tuple[str, str, str, str, list[str]]] = [
    (
        "typo-in-a-setting",
        RULES_FILE,
        "        title: Pipeline silent\n",
        "        titre: Pipeline silent\n",
        ["unknown key 'titre'"],
    ),
    (
        "rule-with-a-route-of-its-own",
        RULES_FILE,
        "        title: Pipeline silent\n",
        "        title: Pipeline silent\n        notification_settings: { receiver: progress-alerts }\n",
        ["notification_settings gives the rule a route of its own"],
    ),
    (
        "contact-point-in-a-rules-file",
        RULES_FILE,
        "apiVersion: 1\n",
        "apiVersion: 1\ncontactPoints: []\n",
        ["'contactPoints' belongs to the platform"],
    ),
    (
        "rule-declared-and-retired",
        RULES_FILE,
        "  - { orgId: 1, uid: progress-run-failed }\n",
        "  - { orgId: 1, uid: progress-run-failed }\n  - { orgId: 1, uid: progress-pipeline-silent }\n",
        ["uid is also listed in deleteRules"],
    ),
    (
        "missing-time-range",
        RULES_FILE,
        "relativeTimeRange: { from: 600, to: 0 }",
        "",
        ["relativeTimeRange must satisfy from > to >= 0"],
    ),
    (
        "alerts-from-staging",
        RULES_FILE,
        'deployment.environment.name="production", exit_code="2"',
        'deployment.environment.name=~"production|staging", exit_code="2"',
        ['selector progress.pipeline.run.completed lacks deployment.environment.name="production"'],
    ),
    (
        "generic-metric-without-service",
        RULES_FILE,
        'http.server.request.duration_count{service.name="progress", deployment.environment.name="production"',
        'http.server.request.duration_count{deployment.environment.name="production"',
        ['selector http.server.request.duration_count lacks service.name="progress"'],
    ),
    (
        "bare-selector-of-another-tenant",
        RULES_FILE,
        "absent_over_time(process.memory.usage{",
        "absent_over_time(process.memory.usage or on() (process.memory.usage{",
        ["selector process.memory.usage has no label matchers"],
    ),
    (
        "paused-rule",
        RULES_FILE,
        "        title: Telemetry gap\n        condition: B\n",
        "        title: Telemetry gap\n        condition: B\n        isPaused: true\n",
        ["a paused rule is a silent alert"],
    ),
    (
        "no-data-pages",
        RULES_FILE,
        "noDataState: OK",
        "noDataState: NoData",
        ["noDataState must be OK"],
    ),
    (
        "platform-key-in-a-tenant-file",
        RULES_FILE,
        "apiVersion: 1\n",
        "apiVersion: 1\npolicies: []\n",
        ["'policies' belongs to the platform"],
    ),
    (
        "uid-outside-the-namespace",
        RULES_FILE,
        "  - { orgId: 1, uid: progress-run-failed }\n",
        "  - { orgId: 1, uid: run-failed }\n",
        ["'run-failed' must start with 'progress-'"],
    ),
    (
        "dangling-panel-link",
        RULES_FILE,
        '__dashboardUid__: progress-overview\n          __panelId__: "7"',
        '__dashboardUid__: progress-overview\n          __panelId__: "999"',
        ["links panel '999'"],
    ),
    (
        "missing-runbook-anchor",
        RULES_FILE,
        "monitoring.md#triage-path",
        "monitoring.md#no-such-section",
        ["anchor #no-such-section has no heading"],
    ),
    (
        "label-grafana-would-expand",
        RULES_FILE,
        "labels: { severity: critical, service: progress }",
        "labels: { severity: $SEVERITY, service: progress }",
        ["'$SEVERITY' contains '$'"],
    ),
    (
        "logs-rule-returning-lines",
        RULES_FILE,
        "              queryType: stats",
        "              queryType: instant",
        ["model.queryType must be stats"],
    ),
    (
        "ui-edits-allowed",
        DASHBOARDS_FILE,
        "allowUiUpdates: false",
        "allowUiUpdates: true",
        ["allowUiUpdates is True, expected False"],
    ),
    (
        "provider-renamed",
        DASHBOARDS_FILE,
        "  - name: progress\n",
        "  - name: progress-main\n",
        ["name must be 'progress'"],
    ),
    (
        "dashboard-crosses-tenants",
        "dashboards/json/progress/progress-runtime.json",
        'max(process.memory.usage{service.name=\\"progress\\", deployment',
        "max(process.memory.usage{deployment",
        ['selector process.memory.usage lacks service.name="progress"'],
    ),
    (
        "dashboard-without-environment-matcher",
        "dashboards/json/progress/progress-runtime.json",
        'max(process.cpu.utilization{service.name=\\"progress\\", deployment.environment.name=~\\"$env\\"})',
        'max(process.cpu.utilization{service.name=\\"progress\\"})',
        ["selector process.cpu.utilization lacks a deployment.environment.name matcher"],
    ),
]

EXPRESSIONS: list[tuple[str, list[str], list[str]]] = [
    (
        'sum by (le) (increase({__name__=~"progress[.]integration[.].*[.]duration_bucket", service.name="progress"}[6h]))',
        ["progress."],
        [],
    ),
    (
        (
            'sum by (event) (label_replace(increase({__name__=~"progress[.](git[.]op)[.]failures", '
            'deployment.environment.name="production"}[1h]) keep_metric_names, "event", "$1", "__name__", "(.+)"))'
        ),
        ["progress."],
        [],
    ),
    (
        (
            "(time() - tlast_over_time((sum by (schedule, integrations) "
            '(increase(progress.pipeline.run.completed{deployment.environment.name="production"}[5m])) > 0)[7d:5m]) '
            "or time() - max by (schedule, integrations) "
            '(progress.pipeline.armed_epoch{deployment.environment.name="production"})) '
            "> 1.5 * max by (schedule, integrations) "
            '(progress.schedule.expected_max_gap_seconds{deployment.environment.name="production"}) + 1800'
        ),
        [
            "progress.pipeline.run.completed",
            "progress.pipeline.armed_epoch",
            "progress.schedule.expected_max_gap_seconds",
        ],
        [],
    ),
    (
        (
            '(sum by (integration) (increase(progress.integration.run{deployment.environment.name="production", '
            'status="failed"}[26h])) > 1 and sum by (integration) '
            '(increase(progress.integration.run{deployment.environment.name="production"}[26h])) '
            '- sum by (integration) (increase(progress.integration.run{deployment.environment.name="production", '
            'status="failed"}[26h])) < 0.5)'
        ),
        ["progress.integration.run", "progress.integration.run", "progress.integration.run"],
        [],
    ),
    (
        'topk(10, sum by (http.route) (increase(http.server.request.duration_count{service.name="progress"}[1h])))',
        ["http.server.request.duration_count"],
        [],
    ),
    ('{__name__=~"other[.]metric", deployment.environment.name="production"}', ["{}"], []),
    (
        'process.memory.usage or process.cpu.utilization{service.name="progress"}',
        ["process.cpu.utilization"],
        ["process.memory.usage"],
    ),
]


@pytest.fixture
def tree_root(tmp_path: Path) -> Path:
    root = tmp_path / "provisioning"
    shutil.copytree(check.PROVISIONING_DIR, root)
    return root


def static_findings(root: Path) -> list[str]:
    tree = check.load_tree(root)
    return check.file_findings(tree) + check.rule_findings(tree) + check.dashboard_findings(root, tree)


def rewrite(root: Path, relative: str, old: str, new: str) -> None:
    path = root / relative
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{relative} no longer carries {old!r}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def loaded_state(tree: check.Tree) -> dict[str, list[dict[str, Any]]]:
    """What Grafana reports after loading the tree, defaults filled in the way its API returns them."""

    def loaded_query(query: dict[str, Any]) -> dict[str, Any]:
        model = dict(query["model"])
        return {
            "refId": query["refId"],
            "queryType": query.get("queryType") or model.get("queryType", ""),
            "relativeTimeRange": query.get("relativeTimeRange") or {"from": 0, "to": 0},
            "datasourceUid": query["datasourceUid"],
            "model": model,
        }

    rules = [
        {
            "uid": rule.uid,
            "title": rule.spec["title"],
            "folderUID": FOLDER_UID,
            "ruleGroup": rule.group,
            "noDataState": rule.spec["noDataState"],
            "execErrState": "Alerting",
            "isPaused": False,
            "for": "0s",
            "keepFiringFor": "0s",
            "labels": rule.spec["labels"],
            "annotations": rule.spec["annotations"],
            "notification_settings": None,
            "data": [loaded_query(query) for query in rule.spec["data"]],
            "provenance": "file",
        }
        for rule in tree.rules
    ]
    dashboards = [{"uid": uid, "title": dashboard.spec["title"]} for uid, dashboard in tree.dashboards.items()]
    return {
        "/api/v1/provisioning/alert-rules": rules,
        "/api/folders": [{"uid": FOLDER_UID, "title": "progress"}],
        "/api/search": dashboards,
    }


def serve(httpserver: HTTPServer, state: dict[str, list[dict[str, Any]]]) -> check.Grafana:
    for path, payload in state.items():
        httpserver.expect_request(path).respond_with_json(payload)
    return check.Grafana(httpserver.url_for("/"), {})


def test_committed_tree_is_consistent() -> None:
    tree = check.load_tree(check.PROVISIONING_DIR)
    assert tree.rules and tree.dashboards
    assert static_findings(check.PROVISIONING_DIR) == []


def test_tree_copy_is_consistent_before_any_defect_is_injected(tree_root: Path) -> None:
    assert static_findings(tree_root) == []


@pytest.mark.parametrize(
    ("defect", "relative", "old", "new", "expected"), DEFECTS, ids=[defect[0] for defect in DEFECTS]
)
def test_static_check_names_the_defect(
    tree_root: Path, defect: str, relative: str, old: str, new: str, expected: list[str]
) -> None:
    rewrite(tree_root, relative, old, new)
    findings = static_findings(tree_root)
    for fragment in expected:
        assert any(fragment in finding for finding in findings), (
            f"{defect}: no finding contains {fragment!r}: {findings}"
        )


@pytest.mark.parametrize(
    ("expr", "metrics", "bare"),
    EXPRESSIONS,
    ids=[f"expr-{index}" for index in range(len(EXPRESSIONS))],
)
def test_selectors_reads_the_shapes_the_rules_use(expr: str, metrics: list[str], bare: list[str]) -> None:
    found, unscoped = check.selectors(expr)
    assert sorted(selector.metric or "{}" for selector in found) == sorted(metrics)
    assert unscoped == bare


def test_production_scope_is_waived_for_namespaced_metrics_only() -> None:
    scoped = check.metrics_findings(
        'progress.run.completed{deployment.environment.name="production"}', "w", check.production_scoped
    )
    unscoped = check.metrics_findings(
        'process.memory.usage{deployment.environment.name="production"}', "w", check.production_scoped
    )
    assert scoped == []
    assert unscoped == ['w: selector process.memory.usage lacks service.name="progress"']


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("0s", 0), ("45s", 45), ("1m", 60), ("1h30m", 5400), ("2w", 1209600)],
)
def test_duration_seconds_reads_prometheus_units(value: str, seconds: int) -> None:
    assert check.duration_seconds(value) == seconds


@pytest.mark.parametrize("value", ["m", "1", "1x", "5m30", ""])
def test_duration_seconds_rejects_what_grafana_rejects(value: str) -> None:
    with pytest.raises(ValueError):
        check.duration_seconds(value)


def test_live_state_equal_to_the_tree_is_clean(httpserver: HTTPServer) -> None:
    tree = check.load_tree(check.PROVISIONING_DIR)
    assert check.live_findings(serve(httpserver, loaded_state(tree)), tree) == []


def test_live_state_reports_every_way_it_can_drift(tree_root: Path, httpserver: HTTPServer) -> None:
    rewrite(
        tree_root,
        RULES_FILE,
        "  - { orgId: 1, uid: progress-run-failed }\n",
        "  - { orgId: 1, uid: progress-run-failed }\n  - { orgId: 1, uid: progress-old-rule }\n",
    )
    tree = check.load_tree(tree_root)
    state = loaded_state(tree)
    rules = state["/api/v1/provisioning/alert-rules"]
    rules[0]["notification_settings"] = {"receiver": "progress-alerts"}
    rules[1]["annotations"] = {**rules[1]["annotations"], "summary": "A setting Grafana never saw"}
    rules[2]["data"][0]["model"]["expr"] = "up"
    rules.append({**rules[1], "uid": "progress-old-rule"})
    rules.append({**rules[1], "uid": "progress-someone-elses-rule", "folderUID": "another-folder"})
    state["/api/search"][0]["title"] = "Renamed in the UI"
    state["/api/search"].pop()

    findings = check.live_findings(serve(httpserver, state), tree)

    assert "rule progress-old-rule is retired in deleteRules but still loaded" in findings
    assert (
        sum(
            "rule progress-pipeline-silent carries notification_settings for 'progress-alerts'" in finding
            for finding in findings
        )
        == 1
    )
    assert sum("summary" in finding for finding in findings) == 1
    assert sum("model.expr loads as 'up'" in finding for finding in findings) == 1
    assert sum("is not loaded in folder 'progress'" in finding for finding in findings) == 1
    assert sum("title loads as 'Renamed in the UI'" in finding for finding in findings) == 1
    assert not any("progress-someone-elses-rule" in finding for finding in findings)


def test_live_check_needs_exactly_one_tenant_folder(httpserver: HTTPServer) -> None:
    tree = check.load_tree(check.PROVISIONING_DIR)
    state = loaded_state(tree)
    state["/api/folders"] = []
    findings = check.live_findings(serve(httpserver, state), tree)
    assert findings == ["expected exactly one folder titled 'progress', found 0"]


def test_unhealthy_rules_name_the_error_and_the_unevaluated_rule(httpserver: HTTPServer) -> None:
    tree = check.load_tree(check.PROVISIONING_DIR)
    evaluated = "2026-12-07T00:00:40Z"
    httpserver.expect_request(HEALTH_RULES).respond_with_json(
        {
            "data": {
                "groups": [
                    {
                        "name": tree.rules[0].group,
                        "rules": [
                            {
                                "uid": tree.rules[0].uid,
                                "health": "error",
                                "lastEvaluation": evaluated,
                                "lastError": "data source not found",
                            },
                            {"uid": tree.rules[1].uid, "health": "ok", "lastEvaluation": evaluated, "lastError": ""},
                            {
                                "uid": tree.rules[2].uid,
                                "health": "ok",
                                "lastEvaluation": "0001-01-01T00:00:00Z",
                                "lastError": "",
                            },
                        ],
                    }
                ]
            }
        }
    )
    grafana = check.Grafana(httpserver.url_for("/"), {})
    findings = check.unhealthy_rules(grafana, tree)
    assert findings == [
        f"{tree.rules[0].file}: rule {tree.rules[0].uid} is error: data source not found",
        f"{tree.rules[2].file}: rule {tree.rules[2].uid} is ok: not evaluated yet",
    ]


def test_wait_until_returns_at_once_when_clean(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(check.time, "sleep", sleeps.append)
    assert check.wait_until(list, 60) == []
    assert sleeps == []


def test_wait_until_settles_on_a_stable_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    polls: list[int] = []
    monkeypatch.setattr(check.time, "sleep", lambda _seconds: None)

    def arriving_late() -> list[str]:
        polls.append(1)
        return [f"rule {len(polls)} still loading"] if len(polls) < 4 else ["gone for good"]

    assert check.wait_until(arriving_late, 60, settle=True) == ["gone for good"]
    assert len(polls) == 5


def test_wait_until_without_settle_waits_for_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([0.0, 1.0, 2.0, 61.0, 70.0])
    monkeypatch.setattr(check.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(check.time, "sleep", lambda _seconds: None)

    def unchanged() -> list[str]:
        return ["unchanged"]

    assert check.wait_until(unchanged, 60) == ["unchanged"]


def test_runbook_must_point_into_this_repo() -> None:
    assert (
        check.runbook_findings("https://github.com/jukanntenn/progress/blob/main/docs/monitoring.md#triage-path", "w")
        == []
    )
    assert check.runbook_findings("https://grafana.com/docs/grafana/latest/alerting/", "w") == [
        "w: runbook_url 'https://grafana.com/docs/grafana/latest/alerting/' is not a document of this repo on the main branch"
    ]
    assert check.runbook_findings("https://github.com/jukanntenn/progress/blob/main/docs/missing.md", "w") == [
        "w: runbook_url points at the missing document docs/missing.md"
    ]


def test_github_anchors_follow_heading_slugs_and_explicit_ids() -> None:
    document = '# Triage path\n\n<a id="run-relevant-checks-locally"></a>\n\n## What the check does — and why\n'
    assert check.github_anchors(document) == {
        "triage-path",
        "run-relevant-checks-locally",
        "what-the-check-does--and-why",
    }
