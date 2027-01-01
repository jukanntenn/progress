# Single sign-on

English | [中文](single-sign-on.zh.md)

Sign in to Progress through an OpenID Connect provider — Pocket ID, Authentik, Keycloak — with the provider's own credentials (for Pocket ID, a passkey). Progress is a relying party of one provider. This page covers enabling it, what every sign-in verifies, how a provider identity becomes an account, and the failures the sign-in page can name. Password sign-in keeps working alongside it ([users.md](users.md)); the decisions are recorded in the [single sign-on RFC](../.agents/rfcs/implemented/feature/2027-01-01-oidc-single-sign-on.md).

## Enable it

Settings → Core → Authentication → **Enable single sign-on** opens a four-step setup inside the card; the page's Save button persists it as `auth.oidc` in the core section.

1. **Connect your provider**: enter its base URL. Progress reads `/.well-known/openid-configuration` from its server side and shows the provider it found — Pocket ID is recognised by its discovery document — or why the address cannot be used.
2. **Register Progress**: copy the redirect URL into the provider when you create a client for Progress. The URL derives from `web.base_url`, else from the origin the browser used; for Pocket ID the card links straight to the client-creation screen. A public client with PKCE needs no secret.
3. **Paste the client ID** (`client_id`). A `client_secret` is only for a confidential client.
4. **Sign-in policy**: `auto_provision`, `link_by_email`, `superuser_groups`, and `allow_password_login` — see [Account mapping](#account-mapping).

Behind a TLS-terminating proxy, set `web.base_url` so the redirect URL and the sign-in cookie are built for the public origin. `auth.oidc.redirect_url` overrides the callback URL when the provider must register a different one. The same keys can be written through the API or the seed file ([config.md](config.md)).

<a id="what-a-sign-in-verifies"></a>

## What a sign-in verifies

The browser only carries redirects; the backend completes the code flow.

- **The state** is a single-use row Progress stores for ten minutes, bound to the browser through an HttpOnly cookie set when the sign-in started. A callback from another browser, or a replayed one, is refused before anything is exchanged.
- **The issuer**: the discovery document must identify itself as the configured address, and when the provider echoes an `iss` parameter into the callback (RFC 9207) it must name the same issuer.
- **The code** is redeemed with a PKCE S256 verifier that never left the server, and with the client secret (`client_secret_basic`) when one is configured.
- **The ID token**: signature against the provider's key set (RS256, PS256, ES256 and their longer variants; never `none` or HMAC), `iss`, `aud`, `exp`, `iat`, and the `nonce` of this sign-in. The key set is refetched when a token names an unknown key, so a rotation is picked up at the next sign-in.
- **The userinfo subject** equals the ID token's `sub` when the provider publishes a userinfo endpoint.

Tokens never travel in a URL: the callback hands the SPA a one-time code in the URL fragment, valid for sixty seconds and only for the browser that started the sign-in, and the SPA swaps it for the JWT pair every sign-in method ends in. Discovery documents and key sets are cached per issuer for an hour, and the sign-in page never waits on the provider: a provider that is down fails the sign-in attempt with a named message, and the page still renders.

<a id="account-mapping"></a>

## Account mapping

The identity is the `(issuer, sub)` pair; `sub` is opaque and stable, usernames and emails are not. A first sign-in resolves the account in this order:

1. The account already bound to that pair — every later sign-in.
2. With `link_by_email` on, an existing account holding the same email — only when the provider reports `email_verified: true`. An account bound to another identity is never re-bound.
3. Otherwise a new account, when `auto_provision` is on (the default). The username is `preferred_username`, else the email's local part, else `user-<sub>`; a taken username gets a `-2`, `-3` suffix.

Pocket ID reports `email_verified: false` until its `EMAILS_VERIFIED` setting or the per-user flag says otherwise, so under its defaults a provider account and a same-email password account stay separate unless an administrator turns the flag on; the other route is explicit linking from the Account page.

Every sign-in refreshes the account's display name, avatar, and email from the provider. When `superuser_groups` lists provider groups, membership decides `is_superuser` on every sign-in, in both directions; when it is empty Progress never changes roles at sign-in.

An account created by single sign-on has no password, so the password form refuses it. Account settings lets it set a first password without a current one, and a signed-in password account can link its provider identity there; unlinking requires a password to fall back on.

## The lockout guard

Password sign-in can be turned off only while single sign-on is fully configured and an active superuser already holds a provider identity. Any other attempt — including through `PUT /api/v1/config/core` — is refused with 422 and the configuration stays as it was.

## Failures the sign-in page names

| Failure | `error` on the sign-in page |
|---|---|
| State unknown, expired, or presented by another browser | `state_invalid` |
| Hand-off code expired or used | `code_invalid` |
| Provider unreachable at start, discovery, or key fetch | `provider_unreachable` |
| Token endpoint rejected the code | `exchange_failed` |
| ID token failed any check, or the callback named another issuer | `id_token_invalid` |
| Userinfo unreachable or naming another subject | `userinfo_failed` |
| No account matches and `auto_provision` is off, or two accounts hold the verified email | `sign_in_refused` |
| The local account is deactivated | `account_disabled` |
| Any other provider error | `provider_error` |

A declined consent returns to the sign-in page without a message. `GET /api/v1/auth/providers` lists the methods the page offers, and every outcome is recorded as `progress.auth.oidc.login`, `progress.auth.oidc.linked`, or `progress.auth.oidc.failed` with a reason and no identity data.

## Logging out

Signing out ends the Progress session only. The provider's session stays, so the next sign-in completes without a passkey prompt; a shared identity provider serves other applications, and ending its session is not Progress's to do.
