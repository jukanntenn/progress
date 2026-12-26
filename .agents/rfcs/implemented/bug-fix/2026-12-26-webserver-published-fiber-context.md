# RFC: One owner for `app.state.ctx`: the lifespan publishes the root context

Status: implemented

English | [中文](2026-12-26-webserver-published-fiber-context.zh.md)

## Problem

Routes reach the composition through `app.state`, and two writers set `app.state.ctx`. The API lifespan published the root context there after `mount_initial`; the `webserver` entry's `apply` also assigned it — with the entry's own fiber-scoped context, whose `inject` is `config`, `telemetry`, `http`, and `authReady`. At boot the lifespan's assignment came last and hid the overlap. A live config reload (L0) re-runs every config-injecting `apply`, so from the first config save onward `app.state.ctx` was the `webserver` fiber's context, and reading a service outside that inject list from it raises `AttributeError` ("cannot get property … without inject"). `POST /api/v1/config/notifications/test` read the hub through `getattr(…, None)`, which turned that error into `None` and answered `no_channels` — while the hub itself was intact: every reload rebuilt it and its channels registered normally. The hub was never broken; the route had lost the path to it, and the failure was reported as a benign empty result.

## Decision

The lifespan is the single writer of `app.state.ctx` (`api/__init__.py`): it publishes the root context once, and a reload does not replace it. The `webserver` entry refreshes only the request-scoped values routes read directly — `app.state.cfg` and `app.state.session` — and leaves `app.state.ctx` alone; its module docstring states why. The test-notification route reads `request.app.state.ctx.notifications` without a default: on the root context a service that is not provided reads as `None`, so the `no_channels` answer is reserved for that case, and an access violation surfaces as an error instead of masquerading as an empty channel list.

## Verification

`tests/component/test_config_notifications.py::test_channels_stay_reachable_after_a_live_config_reload` enables the console channel through `PUT /api/v1/config/core` (which triggers the reload), then asserts that `app.state.ctx` is still the published root context and that the test-notification endpoint answers `summary == "ok"`. Before this change it failed with `Context <webserver> is Context <root>`.

## Alternatives considered

**Have the `webserver` entry publish the root context explicitly.** It lost: the entry has no legitimate handle on the root — its context is the scoped one by design — and two writers of one name would remain, distinguished only by ordering.

**Add `notifications` to the `webserver` entry's `inject`.** It lost: it widens one entry's dependencies for the sake of one route, and still publishes a fiber-scoped context under a name every route treats as the root.

**Keep the `getattr` default and only fix the writer.** It lost: the swallowed `AttributeError` is what turned a wiring defect into a plausible `no_channels` answer; the same class of mistake would stay invisible.

## Consequences

A config save no longer changes what `app.state.ctx` is, so every service reachable from the root before the save is reachable after it. The endpoint's contract is sharper: `no_channels` means no enabled channel, never "could not look". An entry that needs to refresh request-scoped values on reload follows the same line — refresh the value, never the context.
