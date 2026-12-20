# RFC: The deploy playbook validates its request, lets Docker hand over the data directory, and leaves health to Compose

Status: implemented

English | [中文](2026-12-20-deploy-playbook-ownership.zh.md)

## Problem

`devops/ansible/main.yml` carried three repairs, each aimed at a symptom. A pre-task refused to deploy while `home`, `host_port`, `health_url`, or `cron` held the `__FILL_ME__` sentinel — a one-time bootstrap aid whose every value was already filled, covering four variables — while the real invocation hazard stayed open: a misspelled `-e target=` matches no host, Ansible reports "no hosts matched" and exits 0, so a production deploy is skipped while reporting success. `mode: a+rwX` on the bind-mounted data directory let the image's fixed non-root user write a directory owned by the deploy user, because the deploy users cannot `chown`; it left the directory holding the SQLite database and its credential-bearing `config` table writable by every user on the host and touched no pre-existing file. Post-deploy verification ran `scripts/check_deploy.py` on the controller: it re-implemented the readiness wait Compose already provides and was aimed by `health_url`, a hand-copied derivative of `ansible_host` and `host_port`.

## Decision

**The playbook validates the request, not the repository.** A first play on `localhost` asserts that `target` is `staging` (the default) or `prod`; any other value fails before a host is contacted. The playbook carries no placeholder pre-task and no sentinel gate stands in for one — nothing produces the sentinel, and an undefined variable already fails at its first use, before any task changes a host.

**Docker hands the data directory to the container user.** After the templates render, `community.docker.docker_compose_v2_run` starts a one-off root container of the same Compose service and runs `chown -Rc progress:progress /app/data && chmod -c 700 /app/data`; `cleanup: true` removes the container and `changed_when` reads the busybox `-c` output, so the task reports a change only when it corrected something. The image resolves `progress` from its own `/etc/passwd`; `docker/Dockerfile` pins that user to uid 100 and gid 101, so the identity the README and the self-hoster quick start name is a contract rather than busybox's allocation.

**Compose owns health; a module owns the build gate.** `community.docker.docker_compose_v2` runs with `wait: true` and `wait_timeout: 180`, and the rendered healthcheck probes `/readyz`, so `docker compose up --wait` returns only when the app is up and the database answers. The playbook then calls `verify_build` (`devops/ansible/library/verify_build.py`) on the host: it reads `build` from `/api/v1/version` through `ansible.module_utils.urls.fetch_url` and fails unless the value equals the expected build. The URL derives from `ansible_host` and `host_port`; the expected build is `lookup('ansible.builtin.pipe', 'git describe --tags --always')`, which Ansible runs with the playbook directory as its working directory. No controller-side check script exists.

## Verification

- `ansible-playbook devops/ansible/main.yml -e target=prd` exits 2 in the first play; the playbook before this change exited 0 with "no hosts matched".
- `tests/unit/ansible/test_verify_build.py` covers the module's verdicts, the endpoint it queries, its argument spec, and its check-mode support; `tests/component/test_verify_build.py` feeds it the live `/api/v1/version` response. Both load the module with `ansible.module_utils` stubbed, because ansible-core is not a project dependency.
- Busybox `chown -c` and `chmod -c` print only actual changes, checked inside the image as root.
- The playbook has not been run against a host with this change; the first staging deploy owns that verification.

## Alternatives considered

**`become: true` with `ansible.builtin.file` setting owner, group, and mode.** Lost: Ansible's become runs module code as root, so it needs passwordless sudo for the whole module, and `sudo -n true` reports "a password is required" for the deploy user on both hosts.

**A named volume in place of the bind mount.** Lost: Docker provisions the ownership, but the data leaves `~/docker/progress/data` (`/vol1/1000/docker/progress/data` on `fn`), every host needs a one-time migration, and operators read their data only through Docker.

**Running the container as the deploy user.** Lost: it removes the mismatch at its root, but the image is not uid-agnostic — `docker/s6/cont-init.d/02-ssh.sh` writes `$HOME/.gitconfig` and `.ssh` on every start, and s6-overlay needs a writable `/run` — so it reaches into `docker/Dockerfile`, every Compose template, and the self-hoster documentation.

**A static gate for the placeholder sentinel.** Lost: the sentinel was a hand-maintained aid for one first deploy, not a convention any tool emits; a gate over it would guard nothing that can recur.

**Keeping a hand-enumerated runtime check.** Lost: a list of variable names drifts from the inventory it describes, and it validates repository content at the one moment that content is already fixed.

**`ansible.builtin.uri` followed by `ansible.builtin.assert`.** Lost: one check becomes a fetch, a comparison, and retry wiring spread across tasks; the module is one task with one failure message and is covered by pytest.

**A role's `library/` directory or an in-repo collection for the module.** Lost: the module has one consumer, and the Ansible documentation places a standalone module used by a selected playbook in the `library/` directory beside it.

**`/healthz` as the deploy gate.** Lost: it proves that Caddy and FastAPI run, and `/api/v1/version` does not touch the database, so an instance with an unreachable database would pass.

**Verifying from the controller through `delegate_to: localhost`.** Lost: it needs a controller-reachable address written by hand — the `health_url` drift; on the host the address follows from the inventory.

## Consequences

- The data directory ends up `100:101` with mode `0700`, without a migration: the recursive `chown` covers whatever is already there.
- Each deploy starts one short-lived root container before `up`. The handover task is skipped under `--check`, where the module has no support.
- The playbook names no uid and needs no sudo; the privilege is the Docker access it already requires.
- The controller needs `community.docker` 3.13.0 or later and each host the Compose plugin 2.18.0 or later.
- ruff, ty, and deptry carry path-scoped exemptions for `devops/ansible/library/`, because `ansible.module_utils` is not a project dependency.
- [Two-tier deployments](2026-10-03-two-tier-deployments-staging-oect-production-fn.md) keep their tiers, defaults, and vault labels; this RFC supersedes only their "fails loud on unfilled config" paragraph. [Git-describe image builds](../process/2026-12-20-git-describe-image-builds.md) keep the version contract; the `verify_build` module is the consumer their deploy verification names.
