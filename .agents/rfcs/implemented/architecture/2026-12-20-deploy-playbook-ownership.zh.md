# RFC: 部署 playbook 校验请求、让 Docker 交接数据目录、把健康交给 Compose

Status: implemented

[English](2026-12-20-deploy-playbook-ownership.md) | 中文

## Problem

`devops/ansible/main.yml` 带着三处修补，每一处都对准症状。一个前置任务在 `home`、`host_port`、`health_url` 或 `cron` 仍为 `__FILL_ME__` 哨兵值时拒绝部署——那是一次性的引导辅助，其全部取值早已填好，且只覆盖四个变量——而真正的调用风险始终敞开：拼错的 `-e target=` 匹配不到任何主机，Ansible 报告 "no hosts matched" 并以 0 退出，于是一次生产部署被跳过，却报告成功。bind mount 的数据目录上的 `mode: a+rwX` 让镜像内固定的非 root 用户能写入一个属于部署用户的目录，因为部署用户无法 `chown`；它使这个存放 SQLite 数据库及其含凭据的 `config` 表的目录对主机上的每个用户可写，且不触及任何既有文件。部署后校验在控制机上运行 `scripts/check_deploy.py`：它重复实现了 Compose 本已提供的就绪等待，并且由 `health_url` 指向目标——那是 `ansible_host` 与 `host_port` 的手抄衍生值。

## Decision

**playbook 校验的是请求，不是仓库。** 在 `localhost` 上运行的第一个 play 断言 `target` 为 `staging`（默认）或 `prod`；其他任何值都会在接触主机之前失败。playbook 不带占位符前置任务，也没有哨兵门禁替代它——没有任何东西会产生该哨兵，而未定义的变量本就在首次使用处失败，早于任何任务改动主机。

**由 Docker 把数据目录交给容器用户。** 模板渲染完成后，`community.docker.docker_compose_v2_run` 以同一 Compose 服务起一个一次性的 root 容器，执行 `chown -Rc progress:progress /app/data && chmod -c 700 /app/data`；`cleanup: true` 移除该容器，`changed_when` 读取 busybox `-c` 的输出，因此任务只在确实修正了内容时才报告变更。镜像用自己的 `/etc/passwd` 解析 `progress`；`docker/Dockerfile` 把该用户固定为 uid 100、gid 101，于是 README 与自托管快速开始所指的身份是一份契约，而不是 busybox 的分配结果。

**Compose 掌管健康；一个模块掌管构建门禁。** `community.docker.docker_compose_v2` 以 `wait: true` 和 `wait_timeout: 180` 运行，渲染出的 healthcheck 探测 `/readyz`，因此只有应用已起且数据库有应答时 `docker compose up --wait` 才返回。随后 playbook 在主机上调用 `verify_build`（`devops/ansible/library/verify_build.py`）：它通过 `ansible.module_utils.urls.fetch_url` 读取 `/api/v1/version` 的 `build`，值不等于期望构建即失败。URL 由 `ansible_host` 与 `host_port` 推导；期望构建是 `lookup('ansible.builtin.pipe', 'git describe --tags --always')`，Ansible 以 playbook 所在目录作为它的工作目录运行。不存在控制机侧的校验脚本。

## Verification

- `ansible-playbook devops/ansible/main.yml -e target=prd` 在第一个 play 以退出码 2 失败；本次变更之前的 playbook 以 0 退出并输出 "no hosts matched"。
- `tests/unit/ansible/test_verify_build.py` 覆盖模块的各种判定、它查询的端点、参数规格与 check-mode 支持；`tests/component/test_verify_build.py` 把真实的 `/api/v1/version` 响应喂给它。两者都在 `ansible.module_utils` 被打桩的前提下加载模块，因为 ansible-core 不是项目依赖。
- busybox 的 `chown -c` 与 `chmod -c` 只输出实际发生的变更，已在镜像内以 root 验证。
- playbook 尚未带着本次变更在任何主机上运行过；首次 staging 部署负责该项验证。

## Alternatives considered

**`become: true` 配合 `ansible.builtin.file` 设置属主、属组与权限。** 落选：Ansible 的 become 以 root 身份运行模块代码，因此需要覆盖整个模块的免密 sudo，而两台主机上的部署用户执行 `sudo -n true` 都报 "a password is required"。

**用命名卷取代 bind mount。** 落选：归属由 Docker 配置，但数据离开 `~/docker/progress/data`（在 `fn` 上即 `/vol1/1000/docker/progress/data`），每台主机都需要一次性迁移，而且运维者只能经 Docker 读取自己的数据。

**让容器以部署用户身份运行。** 落选：它从根上消除身份错配，但镜像并非与 uid 无关——`docker/s6/cont-init.d/02-ssh.sh` 每次启动都写 `$HOME/.gitconfig` 与 `.ssh`，s6-overlay 需要可写的 `/run`——因此要动 `docker/Dockerfile`、每一个 Compose 模板和自托管文档。

**为占位符哨兵设静态门禁。** 落选：该哨兵是为某一次首次部署手工维护的辅助，不是任何工具会产出的约定；针对它的门禁守不住任何可能复发的问题。

**保留手工枚举的运行时检查。** 落选：一份变量名清单会与它所描述的 inventory 漂移，而且它在仓库内容早已固定的时刻去校验仓库内容。

**`ansible.builtin.uri` 加 `ansible.builtin.assert`。** 落选：一项检查被拆成取数、比较和跨任务的重试接线；而模块是一个任务、一条失败信息，并由 pytest 覆盖。

**把模块放进 role 的 `library/` 目录或仓库内 collection。** 落选：该模块只有一个使用者，而 Ansible 文档把供选定 playbook 使用的独立模块放在它旁边的 `library/` 目录。

**用 `/healthz` 作部署门禁。** 落选：它只能证明 Caddy 与 FastAPI 在运行，而 `/api/v1/version` 不触碰数据库，数据库不可达的实例会通过。

**经 `delegate_to: localhost` 从控制机校验。** 落选：它需要一个手写的、控制机可达的地址——即 `health_url` 这个漂移点；在主机上，地址由 inventory 推导。

## Consequences

- 数据目录最终归属 `100:101`、权限 `0700`，且无需迁移：递归的 `chown` 覆盖其中已有的一切。
- 每次部署在 `up` 之前启动一个短命的 root 容器。在 `--check` 下该交接任务被跳过，因为模块在其中没有支持。
- playbook 不写任何 uid，也不需要 sudo；所用特权就是它本就需要的 Docker 访问权。
- 控制机需要 `community.docker` 3.13.0 及以上，每台主机需要 Compose 插件 2.18.0 及以上。
- ruff、ty 与 deptry 对 `devops/ansible/library/` 带有按路径限定的豁免，因为 `ansible.module_utils` 不是项目依赖。
- [两级部署](2026-10-03-two-tier-deployments-staging-oect-production-fn.zh.md) 保留其层级、默认值与 vault 标签；本 RFC 只取代其中"未填配置时快速失败"一段。[git-describe 镜像构建](../process/2026-12-20-git-describe-image-builds.zh.md) 保留版本契约；`verify_build` 模块是其部署校验所指的使用者。
