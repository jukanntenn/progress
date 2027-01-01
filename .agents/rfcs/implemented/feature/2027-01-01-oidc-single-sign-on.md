# RFC: Single sign-on through OpenID Connect

Status: implemented

English | [中文](2027-01-01-oidc-single-sign-on.zh.md)

## Problem

Password sign-in is the only way into the Web UI. A self-hosted deployment whose people already hold accounts in an identity provider it runs itself — Pocket ID with passkeys, Authentik, Keycloak — cannot offer them the one-click sign-in those people get in every other application, so each of them keeps a separate Progress password and the operator has no way to let the provider's own policy (passkeys, hardware keys, the provider's MFA) stand in for one. The configuration surface for closing that gap was also a bare schema form: a generic nested object cannot tell an administrator whether the provider address works, what to register there, or why password sign-in cannot be switched off yet.

## Decision

[The single sign-on page](../../../../docs/single-sign-on.md) is the current-state reference; the paragraphs below record what that page would not re-derive on its own.

**One generic OpenID Connect provider under `auth.oidc`.** Not a Pocket ID adapter: the protocol is the integration, and Pocket ID, Authentik and Keycloak all speak it. Pocket ID 3.1.0 is the provider the flow was verified against end to end; nothing in the code names it beyond recognising its discovery document to label the button and link to its client-creation screen. `enabled` switches it on together with `issuer_url` and `client_id`, and an empty `client_secret` makes Progress a public client that authenticates with PKCE alone. The configured address only locates the discovery document; the document's `issuer` is the canonical issuer every later check and every stored identity use, so a trailing slash cannot split one provider into two.

**The backend completes the code flow, and the browser only carries redirects.** `GET /api/v1/auth/oidc/start` stores a single-use state (nonce, PKCE verifier, the intended page) for ten minutes, binds it to the browser through an HttpOnly cookie, and redirects to the provider; the callback consumes the state before it exchanges anything, refuses a state presented by another browser, checks the RFC 9207 `iss` parameter when the provider sends one, and verifies the ID token itself — signature against the provider's key set (RS, PS and ES families only; never `none` or HMAC), issuer, audience, expiry, issued-at and nonce — and the userinfo subject against the token's `sub`. Discovery documents and key sets are cached per issuer for the event loop and refetched on an unknown key id, so a provider that is down fails the sign-in attempt instead of the sign-in page.

**Tokens never travel in a URL.** The callback redirects the SPA to `/login/callback#code=…` with a one-time hand-off code — sixty seconds, bound to the same cookie — and `POST /api/v1/auth/oidc/token` swaps it for the JWT pair every sign-in method already ends in, re-checking that the account is still active. State, ticket and code rows live in `auth_handoffs`, keyed by the SHA-256 of the token the browser carries and deleted on first presentation; migration `0003` adds the table and the identity columns.

**An identity is the `(issuer, subject)` pair; the email is a hint under one condition.** A first sign-in resolves the account in a fixed order: the account already bound to the pair, else — only when the provider reports `email_verified: true` and `link_by_email` is on — an account holding that email, else a new account when `auto_provision` is on (the default). An account bound to another identity is never re-bound, two accounts holding the verified email adopt neither, a taken username gets a numeric suffix, and every sign-in refreshes display name, avatar and email. `superuser_groups` makes the provider's groups decide `is_superuser` on each sign-in in both directions; empty leaves roles to Progress.

**Accounts without passwords are first-class, and linking is explicit.** A provisioned account stores an empty password hash, the password form refuses it, and Account settings lets it set a first password without a current one. A signed-in password account links its provider identity from the same card through a short-lived ticket that carries the user id into the round trip; an identity held by another account is refused; unlinking requires a password to fall back on. Pocket ID reports `email_verified: false` by default, so explicit linking — not email adoption — is the everyday route for its users.

**A lockout guard sits on the Web UI's write path.** `PUT /api/v1/config/core` refuses `allow_password_login=false` with 422 unless single sign-on is fully configured and an active superuser already holds a provider identity; `set_config` runs such validators after validation and before the upsert, and the seed import does not pass one, so a deployer's seed file stays the deployer's own responsibility.

**The setup is a field inside the existing Authentication card, not a page of its own.** The `OidcConfig` schema carries a `ui_widget` keyword and the config form renders it through a registered RJSF field: enable switch, connect-the-provider (live discovery through `POST /api/v1/auth/oidc/discover`, which also fetches the key set and returns the redirect URL derived from `web.base_url` or the request origin), register-the-client (copyable client name and redirect URL, a link into the provider's admin screen), paste-the-client-ID, and the sign-in policy. Saving rides the page's ordinary Save button, so the core section keeps one write path and one schema.

**The sign-in page renders from `GET /api/v1/auth/providers`.** A configured provider comes first as a full-width button with its badge, then a divider, then the password form; a withdrawn password form leaves the button alone, and a provider that is not configured renders nothing. The intended page survives the round trip as a same-origin path carried in the state and handed back by the token endpoint.

**Logout ends the Progress session only.** Progress does not call the provider's end-session endpoint: the provider's session serves every application that shares it.

## Testing

`tests/unit/test_oidc.py` pins the pure protocol helpers: the RFC 7636 challenge vector, return-path safety, discovery validation (issuer equality modulo a trailing slash, required endpoints, supported algorithms, Pocket ID detection), the authorization URL, and claim merging. `tests/component/test_oidc.py` and `tests/component/test_oidc_routes.py` run against `tests/component/_oidc_provider.py`, a provider on `pytest-httpserver` whose discovery, JWKS, token and userinfo endpoints answer over real HTTP and whose ID tokens are signed with a real RSA key: client authentication and PKCE are checked by the provider, and every refusal — wrong nonce, audience, issuer, expiry, foreign key, unsigned token, replayed state, foreign browser, expired state and code, declined consent, deactivated account — is pinned at the route level together with account mapping, role sync, linking and unlinking, the lockout guard and the setup helpers. `web/src` tests pin the sign-in page, the callback page under StrictMode, the setup field and the Account page.

The same flows were exercised in a real Chrome against a real Pocket ID 3.1.0 and the production Progress image, with nothing mocked; a CDP virtual authenticator speaks WebAuthn for the passkeys. That run proves the wizard's connection check and saved configuration against the live provider, a first sign-in that provisions an account through the provider's passkey prompt and consent screen, a deep link that survives the round trip, a second sign-in that rides the provider's session, account linking and unlinking, the lockout guard's refusal and its acceptance once a superuser is linked, and the sign-in page with the password form withdrawn.

## Alternatives considered

**A Pocket ID–specific integration.** Fewer knobs, and it would hard-code one vendor's labels and quirks for a protocol three popular providers speak identically. The generic provider costs one discovery document and one key set, and gives every conforming provider the same path.

**An OIDC library (Authlib, python-jose, oic).** Each brings its own discovery cache, key set and verifier at the price of a new direct dependency and its own opinion about which checks are on by default. `pyjwt[crypto]` and `aiohttp` were already in the graph; the rest is a dozen explicit checks the tests name one by one.

**Tokens in the URL fragment.** The simplest SPA hand-off, and it puts a bearer credential into history, extensions and any screenshot of the address bar. A one-time code bound to the browser costs one table and one request and keeps the JWT pair in a response body like password sign-in.

**A server-side cookie session instead of the hand-off code.** It would replace the Bearer-JWT model every route and the refresh interceptor already rely on. The code keeps one token model for both sign-in methods.

**In-memory state.** Lost on restart and invisible to a second worker; the database is already the coordination point for a single-process deployment, and the rows are deleted on use.

**Automatic account creation off by default.** Safer for a provider that admits everyone, but Pocket ID clients start with nobody allowed, and the IdP's allow-list is the gate an administrator configures on purpose. The switch is one field away and documented.

**Linking by email without `email_verified`.** Some providers never verify, and an attacker who registers an unverified address at the provider would then sign in to the Progress account holding it. Requiring the flag costs Pocket ID users a separate account under their defaults; explicit linking from Account settings closes that gap without the hole.

**Linking by username.** Usernames are chosen, not asserted; `sub` is the only claim the provider guarantees stable. A same-named stranger would take over an account.

**A separate identity table.** It would model several identities per user, which the single provider slot and the no-re-bind rule both exclude. Two nullable columns under a unique index keep the user row the one place an account is read.

**A dedicated setup page.** It would give the wizard its own route and its own write path, and the Authentication card would still render the raw `oidc` object below it. One schema-driven form with a purpose-built field keeps one save button and one source of truth for the section.

**A pre-filled client-creation deep link into Pocket ID.** Pocket ID 3.1.0 opens its client-creation screen through `?new` but pre-fills nothing; the card links there and hands the administrator copyable values instead of promising a pre-fill the provider does not offer.

**RP-initiated logout.** Ending the provider's session would sign the person out of every application that shares it; mainstream integrations keep logout local, and so does this one.

## Consequences

A user of a self-hosted provider signs in with the provider's own credential in one click, lands on the page they asked for, and rides the provider's session on the next visit; the password form works exactly as before, including while the provider is down, and an administrator cannot switch it off until a superuser can sign in without it.

What that costs: there is one provider slot, so a deployment behind two identity providers picks one; the stored identity carries the issuer, so changing the provider address afterwards re-provisions accounts rather than re-binding them; the discovery document is cached for an hour, so a provider that moves its endpoints is picked up within the hour or at the next restart; and signing algorithms outside the RS, PS and ES families — Pocket ID's ML-DSA options among them — are refused at discovery rather than verified. The end-to-end run against a real provider is a local acceptance step rather than a CI job: the browser drives the production image against Pocket ID on a developer machine.
