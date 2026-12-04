import { useEffect, useState } from 'react'
import type { UsageSummary, LimitStatus, PlanLimit } from '../types'
import * as api from '../api'

import { t, fmtClock, fmtAgo } from '../i18n'
import { useGuest } from '../security/role'
import { Overlay } from '../overlay/Overlay'

// ---------- plan status as reported by the unmodified CLI during runs (no sign-in, no provider call) ----------
export function fmtResetTime(r: string | null | undefined): string | null {
  if (!r) return null
  const d = new Date(r)
  return isNaN(d.getTime()) ? null : fmtClock(d.getTime() / 1000, false)
}

export function PlanLimitSection() {
  const [pl, setPl] = useState<PlanLimit | null>(null)
  useEffect(() => { api.getPlanLimit().then(setPl).catch(() => setPl({ available: false })) }, [])
  if (!pl) return null
  const box = { background: 'var(--surface-2)' }
  if (!pl.available) {
    return (
      <div className="card pad stack" style={{ ...box, gap: '.3rem' }}>
        <b style={{ fontSize: '.85rem' }}>{t('usage.plan')}</b>
        <div className="muted" style={{ fontSize: '.78rem' }}>{t('usage.planNone')}</div>
      </div>
    )
  }
  const r = fmtResetTime(pl.session?.resets_at)
  const w = fmtResetTime(pl.weekly?.resets_at)
  const ago = pl.at ? fmtAgo(Date.now() / 1000 - pl.at) : ''
  return (
    <div className="card pad stack" style={{ ...box, gap: '.3rem' }}>
      <b style={{ fontSize: '.85rem' }}>{t('usage.plan')}</b>
      <div className="row" style={{ gap: '.6rem', flexWrap: 'wrap' }}>
        {pl.session?.pct != null &&
          <span>{t('usage.session')} <b>{pl.session.pct}%</b>{r ? <span className="muted"> · {t('usage.resets', { time: r })}</span> : null}</span>}
        {pl.weekly?.pct != null &&
          <span>{t('usage.week')} <b>{pl.weekly.pct}%</b>{w ? <span className="muted"> · {t('usage.resets', { time: w })}</span> : null}</span>}
      </div>
      <div className="muted" style={{ fontSize: '.74rem', color: pl.stale ? 'var(--warn)' : undefined }}>
        {pl.stale ? t('usage.planStale', { ago }) : t('usage.planFrom', { ago })}
      </div>
    </div>
  )
}

// ---------- Usage ----------
export function UsageModal({ onClose }: { onClose: () => void }) {
  const guest = useGuest()
  const [u, setU] = useState<UsageSummary | null>(null)
  const [mu, setMu] = useState<import('../types').ModelUsage | null>(null)
  useEffect(() => { api.getUsage().then(setU).catch(() => {}); api.getModelUsage().then(setMu).catch(() => {}) }, [])
  const money = (n: number) => `$${n.toFixed(n < 1 ? 4 : 2)}`
  const Stat = ({ label, s }: { label: string; s: { tokens: number; cost: number; runs: number } }) => (
    <div className="card pad" style={{ flex: 1, background: 'var(--surface-2)' }}>
      <div className="muted" style={{ fontSize: '.72rem' }}>{label}</div>
      <div style={{ fontWeight: 800, fontSize: '1.2rem' }}>{money(s.cost)}</div>
      <div className="muted" style={{ fontSize: '.76rem' }}>{t('usage.statLine', { tokens: s.tokens, n: s.runs })}</div>
    </div>
  )
  return (
    <Overlay onClose={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>📊 {t('usage.title')}</b><button className="chip" onClick={onClose}>✕ {t('usage.close')}</button></div>
        {!guest && <PlanLimitSection />}
        {!u ? <div className="muted pad">{t('usage.loading')}</div> : (
          <>
            <div className="row" style={{ gap: '.6rem', alignItems: 'stretch' }}>
              <Stat label={t('usage.today')} s={u.today} /><Stat label={t('usage.allTime')} s={u.total} />
            </div>
            {u.by_provider.length > 0 && (
              <div className="stack" style={{ gap: '.2rem' }}>
                <div className="muted" style={{ fontSize: '.76rem' }}>{t('usage.byProvider')}</div>
                {u.by_provider.map((p) => (
                  <div key={p.provider} className="between filerow">
                    <b>{p.provider}</b>
                    <span className="muted" style={{ fontSize: '.82rem' }}>{t('usage.providerLine', { tokens: p.tokens, cost: money(p.cost), n: p.runs })}</span>
                  </div>
                ))}
              </div>
            )}
            <div className="muted" style={{ fontSize: '.72rem' }}>{t('usage.footnote')}</div>
          </>
        )}
        {/* 🤖 Auto-mode overview: which model·intensity combo ran most */}
        {mu?.available && mu.rows.length > 0 && (() => {
          const maxN = Math.max(1, ...mu.rows.map((r) => r.count))
          return (
            <div className="stack" style={{ gap: '.3rem' }}>
              <div className="between" style={{ fontSize: '.76rem' }}>
                <span className="muted">🧠 {t('usage.modelUsage')}</span>
                <span className="muted">{mu.top && <b>{mu.top.label}</b>} · {t('usage.total', { n: mu.total })}
                  {mu.auto_total > 0 && ` · ${Math.round((mu.auto_total / mu.total) * 100)}% 🤖`}</span>
              </div>
              {mu.rows.slice(0, 6).map((r) => (
                <div key={r.model + r.effort} className="row" style={{ gap: '.5rem', fontSize: '.8rem' }}>
                  <span style={{ width: '8rem', flex: '0 0 auto' }} title={r.label}>{r.label}</span>
                  <div style={{ flex: 1, height: 12, borderRadius: 6, background: 'var(--surface-2)', overflow: 'hidden' }}>
                    <div style={{ width: `${(r.count / maxN) * 100}%`, height: '100%', background: 'var(--accent, #8b5cf6)' }} />
                  </div>
                  <span className="muted" style={{ width: '4rem', textAlign: 'right', flex: '0 0 auto' }}>
                    {r.count}{r.auto > 0 ? ` · ${r.auto}🤖` : ''}</span>
                </div>
              ))}
            </div>
          )
        })()}
      </div>
    </Overlay>
  )
}

// ---------- Banners ----------
export function LimitBanner() {
  const [l, setL] = useState<LimitStatus | null>(null)
  useEffect(() => {
    let alive = true; const f = () => api.getLimit().then((d) => { if (alive) setL(d) }).catch(() => {})
    f(); const iv = setInterval(f, 30000); return () => { alive = false; clearInterval(iv) }
  }, [])
  if (!l?.active) return null
  const msg = l.reset_known && l.resumes_at ? t('usage.limitAt', { time: l.resumes_at }) : t('usage.limitReset')
  return <div className="banner warn">⏸️ {msg}</div>
}
