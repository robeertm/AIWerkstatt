# Sign-in security: roles, second factor, fresh confirmation, CSRF, rate limits, TLS

> Company entry S1 ([firm-blueprint.md](firm-blueprint.md), section 4.10). Everything here is part of the company area
> `security` and is **off unless** `AIWERKSTATT_FIRM=on` (and `AIWERKSTATT_FIRM_SECURITY` is not `off`). Switched off,
> the app signs in exactly as before (name + PIN, roles admin and member); the new routes answer 404.

## Switches and settings

| Variable | Values | Default | Effect |
| --- | --- | --- | --- |
| `AIWERKSTATT_FIRM` | `off`, `on` | `off` | master switch of every company feature |
| `AIWERKSTATT_FIRM_SECURITY` | `on`, `off` | `on` in docker-compose | this area (while the master switch is on, and also after the master switch was turned off in the app: emergency stop or switch page, security review A1). Unlike the other areas it must say `on`: `docker-compose.yml` sets it by default, a bare process without the variable (running from source, tests of other areas) keeps the old sign-in |
| `AIWERKSTATT_PUBLIC_ORIGIN` | comma-separated origins | empty | origins allowed for passkeys, e.g. `https://aiwerkstatt.lan:8443`; empty = the host the browser used (https, or any localhost) |
| `AIWERKSTATT_RP_ID` | host name | empty | passkey relying party id; empty = host name of the page |
| `AIWERKSTATT_TRUST_PROXY` | `1` | empty | take the client address for rate limits from `X-Forwarded-For` (only behind your own proxy, e.g. the TLS profile) |

The setting **"Second factor required for admins"** lives in the app (Settings → Security, admins only, needs a fresh
confirmation). When it is switched on, admins without a factor keep working for a grace period of 48 hours (a banner
says so); after that every route except sign-out, the own account and the enrolment answers 403 with
`must_enroll: true` until the admin adds a factor. Nobody is ever locked out by switching it on.

## Roles

One table decides who may call which route: `backend/firm/access.py` (`RULES`, one line per Flask endpoint). A test
(`tests/test_access_matrix.py`) walks `app.url_map` and fails when a route has no line, when a line names a route that
no longer exists, or when any role gets further than its line allows.

| Role | May |
| --- | --- |
| `admin` | everything: users, providers, settings, updates, review, company views |
| `member` | as before: projects, tasks, files, knowledge, live feed, publish and release of projects |
| `guest` | **read only**: projects, tasks and their conversation, usage, update state. **No** file contents, no knowledge base, no live feed, no exports. Never writes, except to their own account (PIN, password, second factor) and the read marker |

Kinds of lines: `public` (no sign-in), `self` (own account and session, every signed-in role), `read`, `write`.
Service tokens keep their own narrow profile lists (see [security.md](security.md)); the table does not widen them.
Guests can only be created while the security area is on. When the area is switched off later, a guest stays
read-only (the role table always applies).

## Sign-in

* PIN stays. A user may additionally set a **password** (10–128 characters). With a password set, the PIN no longer
  signs this user in while the security area is on.
* **Second factor** per user, any number of them:
  * **Passkey** (WebAuthn, ES256 or Ed25519). Browsers offer passkeys only in a secure context: `https://` or
    `localhost`. Plain `http://` on the LAN cannot use passkeys; use the TLS profile below or TOTP.
  * **TOTP** (RFC 6238: SHA-1, 6 digits, 30 seconds, one step of clock drift either way, each code once). The secret is
    stored **encrypted** (AES-256-GCM, same key as the provider credentials, see
    [security.md](security.md#encryption-at-rest)). If the server's secret key is missing or different, the factor
    stays on, the code check says so in plain words (a passkey or recovery code still works) and nothing is turned off.
  * **Recovery codes**: ten single-use codes, shown once when the first factor is added; new ones on request.
* With a factor enrolled, `POST /api/login` answers `{second_factor: {...}}` instead of signing in; the browser then
  finishes with `POST /api/login/second` within five minutes.
* Lost every factor? Another admin resets them (Users → Reset second factor). Last admin: on the host,
  `docker compose exec web python -m firm.auth reset-factors <name>` (writes an audit line).

### Passkey verification (own, slim implementation)

No third-party WebAuthn library: the check is about 400 lines of standard-library Python in `backend/firm/webauthn.py`
(CBOR subset, COSE keys, ES256 on P-256 and Ed25519 verification, DER signatures). It checks type, challenge (single
use, 5 minutes), origin, relying party hash, user presence, the signature and the signature counter (a counter that
goes backwards is refused as a cloned key). Attestation statements are not evaluated (`attestation: "none"`); this app
trusts the account that registers the key, not the vendor of the key. Tested against the RFC 8032 vectors and a
virtual authenticator.

## Fresh confirmation for critical writes

These routes need a confirmation made in the last 120 seconds, for exactly this request:

| Purpose | Routes |
| --- | --- |
| `release` | publish a project, release a project, start a release train, approve a waiting release train |
| `settings` | worker slots, quota controller, review runner mode, security settings |
| `users` | add, remove, change role, reset second factor |
| `providers` | connect or disconnect a provider |
| `secrets` | connect or disconnect the forge token, save or remove a stored credential |
| `machine.add` | add a machine of your own (docs/remote-machines.md) |
| `machine.pair` | a new pairing link for a machine |
| `update` | install an update |
| `project.delete` | delete a project |
| `account` | set or remove the own password, change the own PIN |
| `factors` | remove an own factor, new recovery codes, add a further factor (a TOTP app or passkey when one is already there; the first factor needs none) |
| `plan.approve` | approve a plan (company plans) |
| `issue.post` | approve a drafted reply of the issue watch, i.e. the post to the forge |
| `knowledge.restore` | restore an earlier revision of a knowledge document (the text becomes a new revision) |
| `chief.mode` | reserved for the chief entry |

Company routes follow the same purposes: credentials of provider accounts, the notifier, the issue watch forge token and
registry logins are `secrets`; creating or changing provider accounts is `providers`; notifier, plan, quota, tier,
price, related-apps, update-watch, issue-watch and repo settings are `settings`. Routes that already ask for their own
confirmation keep it and get no second one: the kill switch and the department switch (own PIN in the body). The
release train approval keeps its confirm token and, since the security review A1, also needs the `release` confirmation
when the token is asked for.

Flow (the user interface does it on its own):

1. The request without confirmation answers **403** `{"confirm_required": true, "purpose": "..."}`.
2. `POST /api/confirm/begin` with `{"method", "path", "body"}` (the exact body string the browser will send again).
   The server finds the purpose from method and path, hashes the body (SHA-256) and answers
   `{id, purpose, expires_in, methods, passkey}` (`passkey` = request options when the user has a passkey and the page
   is a secure context).
3. `POST /api/confirm/finish` with `{"id", "method": "passkey"|"totp"|"recovery"|"secret", ...}`. Users with a second
   factor must use it; users without one re-enter their PIN or password (`secret`). Answer `{token, expires_in}`.
4. The original request again, same body, with header `X-Confirm: <token>`.

The token is single use, valid until 120 seconds after step 2, and bound to user, purpose, method, path and the SHA-256
of the body. Another body, another route, a second use or an expired token answers 403 again. Every use is written to
the audit chain.

## CSRF and cookies

In every mode, also with the company part off: a browser write (`POST`, `PUT`, `PATCH`, `DELETE` with a session) whose
`Origin` header names another origin than the address the request was sent to (`Host`, or `X-Forwarded-Host` from your
reverse proxy) or an entry of `AIWERKSTATT_PUBLIC_ORIGIN` answers 403 `{"cross_site": true}`; `Origin: null` too. Apps the
agents build are served on other ports of the same host, and browsers count another port as the same site, so cookie
flags alone would not stop a form there. Requests without `Origin` (scripts) and service-token requests are left to the
other checks.

While the area is on: double submit. The server keeps a random token in the session and mirrors it in the cookie
`aiw_csrf` (readable by the page, `SameSite=Strict`). Every `POST`, `PUT`, `PATCH` and `DELETE` of a browser session
must send the same value in the header `X-CSRF-Token`; otherwise 403 `{"csrf": true}` (the page fetches a fresh token and
retries once). Requests with a service token (`Authorization: Bearer`) carry no cookie and are not affected.
The session cookie becomes `SameSite=Strict`, and `Secure` whenever the page is served over https. Signing in starts a
new session (no fixation). The key that signs the session cookie is stored encrypted as well; without the secret key a
restart signs everybody out, nothing else is lost.

## Rate limits

| What | Limit | Answer |
| --- | --- | --- |
| failed sign-ins per client address | 20 in 15 minutes | 429 + `Retry-After` |
| failed sign-ins per user name | 8 in 15 minutes | 429 + `Retry-After` |
| failed second-factor or confirmation codes per user | 6 in 5 minutes | 429 + `Retry-After` |

A successful sign-in clears the counter of that name. Limits live in memory (one web process) and reset on restart.
The sign-in limits also hold for the old sign-in with name and PIN while the company part is off (security review A1).

## Audit

Sign-ins (also failed ones and rate-limit hits), factor changes, recovery code use, password changes, user and role
changes, security settings and every used confirmation are appended to the audit chain of the company core
([firm-core.md](firm-core.md)); actors are written as `user:<name>`; codes, secrets and keys never.

## API

All routes answer 404 while the area is off. `self` = every signed-in role.

| Route | Who | Body → answer |
| --- | --- | --- |
| `GET /api/me` | everyone | adds `security: {on, csrf, role, password_set, factors: {totp, passkeys, recovery_left}, must_enroll, enroll_deadline, passkey_possible, require_admin_2fa}` while on |
| `POST /api/login` | public | `{name, pin}` or `{name, password}` → `{user}` or `{second_factor: {methods, passkey}}` |
| `POST /api/login/second` | public (pending sign-in) | `{method: "totp"|"recovery", code}` or `{method: "passkey", credential}` → `{user}` |
| `GET /api/me/factors` | self | → `{totp: {on, created}, passkeys: [{id, label, created, last_used}], recovery_left, password_set}` |
| `POST /api/me/factors/totp/begin` | self | → `{secret, uri}` (not active yet) |
| `POST /api/me/factors/totp/finish` | self | `{code}` → `{ok, recovery_codes?}` |
| `DELETE /api/me/factors/totp` | self + confirmation `factors` | → `{ok}` |
| `POST /api/me/factors/passkey/begin` | self, secure context | → `{publicKey}` (creation options, binary fields base64url) |
| `POST /api/me/factors/passkey/finish` | self | `{credential, label}` → `{ok, id, recovery_codes?}` |
| `DELETE /api/me/factors/passkey/<id>` | self + confirmation `factors` | → `{ok}` |
| `POST /api/me/factors/recovery` | self + confirmation `factors` | → `{recovery_codes}` |
| `POST /api/me/password` | self + confirmation `account` | `{password}` → `{ok}` |
| `DELETE /api/me/password` | self + confirmation `account` | → `{ok}` |
| `POST /api/confirm/begin` | self | see above |
| `POST /api/confirm/finish` | self | see above |
| `GET /api/security/settings` | admin | → `{require_admin_2fa, since, grace_hours}` |
| `POST /api/security/settings` | admin + confirmation `settings` | `{require_admin_2fa}` → same as GET |
| `POST /api/users/<name>/role` | admin + confirmation `users` | `{role}` → `{user}` |
| `DELETE /api/users/<name>/factors` | admin + confirmation `users` | → `{ok}` |

`credential` is the `PublicKeyCredential` as JSON with every binary field base64url-encoded:
`{id, rawId, type, response: {clientDataJSON, attestationObject}}` (registration) or
`{id, rawId, type, response: {clientDataJSON, authenticatorData, signature, userHandle}}` (sign-in, confirmation).
Options come the same way (`challenge`, `user.id`, `allowCredentials[].id`, `excludeCredentials[].id` base64url).

## TLS profile for the LAN

Passkeys need https. The optional compose profile `tls` adds a small TLS sidecar in front of the app:

```sh
# .env
COMPOSE_PROFILES=tls
AIWERKSTATT_TLS_HOST=aiwerkstatt.lan        # the name you open in the browser
AIWERKSTATT_PUBLIC_ORIGIN=https://aiwerkstatt.lan:8443
AIWERKSTATT_TRUST_PROXY=1

docker compose up -d
```

* **Local CA (default):** the sidecar creates its own certificate authority. Copy its root certificate once and trust
  it on each device: `docker compose cp tls:/data/caddy/pki/authorities/local/root.crt ./aiwerkstatt-root.crt`.
* **Own certificate:** put `cert.pem` and `key.pem` into `./tls/certs/` and set `AIWERKSTATT_TLS=/certs/cert.pem /certs/key.pem`.
* The app stays reachable on its plain port as before; https listens on `AIWERKSTATT_TLS_PORT` (default 8443).
* With `COMPOSE_PROFILES=tls` in `.env` the launchers and the one-click update keep the sidecar running; without it the
  updater never touches it.
