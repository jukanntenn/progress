"""Markdown conversion helpers: Markdown → HTML rendering and HTML → Markdown.

``markdown-it-py`` parses CommonMark with ``html=True`` (so AI-generated inline
HTML survives the parser), then ``nh3.clean`` enforces an allowlist so the
result is safe to inject into Jinja2 templates via ``|safe`` (after sanitize).

``html_to_markdown`` is the inverse direction for fetched external HTML
(V2EX topic bodies, changelog pages): it keeps the document's structure
(headings, lists, code blocks, tables, links) as Markdown instead of
flattening it to text, through a three-stage allowlist chain so untrusted
content can never re-emerge as raw HTML in reports:

1. ``nh3.clean`` strips unknown tags/attributes (children text kept) and
   enforces the URL-scheme allowlist;
2. ``markdownify`` with ``convert=`` converts only allowlisted tags — anything
   else is unwrapped to its text, never emitted;
3. ``escape_misc`` escapes ``& < > ` [ ] \\ ~ = + |`` in text nodes, so a
   literal ``<script>`` typed as text cannot become markup downstream.

``bleach`` is deprecated (2026-06-05) and explicitly avoided
"""

from __future__ import annotations

import re

from markdown_it import MarkdownIt
from markdownify import ATX as ATX_HEADING, MarkdownConverter
import nh3

_md = MarkdownIt("commonmark", {"breaks": True, "html": True})

_ALLOWED_TAGS: set[str] = {
    "a",
    "abbr",
    "b",
    "blockquote",
    "br",
    "code",
    "del",
    "details",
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
    "ins",
    "kbd",
    "li",
    "mark",
    "ol",
    "p",
    "pre",
    "q",
    "s",
    "small",
    "span",
    "strong",
    "sub",
    "summary",
    "sup",
    "table",
    "tbody",
    "td",
    "tfoot",
    "th",
    "thead",
    "tr",
    "u",
    "ul",
}

_ALLOWED_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "title"},
    "abbr": {"title"},
    "details": {"open"},
    "img": {"src", "alt", "title", "width", "height"},
    "th": {"align"},
    "td": {"align"},
    "span": {"class"},
    "code": {"class"},
}

_ALLOWED_URL_SCHEMES: set[str] = {"http", "https", "mailto", "tel"}


def render_markdown(text: str) -> str:
    """Render ``text`` as CommonMark → HTML, then nh3-sanitize the output."""
    if not text:
        return ""
    raw_html = _md.render(text)
    return nh3.clean(
        raw_html,
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRIBUTES,
        url_schemes=_ALLOWED_URL_SCHEMES,
    )


def render_inline(text: str) -> str:
    """Render a single-line markdown snippet (no paragraph wrapping) + sanitize."""
    if not text:
        return ""
    raw_html = _md.renderInline(text)
    return nh3.clean(
        raw_html,
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRIBUTES,
        url_schemes=_ALLOWED_URL_SCHEMES,
    )


#: Tags the HTML → Markdown converter understands; anything else is stripped by
#: nh3 (children kept) or unwrapped by markdownify's ``convert`` allowlist.
_HTML_SOURCE_TAGS: frozenset[str] = frozenset(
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
_HTML_SOURCE_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "title"},
    "code": {"class"},
    "img": {"src", "alt", "title", "width", "height"},
    "td": {"align"},
    "th": {"align"},
}
_HTML_SOURCE_URL_SCHEMES: frozenset[str] = frozenset({"http", "https", "mailto"})
_CODE_LANGUAGE_CLASS_RE = re.compile(r"^(?:language|lang)-(\S+)$")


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


_HTML_MARKDOWNIFIER = MarkdownConverter(
    heading_style=ATX_HEADING,
    bullets="-",
    autolinks=False,
    escape_misc=True,
    convert=sorted(_HTML_SOURCE_TAGS),
    code_language_callback=_code_language,
)


def html_to_markdown(html: str) -> str:
    """Sanitise external HTML and convert it to Markdown, preserving structure."""
    if not html or not html.strip():
        return ""
    cleaned = nh3.clean(
        html,
        tags=_HTML_SOURCE_TAGS,
        attributes=_HTML_SOURCE_ATTRIBUTES,
        url_schemes=_HTML_SOURCE_URL_SCHEMES,
    )
    return _HTML_MARKDOWNIFIER.convert(cleaned).strip()


_ATX_HEADING_RE = re.compile(r"^(#{1,6})\s+\S")
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")


def _scan_fence_state(lines: list[str]) -> list[bool]:
    """Return a per-line mask: True if the line is inside a fenced code block."""
    in_fence = [False] * len(lines)
    cur = False
    marker = ""
    for idx, line in enumerate(lines):
        m = _FENCE_RE.match(line)
        if m:
            ch = m.group(1)[0]
            if not cur:
                cur = True
                marker = ch
            elif line.lstrip().startswith(marker * 3):
                cur = False
                marker = ""
            in_fence[idx] = True
            continue
        in_fence[idx] = cur
    return in_fence


def downgrade_headings(text: str, *, max_level: int = 3) -> str:
    """Downgrade markdown ATX headings so the highest level becomes at most h``max_level``.

    Skips lines inside fenced code blocks (`` ``` `` / ``~~~``) so comment-style
    ``#`` lines are not mistaken for headings. If the resulting minimum level
    would exceed h6, the text is returned unchanged (no partial downgrade).
    """
    if not text:
        return text
    lines = text.split("\n")
    in_fence = _scan_fence_state(lines)
    levels: list[int] = []
    for idx, line in enumerate(lines):
        if in_fence[idx]:
            continue
        m = _ATX_HEADING_RE.match(line)
        if m:
            levels.append(len(m.group(1)))
    if not levels:
        return text
    shift = max_level - min(levels)
    if shift <= 0:
        return text
    min_level = max(levels)
    if min_level + shift > 6:
        return text
    out: list[str] = []
    for idx, line in enumerate(lines):
        if in_fence[idx]:
            out.append(line)
            continue
        m = _ATX_HEADING_RE.match(line)
        if m:
            hashes = m.group(1)
            new_hashes = "#" * (len(hashes) + shift)
            out.append(new_hashes + line[len(hashes) :])
        else:
            out.append(line)
    return "\n".join(out)


__all__ = ["downgrade_headings", "html_to_markdown", "render_inline", "render_markdown"]
