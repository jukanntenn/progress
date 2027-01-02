# RFC: A config save restarts only the rows that read what changed

Status: implemented

English | [中文](2026-12-31-config-save-precise-reload.zh.md)

## Problem

Saving a config section from the Web UI took seconds in every deployed environment: `PUT /api/v1/config/{section}` averaged 7.3 s over 14 days in production (p50 6.7 s, worst 11.7 s) and 4.4 s on staging, and the trace put the whole duration inside the handler. The handler writes the row and then runs the composer's L0 reload, and that reload restarted every row injecting `config` — thirteen of the seventeen serve rows — which the kernel's dependency cascade then amplified to their dependents. One save re-ran 54 fiber loads on a developer machine; in production it re-armed the scheduler about 25 times per request. Each restart repeated work that blocks the event loop: the telemetry rows flushed their SDK buffers (synchronous OTLP exports, plus an HTTPS round trip to Bugsink with a fresh DNS lookup and TLS handshake), the shared HTTP session was closed and reopened, the structlog handlers were rebuilt, FastAPI was re-instrumented, and every integration re-read its section. A plugin-section save changes nothing in `CoreConfig` at all, yet paid the full price. Two more costs sat on the same path: `discover_integrations()` rescanned every installed distribution's entry points on every call — twice per save, and once per plugin section on `GET /api/v1/config`, which averaged 1.3 s in production — and the cascade delivered `integration/registry-changed` to the `scheduled-run` listener while that fiber was already unloading, so each save also pushed an `AttributeError` ("cannot get required service "integrations" in inactive context") into Bugsink through the background error handler — invisibly, because that path writes no log line. All three hosts run a Celeron J3160, which multiplies every synchronous cost several times over.

## Decision

### Rows declare the config they read

An `Entry` — and the `Row` it becomes — carries `config_keys`, the top-level `CoreConfig` fields its plugin reads from `ctx.config`. `None`, the default for third-party and `_py` rows, means any core change restarts it; `()` means it reads nothing and injects `config` for ordering only. Every shipped row declares what it reads: `i18n` → `language`; `http` and `git-proxy` → `github`; `notifications` → `notification` and `timezone`; `scheduled-run` → `schedule`; `auth` → `auth`; `integrations` → `github` and `analysis`, the fields its instances read in `setup`; `ai`, `scheduler` and `runner` → nothing; the telemetry rows → `state_home` and `observability`. The `webserver` row stays undeclared on purpose: it publishes the whole `CoreConfig` to `app.state.cfg`, so it restarts on every core change.

### Declarations are checked

`entries_to_rows` rejects a declared key that is not a `CoreConfig` field — a typo never matches anything, so the row would silently stop seeing the change it was declared for — and the mistake fails at composition instead. Two drift tests keep the shipped declarations honest: every shipped config-injecting row declares its fields (`webserver` is the documented exception) and its `apply` reads none it does not declare; and the built-in integrations, which keep `ctx.config` from `setup` and read it at run time, read only what the `integrations` row declares for them (`state_home` is exempt as fixed for the life of the process).

### L0 restarts what observed a change

`Composer.reload_config(section=…)` re-merges the layered config, swaps the value inside the `config` implementation in place (the provider identity, and so every epoch, is unchanged), and restarts a config-injecting row only when one of its declared fields differs between the previous and the merged value — the whole model when the row is undeclared. `put_section` passes the section it wrote, and so does the language switcher: `PUT /api/v1/config/language` used to patch `app.state.cfg` in place to avoid the reload and left the `i18n` row on the old locale; it is now a core save like any other. A plugin-section save leaves `CoreConfig` untouched, so no row restarts and only that integration's own fiber re-runs; its `setup` reads the new section, and the registry events it emits re-arm the scheduler once for the removal and once for the add. The manual `POST /api/v1/config/reload` passes no section and so compares every row against the previous value: a reload that changes nothing restarts nothing. This is the row-precise reload the [kernel architecture RFC](../architecture/2026-08-31-cordis-kernel-plugin-architecture.md) specified; the implementation had stopped at "every config-injecting row".

### The entry-point scan is cached

`discover_integrations()` scans `importlib.metadata.entry_points` once and serves the result until `invalidate_entry_points()`. `Composer.recompose()` — the activation point of a plugin install — is what invalidates it; a failed scan is not cached, so the next call retries it. `reset_registry()` still clears everything for tests.

### A restart no longer blocks the loop

The telemetry rows flush through `asyncio.to_thread`, so an SDK's network round trip runs on a worker thread; `instrument_fastapi_app` checks the instrumentor's own marker before instrumenting, which removes the "already instrumented" warning every save used to log; and `_rearm` re-checks its closed flag after reading the DB, so a registry event that arrives while the fiber unloads is the no-op the [re-arm RFC](2026-10-10-scheduled-run-registry-rearm.md) promised.

## Verification

`tests/component/test_live_recomposition.py` drives `reload_config` on a spy tree: a language change restarts the row declaring `language` and the undeclared row, and neither the row declaring `github` nor the one declaring nothing; unchanged core config restarts nothing and answers `False`; a plugin-section save restarts only `integration-<section>`, and an unknown section answers `False`. `tests/component/test_config.py::TestLiveReloadPrecision` repeats the first two claims through `PUT` on the real serve tree, and `TestLanguage::test_put_applies_the_language_through_the_live_reload` pins the language route to the same two rows. `tests/unit/runtime/test_config_keys.py` covers the declarations: an unknown key fails composition, and the shipped rows and built-in integrations read nothing they do not declare. `tests/unit/test_integration_registry.py` counts scans across calls and after invalidation, and that a failed scan is retried; `test_recompose_invalidates_the_entry_point_scan` pins the invalidation point. `tests/unit/runtime/test_scheduled_run.py::test_registry_change_during_teardown_is_a_no_op` holds a re-arm inside its DB read, unloads the fiber, releases it, and asserts the background error handler saw nothing — before the fix it captured exactly the production `AttributeError`. `test_backend_flush_leaves_the_event_loop` pins the thread the flush runs on. On a developer machine with OTLP and Bugsink sinks, one save went from 54 fiber loads to 1 (plugin section), 2 (`core.language`) or 5 (`core.timezone`, the notifications cascade), and `GET /api/v1/config` from about 50 ms to about 11 ms.

## Alternatives considered

**Keep restarting every config-injecting row and only make each restart cheap.** It lost: the cascade itself is a cost the slow CPU pays on every save (25 scheduler re-arms, five integration set-ups, DB reads each), and cheapening every restart leaves a tree whose save time grows with its row count.

**Derive each row's reads instead of declaring them — a recording proxy around `ctx.config`.** It lost: instances keep `self._cfg` from `setup` and read it at run time, where no apply-time proxy is watching, so correctness would still rest on declarations while the failure mode became a silent stale read.

**Restart by config section rather than by `CoreConfig` field.** It lost: `CoreConfig` is one section, so section granularity restarts everything on any core edit — the storm again.

**Publish the new value through `provide` and let the epoch cascade restart consumers.** It lost: the cascade is the storm. The in-place swap keeps provider identity stable, which is what lets the composer choose the rows to restart.

**Fix the DNS path and leave the reload alone.** The one 11.7 s outlier in the production burst was a resolver failure for `bugsink.lan.bytehome.fun` (`EAI_AGAIN`, retried by urllib3) while a flush blocked the loop. It lost: the steady-state save was already 7 s with a healthy resolver, and a flush that runs off the loop cannot stretch a save whatever the resolver does.

## Consequences

A save now costs what the edited field implies: a plugin section restarts one fiber, `core.language` restarts two, and no ordinary save touches the telemetry, HTTP session or scheduler rows — so no OTLP export, Bugsink handshake, session reopen or FastAPI re-instrumentation runs inside a save any more. Every config route stopped rescanning site-packages, which also removes the dominant cost of `GET /api/v1/config`. A row that reads a new field must declare it: a typo fails at composition, and the drift tests catch an undeclared read in a shipped row's `apply` or in a built-in integration, while a read hidden in a helper that the `apply` calls stays beyond their reach — the shipped rows are enumerated above, and the undeclared default is the safe direction for everyone else. `core.timezone` and `core.notification` edits still cascade through `runner` and `scheduled-run` because those inject the notifications service; that is the kernel's contract, and the cost is a few milliseconds. The captured `AttributeError` disappears from Bugsink after deployment, which is also how to tell the fix has landed: no new `inactive context` events for `scheduled-run`.
