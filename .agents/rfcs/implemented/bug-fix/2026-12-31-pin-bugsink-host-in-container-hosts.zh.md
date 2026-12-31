# RFC: The container resolves the Bugsink LAN name from its own hosts file

Status: implemented

[English](2026-12-31-pin-bugsink-host-in-container-hosts.md) | 中文

## Problem

两套环境的 Bugsink DSN 都以主机名 `bugsink.lan.bytehome.fun` 指向服务（192.168.5.50，与两台部署主机同处一个局域网），但两台主机都没有本地解析器：`/etc/resolv.conf` 里只有公网的 `114.114.114.114`，容器又经 Docker 内置 DNS（`127.0.0.11`）继承了它。于是每一份错误报告都依赖公网来回答一个与容器同网段的地址。当那台解析器失败时——生产日志里一次配置保存期间的 `EAI_AGAIN`，被 urllib3 重试——那次保存拖到 11.7 s；而这份依赖对每一封从 Celeron J3160 发出的信封都在，这台机器本不该去问互联网自己的邻居住在哪里。部署模板里没有 `extra_hosts`，容器的 `/etc/hosts` 只有 Docker 的默认条目。

## Decision

`progress_extra_hosts` 是 `group_vars/<env>/env.yml` 里的一个明文列表，存放 `host:ip` 条目；compose 模板把它渲染成 `extra_hosts`，Docker 会写进容器的 `/etc/hosts`，而 glibc 在任何 DNS 查询之前先查这个文件，名字因此在主机本地就得到回答。两套环境都钉住 `bugsink.lan.bytehome.fun:192.168.5.50`——这正是公网记录本来返回的地址，其他一切不变。该配置块与可观测性配置块一样带守卫：没有这个变量的环境渲染出的文件与之前完全相同。Runbook（[`observability-deploy.zh.md`](../../../../docs/observability-deploy.zh.md) §2.2）记录了这个变量，故障排查表里也有一行告诉运维如何识别部署于钉定之前的 compose 文件。

## Verification

`tests/unit/test_deploy_template.py` 在带与不带 `progress_extra_hosts` 及可观测性变量的情况下渲染模板，检查 YAML 可解析，且 `extra_hosts` 只在配置了时出现。用 staging 变量渲染出的 compose 文件通过 `docker compose config`。在两台主机上的只读检查确认了起点：容器经 `127.0.0.11` 转向 `114.114.114.114` 解析该名字，`ExtraHosts` 为空。

## Alternatives considered

**通过 `dns:` 把容器指向局域网解析器。** 落选：这个网络里没有局域网解析器——主机自己只配了公网那台——为一个名字专门搭一台并不值得。

**把地址写进 DSN。** 落选：DSN 在两套环境里都是 vault secret，等于要为编码一个地址而在每套环境轮换一次 secret，而一个明文 inventory 值就能钉住名字且不碰 secret。

**继续只以公网记录为来源。** 落选：那正是产生 11.7 s 保存的状态；一个要等公网解析器的局域网地址，会在那台解析器的每次抖动上失败。

## Consequences

错误上报不再依赖公网 DNS。如果 Bugsink 搬家，两个 `env.yml` 文件带上新地址即可；在那之前，名字解析到钉住的地址，所以这是一次用显式的本地值换掉沉默的公网依赖。改动随各主机的下一次部署生效，生效后 `docker exec progress grep bugsink /etc/hosts` 能看到该条目。
