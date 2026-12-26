# Deployment Guide

English | [中文](deployment.zh.md)

Progress ships as a single hardened container: a static Vite SPA served by Caddy and a FastAPI backend, supervised by s6-overlay; scheduled runs execute inside the FastAPI process. This guide covers the Docker deployment and the one-time migration from the legacy build.

## Docker Quick Start

### Docker Compose (Recommended)

1. Pull or build the image (see [Building the Image](#building-the-image)).

2. Create a minimal `config.toml` (Ansible-class). It carries only the data root — all other settings live in the database and are edited via the Web UI:

   ```toml
   state_home = "/app/data"
   ```

3. Create the data directory as the user the container will run as. The container never changes the ownership of what it mounts, and a directory Docker has to create belongs to root:

   ```bash
   mkdir -p data
   ```

4. Create `docker-compose.yml`:

   ```yaml
   services:
     progress:
      image: progress:latest
      container_name: progress
      # Runs as the owner of ./data. The default is the first regular user;
      # set PUID / PGID in the environment or a .env file if yours differ.
      user: "${PUID:-1000}:${PGID:-1000}"
      ports:
        - "5000:5000"
      read_only: true
      tmpfs:
        - /tmp
        - /run:rw,exec,mode=0755,uid=${PUID:-1000},gid=${PGID:-1000}
        - /home/progress:uid=${PUID:-1000},gid=${PGID:-1000}
      cap_drop:
        - ALL
      security_opt:
        - no-new-privileges:true
      volumes:
        - ./config.toml:/app/config.toml:ro
        - ./data:/app/data
      environment:
        - S6_READ_ONLY_ROOT=1
        - PROGRESS_SCHEDULE_CRON=0 8 * * *     # daily at 08:00
      healthcheck:
        test: ["CMD", "curl", "-fsS", "http://127.0.0.1:5000/healthz"]
        interval: 30s
        timeout: 5s
        retries: 3
        start_period: 30s
      restart: always
   ```

   An existing `data/` owned by another user — an instance started when the image ran under its own uid — needs a one-time handover; neither the image nor any playbook does it for you: stop the container, `sudo chown -R "$(id -u):$(id -g)" data`, start it again.

5. Start the container:

   ```bash
   docker compose up -d
   docker compose logs -f
   ```

   The first startup takes ~15s (DB schema creation + migrations + observability init); subsequent restarts are faster. Open the web UI at `http://<your-host>:5000`.

### Single Container

For quick evaluation only — use Docker Compose for long-term deployments.

```bash
mkdir -p data
docker run -d \
  --name progress \
  --user "$(id -u):$(id -g)" \
  -p 5000:5000 \
  -e PROGRESS_SCHEDULE_CRON="0 8 * * *" \
  -v "$PWD/config.toml:/app/config.toml:ro" \
  -v "$PWD/data:/app/data" \
  progress:latest
```

## Container Architecture

Progress runs as a single non-root container with two internal services managed by [s6-overlay](https://github.com/just-containers/s6-overlay):

- **Caddy** — reverse proxy + static SPA server on port `5000` (external entry point)
- **FastAPI** — backend API on `127.0.0.1:8000` (internal); it also hosts the in-process scheduler

```text
                    ┌───────────────────────────────────────────────┐
                    │           progress container (:5000)          │
                    │                                               │
  External ────────►│  Caddy (0.0.0.0:5000)                        │
  :5000             │    ├ /api/v1/*   ──► FastAPI (127.0.0.1:8000) │
                    │    ├ /healthz    ──► FastAPI                  │
                    │    ├ /readyz     ──► FastAPI                  │
                    │    └ rest        ──► Vite SPA (static dist/)  │
                    │                                               │
                    │  FastAPI process: scheduled pipeline runs    │
                    │  in-process (croniter, core.schedule.cron)    │
                    │                                               │
                    │  s6-overlay manages: caddy, fastapi           │
                    └───────────────────────────────────────────────┘
```

Caddy handles TLS termination, security headers, and request routing (see `docker/Caddyfile`). The `/healthz` and `/readyz` probes are reverse-proxied to FastAPI (not served as SPA fallback) so the Docker `HEALTHCHECK` reflects real backend health — `/readyz` additionally pings the database.

## Scheduled Runs

Scheduled pipeline runs execute inside the FastAPI process — croniter, local time, per-entry mutex, no catch-up. The schedule is the `core.schedule.cron` config field, edited at runtime like every other setting (Web UI → Settings, or `PUT /api/v1/config/core`):

- **`core.schedule.cron` set** (e.g. `"0 8 * * *"` for daily at 08:00) — the scheduler fires a full pipeline run on that cron. A change takes effect on the next config reload, with no restart.
- **Empty** — no scheduled runs. Trigger a run manually:

  ```bash
  docker compose exec progress progress run -c /app/config.toml
  ```

- **`PROGRESS_SCHEDULE_CRON`** — the container compatibility fallback, consulted when `core.schedule.cron` is empty (the compose examples above set it).
- An integration whose config section declares a `schedule_cron` override leaves the global group and runs on its own cadence (`feed` is the first such integration).

The cron expression follows standard 5-field syntax:

```text
┌───────────── Minute (0 - 59)
│ ┌───────────── Hour (0 - 23)
│ │ ┌───────────── Day of month (1 - 31)
│ │ │ ┌───────────── Month (1 - 12)
│ │ │ │ ┌───────────── Day of week (0 - 7, Sunday = 0 or 7)
│ │ │ │ │
* * * * *
```

## AI Analysis

Progress uses [Pydantic AI](https://ai.pydantic.dev/) for diff analysis. Configure it through the Web UI (`/settings/config` → `core.analysis`) or the config API after first boot — it is **not** set via `config.toml` or environment variables:

- `provider` + `model` — a Pydantic AI model string, e.g. `model = "anthropic:claude-sonnet-4"`.
- `api_key` — provider API key (stored as a `SecretStr`).
- `base_url` — optional, for OpenAI-compatible self-hosted endpoints.
- `language` — output language for analysis results.
- `concurrency` — per-integration analysis parallelism.

When `provider`/`api_key` are empty, AI analysis is disabled and diffs fall back to truncation. There is no bundled CLI provider — analysis runs through the Pydantic AI API path only.

## Configuration

Application configuration lives in the **database** `config` table, split into sections (`core`, `repo`, `changelog`, `proposal`, `feed`, `v2ex`). `config.toml` is Ansible-class and carries **only** `state_home`; everything else is edited at runtime:

- Edit ongoing settings through the web UI (`/settings/config`) or the API (`PUT /api/v1/config/{section}`). The Web UI renders the config form from the server's JSON Schema via RJSF; secret fields are masked with `type="password"` inputs in the browser. Writes are validated with the section's Pydantic model — invalid payloads return 422 and leave the DB untouched.
- On container startup, after DB migrations, `migrate_config_data()` repairs known-bad structures from the legacy editor (e.g. `core.observability.bugsink` stored as a list, `recipient` containing non-string entries) so the runtime can load the config without falling back to defaults. It is idempotent: healthy data is never touched.
- For a first deploy or testing, place a `config.db.toml` seed file next to `config.toml`; it is imported into the DB on startup (DB values win over the seed). In production, ensure no `config.db.toml` exists — the DB is the single source of truth.

Environment-variable overrides (`PROGRESS_` prefix, `__` for nested keys) sit above both the database and the seed: every startup applies them over the leaf keys they name. For a production deploy, prefer editing via the Web UI over env vars. Note: `core.observability.otel.*` is not a config field (OTel export paths derive from `state_home`) — do **not** set `PROGRESS_OBSERVABILITY__OTEL__*` env vars, they will fail `CoreConfig` validation and prevent startup.

## Data & Database

Progress stores everything under a single data directory (`/app/data` in the container, `state_home`):

- `progress.db` — SQLite database (reports, repository/owner/changelog/proposal state, the `config` table)
- `repos/` — cloned tracked repositories
- `logs/` — application logs
- `observability/` — OpenTelemetry traces/metrics JSONL

SQLite (WAL mode) is the only database backend. Keep the `data/` volume persistent:

```yaml
volumes:
  - ./data:/app/data
```

## Migrating from the Legacy Build

A legacy instance — peewee schema, one `app_config` blob — is carried over by a one-shot migration script that moves all state tables and configuration losslessly onto the tortoise-orm schema and per-section `config` rows:

```bash
# On the new server, with the legacy DB copied to ./old/progress.db:
uv run python scripts/migrate_from_legacy.py \
  --old ./old/progress.db \
  --new ./data/progress.db
```

The script refuses to overwrite a new DB that already contains data. It migrates:

- **State tables** verbatim (repositories, reports, batches, owners, changelog/proposal trackers, proposals) — renaming `batch`→`batches` and `proposal_trackers`→`proposal_tracker_states`.
- **Configuration** from the legacy `app_config.data` JSON blob into the `core` / `repo` / `changelog` / `proposal` sections, dropping fields not in the new schema (e.g. feishu `timeout`) and leaving `analysis` empty (fill via Web UI). Secrets (gh_token, webhook URLs) are preserved in plaintext, matching how the config table stores them.

The `repo` section is populated from the `repositories`/`github_owners` tables so the tracker's reconcile pass does not garbage-collect the migrated checkpoints on first run. Run the migration **before** the first scheduled `progress run`.

## Reverse Proxy

To deploy behind an external reverse proxy, forward traffic to port `5000`:

```caddyfile
progress.example.com {
    reverse_proxy localhost:5000
}
```

If you serve Progress under a public URL, set `core.web.base_url` (via the Web UI or config API) so oversized reports can link back to the full report.

## Building the Image

```bash
uv run python docker/build.py                                        # build for the build host's platform, load as progress:main
uv run python docker/build.py --push                                 # build + push as 192.168.5.200:5001/progress:main
uv run python docker/build.py --push --registry registry.local:5000  # build + push to another registry (a namespace may follow the host)
uv run python docker/build.py --tags v1.0.0 20260813                # additional tags (main always included, duplicates removed)
uv run python docker/build.py --no-cache                            # full rebuild, no layer reuse
```

- **Host platform only**: the script runs the native `docker build`, so the image matches the build host's architecture — run it on an amd64 host, the architecture both deployment hosts use. `release.yml` builds the published multi-arch images on its own runners.
- **Tags**: `main` is always included (the rolling internal tag); `--tags` appends more, duplicates removed. Without `--push` the names carry no registry prefix.
- **Version string**: every build passes the output of `git describe --tags --always` at the repository root, verbatim, as the `VERSION` build arg, and the runtime reports it as `build` at `/api/v1/version`. A checkout that is not a repository or has no commits fails the build instead of baking a placeholder.
- **Clean trees only**: the build refuses when `git status --porcelain=v1 --untracked-files=all` prints anything and names the files in the refusal; commit or stash, then rerun.
- `--push` first loads the image into the local daemon under registry-prefixed tags and then pushes each tag. A failed push stops there and leaves the built image in the daemon, so rerunning pushes the missing tags without rebuilding.
- CI does **not** use this script — GitHub Actions builds with the official `docker/login-action` + `docker/metadata-action` + `docker/build-push-action` (see `release.yml`).
- Third-party binaries (Caddy, s6-overlay) are downloaded with mandatory SHA checksum verification.
- Run `uv run python docker/build.py --help` for the full list of options.

## Ansible Automation

An automated deployment playbook lives in `devops/ansible/`. It creates `data/`, renders `config.toml` and `docker-compose.yml` from templates, starts the stack with `docker compose up --wait`, and verifies the deployed build. It needs `community.docker` 3.8.0 or later on the controller and the Docker Compose plugin 2.18.0 or later on each host. Works from the project root **and** from `devops/ansible/` — the root `ansible.cfg` plus a directory-local one both point at the same files.

Secrets are encrypted as individual `!vault` variables, split per environment in `devops/ansible/group_vars/<env>/vault.yml` (auto-loaded by group). Each environment has its own vault password in the **avpm keyring** — `progress-prod` guards the `prod` group (`fn`), `progress-test` guards the `staging` group (`hs1`) — wired via `vault_identity_list = progress-test@~/.local/bin/avpm-client, progress-prod@~/.local/bin/avpm-client` in `ansible.cfg` (ansible calls the avpm client script as `avpm --vault-id <label>`; the matching password is tried first, then the rest in order). Encrypt a value with:

```bash
ansible-vault encrypt_string --vault-id progress-test@~/.local/bin/avpm-client \
  --stdin-name <name> >> devops/ansible/group_vars/staging/vault.yml
```

Run `avpm unlock` once per session; the agent doing the deploy will tell you if it is missing. Manage the per-variable vault blocks with `uv run python scripts/vault.py` (`set` / `get` / `list` / `check` / `remove`); `check` decrypt-validates every variable of every environment under exactly its own vault-id, without printing values.

```bash
ansible-playbook devops/ansible/main.yml                             # deploy staging (hs1) — default
ansible-playbook devops/ansible/main.yml -e target=prod              # deploy production (fn)
ansible-playbook devops/ansible/main.yml -e verify_build=no          # deploy without the build gate
```

**Data directory ownership**: the rendered Compose file maps the container to the deploy user — `user:` is the uid and gid Ansible connects as — and the playbook creates `data/` as that same user before the first start, so the container owns what it mounts and no task ever changes the ownership of existing data. A deploy needs no sudo. An instance deployed before this model has `data/` owned by the image's own uid (`100:101`); the playbook does not convert it, and the container cannot open a database it does not own — it fails its healthcheck instead of degrading the data. Hand such a directory over once, as an administrator, with the container stopped: `sudo chown -R <deploy user> data`, then deploy.

**Post-deploy verification**: `docker compose up --wait` holds the task until the container's healthcheck passes — `/readyz`, the app up and the database reachable. The playbook then runs the `verify_build` module (`devops/ansible/library/verify_build.py`) on the host: it reads `build` from `/api/v1/version` and compares it with the output of `git describe --tags --always` on the deploying checkout, the command the image was built with. A mismatch fails the playbook: a running container is not proof the new image is live.

Staging (`hs1`, amd64) pulls the rolling `:main` tag from the in-network registry at `192.168.5.200:5001` (hosted on the fn machine itself). `target` accepts only `staging` (the default) and `prod`; any other value fails the playbook before a host is contacted. Shipping a new build for staging validation:

```bash
uv run python docker/build.py --push                   # 1. build + push :main
ansible-playbook devops/ansible/main.yml               # 2. deploy + verify on hs1
```

Production (`fn`) runs the same two commands with `-e target=prod` — a deliberate step taken only after the build has passed acceptance on staging. Publishing a newer `:main` for another staging cycle does not touch the running `fn` container; it changes only on the next explicit prod deploy.

Inventory: `staging` group = `hs1` (validation, amd64; it also hosts the observability platform — see `devops/ansible/hosts.yml`); `prod` group = `fn` (production). External users replace `group_vars/` and `host_vars/` (including the per-environment `vault.yml` files) with their own values.

After each upgrade, verify the DB auto-migration succeeded — startup migrations never crash on schema errors (they log a `migration_failed` metric and degrade), so check `data/observability/metrics.jsonl` and `data/logs/progress.log` rather than relying on the container being up.
