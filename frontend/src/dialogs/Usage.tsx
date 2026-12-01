import { useEffect, useState } from 'react'
import type { UsageSummary, LimitStatus, PlanLimit } from '../types'
import * as api from '../api'

import { ErrMsg } from '../ui'
import { t, fmtClock } from '../i18n'
import { useGuest } from '../security/role'

// ---------- real plan-limit status (per-user Claude account connect) ----------
export function fmtResetTime(r: string | null | undefined): string | null {
  if (!r) return null
  const d = new Date(r)
  return isNaN(d.getTime()) ? null : fmtClock(d.getTime() / 1000, false)
}

export function PlanLimitSection() {
  const [pl, setPl] = useState<PlanLimit | null>(null)
  const [connecting, setConnecting] = useState(false)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const load = () => api.getPlanLimit().then(setPl).catch(() => setPl({ connected: false }))
  useEffect(() => { load() }, [])

  const start = async () => {
    setErr('')
    try {
      const { url } = await api.planLimitStart()
      window.open(url, '_blank', 'noopener')
      setConnecting(true)
    } catch { setErr(t('usage.startFail')) }
  }
  const finish = async () => {
    setBusy(true); setErr('')
    try { await api.planLimitFinish(code.trim()); setConnecting(false); setCode(''); await load() }
    catch (e: any) { setErr(e?.message || t('usage.connectFail')) }
    finally { setBusy(false) }
  }
  const disconnect = async () => { await api.planLimitDisconnect().catch(() => {}); await load() }

  if (!pl) return null
  const box = { background: 'var(--surface-2)' }

  if (pl.connected && pl.available) {
    const r = fmtResetTime(pl.session?.resets_at)
    return (
      <div className="card pad stack" style={{ ...box, gap: '.3rem' }}>
        <div className="between">
          <b style={{ fontSize: '.85rem' }}>{t('usage.plan')}</b>
          <button className="chip" onClick={disconnect} title={t('usage.disconnectTitle')}>{t('usage.disconnect')}</button>
        </div>
        <div className="row" style={{ gap: '.6rem', flexWrap: 'wrap' }}>
          {pl.session?.pct != null &&
            <span>{t('usage.session')} <b>{pl.session.pct}%</b>{r ? <span className="muted"> · {t('usage.resets', { time: r })}</span> : null}</span>}
          {pl.weekly?.pct != null && <span className="muted">{t('usage.week')} <b>{pl.weekly.pct}%</b></span>}
        </div>
      </div>
    )
  }
  return (
    <div className="card pad stack" style={{ ...box, gap: '.35rem' }}>
      <b style={{ fontSize: '.85rem' }}>{t('usage.plan')} {pl.connected && <span className="muted">· {t('usage.connectedNoUsage')}</span>}</b>
      {!connecting ? (
        <>
          <div className="muted" style={{ fontSize: '.78rem' }}>
            {t('usage.connectIntro')}
          </div>
          <button className="chip" onClick={start} style={{ alignSelf: 'flex-start' }}>🔗 {t('usage.connectAccount')}</button>
        </>
      ) : (
        <>
          <div className="muted" style={{ fontSize: '.78rem' }}>{t('usage.authorize')}</div>
          <input className="input" placeholder={t('usage.pasteCode')} value={code} onChange={(e) => setCode(e.target.value)} />
          <div className="row" style={{ gap: '.4rem' }}>
            <button className="chip primary" disabled={busy || !code.trim()} onClick={finish}>{busy ? '…' : t('usage.connect')}</button>
            <button className="chip" onClick={() => { setConnecting(false); setCode(''); setErr('') }}>{t('usage.cancel')}</button>
          </div>
        </>
      )}
      {err && <div className="muted" style={{ color: 'var(--bad)', fontSize: '.76rem' }} role="alert"><ErrMsg text={err} /></div>}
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
    <div className="scrim" onClick={onClose}>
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
    </div>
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
