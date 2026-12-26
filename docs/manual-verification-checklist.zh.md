# 手工验证清单

[English](manual-verification-checklist.md) | 中文

对 Progress 实例的人工可执行冒烟测试：启动、认证、配置、报告、组合与通知。请按顺序执行各节——后面的节依赖前面的节建立的状态。需要真实凭据的路径（GitHub token、AI（人工智能）提供商、Miniflux、SMTP）在此没有手工步骤：由 `tests/e2e/<integration>/` 下的 e2e 套件钉住（见 [testing.zh.md](testing.zh.md)）。

## 0. 准备

使用一次性的 state home，确保你真实的 `data/` 不被触碰。`progress run` 与 `progress serve` 从配置文件读取基础设施设置——CLI 默认指向 `./config.toml`，文件缺失即拒绝启动——因此下文每条命令都指向同一个单行文件。`PROGRESS_STATE_HOME` 覆盖文件里的 `state_home`，所以状态落在一次性目录里；其余一切以代码默认值启动。

```bash
export PROGRESS_STATE_HOME=/tmp/progress-verify
mkdir -p "$PROGRESS_STATE_HOME"
printf 'state_home = "data"\n' > "$PROGRESS_STATE_HOME/config.toml"
uv run progress run -c "$PROGRESS_STATE_HOME/config.toml"
```

**预期**：退出码 0，且日志点名每一项降级而非将其隐藏：

```text
bugsink dsn empty; error reporting disabled
auth.secret_key was empty; generated a random key and persisted it to the DB config
github.gh_token not set; release tracking and owner discovery disabled (zero-config)
v2ex integration disabled: interest_profile empty
created initial admin user 'admin' with a randomly generated password: <password>
run completed: exit_code=0
```

记下 `<password>`：它只在首次启动时记录一次。`$PROGRESS_STATE_HOME` 现在包含 `progress.db`、`logs/`、`observability/` 与 `repos/`。

## 1. API 与认证

启动服务器，并在本清单余下部分保持运行：

```bash
uv run progress serve --port 8000 -c "$PROGRESS_STATE_HOME/config.toml"
```

| 请求 | 预期 |
|---|---|
| `GET /healthz` | `{"status":"ok"}` |
| `GET /readyz` | `{"status":"ok","database":"ok"}` |
| `GET /api/v1/version` | `name`、`version`、`build` |
| `GET /api/v1/reports`（无 token） | `401`——`Not authenticated` |

用记下的密码登录，并演练 token 对：

```bash
curl -s -X POST localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<password>"}'    # → access_token + refresh_token
curl -s -X POST localhost:8000/api/v1/auth/refresh -H 'Content-Type: application/json' \
  -d '{"refresh_token":"<refresh_token>"}'             # → a new pair
curl -s localhost:8000/api/v1/auth/me -H "Authorization: Bearer <access_token>"
```

`GET /api/v1/auth/me` 返回该用户，且 `is_superuser: true`。用户管理用 `progress users ...`（[users.zh.md](users.zh.md)）：

```bash
uv run progress users list -c "$PROGRESS_STATE_HOME/config.toml"                                # 1 admin yes yes
uv run progress users create bob --password <password> -c "$PROGRESS_STATE_HOME/config.toml"  # Created user 'bob' (superuser=False)
```

列表依次打印 `id`、用户名、active 与 superuser。

## 2. 配置

以下请求均携带 `Authorization: Bearer <access_token>`。

- `GET /api/v1/config` → `{"core": {...}, "plugins": {...}}`。secret 在此为**明文**（Web UI 才做遮蔽）；内部字段不出现——`core.auth` 列出 `enabled`、`initial_admin_username` 与 token 有效期，绝无 `secret_key` 或 `initial_admin_password`。
- `PUT /api/v1/config/core` 接收 `data` 信封内的整节并**替换整节**——载荷 `{"data":{"timezone":"UTC"}}` 会把其余每个 `core` 字段重置为默认值。务必发送完整分区；见 [config.zh.md](config.zh.md)。
- `PUT` 带未知键 → `422` 且数据库保持原状；`PUT /api/v1/config/<unknown-section>` → `404`。
- `POST /api/v1/config/reload` → `{"status":"ok","section":"core"}`。

**验证（数据库）**：`sqlite3 "$PROGRESS_STATE_HOME/progress.db" "SELECT section FROM config;"` 列出 `core`，以及每个已存有设置的集成各一行。

## 3. 报告与 RSS

在尚无报告的实例上：

- `GET /api/v1/reports?page=1` → `{"items":[],"page":1,"page_size":20,"total":0,"has_next":false}`。`page_size` 默认 20；超过允许上限的值以 `422` 拒绝，而非截断。
- `GET /api/v1/reports/999999` → `404`。
- `GET /api/v1/rss` → RSS 2.0 `<rss>` 文档，无需 token。

## 4. 组合

```bash
uv run progress inspect -c "$PROGRESS_STATE_HOME/config.toml"              # one line per row; every row must read "active"
uv run progress --dump-config --config "$PROGRESS_STATE_HOME/config.toml"  # the composed rows with their inject lists
```

`inspect` 在行卡住时显性失败。`--dump-config` 是全局选项，因此要用长形式 `--config`；它以 `# effective composition (expressions unevaluated)` 开头，按 `<id> name=<name> inject=[...] disabled=false` 逐行列出行，不注入任何依赖的行显示为 `inject=[-]`。

## 5. 通知

默认配置自带一个启用的 `console` 通道。发送测试通知：

```bash
curl -s -X POST localhost:8000/api/v1/config/notifications/test -H "Authorization: Bearer <access_token>"
```

**预期**：`{"results":[{"channel":"console","ok":true,"error":null}],"summary":"ok"}`，且服务器日志出现一行 `notification sent: event=test channel=console`。该端点限速为每分钟 3 次。Feishu 与 email 通道需要真实的 webhook / SMTP 服务器，此处不覆盖。

## 清理

```bash
rm -rf /tmp/progress-verify
```

## 通过 / 失败汇总

| 区域 | 步骤 | 关键通过信号 |
|---|---|---|
| 首次启动 | 0 | 退出码 0；每项降级都在日志中点名；管理员密码只记录一次 |
| API 与认证 | 1 | 探针 `ok`；未认证 `401`；登录、refresh、`me` 成功 |
| 配置 | 2 | 整节替换；`422`/`404` 拒绝后数据库保持原状；reload `ok` |
| 报告与 RSS | 3 | 分页列表形状；未知 id `404`；RSS XML |
| 组合 | 4 | 每一行 `active` |
| 通知 | 5 | console 通道 `ok:true` |

当观察结果与**预期**不符时，该步骤**失败**；保留命令输出与服务器日志以便排查。
