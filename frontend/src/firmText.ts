// Plain-language text of the company view's service cards. Pure functions (tested with node --test).
import { t, has } from './i18n/core.ts'

type Svc = { name: string; title: string; purpose: string; state: string; detail: string }

/** Name or purpose of a service: the catalog knows every built-in one (both languages); a service that only the
 *  server knows keeps the server text. */
export function svcText(s: Pick<Svc, 'name' | 'title' | 'purpose'>, field: 'title' | 'purpose'): string {
  return has(`company.svc.${s.name}.${field}`) ? t(`company.svc.${s.name}.${field}`) : s[field]
}

/** The short status sentence under a card in the user's language, or '' when the card has none.
 *  The update watch reports "<n> watched" in English; the page turns it into a sentence (n = 0: what to do). */
export function svcLine(s: Pick<Svc, 'name' | 'state' | 'detail'>): string {
  if (s.name !== 'update-watch' || s.state !== 'ok') return ''
  const m = /^(\d+) watched/.exec(s.detail || '')
  if (!m) return ''
  const n = Number(m[1])
  return n === 0 ? t('company.svc.update-watch.none') : t('company.svc.update-watch.watched', { n })
}
