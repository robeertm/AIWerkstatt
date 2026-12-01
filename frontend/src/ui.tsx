import { useSyncExternalStore } from 'react'
import * as api from './api'
import { parts, OFFLINE } from './friendly'


// Friendly error: what happened (bold) + "What now?" on its own line. Text comes from friendly.ts, never raw.
export function ErrMsg({ text }: { text: string }) {
  const { what, now } = parts(text)
  return <span className="errmsg">{now ? <b>{what}</b> : what}{now && <span className="errnow">{now}</span>}</span>
}

// Shown on every page while the server doesn't answer; leaves by itself with the next answer.
export function OfflineBanner() {
  const off = useSyncExternalStore(api.subscribeOffline, api.isOffline)
  if (!off) return null
  return <div className="banner offline" role="alert"><span>📡</span><ErrMsg text={OFFLINE} /></div>
}

// ---------- helpers ----------
export function relTime(iso: string): string {
  const s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000))
  if (s < 60) return 'just now'
  const m = Math.round(s / 60); if (m < 60) return `${m} min ago`
  const h = Math.round(m / 60); if (h < 24) return `${h} h ago`
  return `${Math.round(h / 24)} d ago`
}
export const STATUS: Record<string, { label: string; color: string }> = {
  working: { label: 'working', color: 'var(--warn)' },
  retrying: { label: 'retrying…', color: 'var(--warn)' },
  queued: { label: 'queued', color: 'var(--muted)' },
  waiting: { label: 'waiting for limit', color: 'var(--warn)' },
  review: { label: 'awaiting review', color: 'var(--warn)' },
  done: { label: 'done', color: 'var(--good)' },
  stopped: { label: 'stopped', color: 'var(--bad)' },
  failed: { label: 'failed', color: 'var(--bad)' },
}
export function Pill({ status }: { status: string }) {
  const s = STATUS[status] || STATUS.done
  return <span className="pill" style={{ color: s.color, background: 'currentColor' }}>
    <span style={{ color: 'var(--on-status)', mixBlendMode: 'normal' }}>{s.label}</span></span>
}
// Service token that created a task ("api:<name>" → "via <name>"); nothing for ordinary tasks.
export function OriginBadge({ origin }: { origin?: string | null }) {
  if (!origin) return null
  const name = origin.startsWith('api:') ? origin.slice(4) : origin
  return <span className="origin-badge" title={`Created through the service token "${name}"`}>🤖 <span className="origin-name">via {name}</span></span>
}
export function Working({ color }: { color: string }) {
  return <span className="dots" style={{ color }}><span /><span /><span /></span>
}
