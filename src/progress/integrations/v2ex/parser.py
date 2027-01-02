"""Pure parsing for V2EX API responses.

``parse_topic_list`` turns the items of a topic list (``/api/topics/hot.json``,
``/api/topics/latest.json`` or ``/api/topics/show.json?node_name=``) into
:class:`RawTopic` — decoded plain text plus the rendered body. It is a pure
function (no IO), so it is unit-testable with a captured fixture. Field names
were verified against the live API (the same fields RSSHub's v2ex feeds read).

``html_to_markdown`` converts a topic body (the API's ``content_rendered``,
the HTML the topic page shows in ``topic_content``) into markdown through a
three-stage allowlist chain, so the untrusted external content can never
re-emerge as raw HTML in reports:

1. ``nh3.clean`` strips unknown tags/attributes (children text kept) and
   enforces the URL-scheme allowlist;
2. ``markdownify`` with ``convert=`` converts only allowlisted tags — anything
   else is unwrapped to its text, never emitted;
3. ``escape_misc`` escapes ``& < > ` [ ] \\ ~ = + |`` in text nodes, so a
   literal ``<script>`` typed as text cannot become markup downstream.

A list is ordered by creation (``latest``, a node's ten most recent topics) or
by rank (``hot``), not by topic id, so callers dedup by monotonic topic id (see
:func:`progress.integrations.v2ex.fetcher.filter_new_topics`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import logging
import re
from typing import Any

from markdownify import ATX as ATX_HEADING, MarkdownConverter
import nh3

logger = logging.getLogger(__name__)

_CODE_LANGUAGE_CLASS_RE = re.compile(r"^(?:language|lang)-(\S+)$")

#: Tags the converter understands; anything else is stripped by nh3 (children
#: kept) or unwrapped by markdownify's ``convert`` allowlist. Mirrors the
#: V2EX ``markdown_body`` rendering subset.
_TOPIC_CONTENT_TAGS: frozenset[str] = frozenset(
    {
        "a",
        "b",
        "blockquote",
        "br",
        "code",
        "del",
        "em",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "hr",
        "i",
        "img",
        "li",
        "ol",
        "p",
        "pre",
        "s",
        "strong",
        "sub",
        "sup",
        "u",
        "ul",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
    }
)
_TOPIC_CONTENT_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "title"},
    "code": {"class"},
    "img": {"src", "alt", "title", "width", "height"},
    "td": {"align"},
    "th": {"align"},
}
_TOPIC_CONTENT_URL_SCHEMES: frozenset[str] = frozenset({"http", "https", "mailto"})


def _classes_of(el) -> str:
    """Normalise a bs4 ``class`` attribute (str or multi-valued list) to text."""
    raw = el.get("class")
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    return " ".join(str(c) for c in raw)


def _code_language(el) -> str:
    """Extract a fenced-code language from a ``language-*`` class on ``pre`` or its ``code`` child."""
    class_texts = [_classes_of(el)]
    code = el.find("code") if hasattr(el, "find") else None
    if code is not None:
        class_texts.append(_classes_of(code))
    for classes in class_texts:
        for cls in classes.split():
            match = _CODE_LANGUAGE_CLASS_RE.match(cls)
            if match:
                return match.group(1)
    return ""


_MARKDOWNIFIER = MarkdownConverter(
    heading_style=ATX_HEADING,
    bullets="-",
    autolinks=False,
    escape_misc=True,
    convert=sorted(_TOPIC_CONTENT_TAGS),
    code_language_callback=_code_language,
)


def html_to_markdown(html: str) -> str:
    """Sanitise topic-content HTML and convert it to markdown."""
    if not html or not html.strip():
        return ""
    cleaned = nh3.clean(
        html,
        tags=_TOPIC_CONTENT_TAGS,
        attributes=_TOPIC_CONTENT_ATTRIBUTES,
        url_schemes=_TOPIC_CONTENT_URL_SCHEMES,
    )
    return _MARKDOWNIFIER.convert(cleaned).strip()


@dataclass(frozen=True)
class RawTopic:
    """Normalised metadata for one V2EX topic in a topic list.

    All text fields are decoded plain text, safe to feed to the AI and render.
    ``created_at`` is an aware UTC datetime (from the API's epoch ``created``).
    ``last_replier`` is ``""`` for 0-reply topics. ``body_html`` is the API's
    ``content_rendered`` — the listing carries every body, so no per-topic
    request exists; ``""`` when the topic has no text.
    """

    topic_id: int
    title: str
    node_slug: str
    node_name: str
    author: str
    created_at: datetime
    replies: int
    last_replier: str
    url: str
    source: str
    body_html: str = ""


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _strip(value: Any) -> str:
    return _text(value).strip()


def _positive_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _created_at(value: Any) -> datetime:
    try:
        return datetime.fromtimestamp(int(value), tz=UTC)
    except (TypeError, ValueError, OSError, OverflowError):
        return datetime.now(UTC)


def parse_topic_list(items: list[Any], *, source: str, base_url: str = "https://www.v2ex.com") -> list[RawTopic]:
    """Parse a V2EX topic-list response into normalised :class:`RawTopic` records.

    Malformed items (missing topic id / title) are skipped with a warning
    rather than aborting the whole list — a partial parse beats no parse — and
    deleted topics are dropped. A failed timestamp is non-fatal: the topic is
    kept with ``created_at = now(UTC)``.
    """
    topics: list[RawTopic] = []
    for item in items:
        if not isinstance(item, dict):
            logger.warning("v2ex parser: list item is not an object; skipping")
            continue
        if item.get("deleted"):
            continue
        topic_id = _positive_int(item.get("id"))
        title = _strip(item.get("title"))
        if not topic_id or not title:
            logger.warning("v2ex parser: item without topic id or title; skipping")
            continue
        node = item.get("node") if isinstance(item.get("node"), dict) else {}
        member = item.get("member") if isinstance(item.get("member"), dict) else {}
        topics.append(
            RawTopic(
                topic_id=topic_id,
                title=title,
                node_slug=_strip(node.get("name")),
                node_name=_strip(node.get("title")),
                author=_strip(member.get("username")),
                created_at=_created_at(item.get("created")),
                replies=_positive_int(item.get("replies")),
                last_replier=_strip(item.get("last_reply_by")),
                url=f"{base_url}/t/{topic_id}",
                source=source,
                body_html=_text(item.get("content_rendered")),
            )
        )
    return topics


__all__ = ["RawTopic", "html_to_markdown", "parse_topic_list"]
