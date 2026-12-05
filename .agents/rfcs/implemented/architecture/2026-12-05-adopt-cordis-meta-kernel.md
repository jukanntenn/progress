# RFC: Adopt cordis-meta as the kernel and keep only progress's composition layer

Status: implemented

English | [中文](2026-12-05-adopt-cordis-meta-kernel.zh.md)

## Problem

`progress.kernel` began as a hand-written Python port of cordis semantics: a service store, a fiber settle engine, an event dispatcher, and the isolate/intercept scope machinery. The [kernel architecture RFC](2026-08-31-cordis-kernel-plugin-architecture.md) already named the cost — self-maintained infrastructure whose epoch, effect and inertia reentrancy is genuinely subtle — and the port drifted from its reference where nothing checked it: `inject` ordered activation but never gated access, and the settle loop activated fibers serially in mount order, an ordering with no contract behind it that callers came to rely on. [cordis-meta](https://github.com/jukanntenn/cordis-meta) publishes that port as a maintained dependency: a structure-preserving port of cordis core with the upstream test suite translated to pytest (215 cases), depending only on `typing-extensions`. Two independently maintained ports of one semantics cannot both stay correct; one of them has to go.

## Decision

`cordis-meta` is the kernel. `src/progress/kernel/` is the composition layer on top of it: thin subclasses of cordis's `Context`, `Fiber`, `RegistryService`, `ReflectService`, `EventsService` and `LoggerService` that add only what progress pins, plus the modules that were never engine to begin with — typed service keys, the event catalog, composition entries, TOML patch layers. The hand-written engine is deleted: the service store, the settle engine, the event dispatcher, the disposable list and awaitable helpers, the `KernelError`/`FiberError` hierarchy that nothing caught, and the kernel's own `ValidationError`.

What the layer adds, each piece pinned by a test or by a runtime call site:

- **Typed service keys.** `Definition` subclasses name a service, so `ctx.get(Definition)`, `ctx.has(Definition)` and `ctx.provide(Definition, value)` resolve by type; cordis has string names only. A second provider in one isolate scope raises `DuplicateServiceError`.
- **A fail-loud root.** cordis answers an unresolved root access with `None` (JavaScript's `undefined`), which makes `hasattr(ctx, name)` true for every name; the progress root raises `ServiceNotFound(AttributeError)` instead.
- **The event catalog.** cordis leaves an event's dispatch mode to TypeScript declaration merging; `declare_event` and `catalog` carry it at runtime, and a dispatch of an undeclared event or in the wrong mode fails loud. cordis's own `internal/*` events stay out of the catalog.
- **The event promises plugin code is written against.** `await ctx.emit(...)` and `await next()` inside a waterfall listener are valid (cordis's `emit` returns nothing and its `next()` a bare result), a waterfall may omit its core action, and an emit-mode listener's failure reaches the background error handler instead of leaking as an unretrieved task exception. `bail` remains serial's veto alias.
- **`ctx.effect(disposer)`.** cordis's `ctx.effect(body)` takes a body that returns its disposers; progress registers the callable itself. cordis's form stays available as `ctx.fiber.effect(body)`.
- **pydantic plugin configs.** A plugin's `Config` model is exposed as a Standard Schema (`~standard`), so cordis's own `internal/config` pipeline validates it; a `None` config yields the model's defaults.
- **Tree operations.** `Fiber.settle_tree()` waits until no fiber of a subtree is loading or unloading, `walk()` lists a subtree's plugin fibers depth-first in mount order, and `diagnostics()` names a pending fiber's precise missing services and a failed fiber's error; `boot()` and `assert_active()` turn those into `BootError`.
- **Mount sugar.** `ctx.plugin(plugin, config, name=…, inject=…)` normalizes the three plugin forms — a function carrying `name`/`inject`/`Config`, a mapping, or a class whose instance may define `start`/`stop` — into one component, and a plugin-level `isolate` mapping mounts it through `ctx.isolate`.
- **Kernel logs.** cordis's logger buffers in memory; the root logger exports to stdlib logging so that fiber load and disposer failures surface.

Semantics come from cordis, and five of them are observable changes:

- **`inject` gates access.** A plugin reads only the services it injects; for the rest cordis raises `AttributeError: cannot get property "x" without inject`. `ctx.get(name)` stays the unchecked lookup. The notification channel plugins declare `http` and `notifications`.
- **Fibers activate concurrently, driven by their injects.** There are no settle passes, and mount order does not imply activation order. A row that reads a service it does not inject fails loud at boot (`row 'x': _py expression … failed: config`) instead of working only while it happens to be mounted after its dependency.
- **L2 replacement is `registry.replace`.** Every fiber of a plugin migrates to its replacement with the config preserved; a fiber whose new plugin fails to activate stays FAILED and `PluginReloader.replace` reports `False`. There is no rollback to the previous plugin.
- **Root disposal is cordis's root restart.** `await ctx.fiber.dispose()` unloads every fiber mounted under the root; the root itself survives and can host a new tree.
- **Emit-mode listeners start eagerly.** cordis runs a listener up to its first suspension inside `emit`.

The dependency is declared `cordis-meta>=0.1.0rc1` and locked. The library is a release candidate whose README reserves the right to change its API, so an upgrade re-runs the kernel tests. The layer reads these cordis internals, which is the checklist for such an upgrade: `Context.__init__` (mirrored so that the progress subclasses are the ones constructed) and `_access` (overridden for the fail-loud root), the `_props`/`_parent`/`_root`/`_isolate`/`_intercept` slots, and the root fiber's `_disposables`; `RegistryService.use` (cordis constructs its own `Fiber` and offers no factory hook, so the returned fiber — same layout, added behavior — is re-typed in place) with `_create` and `_internal`, and the fields of the `Runtime` dataclass; `ReflectService._get_impl` with `store` and `props`; `Fiber._store`/`_check_impl`/`_error`/`inertia`/`await_()`; `EventsService._resolve`/`emit`/`waterfall`; `LoggerService.exporter`/`exporters`/`_sn_exporter`; `cordis.utils.resolved`; `cordis.service.merge_intercept`; and the root marker `fiber.runtime is None`.

## Alternatives considered

**Keep the hand-written kernel and borrow only cordis-meta's tests.** It lost: two ports of one semantics means every upstream fix is re-ported by hand, and the settle engine's async reentrancy is exactly the part a maintained upstream exists for.

**Use cordis-meta raw and rewrite the runtime and the kernel tests to its calling conventions.** It lost: the tests pin the composition API the runtime is written against — `boot`/`Entry`, typed keys, the catalog, `settle_tree` — and the progress contracts have no cordis equivalent, so the rewrite would trade working code for none. The layer is what remains once everything cordis provides is delegated to it.

**Gate each fiber's load on the fibers mounted before it, to keep order-dependent rows working.** It lost: it rebuilds the settle passes this decision removes, serializes cordis's concurrent activation, and turns an under-declared row into a hidden ordering dependency. Two `_py` test rows read `ctx.config` while declaring `inject=[]`; they passed only because the settle loop activated fibers serially in mount order. They declare `inject=["config"]`, which is what their own name — evaluates after injection — always meant.

**Fork cordis's `waterfall` so that `next()` returns an awaitable.** It lost: cordis's own `internal/update` and `internal/config` listeners consume the bare result. Wrapping progress's listeners at registration leaves the kernel's dispatch untouched.

## Consequences

- The engine is not progress's to maintain: `progress.kernel` goes from 1562 to 1025 lines, and the files that carry the engine (context, fiber, reflect, events, utils, errors, package surface, and now registry) from 1177 to 663, every remaining member backed by a test or a runtime call site.
- The backend suite stays at 1297 passing tests. The only test edits are the two `_py` rows declaring the injection they read; the runtime edits are the channel plugins' injects, `Composer` mounting through `ctx.plugin(..., inject=…)`, `PluginReloader` delegating to `registry.replace`, and the removal of dead service reads that asserted a dependency had resolved.
- cordis's model is the contract: `inject` both orders and authorizes access, activation is concurrent, and an under-declared plugin fails at boot with its row named. The list order in `compose_base` says what to mount; `inject` alone says what waits for what.
- A cordis-meta upgrade can break the layer through any internal listed above; `tests/unit/kernel/`, `tests/unit/runtime/` and the orchestration component tests are the tripwire, and the lockfile pins the verified version.
- A cordis-native plugin that calls `ctx.effect(body)` in cordis's body form on a progress context registers the body as its disposer; it has to call `ctx.fiber.effect(body)` instead.
- The L2 dev watcher does not restore the previous plugin after a failed activation; the failed fiber is visible through `progress inspect`, and the next file change replaces it again.
