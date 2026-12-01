/**
 * Translation core: no React, no JSON import, so `node --test frontend/tests/` can use it directly.
 *
 * - Catalogs are flat objects: "area.key" -> string, or { one, other } (plural forms of the language).
 * - `t(key, params)` fills `{name}` placeholders; a plural entry is chosen by `params.n` with Intl.PluralRules.
 * - A missing key falls back to English, then to the key itself (the language checker keeps that from happening).
 * - Numbers, dates and relative times go through Intl in the active language.
 */

export type Lang = 'en' | 'de'
export const LANGS: { id: Lang; label: string }[] = [{ id: 'en', label: 'English' }, { id: 'de', label: 'Deutsch' }]
export const DEFAULT_LANG: Lang = 'en'
export const STORAGE_KEY = 'aiw_lang'

export type Plural = { zero?: string; one?: string; two?: string; few?: string; many?: string; other: string }
export type Entry = string | Plural
export type Catalog = Record<string, Entry>
export type Params = Record<string, string | number | null | undefined>

const catalogs: Partial<Record<Lang, Catalog>> = {}
let current: Lang = DEFAULT_LANG
const listeners = new Set<() => void>()

export function registerCatalog(lang: Lang, c: Catalog): void { catalogs[lang] = c }
export function isLang(v: unknown): v is Lang { return v === 'en' || v === 'de' }
export function getLang(): Lang { return current }

export function setLang(lang: Lang, opts: { persist?: boolean } = {}): void {
  if (!isLang(lang) || lang === current) return
  current = lang
  if (opts.persist) { try { globalThis.localStorage?.setItem(STORAGE_KEY, lang) } catch { /* private mode */ } }
  try { if (globalThis.document) globalThis.document.documentElement.lang = lang } catch { /* no document */ }
  listeners.forEach((f) => f())
}
export function subscribeLang(f: () => void): () => void { listeners.add(f); return () => { listeners.delete(f) } }

/** The saved choice, else the browser language (German if it starts with "de"), else English. */
export function detectLang(): Lang {
  try {
    const saved = globalThis.localStorage?.getItem(STORAGE_KEY)
    if (isLang(saved)) return saved
  } catch { /* private mode */ }
  const nav = (globalThis.navigator?.languages?.[0] || globalThis.navigator?.language || '').toLowerCase()
  return nav.startsWith('de') ? 'de' : DEFAULT_LANG
}

function pick(e: Entry, n: number | undefined, lang: Lang): string {
  if (typeof e === 'string') return e
  const cat = new Intl.PluralRules(lang).select(n ?? 0)
  return e[cat] ?? e.other
}

const PLACEHOLDER = /\{([A-Za-z_][A-Za-z0-9_]*)\}/g

export function placeholders(e: Entry): string[] {
  const forms = typeof e === 'string' ? [e] : Object.values(e)
  const out = new Set<string>()
  for (const f of forms) for (const m of f.matchAll(PLACEHOLDER)) out.add(m[1])
  return [...out].sort()
}

export function t(key: string, params: Params = {}): string {
  const e = catalogs[current]?.[key] ?? catalogs[DEFAULT_LANG]?.[key]
  if (e === undefined) return key
  const text = pick(e, typeof params.n === 'number' ? params.n : undefined, catalogs[current]?.[key] !== undefined ? current : DEFAULT_LANG)
  return text.replace(PLACEHOLDER, (_m, name: string) => {
    const v = params[name]
    if (v === undefined || v === null) return ''
    return typeof v === 'number' ? fmtNum(v) : String(v)
  })
}

/** True when the key exists in the active language or in English. */
export function has(key: string): boolean { return catalogs[current]?.[key] !== undefined || catalogs[DEFAULT_LANG]?.[key] !== undefined }

// ---- numbers, dates, durations (Intl, in the active language) ----
export function fmtNum(n: number, opts?: Intl.NumberFormatOptions): string { return new Intl.NumberFormat(current, opts).format(n) }
export function fmtPercent(frac: number, digits = 0): string { return fmtNum(frac, { style: 'percent', maximumFractionDigits: digits }) }
export function fmtClock(unixSeconds: number | undefined, withSeconds = true): string {
  if (!unixSeconds) return ''
  return new Date(unixSeconds * 1000).toLocaleTimeString(current, { hour: '2-digit', minute: '2-digit', ...(withSeconds ? { second: '2-digit' } : {}), hour12: false })
}
export function fmtDateTime(d: Date | string | number, opts: Intl.DateTimeFormatOptions = { dateStyle: 'medium', timeStyle: 'short' }): string {
  return new Intl.DateTimeFormat(current, opts).format(typeof d === 'object' ? d : new Date(d))
}
/** "3 min ago" / "vor 3 Min." via Intl.RelativeTimeFormat; under a minute → the catalog's "just now". */
export function fmtAgo(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return t('time.justNow')
  const rtf = new Intl.RelativeTimeFormat(current, { numeric: 'always', style: 'short' })
  const m = Math.round(s / 60); if (m < 60) return rtf.format(-m, 'minute')
  const h = Math.round(m / 60); if (h < 24) return rtf.format(-h, 'hour')
  return rtf.format(-Math.round(h / 24), 'day')
}
