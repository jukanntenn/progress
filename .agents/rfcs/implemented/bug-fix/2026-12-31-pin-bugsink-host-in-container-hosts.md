# RFC: The container resolves the Bugsink LAN name from its own hosts file

Status: implemented

English | [中文](2026-12-31-pin-bugsink-host-in-container-hosts.zh.md)

## Problem

The Bugsink DSN in both environments names the host `bugsink.lan.bytehome.fun` (192.168.5.50, on the same LAN as both deployment hosts), but neither host runs a local resolver: `/etc/resolv.conf` carries only the public `114.114.114.114`, and the container inherits it through Docker's embedded DNS (`127.0.0.11`). Every error report therefore depended on a public answer for an address on the container's own network. When that resolver failed — the `EAI_AGAIN` in the production log during a config save, retried by urllib3 — the save stretched to 11.7 s, and the dependency stayed for every envelope sent from a Celeron J3160 that has no business asking the internet where its own neighbour is. The deploy template carried no `extra_hosts`, so the container's `/etc/hosts` held only Docker's defaults.

## Decision

`progress_extra_hosts`, a plain list in `group_vars/<env>/env.yml`, holds `host:ip` entries; the compose template renders them as `extra_hosts`, which Docker writes into the container's `/etc/hosts`, and glibc consults that file before any DNS query, so the name is answered on the host itself. Both environments pin `bugsink.lan.bytehome.fun:192.168.5.50` — the address the public record already returns, so nothing else changes. The block is guarded like the observability ones: an environment without the variable renders exactly the file it rendered before. The runbook ([`observability-deploy.md`](../../../../docs/observability-deploy.md), §2.2) documents the variable, and a troubleshooting row tells an operator how to recognize a deployed compose file that predates the pin.

## Verification

`tests/unit/test_deploy_template.py` renders the template with and without `progress_extra_hosts` and the observability variables and checks that the YAML parses, with `extra_hosts` present only when configured. The compose file rendered for the staging variables passes `docker compose config`. A read-only check on both hosts confirmed the starting point: the container resolved the name through `127.0.0.11` towards `114.114.114.114` and its `ExtraHosts` was empty.

## Alternatives considered

**Point the container at a LAN resolver through `dns:`.** It lost: no LAN resolver exists on this network — the hosts themselves use only the public one — so it would mean standing one up for a single name.

**Put the address into the DSN.** It lost: the DSN is a vault secret in both environments, so it would be a secret rotation per environment to encode an address, where a plain inventory value pins the name without touching the secret.

**Keep the public record as the only source.** It lost: that is the state that produced the 11.7 s save; a LAN address that waits on a public resolver fails on every hiccup of that resolver.

## Consequences

Error reporting no longer depends on public DNS. If Bugsink moves, the two `env.yml` files carry the new address; until they do, the name resolves to the pinned one, so the trade is a silent public dependency for an explicit local value. The change reaches a host with its next deploy, and `docker exec progress grep bugsink /etc/hosts` shows the entry once it has.
