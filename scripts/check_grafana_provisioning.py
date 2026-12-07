#!/usr/bin/env python3
"""Prove a Grafana instance loads exactly the Grafana assets this repo declares.

The repo owns progress's slice of the platform Grafana: the provisioning tree
under devops/ansible/files/grafana. Grafana's file provisioning has no dry run,
reads every tenant's files in one pass (one malformed file stops Grafana at
startup for everybody) and drops unknown keys without a word. The tree is
therefore checked against the same declared state at three levels:

  static (default)    the files alone — schema keys, tenant namespacing,
                      production-only queries, panel and runbook links. Needs
                      no Grafana; tests/component/test_grafana_provisioning.py
                      runs it in CI.
  --smoke --image     a throwaway Grafana container started on the tree: Grafana
                      boots on it and loaded exactly what the repo declares.
                      devops/ansible/grafana.yml runs this before every push.
  --url --token-file  a running instance — the platform after a push. With
                      --require-healthy the check also waits until every rule
                      has evaluated without error.

Exit codes:
  0 - every requested check passed
  1 - at least one check failed; each finding is printed
  2 - invalid usage, or Docker could not start the smoke container
"""

from __future__ import annotations

import argparse
import base64
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import itertools
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
PROVISIONING_DIR = REPO_ROOT / "devops/ansible/files/grafana/provisioning"
CONTAINER_PROVISIONING_DIR = "/etc/grafana/provisioning"

TENANT = "progress"
FOLDER = TENANT
ENVIRONMENT_LABEL = "deployment.environment.name"
PRODUCTION = "production"
SERVICE_LABEL = "service.name"
PANEL_DASHBOARD_ANNOTATION = "__dashboardUid__"
PANEL_ID_ANNOTATION = "__panelId__"

# Datasource uids the platform pins for its tenants (devops roles/grafana); any
# other uid names a data source that does not exist.
DATASOURCE_UIDS = frozenset({"victoria-metrics", "victoria-logs", "jaeger"})
METRICS_UID = "victoria-metrics"
LOGS_UID = "victoria-logs"
EXPRESSION_UID = "__expr__"
# VictoriaLogs returns log lines unless the query asks for statistics, and a
# threshold only accepts numbers.
NUMERIC_PANEL_TYPES = frozenset({"timeseries", "stat"})
LOGS_STATS_QUERY_TYPES = frozenset({"stats", "statsRange"})

# Keys of Grafana 13.2.1's provisioning schema (pkg/services/provisioning). The
# decoder ignores unknown keys, so a typo silently drops the setting.
TENANT_FILE_KEYS = frozenset({"apiVersion", "groups", "deleteRules", "contactPoints"})
PLATFORM_FILE_KEYS = frozenset(
    {"deleteContactPoints", "policies", "resetPolicies", "muteTimes", "deleteMuteTimes", "templates", "deleteTemplates"}
)
DELETE_RULE_KEYS = frozenset({"orgId", "uid"})
GROUP_KEYS = frozenset({"orgId", "name", "folder", "interval", "rules"})
RULE_KEYS = frozenset(
    {
        "uid",
        "title",
        "condition",
        "data",
        "dashboardUid",
        "panelId",
        "noDataState",
        "execErrState",
        "for",
        "keepFiringFor",
        "missing_series_evals_to_resolve",
        "annotations",
        "labels",
        "isPaused",
        "notification_settings",
        "record",
    }
)
QUERY_KEYS = frozenset({"refId", "queryType", "relativeTimeRange", "datasourceUid", "model"})
NOTIFICATION_SETTINGS_KEYS = frozenset(
    {
        "receiver",
        "group_by",
        "group_wait",
        "group_interval",
        "repeat_interval",
        "mute_time_intervals",
        "active_time_intervals",
    }
)
CONTACT_POINT_KEYS = frozenset({"orgId", "name", "receivers"})
RECEIVER_KEYS = frozenset({"uid", "type", "settings", "disableResolveMessage"})
PROVIDER_KEYS = frozenset(
    {
        "name",
        "type",
        "orgId",
        "folder",
        "folderUid",
        "editable",
        "options",
        "disableDeletion",
        "updateIntervalSeconds",
        "allowUiUpdates",
    }
)
# receivers/schema/known_types.go of the grafana/alerting module Grafana 13.2.1
# vendors.
RECEIVER_TYPES = frozenset(
    {
        "prometheus-alertmanager",
        "dingding",
        "discord",
        "email",
        "googlechat",
        "jira",
        "kafka",
        "LINE",
        "mqtt",
        "oncall",
        "opsgenie",
        "pagerduty",
        "pushover",
        "sensugo",
        "slack",
        "sns",
        "teams",
        "telegram",
        "threema",
        "victorops",
        "webex",
        "webhook",
        "wechat",
        "wecom",
    }
)
UID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,40}")
DURATION_PART = re.compile(r"\d+(?:ms|[smhdwy])")
DURATION = re.compile(f"(?:{DURATION_PART.pattern})+")
DURATION_UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "y": 31536000}

STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
BRACES = re.compile(r"\{[^{}]*\}")
SELECTOR_NAME = re.compile(r"([A-Za-z_:][A-Za-z0-9_.:]*)\s*$")
LABEL_MATCHER = re.compile(r'([A-Za-z_][A-Za-z0-9_.]*)\s*(=~|!~|!=|=)\s*"((?:[^"\\]|\\.)*)"')
JOIN_CLAUSE = re.compile(r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\([^()]*\)")
DOTTED_NAME = re.compile(r"[A-Za-z_:][A-Za-z0-9_:]*\.[A-Za-z0-9_.]*")
NAMESPACED_NAME = re.compile(r"\^?progress(?:\\\.|\[\.|\.)")

RUNBOOK = re.compile(r"https://github\.com/jukanntenn/progress/blob/main/([\w./-]+\.md)(?:#([\w-]+))?")
HEADING = re.compile(r"^#{1,6} +(.+?) *#*$", re.MULTILINE)
EXPLICIT_ANCHOR = re.compile(r'<a (?:id|name)="([^"]+)"')


@dataclass(frozen=True)
class Rule:
    file: str
    group: str
    folder: str
    uid: str
    spec: dict[str, Any]


@dataclass(frozen=True)
class Dashboard:
    file: str
    uid: str
    spec: dict[str, Any]


@dataclass(frozen=True)
class Provider:
    file: str
    spec: dict[str, Any]
    directory: Path | None


@dataclass(frozen=True)
class Tree:
    files: dict[str, dict[str, Any]]
    rules: list[Rule]
    deleted_rule_uids: dict[str, str]
    contact_points: dict[str, list[dict[str, Any]]]
    providers: list[Provider]
    dashboards: dict[str, Dashboard]


@dataclass(frozen=True)
class Selector:
    metric: str
    start: int
    labels: dict[str, tuple[str, str]]


class Grafana:
    def __init__(self, base_url: str, headers: dict[str, str]) -> None:
        self.base_url = base_url.rstrip("/")
        self._headers = headers

    @classmethod
    def with_token(cls, base_url: str, token: str) -> Grafana:
        return cls(base_url, {"Authorization": f"Bearer {token.strip()}"})

    @classmethod
    def with_password(cls, base_url: str, user: str, password: str) -> Grafana:
        encoded = base64.b64encode(f"{user}:{password}".encode()).decode()
        return cls(base_url, {"Authorization": f"Basic {encoded}"})

    def get(self, path: str) -> Any:
        request = Request(self.base_url + path, headers=self._headers)
        with urlopen(request, timeout=15) as response:
            return json.loads(response.read())

    def ready(self) -> bool:
        try:
            return mapping(self.get("/api/health")).get("database") == "ok"
        except (HTTPError, URLError, OSError, ValueError):
            return False


def mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def read_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    if not isinstance(loaded, dict):
        raise ValueError(f"{path} is not a YAML mapping")
    return loaded


def read_json(path: Path) -> dict[str, Any]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"{path} is not a JSON object")
    return loaded


def dashboards_of(document: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for panel in document.get("panels") or []:
        if isinstance(panel, dict):
            yield panel
            yield from dashboards_of(panel)


def panel_ids(document: dict[str, Any]) -> set[str]:
    return {str(panel["id"]) for panel in dashboards_of(document) if isinstance(panel.get("id"), int)}


def duration_seconds(value: str) -> int:
    if DURATION.fullmatch(value) is None:
        raise ValueError(f"not a Grafana duration: {value!r}")
    total = 0.0
    for part in DURATION_PART.findall(value):
        unit = "ms" if part.endswith("ms") else part[-1]
        total += int(part[: -len(unit)]) * DURATION_UNITS[unit]
    return round(total)


def dollar_findings(value: Any, where: str) -> list[str]:
    if isinstance(value, str):
        if "$" not in value:
            return []
        return [
            f"{where}: {value!r} contains '$', which Grafana expands from its own environment (write '$$' for a literal)"
        ]
    if isinstance(value, dict):
        return [finding for key, item in value.items() for finding in dollar_findings(item, f"{where}.{key}")]
    if isinstance(value, list):
        return [finding for item in value for finding in dollar_findings(item, where)]
    return []


def selectors(expr: str) -> tuple[list[Selector], list[str]]:
    """Series selectors of a PromQL/MetricsQL expression and the dotted metric names written without matchers."""
    masked = STRING.sub(lambda match: '"' + " " * (len(match[0]) - 2) + '"', expr)
    residue = list(masked)
    found: list[Selector] = []
    for block in BRACES.finditer(masked):
        name = SELECTOR_NAME.search(masked, 0, block.start())
        labels = {
            label: (operator, text)
            for label, operator, text in LABEL_MATCHER.findall(expr[block.start() : block.end()])
        }
        start = name.start() if name else block.start()
        found.append(Selector(metric_of(name[1] if name else "", labels), start, labels))
        residue[block.start() : block.end()] = [" "] * (block.end() - block.start())
    scoped = {selector.start for selector in found}
    unjoined = JOIN_CLAUSE.sub(lambda match: " " * len(match[0]), "".join(residue))
    return found, [match[0] for match in DOTTED_NAME.finditer(unjoined) if match.start() not in scoped]


def metric_of(name: str, labels: dict[str, tuple[str, str]]) -> str:
    """A ``{__name__=~"progress[.]…"}`` selector stands for this tenant's metrics, like a ``progress.`` name does."""
    if name:
        return name
    return f"{TENANT}." if NAMESPACED_NAME.match(labels.get("__name__", ("", ""))[1]) else ""


def production_scoped(selector: Selector) -> dict[str, str]:
    required = {ENVIRONMENT_LABEL: PRODUCTION}
    if not selector.metric.startswith(f"{TENANT}."):
        required[SERVICE_LABEL] = TENANT
    return required


def metrics_findings(
    expr: str,
    where: str,
    required: Callable[[Selector], dict[str, str]],
    present: tuple[str, ...] = (),
    unscoped: bool = True,
) -> list[str]:
    found, bare = selectors(expr)
    findings = [
        f'{where}: selector {selector.metric or "{…}"} lacks {label}="{value}"'
        for selector in found
        for label, value in required(selector).items()
        if selector.labels.get(label) != ("=", value)
    ]
    findings += [
        f"{where}: selector {selector.metric or '{…}'} lacks a {label} matcher"
        for selector in found
        for label in present
        if label not in selector.labels
    ]
    if unscoped:
        findings += [f"{where}: selector {name} has no label matchers" for name in bare]
    return findings


def logs_findings(expr: str, where: str, required: dict[str, str], present: tuple[str, ...] = ()) -> list[str]:
    if not expr.lstrip().startswith("{"):
        return [f"{where}: a logs query must start with its stream selector"]
    labels = selectors(expr)[0][0].labels
    findings = [
        f'{where}: stream selector lacks {label}="{value}"'
        for label, value in required.items()
        if labels.get(label) != ("=", value)
    ]
    return findings + [f"{where}: stream selector lacks a {label} matcher" for label in present if label not in labels]


def github_anchors(text: str) -> set[str]:
    headings = {re.sub(r"[^\w\s-]", "", heading.lower()).replace(" ", "-") for heading in HEADING.findall(text)}
    return headings | set(EXPLICIT_ANCHOR.findall(text))


def runbook_findings(url: str, where: str) -> list[str]:
    match = RUNBOOK.fullmatch(url)
    if match is None:
        return [f"{where}: runbook_url {url!r} is not a document of this repo on the main branch"]
    path, anchor = REPO_ROOT / match[1], match[2]
    if not path.is_file():
        return [f"{where}: runbook_url points at the missing document {match[1]}"]
    if anchor and anchor not in github_anchors(path.read_text(encoding="utf-8")):
        return [f"{where}: runbook_url anchor #{anchor} has no heading in {match[1]}"]
    return []


def load_tree(root: Path) -> Tree:
    files: dict[str, dict[str, Any]] = {}
    rules: list[Rule] = []
    deleted_rule_uids: dict[str, str] = {}
    contact_points: dict[str, list[dict[str, Any]]] = {}
    for path in sorted((root / "alerting").glob("*.y*ml")):
        name = path.relative_to(root).as_posix()
        document = read_yaml(path)
        files[name] = document
        for entry in document.get("deleteRules") or []:
            if isinstance(entry, dict):
                deleted_rule_uids[str(entry.get("uid"))] = name
        for group in document.get("groups") or []:
            group_spec = mapping(group)
            rules.extend(
                Rule(
                    name,
                    str(group_spec.get("name")),
                    str(group_spec.get("folder")),
                    str(mapping(spec).get("uid")),
                    mapping(spec),
                )
                for spec in group_spec.get("rules") or []
            )
        for contact_point in document.get("contactPoints") or []:
            if isinstance(contact_point, dict):
                receivers = [
                    receiver for receiver in contact_point.get("receivers") or [] if isinstance(receiver, dict)
                ]
                contact_points[str(contact_point.get("name"))] = receivers
    providers: list[Provider] = []
    for path in sorted((root / "dashboards").glob("*.y*ml")):
        for spec in read_yaml(path).get("providers") or []:
            if not isinstance(spec, dict):
                continue
            location = str(mapping(spec.get("options")).get("path") or "")
            directory = None
            if location.startswith(f"{CONTAINER_PROVISIONING_DIR}/"):
                directory = root / PurePosixPath(location).relative_to(CONTAINER_PROVISIONING_DIR)
            providers.append(Provider(path.relative_to(root).as_posix(), spec, directory))
    dashboards: dict[str, Dashboard] = {}
    for provider in providers:
        for path in sorted(provider.directory.glob("*.json")) if provider.directory else []:
            dashboards[path.stem] = Dashboard(path.relative_to(root).as_posix(), path.stem, read_json(path))
    return Tree(files, rules, deleted_rule_uids, contact_points, providers, dashboards)


def key_findings(where: str, entry: Any, allowed: frozenset[str]) -> list[str]:
    return [
        f"{where}: unknown key '{key}' (Grafana drops it silently)" for key in sorted(set(mapping(entry)) - allowed)
    ]


def namespacing_findings(name: str, where: str) -> list[str]:
    if name.startswith(f"{TENANT}-"):
        return []
    return [f"{where}: {name!r} must start with '{TENANT}-' — the shared org has no other isolation between tenants"]


def file_findings(tree: Tree) -> list[str]:
    findings: list[str] = []
    group_names: set[str] = set()
    for name, document in tree.files.items():
        for key in sorted(set(document) - TENANT_FILE_KEYS):
            if key.startswith("x-"):
                continue
            if key in PLATFORM_FILE_KEYS:
                findings.append(
                    f"{name}: '{key}' belongs to the platform — policies and resetPolicies replace the org's whole "
                    "routing tree, and the other delete lists reach other tenants' resources"
                )
            else:
                findings.append(f"{name}: unknown key '{key}' (Grafana drops it silently)")
        for entry in document.get("deleteRules") or []:
            uid = str(mapping(entry).get("uid"))
            findings += key_findings(f"{name}: deleteRules {uid}", entry, DELETE_RULE_KEYS)
            findings += namespacing_findings(uid, f"{name}: deleteRules {uid}")
        for group in document.get("groups") or []:
            group_name = str(mapping(group).get("name"))
            where = f"{name}: group {group_name}"
            findings += key_findings(where, group, GROUP_KEYS)
            findings += namespacing_findings(group_name, where)
            if mapping(group).get("folder") != FOLDER:
                findings.append(f"{where}: folder is {mapping(group).get('folder')!r}, expected {FOLDER!r}")
            if group.get("orgId", 1) != 1:
                findings.append(f"{where}: orgId must be 1")
            if not isinstance(group.get("interval", "1m"), str) or duration_seconds(group.get("interval", "1m")) <= 0:
                findings.append(f"{where}: interval {group.get('interval')!r} is not a positive duration")
            if group_name in group_names:
                findings.append(f"{where}: group name is declared twice")
            group_names.add(group_name)
        for contact_point in document.get("contactPoints") or []:
            contact_point_name = str(mapping(contact_point).get("name"))
            where = f"{name}: contact point {contact_point_name}"
            findings += key_findings(where, contact_point, CONTACT_POINT_KEYS)
            findings += namespacing_findings(contact_point_name, where)
            if contact_point.get("orgId", 1) != 1:
                findings.append(f"{where}: orgId must be 1")
            receivers = [receiver for receiver in contact_point.get("receivers") or [] if isinstance(receiver, dict)]
            if not receivers:
                findings.append(f"{where}: has no receiver")
            for receiver in receivers:
                receiver_where = f"{where}: receiver {mapping(receiver).get('uid')}"
                findings += key_findings(receiver_where, receiver, RECEIVER_KEYS)
                findings += namespacing_findings(str(receiver.get("uid")), receiver_where)
                if receiver.get("type") not in RECEIVER_TYPES:
                    findings.append(f"{receiver_where}: type {receiver.get('type')!r} is not one Grafana 13.2.1 ships")
                if not isinstance(receiver.get("settings"), dict) or not receiver["settings"]:
                    findings.append(f"{receiver_where}: settings are required")
                findings += dollar_findings(receiver.get("settings"), f"{receiver_where}: settings")
    return findings


def rule_findings(tree: Tree) -> list[str]:
    findings: list[str] = []
    seen: set[str] = set()
    for rule in tree.rules:
        where = f"{rule.file}: rule {rule.uid}"
        findings += key_findings(where, rule.spec, RULE_KEYS)
        findings += namespacing_findings(rule.uid, where)
        if not UID_PATTERN.fullmatch(rule.uid):
            findings.append(f"{where}: uid must match {UID_PATTERN.pattern!r}")
        if rule.uid in seen:
            findings.append(f"{where}: uid is declared twice")
        seen.add(rule.uid)
        if rule.uid in tree.deleted_rule_uids:
            findings.append(f"{where}: uid is also listed in deleteRules of {tree.deleted_rule_uids[rule.uid]}")
        if rule.spec.get("isPaused"):
            findings.append(f"{where}: a paused rule is a silent alert")
        if rule.spec.get("noDataState") != "OK":
            findings.append(
                f"{where}: noDataState must be OK — an untouched failure counter is simply absent, and any other state pages on it"
            )
        for key in ("for", "keepFiringFor"):
            if key in rule.spec:
                try:
                    valid = duration_seconds(str(rule.spec[key])) > 0
                except ValueError:
                    valid = False
                if not valid:
                    findings.append(f"{where}: {key} {rule.spec[key]!r} is not a positive duration")
        settings = mapping(rule.spec.get("notification_settings"))
        findings += key_findings(f"{where}: notification_settings", settings, NOTIFICATION_SETTINGS_KEYS)
        receiver = str(settings.get("receiver"))
        if receiver not in tree.contact_points:
            findings.append(f"{where}: notification_settings.receiver {receiver!r} is not a contact point of this tree")
        findings += dollar_findings(
            {key: rule.spec.get(key) for key in ("title", "labels", "notification_settings")}, where
        )
        findings += annotation_findings(rule, tree)
        findings += query_findings(rule)
    return findings


def annotation_findings(rule: Rule, tree: Tree) -> list[str]:
    where = f"{rule.file}: rule {rule.uid}"
    annotations = mapping(rule.spec.get("annotations"))
    findings = [
        f"{where}: annotation {key} is required"
        for key in ("summary", "runbook_url")
        if not str(annotations.get(key) or "").strip()
    ]
    if annotations.get("runbook_url"):
        findings += runbook_findings(str(annotations["runbook_url"]), where)
    dashboard_uid, panel_id = annotations.get(PANEL_DASHBOARD_ANNOTATION), annotations.get(PANEL_ID_ANNOTATION)
    if dashboard_uid is None or panel_id is None:
        return [
            *findings,
            f"{where}: {PANEL_DASHBOARD_ANNOTATION} and {PANEL_ID_ANNOTATION} link the alert to its panel and must come together",
        ]
    dashboard = tree.dashboards.get(str(dashboard_uid))
    if dashboard is None:
        return [*findings, f"{where}: links dashboard {dashboard_uid!r}, which this tree does not provision"]
    if str(panel_id) not in panel_ids(dashboard.spec):
        findings.append(f"{where}: links panel {panel_id!r}, which dashboard {dashboard_uid} does not have")
    return findings


def query_findings(rule: Rule) -> list[str]:
    where = f"{rule.file}: rule {rule.uid}"
    queries = [query for query in rule.spec.get("data") or [] if isinstance(query, dict)]
    if not queries:
        return [f"{where}: has no query"]
    findings: list[str] = []
    ref_ids: list[str] = []
    for query in queries:
        ref_id = str(query.get("refId"))
        query_where = f"{where}: query {ref_id}"
        findings += key_findings(query_where, query, QUERY_KEYS)
        ref_ids.append(ref_id)
        uid = str(query.get("datasourceUid"))
        if uid == EXPRESSION_UID:
            continue
        findings += datasource_findings(uid, query_where)
        time_range = mapping(query.get("relativeTimeRange"))
        from_, to = time_range.get("from"), time_range.get("to")
        if not (isinstance(from_, int) and isinstance(to, int) and from_ > to >= 0):
            findings.append(
                f"{query_where}: relativeTimeRange must satisfy from > to >= 0 — Grafana refuses to start without it"
            )
        expr = mapping(query.get("model")).get("expr")
        if not isinstance(expr, str) or not expr.strip():
            findings.append(f"{query_where}: model.expr is required")
        elif uid == METRICS_UID:
            findings += metrics_findings(expr, query_where, production_scoped)
        elif uid == LOGS_UID:
            findings += logs_findings(expr, query_where, {ENVIRONMENT_LABEL: PRODUCTION, SERVICE_LABEL: TENANT})
            if mapping(query.get("model")).get("queryType") != "stats":
                findings.append(f"{query_where}: model.queryType must be stats — log lines are not numbers")
    if sorted(set(ref_ids)) != sorted(ref_ids):
        findings.append(f"{where}: refIds are not unique")
    if rule.spec.get("condition") not in ref_ids:
        findings.append(f"{where}: condition {rule.spec.get('condition')!r} is not a refId of the rule")
    return findings


def datasource_findings(uid: str, where: str) -> list[str]:
    if uid in DATASOURCE_UIDS:
        return []
    return [f"{where}: datasource {uid!r} is not one the platform provisions: {', '.join(sorted(DATASOURCE_UIDS))}"]


def dashboard_findings(root: Path, tree: Tree) -> list[str]:
    findings: list[str] = []
    if not tree.providers:
        findings.append("dashboards: no provider is declared")
    for provider in tree.providers:
        where = f"{provider.file}: provider {mapping(provider.spec).get('name')}"
        findings += key_findings(where, provider.spec, PROVIDER_KEYS)
        if provider.spec.get("name") != TENANT:
            findings.append(
                f"{where}: name must be {TENANT!r} — a provider adopts and prunes the stored dashboards of its own name"
            )
        expected = {"type": "file", "orgId": 1, "folder": FOLDER, "allowUiUpdates": False, "disableDeletion": False}
        findings += [
            f"{where}: {key} is {provider.spec.get(key, default)!r}, expected {default!r}"
            for key, default in expected.items()
            if provider.spec.get(key, default) != default
        ]
        if provider.directory is None:
            findings.append(f"{where}: options.path must point below {CONTAINER_PROVISIONING_DIR}")
    if not tree.dashboards:
        findings.append("dashboards: no dashboard is declared")
    declared = {root / dashboard.file for dashboard in tree.dashboards.values()}
    findings += [
        f"{path.relative_to(root).as_posix()}: dashboard is not in a provider's directory, so nothing provisions it"
        for path in sorted((root / "dashboards").rglob("*.json"))
        if path not in declared
    ]
    for dashboard in tree.dashboards.values():
        findings += panel_findings(dashboard)
    return findings


def panel_findings(dashboard: Dashboard) -> list[str]:
    where = dashboard.file
    spec = dashboard.spec
    findings: list[str] = []
    if spec.get("uid") != dashboard.uid:
        findings.append(f"{where}: uid {spec.get('uid')!r} differs from the file name")
    findings += namespacing_findings(dashboard.uid, where)
    if not str(spec.get("title") or "").strip():
        findings.append(f"{where}: title is required")
    counts: dict[int, int] = {}
    for panel in dashboards_of(spec):
        if isinstance(panel.get("id"), int):
            counts[panel["id"]] = counts.get(panel["id"], 0) + 1
    findings += [
        f"{where}: panel id {identifier} is used {count} times"
        for identifier, count in sorted(counts.items())
        if count > 1
    ]
    variables = [
        variable for variable in mapping(spec.get("templating")).get("list") or [] if isinstance(variable, dict)
    ]
    for variable in variables:
        datasource = mapping(variable.get("datasource"))
        query = mapping(variable.get("query"))
        if datasource.get("uid") == METRICS_UID and isinstance(query.get("query"), str):
            findings += metrics_findings(
                query["query"],
                f"{where}: variable {variable.get('name')}",
                lambda _selector: {SERVICE_LABEL: TENANT},
                unscoped=False,
            )
    for panel in dashboards_of(spec):
        panel_where = f"{where}: panel {panel.get('id')}"
        datasource = panel.get("datasource")
        uid = str(datasource.get("uid") if isinstance(datasource, dict) else datasource)
        findings += datasource_findings(uid, panel_where)
        for target in panel.get("targets") or []:
            target_where = f"{panel_where}: query {mapping(target).get('refId')}"
            expr = mapping(target).get("expr")
            if not isinstance(expr, str) or not expr.strip():
                findings.append(f"{target_where}: expr is required")
            elif uid == METRICS_UID:
                findings += metrics_findings(
                    expr, target_where, lambda _selector: {SERVICE_LABEL: TENANT}, (ENVIRONMENT_LABEL,)
                )
            elif uid == LOGS_UID:
                findings += logs_findings(expr, target_where, {SERVICE_LABEL: TENANT}, (ENVIRONMENT_LABEL,))
                if panel.get("type") in NUMERIC_PANEL_TYPES and target.get("queryType") not in LOGS_STATS_QUERY_TYPES:
                    findings.append(
                        f"{target_where}: queryType must be one of {', '.join(sorted(LOGS_STATS_QUERY_TYPES))} to plot numbers"
                    )
    return findings


def rule_differences(rule: Rule, live: dict[str, Any]) -> list[str]:
    spec = rule.spec
    where = f"{rule.file}: rule {rule.uid}"
    expected = {
        "title": str(spec.get("title", "")),
        "ruleGroup": rule.group,
        "noDataState": spec.get("noDataState", "NoData"),
        "execErrState": spec.get("execErrState", "Alerting"),
        "isPaused": bool(spec.get("isPaused", False)),
        "labels": {key: str(value) for key, value in mapping(spec.get("labels")).items()},
        "annotations": {key: str(value) for key, value in mapping(spec.get("annotations")).items()},
    }
    findings = [
        f"{where}: {key} loads as {live.get(key)!r}, repo declares {value!r}"
        for key, value in expected.items()
        if live.get(key) != value
    ]
    for key in ("for", "keepFiringFor"):
        declared, loaded = str(spec.get(key) or "0s"), str(live.get(key) or "0s")
        if duration_seconds(declared) != duration_seconds(loaded):
            findings.append(f"{where}: {key} loads as {loaded!r}, repo declares {declared!r}")
    receiver = mapping(spec.get("notification_settings")).get("receiver")
    loaded_receiver = mapping(live.get("notification_settings")).get("receiver")
    if loaded_receiver != receiver:
        findings.append(f"{where}: receiver loads as {loaded_receiver!r}, repo declares {receiver!r}")
    for declared, loaded in itertools.zip_longest(spec.get("data") or [], live.get("data") or []):
        if not isinstance(declared, dict) or not isinstance(loaded, dict):
            findings.append(f"{where}: query count differs from the repo")
            break
        declared_model = mapping(declared.get("model"))
        expected_query = {
            "refId": declared.get("refId"),
            "datasourceUid": declared.get("datasourceUid", ""),
            "queryType": declared.get("queryType") or declared_model.get("queryType", ""),
        }
        expected_query.update({f"model.{key}": value for key, value in declared_model.items()})
        expected_query.update(
            {
                f"relativeTimeRange.{key}": value
                for key, value in (mapping(declared.get("relativeTimeRange")) or {"from": 0, "to": 0}).items()
            }
        )
        actual_query = {
            "refId": loaded.get("refId"),
            "datasourceUid": loaded.get("datasourceUid", ""),
            "queryType": loaded.get("queryType", ""),
        }
        actual_query.update({f"model.{key}": value for key, value in mapping(loaded.get("model")).items()})
        actual_query.update(
            {f"relativeTimeRange.{key}": value for key, value in mapping(loaded.get("relativeTimeRange")).items()}
        )
        findings += [
            f"{where}: query {declared.get('refId')} {key} loads as {actual_query.get(key)!r}, repo declares {value!r}"
            for key, value in expected_query.items()
            if actual_query.get(key) != value
        ]
    return findings


def live_findings(grafana: Grafana, tree: Tree) -> list[str]:
    live_rules = [mapping(rule) for rule in grafana.get("/api/v1/provisioning/alert-rules")]
    loaded_uids = {str(rule.get("uid")) for rule in live_rules}
    findings = [
        f"rule {uid} is retired in deleteRules but still loaded"
        for uid in sorted(tree.deleted_rule_uids.keys() & loaded_uids)
    ]
    folders = [
        folder for folder in (mapping(entry) for entry in grafana.get("/api/folders")) if folder.get("title") == FOLDER
    ]
    if len(folders) != 1:
        findings.append(f"expected exactly one folder titled {FOLDER!r}, found {len(folders)}")
        return findings
    folder_uid = folders[0].get("uid")
    loaded = {str(rule.get("uid")): rule for rule in live_rules if rule.get("folderUID") == folder_uid}
    findings += [
        f"rule {uid} is loaded in folder {FOLDER!r} but is not in the repo"
        for uid in sorted(loaded.keys() - {rule.uid for rule in tree.rules})
    ]
    findings += [
        f"rule {uid} routes to {receiver!r} instead of a contact point of this repo — an unrouted alert goes to the platform's default receiver"
        for uid, rule in sorted(loaded.items())
        if (receiver := mapping(rule.get("notification_settings")).get("receiver")) not in tree.contact_points
    ]
    for rule in tree.rules:
        if rule.uid in loaded:
            findings += rule_differences(rule, loaded[rule.uid])
        else:
            findings.append(f"{rule.file}: rule {rule.uid} is not loaded in folder {FOLDER!r}")
    live_contact_points: dict[str, set[str]] = {}
    for row in (mapping(entry) for entry in grafana.get("/api/v1/provisioning/contact-points")):
        live_contact_points.setdefault(str(row.get("name")), set()).add(str(row.get("type")))
    for name, receivers in sorted(tree.contact_points.items()):
        declared = {str(receiver.get("type")) for receiver in receivers}
        if live_contact_points.get(name) != declared:
            findings.append(
                f"contact point {name} loads as {sorted(live_contact_points.get(name, set()))}, repo declares {sorted(declared)}"
            )
    dashboards = {
        str(entry.get("uid")): str(entry.get("title"))
        for entry in grafana.get(f"/api/search?type=dash-db&folderUIDs={folder_uid}")
    }
    findings += [
        f"dashboard {uid} is loaded in folder {FOLDER!r} but is not in the repo"
        for uid in sorted(dashboards.keys() - tree.dashboards.keys())
    ]
    for uid, dashboard in sorted(tree.dashboards.items()):
        if uid not in dashboards:
            findings.append(f"{dashboard.file}: dashboard is not loaded in folder {FOLDER!r}")
        elif dashboards[uid] != dashboard.spec.get("title"):
            findings.append(
                f"{dashboard.file}: title loads as {dashboards[uid]!r}, repo declares {dashboard.spec.get('title')!r}"
            )
    return findings


def unhealthy_rules(grafana: Grafana, tree: Tree) -> list[str]:
    payload = mapping(mapping(grafana.get("/api/prometheus/grafana/api/v1/rules")).get("data"))
    state = {
        str(rule.get("uid")): rule
        for group in payload.get("groups") or []
        for rule in mapping(group).get("rules") or []
        if isinstance(rule, dict)
    }
    findings = []
    for rule in tree.rules:
        live = mapping(state.get(rule.uid))
        if live and (live.get("health") != "ok" or str(live.get("lastEvaluation", "")).startswith("0001")):
            findings.append(
                f"{rule.file}: rule {rule.uid} is {live.get('health')}: {live.get('lastError') or 'not evaluated yet'}"
            )
    return findings


def wait_until(probe: Callable[[], list[str]], timeout: float, settle: bool = False) -> list[str]:
    """Poll the probe until it is clean or the timeout passes; with ``settle`` also stop once two polls report the same findings."""
    deadline = time.monotonic() + timeout
    previous: list[str] | None = None
    while True:
        findings = probe()
        if not findings or time.monotonic() >= deadline or (settle and findings == previous):
            return findings
        previous = findings
        time.sleep(3)


def docker(*args: str) -> str:
    result = subprocess.run(["docker", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"docker {' '.join(args)} failed: {result.stdout.strip()}")
    return result.stdout.strip()


@contextmanager
def smoke_container(root: Path, image: str) -> Iterator[str]:
    name = f"grafana-provisioning-smoke-{time.time_ns()}"
    docker(
        "run",
        "--detach",
        "--name",
        name,
        "--publish",
        "127.0.0.1::3000",
        "--volume",
        f"{root}:{CONTAINER_PROVISIONING_DIR}:ro",
        "--env",
        "GF_SECURITY_ADMIN_USER=smoke",
        "--env",
        "GF_SECURITY_ADMIN_PASSWORD=smoke",
        "--env",
        "GF_ANALYTICS_REPORTING_ENABLED=false",
        "--env",
        "GF_ANALYTICS_CHECK_FOR_UPDATES=false",
        "--env",
        "GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES=false",
        image,
    )
    try:
        yield name
    finally:
        subprocess.run(["docker", "rm", "--force", name], capture_output=True, check=False)


def provisioning_failures(name: str) -> list[str]:
    """The ``Failed to provision …`` lines of a smoke container: why Grafana never comes up on a rejected tree."""
    return [line[line.index("msg=") :] for line in docker("logs", name).splitlines() if "Failed to provision" in line]


def smoke_findings(root: Path, image: str, timeout: float, tree: Tree) -> list[str]:
    with smoke_container(root, image) as name:
        deadline = time.monotonic() + timeout
        grafana = None
        while grafana is None and time.monotonic() < deadline:
            if docker("inspect", "--format", "{{.State.Running}}", name) != "true":
                return ["Grafana exits on this tree:", *provisioning_failures(name)]
            address = docker("port", name, "3000/tcp").splitlines()[0]
            candidate = Grafana.with_password(f"http://{address}", "smoke", "smoke")
            if candidate.ready():
                grafana = candidate
                continue
            failures = provisioning_failures(name)
            if failures:
                return [f"Grafana refuses this tree: {failures[0]}"]
            time.sleep(2)
        if grafana is None:
            return [f"Grafana did not become ready within {timeout:.0f}s"]
        return wait_until(lambda: live_findings(grafana, tree), deadline - time.monotonic())


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--smoke", action="store_true", help="Start a throwaway Grafana on the tree and compare what it loaded"
    )
    parser.add_argument(
        "--image", help="Grafana image for --smoke, e.g. grafana/grafana:13.2.1 — pass the platform's own image"
    )
    parser.add_argument("--url", help="Base URL of a running Grafana to compare with the tree")
    parser.add_argument(
        "--token-file", type=Path, help="File holding a service-account token for --url (Viewer role is enough)"
    )
    parser.add_argument(
        "--require-healthy",
        action="store_true",
        help="With --url: also wait until every rule has evaluated without error",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=180.0,
        help="Seconds to wait for the smoke container or for evaluations (default: 180)",
    )
    args = parser.parse_args()
    if args.smoke and not args.image:
        parser.error("--smoke needs --image")
    if args.url and not args.token_file:
        parser.error("--url needs --token-file")
    return args


def main() -> int:
    args = parse_args()
    try:
        tree = load_tree(PROVISIONING_DIR)
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"FAIL: cannot read the provisioning tree: {error}", file=sys.stderr)
        return 1
    findings = file_findings(tree) + rule_findings(tree) + dashboard_findings(PROVISIONING_DIR, tree)
    stage = f"static: {len(tree.rules)} rules, {len(tree.dashboards)} dashboards"
    if args.smoke:
        try:
            findings += smoke_findings(PROVISIONING_DIR, args.image, args.timeout, tree)
        except RuntimeError as error:
            print(f"FAIL: {error}", file=sys.stderr)
            return 2
        stage += f"; smoke: Grafana {args.image} loaded the tree"
    if args.url:
        grafana = Grafana.with_token(args.url, args.token_file.read_text(encoding="utf-8"))
        try:
            findings += wait_until(lambda: live_findings(grafana, tree), 0 if findings else args.timeout, settle=True)
            if args.require_healthy and not findings:
                findings += wait_until(lambda: unhealthy_rules(grafana, tree), args.timeout)
        except (HTTPError, URLError, OSError, ValueError) as error:
            print(f"FAIL: {args.url}: {error}", file=sys.stderr)
            return 1
        stage += f"; live: {args.url} matches the tree"
    for finding in findings:
        print(f"FAIL: {finding}", file=sys.stderr)
    if findings:
        return 1
    print(f"ok: {stage}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
