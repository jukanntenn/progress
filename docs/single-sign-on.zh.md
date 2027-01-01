# 单点登录

[English](single-sign-on.md) | 中文

通过 OpenID Connect 身份提供方（Pocket ID、Authentik、Keycloak）并使用提供方自身的凭据登录 Progress（对 Pocket ID 而言是通行密钥）。Progress 是且仅是一个提供方的依赖方。本页涵盖如何启用、每次登录校验什么、提供方身份如何映射为账户，以及登录页可能提示的失败。密码登录与之并行可用（[users.md](users.zh.md)）；相关决策记录在[单点登录 RFC](../.agents/rfcs/implemented/feature/2027-01-01-oidc-single-sign-on.zh.md)。

## 启用

设置 → 核心 → 认证 → **启用单点登录**，卡片内会展开四步配置；点击页面的保存按钮后，以核心配置段的 `auth.oidc` 持久化。

1. **连接身份提供方**：输入其基础地址。Progress 从服务器侧读取 `/.well-known/openid-configuration`，并显示识别到的提供方——Pocket ID 通过其发现文档被识别——或说明该地址不可用的原因。
2. **注册 Progress**：在提供方为 Progress 创建客户端时，把回调地址填入其中。该地址由 `web.base_url` 推导，未设置时取浏览器访问所用的源；对 Pocket ID，卡片会直接链接到客户端创建页面。使用 PKCE 的公开客户端无需密钥。
3. **粘贴客户端 ID**（`client_id`）。`client_secret` 仅机密客户端需要。
4. **登录策略**：`auto_provision`、`link_by_email`、`superuser_groups` 与 `allow_password_login`——见[账户映射](#account-mapping)。

位于 TLS 终结代理之后时，请设置 `web.base_url`，使回调地址和登录 cookie 按公开源构造。当提供方必须登记另一个回调地址时，用 `auth.oidc.redirect_url` 覆盖。这些键同样可以通过 API 或种子文件写入（[config.md](config.zh.md)）。

<a id="what-a-sign-in-verifies"></a>

## 每次登录校验什么

浏览器只负责携带重定向；授权码流程由后端完成。

- **state**：Progress 存储十分钟的一次性记录，并通过登录开始时设置的 HttpOnly cookie 绑定到发起的浏览器。来自其他浏览器的回调或被重放的回调，会在任何交换发生之前被拒绝。
- **颁发者**：发现文档必须声明自己就是所配置的地址；当提供方在回调中回传 `iss` 参数（RFC 9207）时，它必须指向同一颁发者。
- **授权码**：使用从未离开服务器的 PKCE S256 verifier 兑换；配置了客户端密钥时一并使用（`client_secret_basic`）。
- **ID token**：以提供方密钥集校验签名（RS256、PS256、ES256 及其更长变体；绝不接受 `none` 或 HMAC），并校验 `iss`、`aud`、`exp`、`iat` 以及本次登录的 `nonce`。当 token 指向未知密钥时会重新拉取密钥集，因此密钥轮换会在下次登录时被采纳。
- **userinfo 主题**：当提供方发布 userinfo 端点时，其 `sub` 必须与 ID token 一致。

token 绝不出现在 URL 中：回调在 URL 片段中交给 SPA 一个一次性代码，六十秒内有效且仅限发起登录的浏览器，SPA 再将其换取所有登录方式最终都会得到的 JWT 对。发现文档和密钥集按颁发者缓存一小时，登录页从不等待提供方：提供方宕机时本次登录失败并给出明确提示，页面照常渲染。

<a id="account-mapping"></a>

## 账户映射

身份是 `(issuer, sub)` 对；`sub` 不透明且稳定，而用户名和邮箱不是。首次登录按以下顺序确定账户：

1. 已绑定到该身份对的账户——之后每次登录都走这里。
2. 开启 `link_by_email` 时，持有相同邮箱的现有账户——仅当提供方报告 `email_verified: true`。已绑定到其他身份的账户绝不会被重新绑定。
3. 否则，在 `auto_provision` 开启（默认）时创建新账户。用户名取 `preferred_username`，其次邮箱的本地部分，再次为 `user-<sub>`；用户名被占用时追加 `-2`、`-3` 后缀。

在 Pocket ID 的 `EMAILS_VERIFIED` 设置或用户级标记生效之前，它报告 `email_verified: false`；因此在默认配置下，提供方账户与同邮箱的密码账户彼此独立，除非管理员打开该标记；另一条路径是在账户页面显式关联。

每次登录都会用提供方的数据刷新账户的显示名称、头像和邮箱。当 `superuser_groups` 列出提供方分组时，成员资格在每次登录时决定 `is_superuser`，双向生效；为空时 Progress 在登录时绝不改动角色。

通过单点登录创建的账户没有密码，因此密码表单会拒绝它。账户设置允许它在无需当前密码的情况下设置首个密码；已登录的密码账户可以在那里关联其提供方身份；解除关联要求账户有密码可回退。

## 防锁出守卫

只有当单点登录已完整配置，且某个活跃的超级用户已持有提供方身份时，才允许关闭密码登录。任何其他尝试——包括通过 `PUT /api/v1/config/core`——都会被 422 拒绝，配置保持原样。

## 登录页提示的失败

| 失败 | 登录页的 `error` |
|---|---|
| state 未知、已过期，或由其他浏览器提交 | `state_invalid` |
| 交接代码已过期或已使用 | `code_invalid` |
| 开始登录、发现或拉取密钥时提供方不可达 | `provider_unreachable` |
| token 端点拒绝了授权码 | `exchange_failed` |
| ID token 任一项校验失败，或回调指向其他颁发者 | `id_token_invalid` |
| userinfo 不可达或指向其他主题 | `userinfo_failed` |
| 没有匹配的账户且 `auto_provision` 关闭，或两个账户持有该已验证邮箱 | `sign_in_refused` |
| 本地账户已停用 | `account_disabled` |
| 其他任何提供方错误 | `provider_error` |

用户拒绝授权时静默返回登录页。`GET /api/v1/auth/providers` 列出登录页提供的方式；每种结果都会记录为 `progress.auth.oidc.login`、`progress.auth.oidc.linked` 或 `progress.auth.oidc.failed`，附带原因而不含身份数据。

## 退出登录

退出仅结束 Progress 会话。提供方的会话保留，因此下次登录无需再验证通行密钥；共享的身份提供方还服务于其他应用，结束其会话不是 Progress 该做的事。
