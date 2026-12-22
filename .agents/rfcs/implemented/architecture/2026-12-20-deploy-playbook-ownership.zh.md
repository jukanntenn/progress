# RFC: 部署 playbook 校验请求、让容器以部署用户身份运行、把健康交给 Compose

Status: implemented

[English](2026-12-20-deploy-playbook-ownership.md) | 中文

## Problem

`devops/ansible/main.yml` 带着三处修补，每一处都对准症状。一个前置任务在 `home`、`host_port`、`health_url` 或 `cron` 仍为 `__FILL_ME__` 哨兵值时拒绝部署——那是一次性的引导辅助，其全部取值早已填好，且只覆盖四个变量——而真正的调用风险始终敞开：拼错的 `-e target=` 匹配不到任何主机，Ansible 报告 "no hosts matched" 并以 0 退出，于是一次生产部署被跳过，却报告成功。bind mount 的数据目录上的 `mode: a+rwX` 让镜像内固定的非 root 用户能写入一个属于部署用户的目录，因为部署用户无法 `chown`；它使这个存放 SQLite 数据库及其含凭据的 `config` 表的目录对主机上的每个用户可写，且不触及任何既有文件。部署后校验在控制机上运行 `scripts/check_deploy.py`：它重复实现了 Compose 本已提供的就绪等待，并且由 `health_url` 指向目标——那是 `ansible_host` 与 `host_port` 的手抄衍生值。

在第二处修补之下，是两个身份在同一个目录上相遇：playbook 以部署用户的身份创建 `data/`，镜像却以它自己的 uid 运行，而自托管文档要求读者把数据 `chown` 给这个 uid。

## Decision

**playbook 校验的是请求，不是仓库。** 在 `localhost` 上运行的第一个 play 断言 `target` 为 `staging`（默认）或 `prod`；其他任何值都会在接触主机之前失败。playbook 不带占位符前置任务，也没有哨兵门禁替代它——没有任何东西会产生该哨兵，而未定义的变量本就在首次使用处失败，早于任何任务改动主机。

**容器以部署用户身份运行，数据归该用户所有。** 渲染出的 Compose 文件把 `user:` 设为 `ansible_user_uid:ansible_user_gid`——即 Ansible 连接所用的身份——而 playbook 的第一个任务就以该用户创建应用路径与 `data_path`，因此在 Docker 第一次看到这个目录之前，它就已存在并属于容器；由 Docker 代为创建的目录属于 root。没有任何部署任务改动数据的归属或权限，也无需 sudo。`data_path` 若属于另一个 uid，playbook 在写入任何文件之前停下并指明交接做法，因为在它之上部署会用一个永远不会健康的容器替换正在运行的容器。镜像保持与 uid 无关：`docker/Dockerfile` 仍为没有映射的运行创建 `progress`，显式声明 `HOME`（Docker 会把没有 passwd 条目的 uid 的 HOME 设为 `/`），并让 `/home/progress` 对任意 uid 可写，因为 `docker/s6/cont-init.d/02-ssh.sh` 每次启动都写 `$HOME/.ssh` 与 `.gitconfig`。自托管配方（`docker/docker-compose.yml`、README、部署指南）以 `user: "${PUID:-1000}:${PGID:-1000}"` 承载同一契约——这正是 `specs/redesign/14-docker.md` 在其 Compose 加固示例中画出的映射。属于另一个 uid 的数据由管理员在 playbook 之外一次性交接：停止容器，`sudo chown -R <uid:gid> data`。

**Compose 掌管健康；一个模块掌管构建门禁。** `community.docker.docker_compose_v2` 以 `wait: true` 和 `wait_timeout: 180` 运行，渲染出的 healthcheck 探测 `/readyz`，因此只有应用已起且数据库有应答时 `docker compose up --wait` 才返回。随后 playbook 在主机上调用 `verify_build`（`devops/ansible/library/verify_build.py`）：它通过 `ansible.module_utils.urls.fetch_url` 读取 `/api/v1/version` 的 `build`，值不等于期望构建即失败。URL 由 `ansible_host` 与 `host_port` 推导；期望构建是 `lookup('ansible.builtin.pipe', 'git describe --tags --always')`，Ansible 以 playbook 所在目录作为它的工作目录运行。不存在控制机侧的校验脚本。

## Verification

- `ansible-playbook devops/ansible/main.yml -e target=prd` 在第一个 play 以退出码 2 失败；本次变更之前的 playbook 以 0 退出并输出 "no hosts matched"。
- 对 localhost 以 check 模式运行时，playbook 在 `data_path` 属于 uid 100 时以退出码 2 停下——"is owned by uid 100 but the container runs as 1000:1000 … hand it over once: sudo chown -R 1000:1000 …"——且没有运行任何模板任务；目录属于连接用户时则通过这道守卫。首次部署在 check 模式下目录尚未被创建，守卫被跳过。
- 以改动后的 `Dockerfile` 构建，镜像以 `--user 1000:1000`（一个没有 passwd 条目的 uid）运行时上报 `HOME=/home/progress`，且可写。
- 以 uid 1000 运行在属于该用户的 `./data` 之上，`docker compose up --wait` 对 README 的加固配方（`read_only`、`cap_drop: ALL`、`no-new-privileges`、带 `uid=` 与 `gid=` 的 `/run` 和 `/home/progress` tmpfs）、`docker/docker-compose.yml`、部署指南的配方，以及以 `container_user: "1000:1000"` 渲染的 Ansible 模板均达到 `healthy`；`data/` 下的每个文件都以 `1000:1000` 创建。
- `./data` 缺失时，Docker 以 `0:0` 创建它，容器以 `unable to open database file` 失败。`./data` 属于 `100:101` 而容器映射为 `1000:1000` 时，`up --wait` 以 1 退出，`data/` 下的每个属主与权限保持不变。
- 经 Ansible 对本地容器运行，`verify_build` 模块在构建匹配时报告 `changed: false`，在构建不同时以 2 退出并报 `build mismatch`，在无人监听时以 2 退出并报 `version endpoint unreachable`。
- playbook 尚未带着本次变更在任何主机上运行过；首次 staging 部署负责该项验证。

## Alternatives considered

**`become: true` 配合 `ansible.builtin.file` 设置属主、属组与权限。** 落选：Ansible 的 become 以 root 身份运行模块代码，因此需要覆盖整个模块的免密 sudo，而两台主机上的部署用户执行 `sudo -n true` 都报 "a password is required"。

**用命名卷取代 bind mount。** 落选：归属由 Docker 配置，但数据离开 `~/docker/progress/data`（在 `fn` 上即 `/vol1/1000/docker/progress/data`），每台主机都需要一次性迁移，而且运维者只能经 Docker 读取自己的数据。

**固定的镜像身份，每次部署都交接数据目录。** 落选：把镜像用户固定为 uid 100、gid 101 使该身份成为契约，但固定的 uid 正是错配的成因——部署用户和每一位自托管者都得把数据 `chown` 给它。每次 `up` 之前用一次性的 root 容器执行 `chown -Rc`，是在修补部署本不拥有的数据，需要 `community.docker` 3.13.0，还让 `chown 100:101 ./data` 留在自托管文档里。

**在挂载目录上使用 s6-overlay 的 `fix-attrs`。** 落选：上游已弃用它并建议交由容器管理器处理，而且它仍然是镜像在改动所挂载内容的归属。

**为 `verify_build` 编写单元与组件测试。** 落选：`ansible.module_utils` 不是项目依赖，因此每项测试都要给它想要证明的模块打桩；经 Ansible 对容器运行真实模块，锻炼的才是交付的代码。

**为占位符哨兵设静态门禁。** 落选：该哨兵是为某一次首次部署手工维护的辅助，不是任何工具会产出的约定；针对它的门禁守不住任何可能复发的问题。

**保留手工枚举的运行时检查。** 落选：一份变量名清单会与它所描述的 inventory 漂移，而且它在仓库内容早已固定的时刻去校验仓库内容。

**`ansible.builtin.uri` 加 `ansible.builtin.assert`。** 落选：一项检查被拆成取数、比较和跨任务的重试接线；而模块是一个任务、一条失败信息。

**把模块放进 role 的 `library/` 目录或仓库内 collection。** 落选：该模块只有一个使用者，而 Ansible 文档把供选定 playbook 使用的独立模块放在它旁边的 `library/` 目录。

**用 `/healthz` 作部署门禁。** 落选：它只能证明 Caddy 与 FastAPI 在运行，而 `/api/v1/version` 不触碰数据库，数据库不可达的实例会通过。

**经 `delegate_to: localhost` 从控制机校验。** 落选：它需要一个手写的、控制机可达的地址——即 `health_url` 这个漂移点；在主机上，地址由 inventory 推导。

## Consequences

- 部署不改动任何归属，也无需 sudo：以部署用户创建路径，渲染两个文件，启动整个栈，并校验构建。
- 容器的 uid 因主机而异（`hs1` 上是 `1000:1000`，`fn` 上是 `1000:1001`），因此镜像必须保持与 uid 无关：任何预设 `progress` 的 passwd 条目的东西——属于它的 `$HOME`、钉在其 uid 上的文件——在 `user:` 之下都会失效。
- 在本模型之前部署的 `data/` 属于 `100:101`，权限被 `a+rwX` 那次修补放宽：两台主机上目录都是 `0777`，`hs1` 上有 30,392 个条目、`fn` 上有 4 个对组或其他用户可写。playbook 拒绝在它之上部署；一次性交接是在容器停止时执行 `sudo chown -R <uid:gid> data`，这也是 `chmod 700 data` 并去掉组与其他用户写权限位的时机。
- 控制机需要 `community.docker` 3.8.0 及以上，每台主机需要 Compose 插件 2.18.0 及以上。
- ruff、ty 与 deptry 对 `devops/ansible/library/` 带有按路径限定的豁免，因为 `ansible.module_utils` 不是项目依赖。
- [两级部署](2026-10-03-two-tier-deployments-staging-oect-production-fn.zh.md) 保留其层级、默认值与 vault 标签；本 RFC 只取代其中"未填配置时快速失败"一段。[git-describe 镜像构建](../process/2026-12-20-git-describe-image-builds.zh.md) 保留版本契约；`verify_build` 模块是其部署校验所指的使用者。
