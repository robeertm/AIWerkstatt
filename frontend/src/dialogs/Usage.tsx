import { useEffect, useState } from 'react'
import type { UsageSummary, LimitStatus, PlanLimit } from '../types'
import * as api from '../api'

import { ErrMsg } from '../ui'

// ---------- real plan-limit status (per-user Claude account connect) ----------
export function fmtResetTime(r: string | null | undefined): string | null {
  if (!r) return null
  const d = new Date(r)
  return isNaN(d.getTime()) ? null : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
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
    } catch { setErr('Could not start — try again.') }
  }
  const finish = async () => {
    setBusy(true); setErr('')
    try { await api.planLimitFinish(code.trim()); setConnecting(false); setCode(''); await load() }
    catch (e: any) { setErr(e?.message || 'Could not connect — check the code.') }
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
          <b style={{ fontSize: '.85rem' }}>Your Claude plan</b>
          <button className="chip" onClick={disconnect} title="Disconnect this Claude account">Disconnect</button>
        </div>
        <div className="row" style={{ gap: '.6rem', flexWrap: 'wrap' }}>
          {pl.session?.pct != null &&
            <span>Session <b>{pl.session.pct}%</b>{r ? <span className="muted"> · resets {r}</span> : null}</span>}
          {pl.weekly?.pct != null && <span className="muted">Week <b>{pl.weekly.pct}%</b></span>}
        </div>
      </div>
    )
  }
  return (
    <div className="card pad stack" style={{ ...box, gap: '.35rem' }}>
      <b style={{ fontSize: '.85rem' }}>Your Claude plan {pl.connected && <span className="muted">· connected (usage unavailable right now)</span>}</b>
      {!connecting ? (
        <>
          <div className="muted" style={{ fontSize: '.78rem' }}>
            Connect your Claude account to see your live session &amp; weekly usage. Read-only; you can disconnect anytime.
          </div>
          <button className="chip" onClick={start} style={{ alignSelf: 'flex-start' }}>🔗 Connect Claude account</button>
        </>
      ) : (
        <>
          <div className="muted" style={{ fontSize: '.78rem' }}>Authorize in the opened tab, then paste the code shown there:</div>
          <input className="input" placeholder="Paste code here" value={code} onChange={(e) => setCode(e.target.value)} />
          <div className="row" style={{ gap: '.4rem' }}>
            <button className="chip primary" disabled={busy || !code.trim()} onClick={finish}>{busy ? '…' : 'Connect'}</button>
            <button className="chip" onClick={() => { setConnecting(false); setCode(''); setErr('') }}>Cancel</button>
          </div>
        </>
      )}
      {err && <div className="muted" style={{ color: 'var(--bad)', fontSize: '.76rem' }} role="alert"><ErrMsg text={err} /></div>}
    </div>
  )
}

// ---------- Usage ----------
export function UsageModal({ onClose }: { onClose: () => void }) {
  const [u, setU] = useState<UsageSummary | null>(null)
  const [mu, setMu] = useState<import('../types').ModelUsage | null>(null)
  useEffect(() => { api.getUsage().then(setU).catch(() => {}); api.getModelUsage().then(setMu).catch(() => {}) }, [])
  const fmt = (n: number) => n.toLocaleString()
  const money = (n: number) => `$${n.toFixed(n < 1 ? 4 : 2)}`
  const Stat = ({ label, s }: { label: string; s: { tokens: number; cost: number; runs: number } }) => (
    <div className="card pad" style={{ flex: 1, background: 'var(--surface-2)' }}>
      <div className="muted" style={{ fontSize: '.72rem' }}>{label}</div>
      <div style={{ fontWeight: 800, fontSize: '1.2rem' }}>{money(s.cost)}</div>
      <div className="muted" style={{ fontSize: '.76rem' }}>{fmt(s.tokens)} tokens · {s.runs} runs</div>
    </div>
  )
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>📊 Usage</b><button className="chip" onClick={onClose}>✕ close</button></div>
        <PlanLimitSection />
        {!u ? <div className="muted pad">Loading…</div> : (
          <>
            <div className="row" style={{ gap: '.6rem', alignItems: 'stretch' }}>
              <Stat label="Today" s={u.today} /><Stat label="All time" s={u.total} />
            </div>
            {u.by_provider.length > 0 && (
              <div className="stack" style={{ gap: '.2rem' }}>
                <div className="muted" style={{ fontSize: '.76rem' }}>By provider</div>
                {u.by_provider.map((p) => (
                  <div key={p.provider} className="between filerow">
                    <b>{p.provider}</b>
                    <span className="muted" style={{ fontSize: '.82rem' }}>{fmt(p.tokens)} tok · {money(p.cost)} · {p.runs} runs</span>
                  </div>
                ))}
              </div>
            )}
            <div className="muted" style={{ fontSize: '.72rem' }}>Output-token usage as reported by each provider. Demo runs are free.</div>
          </>
        )}
        {/* 🤖 Auto-mode overview: which model·intensity combo ran most */}
        {mu?.available && mu.rows.length > 0 && (() => {
          const maxN = Math.max(1, ...mu.rows.map((r) => r.count))
          return (
            <div className="stack" style={{ gap: '.3rem' }}>
              <div className="between" style={{ fontSize: '.76rem' }}>
                <span className="muted">🧠 Model usage (tasks)</span>
                <span className="muted">{mu.top && <b>{mu.top.label}</b>} · {mu.total} total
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
    f(); const t = setInterval(f, 30000); return () => { alive = false; clearInterval(t) }
  }, [])
  if (!l?.active) return null
  const when = l.reset_known && l.resumes_at ? ` at ${l.resumes_at}` : ' once the limit resets'
  return <div className="banner warn">⏸️ Usage limit reached — agents pause and resume automatically{when}.</div>
}
