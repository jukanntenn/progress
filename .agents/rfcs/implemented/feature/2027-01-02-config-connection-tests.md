# RFC: Connection tests for configured external services

Status: implemented

English | [中文](2027-01-02-config-connection-tests.zh.md)

## Problem

Every external service a config section points at — a changelog URL, a Miniflux base URL with its API key, a GitHub token behind a proxy, a custom AI endpoint, a MarkPost instance — was verified only by the next pipeline run. A mistyped host, a wrong key or an unreachable proxy surfaced as a `partial` or `failed` run on the schedule, with the error in the server log rather than next to the field the user was editing. The one existing probe, "Test Notifications", covers notification channels only and works by posting a real message.

## Decision

### One endpoint, the section as currently edited

`POST /api/v1/config/{section}/test` takes `{data}` — the same envelope as the PUT — and probes that payload before it is saved. The payload is validated by `validate_section`, factored out of `set_config` so both paths share the null normalisation and the re-injection of core's internal fields; an invalid payload returns the same 422 as a failed save and no probe runs. Nothing is persisted. Probes run concurrently; each yields a `ConnectionTestResult` (`target`, `url`, `ok`, `status_code`, `elapsed_ms`, `error`) and the response's `summary` is `ok`, `partial_failure` or `no_targets`. The route is rate-limited to ten calls per minute and records one `progress.config.connection_test` business event per target.

### Probes live with their clients

`progress.config.connectivity` owns the `probe()` helper — wall-clock budget, exception-to-result translation, secret redaction — and the core probes: GitHub through `create_github_client` with `GET /user`, the AI provider through one one-token completion on the model `_resolve_model` builds for production, MarkPost through the SDK client's `health()`. An integration that talks to a user-configured service exposes `test_connection = staticmethod(test_connection)` on its registered class, implemented in its own `connectivity.py`: changelog fetches every enabled tracker once through `fetch_changelog`; feed calls `MinifluxClient.me()`; v2ex fetches its first tab through `V2exClient`; repo resolves every enabled repository and owner through the GitHub client with the live core token and proxy. It is a class attribute rather than a lifecycle hook because it runs on an unsaved payload, not on the instance's synced state. `connection_test_sections()` is derived from that attribute and shipped with the schema (`GET /api/v1/config/schema` → `connection_test_sections`), so the editor shows the button exactly where a probe exists and a third-party integration without one is simply not listed.

### The cheapest real request, bounded

Every probe does what a run would do, once, under a 15-second budget (30 for the AI round-trip); the probe adds no retries of its own, and a client that carries a retry policy stays bounded by the budget. Only configured targets are probed: an empty `base_url`, a disabled tracker or `markpost.enabled = false` means no target, and a section with nothing configured answers `no_targets`. An error is the exception text after `scrub_secrets` and with every configured secret replaced by `[REDACTED]`; the reported `url` never carries a credential — MarkPost reports scheme and host, the path is the post key.

### The editor

Sections listed in `connection_test_sections` get a "Test connection" toolbar button next to "Test Notifications". It sends the live form data, so a user verifies while editing and the form stays clean; results open in a dialog with a summary banner and one row per target (outcome icon, HTTP status, elapsed time, URL, error), `no_targets` is an info toast, and a 422 lands on the fields exactly like a failed save.

## Testing

`tests/component/test_config_connection_test.py` drives the real app: the schema advertises `core`, `changelog`, `feed`, `repo` and `v2ex` and not `proposal`; changelog results per enabled tracker over `pytest-httpserver` (success, 404, empty body, per-tracker proxy, disabled skipped, none configured); feed through a local Miniflux-shaped `/v1/me` (good and bad key, nothing configured); v2ex tab fetch; repo through `aioresponses` (found, 404, missing token); core (nothing configured, GitHub 200 and 401 without the token leaking, AI success on a `TestModel`, AI failure with the API key redacted, MarkPost `health()` with the post key hidden); and the guards — 422 on an invalid or unknown payload with nothing persisted, and a good payload never persisted. `tests/unit/test_connectivity.py` pins `probe()` (status on success, exception text, type name without a message, URL-credential and known-secret redaction, timeout) and that `connection_test_sections()` mirrors the registry. `web/e2e/tests/report-navigation-and-connection-test.spec.ts` covers the page wiring in a browser.

## Alternatives considered

**Probe the saved config only, with no request body.** Testing would require saving first; the point is to verify while the form is still open, so the endpoint takes the payload the editor holds.

**A "Test" button beside every URL input.** A URL alone is often not enough — Miniflux needs the API key, changelog a per-tracker proxy, `repo` the GitHub token and proxy from core — and RJSF per-field wiring would repeat that for every field; one section-level call with a row per target covers every service uniformly.

**One `/test` endpoint per service.** N routes and N buttons for one idea; the section already names the group of services the user is editing.

**Advertise testability with a `json_schema_extra` flag per integration, the way `ui_group` does.** A second declaration next to the probe itself, free to drift; the probe's presence on the registered class is the only truth.

**List models for the AI probe instead of a completion.** Providers and OpenAI-compatible proxies differ in whether they expose a model-list endpoint; a one-token completion is the only request that proves provider, model, key and base URL together. It costs a few tokens per click, which the rate limit bounds.

**Run the AI probe through `run_extraction`.** That path carries a 600-second timeout, three retries and the global AI semaphore — the shape of a pipeline call, not a probe; a fresh `Agent` on the same resolved model is enough.

**Include notification channels.** "Test Notifications" already drives every enabled channel end to end, and a Feishu webhook can only be verified by posting to it; a second button with overlapping meaning helps nobody.

**`POST /config/test/{section}`.** Avoids the shape of `/config/notifications/test`, but reads as an action on a collection; `{section}/test` is the resource-oriented form, `notifications` is not a section, and the static route is registered first.

## Consequences

- The AI probe spends a few tokens and up to 30 seconds per click; the ten-per-minute limit bounds the spend.
- Probes run from the server, so they verify the server's network path — the one the pipeline uses — not the browser's.
- A GitHub client probe keeps the client's retry policy for transient errors, bounded by the probe budget; a dead network can therefore take a few seconds before reporting.
- The Miniflux client raises with the response's message only, so a wrong key reports `invalid credentials` without the HTTP status.
- `set_config` and the test endpoint share `validate_section`; a future change to how a payload is normalised applies to both.
- Bugsink stays unprobed: sentry-sdk owns its transport and exposes no cheap authenticated call.
