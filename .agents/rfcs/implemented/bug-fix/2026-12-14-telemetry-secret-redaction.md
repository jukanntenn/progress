# RFC: Telemetry secrets are redacted at every sink and at the git error source

Status: implemented

English | [中文](2026-12-14-telemetry-secret-redaction.zh.md)

## Problem

The GitHub token travels in the authenticated clone URL (`https://x-access-token:<token>@github.com/…`), and it reached four sinks in plaintext. `clone()` logged that URL at DEBUG into `progress.log` on every first clone. A failed clone raised a `CommandException` quoting the full command line, and the repo integration logged it as a warning: file, console and, in OTLP mode, the remote log store. The same exception crossed a span, which recorded it as an exception event and in its status. Reported through `report_severe`, its message survived the Bugsink `before_send` hook.

[Secret redaction](../../../../specs/redesign/04-observability.md) covered one shape only: a value under a secret-named key, or a string that was exactly a URL with credentials. A credential-bearing URL inside a sentence was passed through, a stdlib record reached the OTel logs signal with its attributes untouched, the span-attribute filter spec 04 calls for had no implementation, and the URL check raised `ValueError` on a non-numeric port.

## Decision

**One redaction rule, `scrub_secrets`.** The value of a secret-named key becomes `[REDACTED]`: the sentry-sdk denylist (`DEFAULT_DENYLIST`), `webhook_url`, `dsn`, and any name containing `token`, `secret`, `password`, `api_key` or `apikey`. Credentials (`user:password@`) are stripped from every `://` URL in a string, wherever the URL sits in that string. The strip is a scan rather than a regular expression — `str.find` locates each `://`, the run ends at the first `/` or whitespace, `str.rfind` takes the last `@` — so each step walks a disjoint span once, and it cannot raise on malformed input.

**Every sink redacts at the sink.** The structlog processor chain covers the file and console sinks, `OtelLogHandler` redacts the body and the attributes of each record regardless of which producer built it, the Sentry `before_send` hook redacts each event, and the attributes handed to `observe_span` and `record_business_event` are redacted before they are recorded.

**Exception messages are redacted where they are built.** `_run_git` redacts the command line and git's stderr before it raises, and `clone()` keeps the URL out of its log line. A span records the exception it escapes with verbatim, so no sink-side rule reaches that text; this is the only point where the span path closes.

**`OtelLogHandler` skips the OTel SDK's own loggers** (`opentelemetry.*`), so an export failure cannot feed back into the signal it reports on.

## Testing

`tests/component/test_observability_wiring.py` replays the leak through the real `clone()` on the production composition tree, in a fresh interpreter, in OTLP mode and in file mode, and asserts zero token occurrences in `progress.log`, the exported log records, the spans and the three JSON-Lines files. `tests/unit/test_scrub.py` pins the rule: a URL inside a message, an IPv6 host, a non-numeric port, an `@` in a path, two URLs in one string, the denylist names. `tests/unit/test_git_run_redaction.py` pins the three `_run_git` messages and the `clone()` log line, and `tests/unit/test_observability_wiring.py` a stdlib dict and a stdlib message scrubbed at the handler.

## Alternatives considered

**A span exporter that redacts a copy of each finished span.** It lost: it constructs `ReadableSpan` objects by hand, which the SDK documents as not meant for users, and the recorded leak is closed at its source; exception text is the only span content a sink-side rule cannot reach.

**Exact key names only, the rule sentry-sdk's own scrubber applies.** It lost: an unlisted compound name (`my_token_field`) would pass. No call site passes an observability key that contains a marker, so over-redaction is hypothetical and under-redaction is not.

**One lookbehind regular expression, `(?<=://)[^/\s]*@`.** It lost: one line, but its worst case is linear only because the lookbehind pins every match start right after `://` — an argument a reader must reconstruct and a static analyzer cannot make, so CodeQL flags the shape on uncontrolled data (`py/polynomial-redos`). The scan keeps the behavior and states the bound structurally: `str.find`, `str.rfind` and one single-character `[/\s]` search each walk a disjoint span once.

**The redaction already in the structlog chain, left as the only one.** It lost: it runs at the producer, so a stdlib record reaching `OtelLogHandler` and an exception crossing a span bypass it — the two paths the leak used.

**An askpass or credential helper instead of a token in the URL.** Deferred, not lost: it also keeps the token out of the process list while git runs, but it changes how every clone authenticates ([spec 07](../../../../specs/redesign/07-git-http-clients.md)) and the recorded leak closes without it.

**Server-side redaction.** It lost: Bugsink applies none, and a collector-side processor sees only what reaches the collector — not `progress.log`, the console or the JSON-Lines files.

## Consequences

- One rule covers four sinks, and `scrub.py` is the only place it is written: a new sink adopts it by calling `scrub_secrets`.
- Each failing span carries one exception event whose text is the producer's responsibility: code that builds a message from a credential-bearing value redacts it where the message is built.
- Substring matching still redacts benign names that contain a marker (`max_tokens`), and a token carried in a URL path rather than as `user:password@` is not covered.
- The token remains in the clone URL, so it is still visible in the process list while git runs.
