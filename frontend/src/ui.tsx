import { useSyncExternalStore } from 'react'
import * as api from './api'
import { parts, offlineText } from './friendly'
import { t, fmtAgo, getLang, setLang, LANGS, type Lang } from './i18n'

// Friendly error: what happened (bold) + "What now?" on its own line. Text comes from friendly.ts, never raw.
export function ErrMsg({ text }: { text: string }) {
  const { what, now } = parts(text)
  return <span className="errmsg">{now ? <b>{what}</b> : what}{now && <span className="errnow">{now}</span>}</span>
}

/** One shape for every page the signed-in person may not open: the same card as the others, one sentence, a way back. */
export function NoAccessCard({ text }: { text: string }) {
  return (
    <div className="card pad stack" role="status" data-noaccess>
      <p className="muted" style={{ margin: 0 }}>{text}</p>
      <div><a className="btn linkbtn" href="#/gallery">{t('access.back')}</a></div>
    </div>
  )
}

/** A whole page (title + no-access card) for views that did not get as far as drawing their own head. */
export function NoAccessPage({ icon, title, text }: { icon: string; title: string; text: string }) {
  return (
    <div className="wrap fadein">
      <div className="stack orgpage">
        <div className="between orgtop"><h2 className="firmtitle"><span aria-hidden>{icon}</span> {title}</h2></div>
        <NoAccessCard text={text} />
      </div>
    </div>
  )
}

// Shown on every page while the server doesn't answer; leaves by itself with the next answer.
export function OfflineBanner() {
  const off = useSyncExternalStore(api.subscribeOffline, api.isOffline)
  if (!off) return null
  return <div className="banner offline" role="alert"><span>📡</span><ErrMsg text={offlineText()} /></div>
}

// ---------- helpers ----------
export function relTime(iso: string): string {
  return fmtAgo((Date.now() - new Date(iso).getTime()) / 1000)
}
/** Colour per task status; the words come from the catalog (`status.<id>`), see `statusLabel`. */
export const STATUS: Record<string, { color: string }> = {
  working: { color: 'var(--warn)' },
  retrying: { color: 'var(--warn)' },
  queued: { color: 'var(--muted)' },
  waiting: { color: 'var(--warn)' },
  review: { color: 'var(--warn)' },
  done: { color: 'var(--good)' },
  stopped: { color: 'var(--bad)' },
  failed: { color: 'var(--bad)' },
}
export const statusLabel = (status: string): string => t(`status.${STATUS[status] ? status : 'done'}`)
export function Pill({ status }: { status: string }) {
  const s = STATUS[status] || STATUS.done
  return <span className="pill" style={{ color: s.color, background: 'currentColor' }}>
    <span style={{ color: 'var(--on-status)', mixBlendMode: 'normal' }}>{statusLabel(status)}</span></span>
}
// Service token that created a task ("api:<name>" → "via <name>"); nothing for ordinary tasks.
export function OriginBadge({ origin }: { origin?: string | null }) {
  if (!origin) return null
  const name = origin.startsWith('api:') ? origin.slice(4) : origin
  return <span className="origin-badge" title={t('origin.title', { name })}>🤖 <span className="origin-name">{t('origin.via', { name })}</span></span>
}
export function Working({ color }: { color: string }) {
  return <span className="dots" style={{ color }}><span /><span /><span /></span>
}

/** Language switch (English / Deutsch); the choice is remembered in this browser. */
export function LangSwitch() {
  return (
    <select className="chip langsel" aria-label={t('lang.label')} title={t('lang.label')} value={getLang()}
      onChange={(e) => setLang(e.target.value as Lang, { persist: true })}>
      {LANGS.map((l) => <option key={l.id} value={l.id} title={l.label}>{l.id.toUpperCase()}</option>)}
    </select>
  )
}
