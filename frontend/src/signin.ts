// Guided subscription sign-in and credential status (docs/providers.md, "Subscription sign-in").
// Pure helpers (no React, no fetch) so `node --test frontend/tests/` can pin them: which sentence belongs to which
// answer of the server, whether a stored credential needs a reminder, and when to keep polling.

export type CredKind = 'subscription' | 'api_key'
export type CheckResult = 'ok' | 'invalid' | 'expired' | 'no_access' | 'limited' | 'no_credit' | 'unreachable'
  | 'unknown' | 'not_checked' | 'running' | 'sso' | 'policy' | 'no_seat'
export type Credential = {
  kind: CredKind; source: string; connected_at: number | null; token_type?: 'oauth' | 'fine_grained' | string
  expires_at: number | null; expires_known: boolean; days_left: number | null
  renew_soon: boolean; expired: boolean
  check: { result: CheckResult | string; at: number | null; detail?: string }
}
export type SigninState = 'starting' | 'open_link' | 'show_code' | 'checking' | 'connected' | 'failed' | 'cancelled'
export type Signin = { id: string; provider: string; state: SigninState; started: number; reason: string | null; detail: string; url?: string; user_code?: string; credential?: Credential }
export type Classified = { kind: string; use: 'oauth' | 'api_key' | null; length: number }

// What the pasted value is, as one plain sentence (keys spelled out so the language checker sees every one).
const PASTE: Record<string, string> = {
  subscription: 'signin.paste.subscription',
  api_key: 'signin.paste.apiKey',
  refresh_token: 'signin.paste.refreshToken',
  admin_key: 'signin.paste.adminKey',
  session_cookie: 'signin.paste.sessionCookie',
  other_provider: 'signin.paste.otherProvider',
  signin_code: 'signin.paste.signinCode',
  too_short: 'signin.paste.unknown',
  unknown: 'signin.paste.unknown',
}
export function pasteKey(kind: string, provider: string): string | null {
  if (kind === 'empty') return null
  if (kind === 'api_key' && provider !== 'claude') return 'signin.paste.apiKeyOther'
  return PASTE[kind] ?? 'signin.paste.unknown'
}
export type Tone = 'good' | 'warn' | 'bad'
export function pasteTone(kind: string): Tone {
  if (kind === 'subscription') return 'good'
  if (kind === 'api_key') return 'warn'
  return 'bad'
}

// Why a sign-in ended without success.
const REASON: Record<string, string> = {
  invalid_code: 'signin.reason.invalidCode',
  no_subscription: 'signin.reason.noSubscription',
  network: 'signin.reason.network',
  timeout: 'signin.reason.timeout',
  busy: 'signin.reason.busy',
  code_is_api_key: 'signin.reason.codeIsApiKey',
  code_format: 'signin.reason.codeFormat',
}
export function reasonKey(reason: string | null | undefined): string {
  return (reason && REASON[reason]) || 'signin.reason.unknown'
}

// The last test call, as icon + sentence.
const CHECK: Record<string, { icon: string; key: string; tone: Tone | 'muted' }> = {
  ok: { icon: '✓', key: 'signin.check.ok', tone: 'good' },
  limited: { icon: '✓', key: 'signin.check.limited', tone: 'warn' },
  invalid: { icon: '✗', key: 'signin.check.invalid', tone: 'bad' },
  expired: { icon: '✗', key: 'signin.check.expired', tone: 'bad' },
  no_access: { icon: '✗', key: 'signin.check.noAccess', tone: 'bad' },
  no_credit: { icon: '✗', key: 'signin.check.noCredit', tone: 'bad' },
  unreachable: { icon: '…', key: 'signin.check.unreachable', tone: 'muted' },
  unknown: { icon: '?', key: 'signin.check.unknown', tone: 'muted' },
  not_checked: { icon: '·', key: 'signin.check.notChecked', tone: 'muted' },
  running: { icon: '⏳', key: 'signin.check.running', tone: 'muted' },
}
export function checkView(result: string | undefined) {
  return CHECK[result || 'not_checked'] ?? CHECK.unknown
}

/** The sentence about how long the stored credential lasts, or null when there is nothing to say. */
export function expiryLine(c: Credential): { key: string; params: Record<string, string | number> } | null {
  if (c.kind !== 'subscription') return null
  if (c.check?.result === 'expired') return null      // the test line already says it ended: never twice
  if (c.expired) return { key: 'signin.expiry.ended', params: {} }
  if (c.expires_at === null || c.days_left === null) return { key: 'signin.expiry.unknown', params: {} }
  return { key: c.expires_known ? 'signin.expiry.until' : 'signin.expiry.untilAbout', params: { n: c.days_left } }
}

/** True when an admin should see the reminder: ends within two weeks, has ended, or the test said it ended. */
export function needsRenewal(c: Credential | null | undefined): boolean {
  return !!c && c.kind === 'subscription' && (c.renew_soon || c.expired)
}

export const ACTIVE: SigninState[] = ['starting', 'open_link', 'checking']
export const isActive = (s: SigninState | undefined) => !!s && ACTIVE.includes(s)

/** Which of the three steps is current (1 open the page, 2 paste the code, 3 done). */
export function stepOf(s: Signin | null, opened: boolean): 1 | 2 | 3 {
  if (!s) return 1
  if (s.state === 'connected') return 3
  if (s.state === 'checking') return 2
  if (s.state === 'open_link' && opened) return 2
  return 1
}

/** The value as the server will see it: no `export NAME=`, quotes or line breaks (mirrors provider_signin.clean). */
export function cleanPaste(v: string): string {
  let s = (v || '').trim().replace(/^\s*(?:export\s+|set\s+|\$env:)?[A-Z_][A-Z0-9_]*\s*=\s*/i, '')
  s = s.trim().replace(/^['"`]+|['"`]+$/g, '').trim()
  return s.replace(/\s+/g, '')
}

/** What to tell the person after a "replace key" request: catalog key + whether it worked. The old key is never lost. */
export function replaceOutcome(status: number, data: { ok?: boolean; code?: string; result?: string; kind?: string }): { ok: boolean; key: string; detailKey: string | null } {
  if (data.ok) return { ok: true, key: 'providers.replaceDone', detailKey: null }
  if (data.code === 'cannot_test') return { ok: false, key: 'providers.replaceCannotTest', detailKey: null }
  if (data.code === 'format' || status === 400) return { ok: false, key: 'providers.replaceFormat', detailKey: null }
  if (data.code === 'probe_failed') {
    const r = data.result || 'unknown'
    if (r === 'not_checked') return { ok: false, key: 'providers.replaceCannotTest', detailKey: null }
    return { ok: false, key: 'providers.replaceKept', detailKey: checkView(r).key }
  }
  return { ok: false, key: 'providers.replaceKept', detailKey: 'signin.check.unknown' }
}

/** "Last checked" needs a real finished test: a time and not a test that is still running. */
export function checkedAt(c: Credential): number | null {
  const at = c.check?.at
  return at && c.check.result !== 'running' && c.check.result !== 'not_checked' ? at : null
}
