# RFC: Changelog HTML sources keep their structure as Markdown

Status: implemented

English | [中文](2027-01-02-changelog-html-structure-preserved.zh.md)

## Problem

A changelog version's body reached the report as plain text whenever the source page was HTML. Both deterministic HTML paths — the built-in `html_generic` heuristic and the CSS-selector branch of a learned `ChangelogRule` — found the version block correctly and then read each body node with lxml's `text_content()`, which concatenates every descendant text node: headings, list items, code and tables collapsed into newline-joined paragraphs, and nested list items ran together with no separator at all. The AI fallback asked the model for the "body text of this version" and produced the same shape. The report template emitted that string verbatim, so the Web UI, which renders reports through react-markdown, had nothing but paragraphs to show. Markdown sources (Keep-a-Changelog `## [x.y.z]`) were unaffected because their bodies are sliced verbatim, which is why the defect surfaced only on HTML pages such as a project's rendered release notes. The V2EX integration had already solved the same problem for topic bodies with an allowlist HTML → Markdown converter, but it lived inside the `v2ex` package and was not reachable from `changelog` without a cross-integration import.

The template compounded it: each version was rendered as `<small>🏷️ x.y.z</small>`, a badge with no heading level of its own, so a version was visually weaker than the `###` category headings inside its body and never appeared in the page's table of contents.

## Decision

### One shared converter

`progress.utils.markdown.html_to_markdown` is the single HTML → Markdown path for fetched external content. It moved from `progress.integrations.v2ex.parser` with its behaviour unchanged — the nh3 tag allowlist, the markdownify `convert=` subset, the `escape_misc` text escaping and the `language-*` code-fence callback are the same three-stage chain, so untrusted markup can never re-emerge as raw HTML in a report. `v2ex.parser` re-exports it, leaving its callers and tests untouched.

### Changelog bodies are always Markdown

`parse_html_generic` and the HTML branch of `apply_rule` convert each body node (`lxml.html.tostring` → `html_to_markdown`) and join the parts with blank lines; bare text between the version heading and its first sibling element (the heading's tail) is kept as a paragraph. The Markdown paths are unchanged. The structure-analysis prompt now asks for each `description` as Markdown copied from the content — HTML converted, never summarised or flattened — so the AI fallback stops being a second flattening path.

### Transport is its own module

The fetch moved out of `tracker.py` into `progress.integrations.changelog.fetch`: `fetch_changelog` performs one attempt and returns `(status, text)`; `ChangelogIntegration._fetch_text` keeps its retry policy on top of it. The [connection test](../feature/2027-01-02-config-connection-tests.md) fetches through the same function, so `tracker` and `connectivity` both depend on `fetch` instead of on each other.

### Versions are headings

`changelog_report.j2` renders every version as `### x.y.z` under the tracker's h2. `tracker._nest_body_headings` shifts a body's own headings with `downgrade_headings(description, max_level=4)` so the body's top heading sits at h4 or deeper whatever the source page used; `downgrade_headings` gained the `max_level` keyword and its default of 3 is unchanged for every existing caller. Versions now appear in the table of contents (which lists h2/h3) and category headings no longer outrank them. `.prose-progress` styles h4–h6 for the same reason.

### TOC labels are the visible text

`extractTocItems` in `web/src/lib/reportToc.ts` collapses link, emphasis, code-span and inline-tag syntax to the label a reader sees before slugifying it. The previous extraction fed the raw heading text to both the display and github-slugger, so a linked tracker heading showed as `[name](url)` and received an id that did not match the one rehype-slug gave the rendered heading.

## Testing

`tests/unit/test_changelog_parsers.py` pins that `parse_html_generic` and both `apply_rule` HTML branches keep headings, nested and ordered lists, fenced code, tables and links, keep the heading tail as a paragraph, stop at the next version heading, and never emit scripts or event handlers. `tests/unit/test_markdown.py` pins the moved converter's behaviour, its escaping and its sanitisation, and the `max_level` shift including the unchanged-overflow guard. `tests/unit/test_v2ex_html_to_markdown.py` runs unchanged against the re-export. `tests/component/test_report_templates.py` pins the template (tracker h2 link, `### x.y.z` versions, one `---` between versions, no `<small>`), and `tests/component/test_changelog_integration.py` drives an HTML tracker through `setup` → `sync` → `run` and pins the report payload with headings nested at h4 while the notification event keeps the body as parsed. `src/lib/reportToc.test.ts` pins label collapsing, fence skipping and duplicate-id suffixing.

## Alternatives considered

**Import `html_to_markdown` from the v2ex package.** Couples two integrations that the self-contained-package layout keeps apart; the converter describes a conversion over external HTML, not a V2EX concern, so its home is the shared markdown helpers.

**Copy the converter into changelog.** Two allowlists to keep in sync is exactly the drift a security-relevant sanitisation chain must not have.

**Convert the whole page to Markdown first and parse it with the Markdown parser.** Version detection would lose the DOM: the `html_generic` heuristic and learned CSS-selector rules match heading elements and body containers, and a flat Markdown conversion has neither.

**Keep the `<small>` badge and style it larger.** A badge carries no heading semantics: it stays out of the table of contents and below the body's own headings in the outline, which is the hierarchy a reader scans.

**Extend `parse_markdown_heading` to `#` and `###` version headings.** The two-hash rule is the Keep-a-Changelog convention and is pinned by `test_one_hash_does_not_match`; `_extract_version_number` accepts any heading text, so matching every level would turn `### Fixed` into a version. Learned rules already match `#{1,6}` headings once the AI fallback has seen the source.

**Apply the heading shift in the report template through a Jinja filter.** Every other integration shifts headings in its tracker before building the section payload; the changelog tracker does the same so the presentation rule lives with the only template that needs it.

## Consequences

- Reports are persisted markdown, so reports already stored keep their flattened text; only reports generated after this change carry the structure.
- The AI fallback still sees only the first 8000 characters of a page and may return prose for a version whose body lies beyond the window; the prompt asks for Markdown, and the deterministic paths — which every HTML page with a version-bearing heading takes — never flatten.
- A body whose headings already span from h1 to h6 is left unshifted, because `downgrade_headings` refuses a partial shift; such a body can render a heading above its version.
- `ChangelogEvent.body` carries the body as parsed, with the source heading levels; only the report payload is nested.
- `tests/component/test_changelog_fetch.py` imports the transport constants and decoding helpers from `fetch` and patches `fetch._decode_response` instead of `tracker._decode_response`.
