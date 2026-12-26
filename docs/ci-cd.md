# CI / CD

English | [中文](ci-cd.zh.md)

GitHub Actions workflows under `.github/workflows/`:

- `ci.yml` — lint (ruff), type-check (ty), tests (unit/component/e2e, feed e2e included via Docker compose), frontend (lint/typecheck/test/build), drift checks (`scripts/check_drift.py`), documentation gates (the `hdsh` group), Docker build smoke. Runs on every push to `main` and every PR.
- `codeql.yml` — CodeQL security analysis (Python).
- `security.yml` — Bandit SAST (Python), with findings exported as SARIF.
- `release.yml` — multi-arch Docker image to GHCR **and Docker Hub** on `v*` tags (official login/metadata/build-push actions, native amd64+arm64 runners) + GitHub Release.
- `e2e.yml` — Playwright browser e2e against the production container; a PR fires it when `src/`, `web/src/`, `web/package.json`, `web/pnpm-lock.yaml`, `docker/Dockerfile`, `docker/Caddyfile`, `docker/docker-compose.local.yml`, or `web/e2e/` change (docs-only edits do not trigger it); also manual via `workflow_dispatch`.
- `issue-policy.yml` — hdsh Issue/PR policy enforcement on PR events.
- `issue-lifecycle.yml` — hdsh issue lifecycle management on issue events.

Local parity: the drift and documentation steps run the exact commands available locally — `uv run python scripts/check_drift.py` and the `hdsh` gates — so a green local run predicts a green CI run.
