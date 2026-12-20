# RFC：镜像构建携带已提交工作树的 git describe 串

Status: implemented

[English](2026-12-20-git-describe-image-builds.md) | 中文

## Problem

`docker/build.py` 把 `git rev-parse HEAD` 作为 `GIT_SHA` 构建参数传入，并在 git 失败时回退为字符串 `unknown`，于是一个拷贝出来的目录或零 commit 的检出区都能像仓库一样构建成功，而镜像里没有任何信息说明这一点。脚本从不查看工作树：带着未提交改动构建出的镜像，顶着某个 commit 的 sha 发布，而该 commit 并不是实际构建的内容；部署自动化随后又把这个 sha 与部署检出区的 HEAD 比对——两句话说的都是 commit，却都不涉及双方实际拥有的工作树。

构建还经由 buildx 进行，带着 `--platform`、`--all-platforms`、builder 检查和 QEMU 检查，因此一次跨平台本地推送会在模拟之下产出 arm64 镜像，尽管两台部署主机都是 amd64，而发布流水线在原生 runner 上构建 arm64。registry 别名与从 git remote 推导的 owner，为一个部署只从单个 registry 拉取的工具增添了参数解析。

## Decision

### 版本串就是 git 的原样输出

`docker/build.py` 在仓库根目录运行 `git describe --tags --always`，并把输出不加修改地作为 `VERSION` 构建参数传入。不存在回退字符串：不是仓库的目录，或没有 commit 的仓库，以退出码 2 退出，并带上 describe 自己的报错。`docker/Dockerfile` 声明了 `ARG VERSION=undefined`，因此不传版本的构建——CI 冒烟构建、手动的 `docker build`——上报 `undefined`；`release.yml` 传入被推送的 git tag，即在打了 tag 的 commit 上 describe 的输出。

### 只有干净工作树才能构建

`git status --porcelain=v1 --untracked-files=all` 只要有输出，构建即以退出码 2 拒绝，并附上点名这些文件的 status 行。describe 先运行，因此无法解析的版本以其自身原因失败，而不是被一份脏文件列表掩盖。两道门禁合在一起，使版本串恰好指明所构建的内容：某一个 commit 已提交的工作树。

### 一台构建主机、一个平台，再逐个 tag 推送

脚本运行原生 `docker build`；buildx、builder 检查、QEMU 检查和平台参数均已移除，镜像与构建主机的架构一致——在部署主机上即 amd64。`--push` 为镜像打上带 registry 前缀的 tag，载入本地 daemon，再用 `docker push` 逐个推送，遇到第一个失败即以退出码 1 停止；已构建的镜像留在 daemon 中，因此重试只是一次推送。不带 `--push` 时镜像名不带 registry 前缀。`DEFAULT_REGISTRY` 与 `devops/ansible/group_vars/` 中的 `registry_url` 指向同一个 registry。

### 部署校验运行同一条命令

`devops/ansible/main.yml` 在主机上调用 playbook 同级的 `verify_build` 模块：它把 `/api/v1/version` 的 `build` 字段与部署检出区上 `git describe --tags --always` 的输出比对，该命令由 `ansible.builtin.pipe` lookup 以 playbook 所在目录为工作目录运行（`-e verify_build=no` 跳过比对）。`/api/v1/version` 把该构建参数作为 `build` 上报；`version` 仍是包版本，`build` 在镜像之外读作 `undefined`。

## Testing

`tests/unit/test_build.py` 通过一个伪造的 `subprocess.run` 驱动 `main()`：构建命令的形状、版本构建参数、两种模式下的 tag 命名、门禁顺序与推送顺序，并带一道 autouse 防线，让任何未打桩的 subprocess 调用直接失败。`tests/component/test_build_gates.py` 对真实仓库运行这两道门禁——打了 tag、未打 tag、零 commit、非仓库、已修改、未跟踪与被忽略的文件。`tests/component/test_verify_build.py` 把真实的 `/api/v1/version` 响应喂给 `verify_build` 模块，`TestDockerfileContract` 则钉住脚本与 Dockerfile 共用的 `VERSION` 构建参数名。

## Alternatives considered

**保留 sha，只加干净工作树门禁。** 落选：sha 指明一个 commit，却不指明一个发布版本。`git describe` 带有最近的 tag 及距它的距离，运维者一眼就能读出所部署的镜像，且同一条命令同时服务于构建与校验。

**用 `git describe --dirty` 标记脏构建，而不是拒绝。** 落选：内置旗标忽略未跟踪文件，因此仅有未跟踪文件的脏工作树会被当作干净树构建，并与真正干净的构建共用同一个版本串；只有拒绝才是站得住的门禁。

**把 buildx 固定为 `linux/amd64`。** 落选：在另一种架构的构建主机上固定平台意味着模拟——正是本次改动移除的路径——而原生构建不可能产出没有任何部署主机会运行的镜像。

**CI 也只发布 amd64。** 落选：CI 在原生 GitHub runner 上构建 arm64，发布不付出任何模拟成本，而 GHCR 与 Docker Hub 镜像的外部使用者并不受本项目的部署主机约束。

**让 `version` 承载 describe 串。** 落选：那会丢掉包版本，且在镜像之外该字段只能读作 `undefined`；`build` 把两种身份分开。`build_version` 与 `git_describe` 败给 `build`：前者更长，后者把值背后的命令暴露进了名字。

**保留 registry 别名。** 落选：部署只从一个 registry 拉取，发布用的 registry 由 CI 写入，而一个朴素的 `--registry host[/namespace]` 无需任何解析代码即可覆盖剩余的全部情形。

## Consequences

- 构建要求已提交的检出区：进行中的工作无法以 `:main` 发布，版本串指明镜像构建自哪个 commit。
- 校验指明的是 commit 而不是工作树：构建之后在部署检出区所做的本地改动不影响任何东西。控制机必须停在所构建的 commit 上并已拉取 tag——缺少 tag 时 `--always` 输出缩写 sha，比对会响亮地失败。
- `/api/v1/version` 不再携带 `git_sha`；原本读它的使用者改读 `build`。在本仓库中，这样的使用者只有 `verify_build` 模块。
- 本地构建的镜像为 amd64。[两级部署](../architecture/2026-10-03-two-tier-deployments-staging-oect-production-fn.zh.md) 继续从内网 registry 拉取滚动 `:main` tag，`release.yml` 仍是公开发布多架构镜像的唯一产出方。
- 本地工具不再向 GHCR 或 Docker Hub 推送；发布留在 CI。
