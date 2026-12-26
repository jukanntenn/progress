# Manual Verification Checklist

English | [中文](manual-verification-checklist.zh.md)

A human-executable smoke test of a Progress instance: boot, auth, configuration, reports, composition, and notifications. Run the sections in order — later ones assume the state earlier ones create. Paths that need real credentials (GitHub token, AI provider, Miniflux, SMTP) have no manual steps here: the e2e suites under `tests/e2e/<integration>/` pin them (see [testing.md](testing.md)).

## 0. Setup

Use a throwaway state home so your real `data/` is never touched. `progress run` and `progress serve` read infrastructure settings from a config file — the CLI defaults to `./config.toml` and refuses to start when it is missing — so point every command below at a one-line file. `PROGRESS_STATE_HOME` overrides the file's `state_home`, so the throwaway home wins, and everything else boots on code defaults.

```bash
export PROGRESS_STATE_HOME=/tmp/progress-verify
mkdir -p "$PROGRESS_STATE_HOME"
printf 'state_home = "data"\n' > "$PROGRESS_STATE_HOME/config.toml"
uv run progress run -c "$PROGRESS_STATE_HOME/config.toml"
```

**Expected:** exit code 0, and a log that names every degradation instead of hiding it:

```text
bugsink dsn empty; error reporting disabled
auth.secret_key was empty; generated a random key and persisted it to the DB config
github.gh_token not set; release tracking and owner discovery disabled (zero-config)
v2ex integration disabled: interest_profile empty
created initial admin user 'admin' with a randomly generated password: <password>
run completed: exit_code=0
```

Record `<password>`: it is logged once, on the first boot only. `$PROGRESS_STATE_HOME` now holds `progress.db`, `logs/`, `observability/`, and `repos/`.

## 1. API and auth

Start the server and keep it running for the rest of the checklist:

```bash
uv run progress serve --port 8000 -c "$PROGRESS_STATE_HOME/config.toml"
```

| Request | Expected |
|---|---|
| `GET /healthz` | `{"status":"ok"}` |
| `GET /readyz` | `{"status":"ok","database":"ok"}` |
| `GET /api/v1/version` | `name`, `version`, `build` |
| `GET /api/v1/reports` (no token) | `401` — `Not authenticated` |

Log in with the recorded password and exercise the token pair:

```bash
curl -s -X POST localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<password>"}'    # → access_token + refresh_token
curl -s -X POST localhost:8000/api/v1/auth/refresh -H 'Content-Type: application/json' \
  -d '{"refresh_token":"<refresh_token>"}'             # → a new pair
curl -s localhost:8000/api/v1/auth/me -H "Authorization: Bearer <access_token>"
```

`GET /api/v1/auth/me` returns the user with `is_superuser: true`. User management is `progress users ...` ([users.md](users.md)):

```bash
uv run progress users list -c "$PROGRESS_STATE_HOME/config.toml"                                # 1 admin yes yes
uv run progress users create bob --password <password> -c "$PROGRESS_STATE_HOME/config.toml"  # Created user 'bob' (superuser=False)
```

The list prints `id`, name, active, and superuser.

## 2. Configuration

All requests below carry `Authorization: Bearer <access_token>`.

- `GET /api/v1/config` → `{"core": {...}, "plugins": {...}}`. Secrets are **plaintext** here (the Web UI masks them); internal fields are absent — `core.auth` lists `enabled`, `initial_admin_username`, and the token lifetimes, never `secret_key` or `initial_admin_password`.
- `PUT /api/v1/config/core` takes the section under a `data` envelope and **replaces the whole section** — a payload of `{"data":{"timezone":"UTC"}}` resets every other `core` field to its default. Always send the full section; see [config.md](config.md).
- `PUT` with an unknown key → `422` and the database is untouched; `PUT /api/v1/config/<unknown-section>` → `404`.
- `POST /api/v1/config/reload` → `{"status":"ok","section":"core"}`.

**Verify (database):** `sqlite3 "$PROGRESS_STATE_HOME/progress.db" "SELECT section FROM config;"` lists `core`, plus one row per integration that has stored settings.

## 3. Reports and RSS

On an instance with no reports yet:

- `GET /api/v1/reports?page=1` → `{"items":[],"page":1,"page_size":20,"total":0,"has_next":false}`. `page_size` defaults to 20; a value above the allowed maximum is rejected with `422` rather than clamped.
- `GET /api/v1/reports/999999` → `404`.
- `GET /api/v1/rss` → an RSS 2.0 `<rss>` document, served without a token.

## 4. Composition

```bash
uv run progress inspect -c "$PROGRESS_STATE_HOME/config.toml"              # one line per row; every row must read "active"
uv run progress --dump-config --config "$PROGRESS_STATE_HOME/config.toml"  # the composed rows with their inject lists
```

`inspect` fails loud on a stuck row. `--dump-config` is a global option, so it takes the long `--config` form; it opens with `# effective composition (expressions unevaluated)` and lists rows as `<id> name=<name> inject=[...] disabled=false`, with `inject=[-]` for a row that injects nothing.

## 5. Notifications

The default configuration ships one enabled `console` channel. Send the test notification:

```bash
curl -s -X POST localhost:8000/api/v1/config/notifications/test -H "Authorization: Bearer <access_token>"
```

**Expected:** `{"results":[{"channel":"console","ok":true,"error":null}],"summary":"ok"}`, and a `notification sent: event=test channel=console` line in the server log. The endpoint is rate-limited to 3 calls per minute. Feishu and email channels need a real webhook / SMTP server and are not covered here.

## Cleanup

```bash
rm -rf /tmp/progress-verify
```

## Pass / fail summary

| Area | Steps | Key pass signal |
|---|---|---|
| First boot | 0 | exit 0; every degradation named in the log; admin password logged once |
| API and auth | 1 | probes `ok`; unauthenticated `401`; login, refresh, `me` succeed |
| Configuration | 2 | whole-section replace; `422`/`404` rejections leave the DB untouched; reload `ok` |
| Reports and RSS | 3 | paged list shape; `404` on unknown id; RSS XML |
| Composition | 4 | every row `active` |
| Notifications | 5 | console channel `ok:true` |

A step **fails** when the observed result differs from **Expected**; keep the command output and the server log for triage.
