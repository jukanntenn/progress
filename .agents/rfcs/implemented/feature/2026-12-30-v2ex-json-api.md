# RFC: v2ex topics come from the JSON API, one request per source

Status: implemented

English | [中文](2026-12-30-v2ex-json-api.zh.md)

## Problem

The v2ex integration scraped the HTML tab page (`/?tab=<id>`) for each configured tab and the HTML topic page (`/t/<id>`) for every selected post. v2ex sits behind Cloudflare, and from 2026-12-26 every scheduled run answered both with a managed challenge: `PROGRESS-1` and `PROGRESS-2` on production recorded `HTTP 403` with `Cf-Mitigated: challenge`, on a direct connection and through the proxy alike, so the integration produced nothing for days and opened a Bugsink issue per run. RSSHub's v2ex feeds never had the problem: their hot and latest routes read the public JSON API (`/api/topics/hot.json`, `/api/topics/latest.json`, `/api/topics/show.json`) with nothing but a browser User-Agent.

## Decision

**One request per source, to the JSON API.** `V2exClient.fetch_tab` reads `hot` from `/api/topics/hot.json`, `all` from `/api/topics/latest.json`, and any other id as a node from `/api/topics/show.json?node_name=`; `parse_topic_list` maps the items onto `RawTopic`. Every item carries its rendered body (`content_rendered`), which yields the same markdown the topic page's `topic_content` did, so there is no per-topic request and no jitter. The water mark, the AI classification, the top-K selection and the report are unchanged.

**`tabs` names what the API serves.** `hot`, `all`, or any node name (`jobs`, `create`, `tech`, `programmer`, …), validated as `[a-z0-9][a-z0-9_-]{0,63}`; a node that does not exist fails at fetch time with v2ex's own message (`HTTP 404 (Object Not Found)`), the way a wrong changelog URL does. The default is `["jobs", "create"]`. A section's `tab_url` points a list at `/?tab=<id>` and a node at `/go/<id>`.

**The three multi-node tabs are retired, not rejected.** `creative`, `city` and `r2` aggregate several nodes and have no API. A stored config that still lists them validates — the rest of that config keeps working — `setup` warns once which ids it skips, `sync` gives them no row and removes an old one, and `run` does not request them.

**A cut node list is reported, not silent.** A node lists a fixed number of recent topics; when every listed topic is newer than the water mark — the list no longer overlaps the previous run — older new topics may have been cut above it. `run` logs a warning and records `progress.v2ex.window_gap{tab, new}` for that node. The ranked `hot` list, `all` and a first run say nothing.

**Errors keep the shape they had.** `429`/`503` and network errors retry through `retry_async`; `403` and other 4xx raise a non-retried `ProgressException` that quotes a Cloudflare challenge and the API's own error message; a non-JSON body (a challenge page served as 200) and a JSON error object are the same kind of failure.

## Verification

`tests/component/test_v2ex_client.py` serves each endpoint from pytest-httpserver and pins the routing, the retry split, the quoted messages and the `proxy=` kwarg; `tests/unit/test_v2ex_parser.py` reads a sanitized capture of the real `jobs` node response; `tests/component/test_v2ex_integration.py` and `tests/e2e/v2ex/` drive the whole pipeline on JSON responses, the retired-tab path and the window-gap signal included. Against the live API on 2026-12-29, the client and the parser read `jobs` and `create` (ten topics each, every body present), `hot` (nine) and `all` (39) on a direct connection and through the proxy, and an unknown node answered `HTTP 404 (Object Not Found)`.

## Alternatives considered

**Keep the scrape and defeat the challenge** — a browser-grade TLS fingerprint, a headless browser, or a `cf_clearance` cookie. It lost: it arms a race with a bot-detection vendor over a page the site does not offer to programs, while the API is the site's own way in.

**API v2 with a personal access token** (`/api/v2/nodes/:name/topics`, paged). Deferred, not lost: paging would close the ten-topic window of a busy node, but it costs every deploy a token for the same data, and the window is wide for the nodes a twice-daily digest follows.

**Keep the HTML page as a fallback for the multi-node tabs.** It lost: the fallback is the path that fails, and the vocabulary would still promise three sources the integration cannot deliver.

**Expand `creative` into its constituent nodes** (`create`, `ideas`). It lost: the tab's node set is v2ex's to change, and a user who wants 分享创造 can name `create`.

**Reject the retired ids at config time.** It lost: `_load_plugin_config` answers an invalid config with the defaults, so the user's whole `tabs` list would silently become `["jobs", "create"]` — the silent degradation the fail-loud principle forbids.

## Consequences

- A run makes one request per configured source and none per selected post; v2ex's limit of 600 requests per hour per IP and its 120-second CDN cache sit far above that.
- A node yields its ten most recently created topics and no second page, and `hot` is a short ranked list (nine when checked). A node that gains more than ten topics between two runs loses the older ones for that run — `qna` moves at about fifty a day, `jobs` at about five — and the `window_gap` warning and event say when it does.
- The HTML tab page listed fifty topics by last-active; the tracker keys (`tab:jobs`, `tab:hot`, …) are unchanged, so existing water marks carry over. A source renamed by this change — `creative` to `create` — starts from an empty water mark and reports its first ten topics as new.
- The HTML fixtures and the cell parser are gone with the scrape they tested; the sanitizer that turns `content_rendered` into markdown is the one that handled `topic_content`.
