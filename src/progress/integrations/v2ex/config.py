"""Pydantic config schema for the ``v2ex`` integration.

The v2ex integration owns only v2ex-specific knobs:

    base_url        = "https://www.v2ex.com"
    interest_profile = ""           # free-text; empty → disabled
    tabs            = ["jobs", "create"]
    max_summaries   = 8             # 1..20, global top-K

Provider/model/api_key/base_url/language for the AI come from ``[core.analysis]``
(single source); HTTP timeout/retry/UA/jitter are code constants.
Zero-config degrade: an empty ``interest_profile`` (or empty ``base_url``)
disables the integration at ``setup`` time.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: Sources served as site-wide lists rather than nodes: ``hot`` reads
#: ``/api/topics/hot.json`` and ``all`` reads ``/api/topics/latest.json``. Any
#: other id is a node name read through ``/api/topics/show.json?node_name=``.
_LIST_TABS: frozenset[str] = frozenset({"hot", "all"})

#: Tab ids of the former HTML scrape that aggregate several nodes. The API has
#: no counterpart, so a stored config may still list them: validation keeps
#: them and the tracker skips them with a warning instead of discarding the
#: whole config.
_RETIRED_TABS: frozenset[str] = frozenset({"creative", "city", "r2"})

#: A v2ex node name: lowercase letters, digits, ``_`` and ``-``.
_NODE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

#: Display metadata per tab: ``(Chinese name, emoji)``. V2EX is a Chinese site
#: so the canonical node/tab names are Chinese; these are code constants (not
#: i18n-translated) mirroring how the site labels itself. A node outside this
#: table displays as its raw id.
_TAB_META: dict[str, tuple[str, str]] = {
    "tech": ("技术", "💻"),
    "create": ("分享创造", "💡"),
    "play": ("好玩", "🎮"),
    "apple": ("Apple", "🍎"),
    "jobs": ("酷工作", "🎯"),
    "deals": ("交易", "💰"),
    "qna": ("问与答", "❓"),
    "hot": ("热门", "🔥"),
    "all": ("全部", "📋"),
}


class V2exIntegrationConfig(BaseModel):
    """Top-level config for the ``v2ex`` integration."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"ui_group": "integrations", "ui_order": 130},
    )

    base_url: str = Field(
        default="https://www.v2ex.com",
        title="V2EX Base URL",
        description="Base URL of V2EX. Point at a local pytest-httpserver in tests. Empty → disabled.",
        examples=["https://www.v2ex.com"],
    )
    interest_profile: str = Field(
        default="",
        title="兴趣画像",
        description=(
            "Free-text description of what you want (and do NOT want) to see. "
            "Semantic matching by the AI, so express nuanced/negative preferences freely. "
            "Empty → integration disabled (no profile = no filtering)."
        ),
        json_schema_extra={"format": "textarea"},
    )
    tabs: list[str] = Field(
        default=["jobs", "create"],
        title="跟踪的板块",
        description=(
            "Which V2EX sources to scan: `hot` (热门), `all` (最新), or any node name "
            "(`jobs`, `create`, `tech`, `programmer`, …), each one API call. A node yields its "
            "ten most recent topics. The HTML-only tabs `creative`, `city` and `r2` have no API "
            "and are skipped with a warning."
        ),
        examples=[["jobs", "create"]],
    )
    max_summaries: int = Field(
        default=8,
        ge=1,
        le=20,
        title="每轮最大总结数",
        description="Global top-K cap: bounds how many posts are summarized and how long the report gets.",
    )

    @field_validator("tabs")
    @classmethod
    def _validate_tabs(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("tabs must not be empty")
        seen: set[str] = set()
        out: list[str] = []
        for item in v:
            if item in seen:
                continue
            if item not in _RETIRED_TABS and not _NODE_NAME_RE.match(item):
                raise ValueError(f"unsupported v2ex tab {item!r}: expected hot, all or a node name")
            seen.add(item)
            out.append(item)
        return out


def tab_display(tab: str) -> tuple[str, str]:
    """Return ``(display_name, emoji)`` for a tab, defaulting to the raw id."""
    return _TAB_META.get(tab, (tab, "📋"))


def served_tabs(tabs: list[str]) -> list[str]:
    """The tabs the API serves: ``tabs`` without the retired multi-node ones."""
    return [tab for tab in tabs if tab not in _RETIRED_TABS]


def retired_tabs(tabs: list[str]) -> list[str]:
    """The retired multi-node tabs still listed in ``tabs`` (skipped at run time)."""
    return [tab for tab in tabs if tab in _RETIRED_TABS]


def tab_url(base_url: str, tab: str) -> str:
    """Where a source lives on the site: a list tab under ``/?tab=``, a node under ``/go/``."""
    if tab in _LIST_TABS:
        return f"{base_url}/?tab={tab}"
    return f"{base_url}/go/{tab}"


__all__ = [
    "_LIST_TABS",
    "_RETIRED_TABS",
    "_TAB_META",
    "V2exIntegrationConfig",
    "retired_tabs",
    "served_tabs",
    "tab_display",
    "tab_url",
]
