// GitHub Copilot provider helpers (dialogs/CopilotSignin.tsx). Pure functions, no React, no fetch, so
// `node --test frontend/tests/` can pin them: which sentence belongs to which answer of the server.
import { fmtNum, fmtDateTime } from './i18n/core.ts'
import type { CopilotMonth } from './types'

export type Line = { key: string; params: Record<string, string | number> }
export type Tone = 'good' | 'warn' | 'bad' | 'muted'

// ---- the result of the last test call ----
const CHECK: Record<string, { key: string; tone: Tone; icon: string }> = {
  ok: { key: 'copilot.check.ok', tone: 'good', icon: '✓' },
  invalid: { key: 'copilot.check.invalid', tone: 'bad', icon: '✕' },
  expired: { key: 'copilot.check.expired', tone: 'bad', icon: '✕' },
  no_access: { key: 'copilot.check.noAccess', tone: 'bad', icon: '✕' },
  limited: { key: 'copilot.check.limited', tone: 'warn', icon: '!' },
  no_credit: { key: 'copilot.check.noCredit', tone: 'warn', icon: '!' },
  unreachable: { key: 'copilot.check.unreachable', tone: 'warn', icon: '!' },
  unknown: { key: 'copilot.check.unknown', tone: 'warn', icon: '?' },
  not_checked: { key: 'copilot.check.notChecked', tone: 'muted', icon: '·' },
  running: { key: 'copilot.check.running', tone: 'muted', icon: '·' },
  sso: { key: 'copilot.check.sso', tone: 'warn', icon: '!' },
  policy: { key: 'copilot.check.policy', tone: 'warn', icon: '!' },
  no_seat: { key: 'copilot.check.noSeat', tone: 'bad', icon: '✕' },
}
export function checkView(result: string | undefined) { return CHECK[result || 'not_checked'] ?? CHECK.unknown }
export const checkKey = (result: string | undefined) => checkView(result).key
/** The test call is still on its way (or has not started yet): keep asking. */
export const isTesting = (result: string | undefined) => result === 'running' || result === 'not_checked'

// ---- why a sign-in failed ----
const FAIL: Record<string, string> = {
  code_expired: 'copilot.fail.codeExpired',
  denied: 'copilot.fail.denied',
  network: 'copilot.fail.network',
  no_subscription: 'copilot.fail.noSubscription',
  no_token: 'copilot.fail.noToken',
  timeout: 'copilot.fail.timeout',
  unavailable: 'copilot.fail.unavailable',
  no_link: 'copilot.fail.noLink',
  unknown: 'copilot.fail.unknown',
}
export function signinFailKey(reason: string | null | undefined): string { return FAIL[reason || 'unknown'] ?? FAIL.unknown }

// ---- the personal access token alternative ----
const PAT: Record<string, string> = {
  classic_token: 'copilot.pat.classic',
  other_provider: 'copilot.pat.otherProvider',
  signin_code: 'copilot.pat.signinCode',
  too_short: 'copilot.pat.tooShort',
  unknown: 'copilot.pat.unknown',
}
/** Plain sentence for a value that was refused (kind from the server); null when there is nothing to say. */
export function patKey(kind: string | undefined): string | null {
  if (!kind || kind === 'empty') return null
  return PAT[kind] ?? PAT.unknown
}
/** Live format check: a usable value gets the green sentence, anything else its own reason. */
export function patHint(found: { kind: string; use: string | null } | null): { key: string; tone: Tone } | null {
  if (!found || found.kind === 'empty') return null
  if (found.use) return { key: 'copilot.pat.ok', tone: 'good' }
  return { key: patKey(found.kind) ?? PAT.unknown, tone: 'bad' }
}

// ---- this month's allowance ----
const dateOf = (unix: number | null | undefined) => (unix ? fmtDateTime(unix * 1000, { dateStyle: 'medium' }) : '')
const num = (n: number | null | undefined) => (n == null || !Number.isFinite(n) ? '–' : fmtNum(n, { maximumFractionDigits: 1 }))

/** The one sentence under "Left this month". */
export function monthLine(m: CopilotMonth | null | undefined): Line {
  if (!m) return { key: 'copilot.month.none', params: {} }
  const requests = m.unit === 'requests'
  const date = dateOf(m.resets_at)
  if (m.unlimited) return { key: 'copilot.month.unlimited', params: { used: num(m.used) } }
  const budgeted = (m.basis === 'plan' || m.basis === 'own_budget') && m.limit != null
  if (budgeted) {
    const left = m.remaining != null ? m.remaining : Math.max(0, (m.limit as number) - (m.used ?? 0))
    const key = requests
      ? (date ? 'copilot.month.leftRequests' : 'copilot.month.leftRequestsNoDate')
      : (date ? 'copilot.month.left' : 'copilot.month.leftNoDate')
    return { key, params: { left: num(left), limit: num(m.limit), date } }
  }
  if (m.used != null) return { key: requests ? 'copilot.month.usedRequests' : 'copilot.month.used', params: { used: num(m.used) } }
  return { key: 'copilot.month.none', params: {} }
}

/** Extra small notes under the sentence: old figure, figure from before the reset, extra use allowed. */
export function monthNotes(m: CopilotMonth | null | undefined): string[] {
  if (!m) return []
  const out: string[] = []
  if (m.after_reset) out.push('copilot.month.afterReset')
  else if (m.stale) out.push('copilot.month.stale')
  if (m.overage_allowed) out.push('copilot.month.overage')
  return out
}

/** How much of the allowance is used, 0..100, or null when there is no limit to measure against. */
export function monthPct(m: CopilotMonth | null | undefined): number | null {
  if (!m || m.unlimited || m.limit == null || m.limit <= 0) return null
  if (m.basis !== 'plan' && m.basis !== 'own_budget') return null
  const p = m.pct != null && Number.isFinite(m.pct) ? m.pct : ((m.used ?? 0) / m.limit) * 100
  return Math.max(0, Math.min(100, Math.round(p)))
}
export const pctTone = (p: number): Tone => (p >= 100 ? 'bad' : p >= 80 ? 'warn' : 'good')

// ---- company settings ----
/** Address field: "" (github.com) or https://<name>.ghe.com. Forgives a missing scheme and a trailing slash. */
export function normalizeHost(s: string): string {
  let v = String(s ?? '').trim().replace(/\/+$/, '')
  if (v && !/^https?:\/\//i.test(v)) v = 'https://' + v
  return v
}
export function validHost(s: string): boolean {
  const v = normalizeHost(s)
  return v === '' || /^https:\/\/[a-z0-9]([a-z0-9-]*[a-z0-9])?\.ghe\.com$/i.test(v)
}

/** Models text (comma, space or line separated) to a clean list without doubles. */
export function parseModels(text: string): string[] {
  const out: string[] = []
  for (const m of String(text ?? '').split(/[\s,;]+/)) {
    if (m && /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$/.test(m) && !out.includes(m)) out.push(m)
  }
  return out
}
/** True when some word of the text cannot be a model id (so the form can warn instead of silently dropping it). */
export function hasBadModel(text: string): boolean {
  const words = String(text ?? '').split(/[\s,;]+/).filter(Boolean)
  return words.some((w) => !/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$/.test(w))
}

/** Monthly budget field: "" = none (null), a number >= 0, or undefined when it is not a number. */
export function parseBudget(raw: string): number | null | undefined {
  const v = String(raw ?? '').trim().replace(',', '.')
  if (!v) return null
  if (!/^\d+(\.\d+)?$/.test(v)) return undefined
  const n = Number(v)
  return Number.isFinite(n) ? n : undefined
}

/** The read-only "Company network" line. */
export function networkKey(n: { proxy: boolean; ca_file: boolean; ca_ok: boolean } | null | undefined): string {
  if (!n) return 'copilot.net.none'
  if (n.ca_file && !n.ca_ok) return 'copilot.net.certBroken'
  if (n.proxy && n.ca_ok) return 'copilot.net.both'
  if (n.proxy) return 'copilot.net.proxy'
  if (n.ca_ok) return 'copilot.net.cert'
  return 'copilot.net.none'
}

/** Error of the settings call: server code to catalog key. */
export function settingsErrKey(code: string | undefined): string {
  return code === 'host' ? 'copilot.err.host' : code === 'models' ? 'copilot.err.models' : 'copilot.err.save'
}
