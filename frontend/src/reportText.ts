/**
 * Night report: the text and the small rules of the view `#/reports` (docs/notify.md). Kept free of React so
 * `node --test frontend/tests/` can pin it. The words live in the catalogs (`reports.*`); this file only picks which
 * entry fits and never shows a raw identifier.
 *
 * A report message is `{code, params, text}`: the code names the catalog entry `reports.msg.<code>`, `params` fill it,
 * `text` is the English fallback of the server for a code this page does not know (a newer server).
 *  - A boolean parameter that is true selects the variant `<code>.<name>` when the catalog has it
 *    (`quota.account.over`, `releases.open.stuck`).
 *  - A parameter that is missing (or empty) selects the variant `<code>.no_<name>` (`quota.account.no_target`).
 */
import { fmtDateTime, has, t } from './i18n/core.ts'
import type { Report, ReportItem, ReportList, ReportListEntry, ReportMsg } from './types'

/** Catalog prefix of the messages (`reports.msg.<code>`). */
const MSG = 'reports.msg'

export const SECTION_KEYS = ['tasks', 'releases', 'issues', 'updates', 'quota', 'health', 'questions', 'decisions', 'notices'] as const

export const DATE_RE = /^\d{4}-\d{2}-\d{2}$/
export type ReportsTab = 'reports' | 'notifier'
export const NOTIFIER_HASH = '#/reports/notifier'
export const listHash = '#/reports'
export const dateHash = (date: string): string => `#/reports/${date}`

/** The report date named by the sub path of `#/reports/...`, else null. */
export function dateFromSub(sub: string[]): string | null {
  return sub.length === 1 && DATE_RE.test(sub[0]) ? sub[0] : null
}
/** Which tab the sub path names (`notifier`); anything else is the list of reports. */
export function tabFromSub(sub: string[]): ReportsTab {
  return sub.length === 1 && sub[0] === 'notifier' ? 'notifier' : 'reports'
}

/** "Wed, Dec 2, 2026"; the date is read as a calendar day, never shifted by a time zone. */
export function dayLabel(date: string): string {
  const m = DATE_RE.test(date) ? date.split('-').map(Number) : null
  if (!m) return date
  return fmtDateTime(new Date(m[0], m[1] - 1, m[2], 12), { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
}

/** A state id such as `waiting_release` shown as words when the catalog has no entry for it. */
function stateWords(v: string): string {
  return has(`reports.state.${v}`) ? t(`reports.state.${v}`) : v.replace(/[_-]+/g, ' ')
}

/** The parameters for `t()`: no booleans or gaps, ids as plain digits (`#1234`, not `#1,234`), states as words. */
export function cleanParams(params: ReportMsg['params'] | null | undefined): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  for (const [k, v] of Object.entries(params || {})) {
    if (v === null || v === undefined || typeof v === 'boolean') continue
    if (k === 'id') out[k] = String(v)
    else if (k === 'state') out[k] = stateWords(String(v))
    else out[k] = v
  }
  // "repo 1.2.3", or just the repo when no version is known (so the text never has a stray space before the colon)
  if (typeof params?.repo === 'string' && params.repo) out.release = `${params.repo} ${params.version || ''}`.trim()
  return out
}

/** The catalog key for a message (flag and gap variants first), or null when the code is unknown. */
export function msgKey(m: Pick<ReportMsg, 'code' | 'params'>): string | null {
  const code = String(m.code || '')
  if (!code) return null
  const p = m.params || {}
  const flags = Object.keys(p).filter((k) => p[k] === true)
  const gaps = Object.keys(p).filter((k) => p[k] === null || p[k] === undefined || p[k] === '')
  const candidates = [...flags.map((k) => `${MSG}.${code}.${k}`), ...gaps.map((k) => `${MSG}.${code}.no_${k}`), `${MSG}.${code}`]
  return candidates.find((k) => has(k)) ?? null
}

/** The text of one message in the language of the page; an unknown code shows the server's English text. */
export function msgText(m: ReportMsg | null | undefined): string {
  if (!m) return ''
  const key = msgKey(m)
  return key ? t(key, cleanParams(m.params)) /* i18n-ok: key from reports.msg.* */ : String(m.text || '')
}

/** The title of a section: the catalog for the known ones, the server's title for a new one. */
export function sectionTitle(key: string, serverTitle: string): string {
  return (SECTION_KEYS as readonly string[]).includes(key) && has(`reports.section.${key}`) ? t(`reports.section.${key}`) : serverTitle
}

export type Level = 'overdue' | 'attention' | 'info'
const RANK: Record<Level, number> = { overdue: 0, attention: 1, info: 2 }
/** An unknown level (newer server) counts as "info". */
export const levelOf = (l: string): Level => (l === 'overdue' || l === 'attention' ? l : 'info')

/** Overdue first, then attention, then info; the server's order is kept inside a level. */
export function sortItems(items: ReportItem[]): ReportItem[] {
  return items.map((it, i) => ({ it, i })).sort((a, b) => RANK[levelOf(a.it.level)] - RANK[levelOf(b.it.level)] || a.i - b.i).map((x) => x.it)
}

/** How many of a section's items need a look (overdue or attention). */
export const attentionCount = (items: ReportItem[]): number => items.filter((i) => levelOf(i.level) !== 'info').length

export function progress(r: Pick<Report, 'items' | 'done'>): { done: number; total: number; pct: number } {
  const total = Math.max(0, r.items), done = Math.min(Math.max(0, r.done), total)
  return { done, total, pct: total ? Math.round((done / total) * 100) : 0 }
}

/** The sections of a list entry that need a look, for the chips next to the date. */
export const attentionChips = (e: ReportListEntry): { key: string; title: string; attention: number }[] =>
  e.sections.filter((s) => s.attention > 0).map((s) => ({ key: s.key, title: s.title, attention: s.attention }))

/** The report with one item ticked or unticked and the counts redone (the optimistic step; the server's numbers follow). */
export function setItemChecked(r: Report, id: string, checked: boolean): Report {
  let found = false
  const sections = r.sections.map((s) => ({
    ...s, items: s.items.map((it) => { if (it.id !== id) return it; found = true; return { ...it, checked } }),
  }))
  if (!found) return r
  const total = sections.reduce((n, s) => n + s.items.length, 0)
  const done = sections.reduce((n, s) => n + s.items.filter((i) => i.checked).length, 0)
  return { ...r, sections, items: total, done, open: total - done }
}

/** The list with the counts of one report replaced (after ticking). */
export function patchEntry(l: ReportList, date: string, done: number, open: number): ReportList {
  return { ...l, reports: l.reports.map((e) => (e.date === date ? { ...e, done, open } : e)) }
}

/** The report to show: the one in the hash; on a wide screen the newest when the hash names none. */
export const selectedDate = (l: ReportList | null, fromHash: string | null): string | null => fromHash ?? l?.reports[0]?.date ?? null
