# RFC: The deploy playbook validates its request, runs the container as the deploy user, and leaves health to Compose

Status: implemented

English | [中文](2026-12-20-deploy-playbook-ownership.zh.md)

## Problem

`devops/ansible/main.yml` carried three repairs, each aimed at a symptom. A pre-task refused to deploy while `home`, `host_port`, `health_url`, or `cron` held the `__FILL_ME__` sentinel — a one-time bootstrap aid whose every value was already filled, covering four variables — while the real invocation hazard stayed open: a misspelled `-e target=` matches no host, Ansible reports "no hosts matched" and exits 0, so a production deploy is skipped while reporting success. `mode: a+rwX` on the bind-mounted data directory let the image's fixed non-root user write a directory owned by the deploy user, because the deploy users cannot `chown`; it left the directory holding the SQLite database and its credential-bearing `config` table writable by every user on the host and touched no pre-existing file. Post-deploy verification ran `scripts/check_deploy.py` on the controller: it re-implemented the readiness wait Compose already provides and was aimed by `health_url`, a hand-copied derivative of `ansible_host` and `host_port`.

Underneath the second repair, two identities met on one directory: the playbook created `data/` as the deploy user, the image ran under a uid of its own, and the self-hosting documentation told readers to `chown` their data to that uid.

## Decision

**The playbook validates the request, not the repository.** A first play on `localhost` asserts that `target` is `staging` (the default) or `prod`; any other value fails before a host is contacted. The playbook carries no placeholder pre-task and no sentinel gate stands in for one — nothing produces the sentinel, and an undefined variable already fails at its first use, before any task changes a host.

**The container runs as the deploy user, who owns the data.** The rendered Compose file sets `user:` to `ansible_user_uid:ansible_user_gid` — the identity Ansible connects as — and the playbook's first task creates the app path and `data_path` as that user, so the directory exists and belongs to the container before Docker first sees it; a directory Docker has to create belongs to root. No deploy task changes the ownership or the mode of data and none needs sudo. A `data_path` owned by another uid stops the playbook before any file is written, naming the handover, because deploying over it replaces a running container with one that never turns healthy. The image stays uid-agnostic: `docker/Dockerfile` still creates `progress` for runs without a mapping, declares `HOME` explicitly because Docker hands a uid with no passwd entry `/`, and keeps `/home/progress` writable by any uid because `docker/s6/cont-init.d/02-ssh.sh` writes `$HOME/.ssh` and `.gitconfig` on every start. The self-hoster recipes (`docker/docker-compose.yml`, the README, the deployment guide) carry the same contract as `user: "${PUID:-1000}:${PGID:-1000}"` — the mapping `specs/redesign/14-docker.md` draws in its Compose hardening example. Data that belongs to another uid is handed over once by an administrator, outside the playbook: container stopped, `sudo chown -R <uid:gid> data`.

**Compose owns health; a module owns the build gate.** `community.docker.docker_compose_v2` runs with `wait: true` and `wait_timeout: 180`, and the rendered healthcheck probes `/readyz`, so `docker compose up --wait` returns only when the app is up and the database answers. The playbook then calls `verify_build` (`devops/ansible/library/verify_build.py`) on the host: it reads `build` from `/api/v1/version` through `ansible.module_utils.urls.fetch_url` and fails unless the value equals the expected build. The URL derives from `ansible_host` and `host_port`; the expected build is `lookup('ansible.builtin.pipe', 'git describe --tags --always')`, which Ansible runs with the playbook directory as its working directory. No controller-side check script exists.

## Verification

- `ansible-playbook devops/ansible/main.yml -e target=prd` exits 2 in the first play; the playbook before this change exited 0 with "no hosts matched".
- Run in check mode against localhost, the playbook exits 2 on a `data_path` owned by uid 100 — "is owned by uid 100 but the container runs as 1000:1000 … hand it over once: sudo chown -R 1000:1000 …" — with no template task run, and passes the guard when the directory belongs to the connecting user. On a first deploy in check mode, where nothing has created the directory, the guard is skipped.
- Built from the changed `Dockerfile`, the image reports `HOME=/home/progress`, writable, when run as `--user 1000:1000`, a uid with no passwd entry.
- As uid 1000 over a `./data` owned by that uid, `docker compose up --wait` reaches `healthy` for the README's hardened recipe (`read_only`, `cap_drop: ALL`, `no-new-privileges`, tmpfs `/run` and `/home/progress` with `uid=` and `gid=`), for `docker/docker-compose.yml`, for the deployment guide's recipe, and for the Ansible template rendered with `container_user: "1000:1000"`; every file under `data/` is created `1000:1000`.
- With `./data` absent, Docker creates it `0:0` and the container fails with `unable to open database file`. With `./data` owned by `100:101` and the container mapped to `1000:1000`, `up --wait` exits 1 and every owner and mode under `data/` is unchanged.
- Through Ansible, against a local container, the `verify_build` module reports `changed: false` on a matching build, exits 2 with `build mismatch` on another, and exits 2 with `version endpoint unreachable` when nothing listens.
- The playbook has not been run against a host with this change; the first staging deploy owns that verification.

## Alternatives considered

**`become: true` with `ansible.builtin.file` setting owner, group, and mode.** Lost: Ansible's become runs module code as root, so it needs passwordless sudo for the whole module, and `sudo -n true` reports "a password is required" for the deploy user on both hosts.

**A named volume in place of the bind mount.** Lost: Docker provisions the ownership, but the data leaves `~/docker/progress/data` (`/vol1/1000/docker/progress/data` on `fn`), every host needs a one-time migration, and operators read their data only through Docker.

**A fixed image identity, handed the data directory on every deploy.** Lost: pinning the image user to uid 100 and gid 101 makes the identity a contract, but a fixed uid is what causes the mismatch — the deploy user and every self-hoster would have to `chown` their data to it. A one-off root container running `chown -Rc` before every `up` repairs data the deploy does not own, needs `community.docker` 3.13.0, and leaves `chown 100:101 ./data` in the self-hosting documentation.

**s6-overlay `fix-attrs` on the mounted directory.** Lost: upstream deprecates it in favor of the container manager, and it is still the image changing the ownership of what it mounts.

**Unit and component tests for `verify_build`.** Lost: `ansible.module_utils` is not a project dependency, so every test stubs the module it exists to prove; running the real module through Ansible against a container exercises the code that ships.

**A static gate for the placeholder sentinel.** Lost: the sentinel was a hand-maintained aid for one first deploy, not a convention any tool emits; a gate over it would guard nothing that can recur.

**Keeping a hand-enumerated runtime check.** Lost: a list of variable names drifts from the inventory it describes, and it validates repository content at the one moment that content is already fixed.

**`ansible.builtin.uri` followed by `ansible.builtin.assert`.** Lost: one check becomes a fetch, a comparison, and retry wiring spread across tasks; the module is one task with one failure message.

**A role's `library/` directory or an in-repo collection for the module.** Lost: the module has one consumer, and the Ansible documentation places a standalone module used by a selected playbook in the `library/` directory beside it.

**`/healthz` as the deploy gate.** Lost: it proves that Caddy and FastAPI run, and `/api/v1/version` does not touch the database, so an instance with an unreachable database would pass.

**Verifying from the controller through `delegate_to: localhost`.** Lost: it needs a controller-reachable address written by hand — the `health_url` drift; on the host the address follows from the inventory.

## Consequences

- A deploy changes no ownership and needs no sudo: it creates the paths as the deploy user, renders two files, starts the stack, and verifies the build.
- The container's uid differs per host (`1000:1000` on `hs1`, `1000:1001` on `fn`), so the image must stay uid-agnostic: anything that presumes the `progress` passwd entry — a `$HOME` owned by it, a file pinned to its uid — breaks under `user:`.
- `data/` deployed before this model belongs to `100:101`, with modes loosened by the `a+rwX` repair: the directory is `0777` on both hosts, and 30,392 entries on `hs1` and 4 on `fn` are group- or other-writable. The playbook refuses to deploy over it; the one-time handover is `sudo chown -R <uid:gid> data` with the container stopped, and it is the moment to `chmod 700 data` and strip the group and other write bits.
- The controller needs `community.docker` 3.8.0 or later and each host the Compose plugin 2.18.0 or later.
- ruff, ty, and deptry carry path-scoped exemptions for `devops/ansible/library/`, because `ansible.module_utils` is not a project dependency.
- [Two-tier deployments](2026-10-03-two-tier-deployments-staging-oect-production-fn.md) keep their tiers, defaults, and vault labels; this RFC supersedes only their "fails loud on unfilled config" paragraph. [Git-describe image builds](../process/2026-12-20-git-describe-image-builds.md) keep the version contract; the `verify_build` module is the consumer their deploy verification names.
