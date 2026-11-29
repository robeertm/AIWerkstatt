import { useEffect, useRef, useState } from 'react'
import type { QuotaView } from './types'
import * as api from './api'

const PL = 30, PR = 8, PT = 8, PB = 26

function dayLabel(ts: number): string {
  return new Date(ts * 1000).toLocaleDateString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' })
}
function pctText(v: number | null | undefined, signed = false): string {
  if (v == null) return '–'
  const t = Math.abs(v) >= 10 ? v.toFixed(0) : v.toFixed(1)
  return (signed && v > 0 ? '+' : '') + t + ' %'
}
function age(s: number | null | undefined): string {
  if (s == null) return '–'
  if (s < 90) return `${s} s`
  if (s < 5400) return `${Math.round(s / 60)} min`
  return `${Math.round(s / 3600)} h`
}

function Chart({ c }: { c: NonNullable<QuotaView['curve']> }) {
  // The drawing uses the real pixel width of its box, so the 11 px labels stay 11 px on a phone and on a wide screen.
  const box = useRef<HTMLDivElement>(null)
  const [W, setW] = useState(360)
  useEffect(() => {
    const el = box.current
    if (!el) return
    const measure = () => setW(Math.max(260, Math.round(el.getBoundingClientRect().width)))
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(measure); ro.observe(el)
    return () => ro.disconnect()
  }, [])
  const H = Math.max(150, Math.min(230, Math.round(W * 0.36)))
  const x = (ts: number) => PL + ((ts - c.start_ts) / Math.max(1, c.reset_ts - c.start_ts)) * (W - PL - PR)
  const y = (p: number) => PT + (1 - Math.min(100, Math.max(0, p)) / 100) * (H - PT - PB)
  const line = (pts: { ts: number; pct: number | null }[]) =>
    pts.filter((p) => p.pct != null).map((p, i) => `${i ? 'L' : 'M'}${x(p.ts).toFixed(1)},${y(p.pct as number).toFixed(1)}`).join(' ')
  const nowX = x(c.now_ts)
  return (
    <div ref={box} className="qchartbox">
    <svg className="qchart" width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Weekly usage against the target curve" data-testid="quota-chart">
      {[0, 50, 100].map((g) => (
        <g key={g}>
          <line x1={PL} x2={W - PR} y1={y(g)} y2={y(g)} className="qgrid" />
          <text x={PL - 6} y={y(g) + 4} textAnchor="end" className="qaxis">{g}</text>
        </g>
      ))}
      <line x1={x(c.goal_ts)} x2={x(c.goal_ts)} y1={PT} y2={H - PB} className="qgoal" />
      <path d={line(c.target)} className="qtarget" fill="none" />
      {c.forecast.length > 1 && <path d={line(c.forecast)} className="qforecast" fill="none" />}
      {c.actual.length > 1 && <path d={line(c.actual)} className="qactual" fill="none" />}
      {c.actual.length === 1 && c.actual[0].pct != null && <circle cx={x(c.actual[0].ts)} cy={y(c.actual[0].pct)} r={3} className="qdot" />}
      <line x1={nowX} x2={nowX} y1={PT} y2={H - PB} className="qnow" />
      <text x={PL} y={H - 6} className="qaxis">Start {dayLabel(c.start_ts)}</text>
      <text x={W - PR} y={H - 6} textAnchor="end" className="qaxis">Reset {dayLabel(c.reset_ts)}</text>
    </svg>
    </div>
  )
}

// Quota controller card (admins): target curve of the plan week and the build slots it moves. Polls only while the tab is visible.
export default function QuotaCard() {
  const [q, setQ] = useState<QuotaView | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    const f = () => {
      if (document.visibilityState !== 'visible') return
      api.getQuota().then((d) => { if (alive) setQ(d) }).catch(() => {})
    }
    f(); const t = setInterval(f, 15000)
    document.addEventListener('visibilitychange', f)
    return () => { alive = false; clearInterval(t); document.removeEventListener('visibilitychange', f) }
  }, [])
  if (!q) return null
  const pick = (m: 'off' | 'observe' | 'on') => {
    setErr(null)
    api.setQuotaMode(m).then(setQ).catch((e) => setErr(String(e?.message || e)))
  }
  const noSource = q.state === 'no_source' || q.state === 'unlimited'
  const s = q.slots, w = q.week
  const ahead = (w.gap_pct ?? 0) > 0
  return (
    <div className="card pad quotacard" style={{ marginBottom: '1.2rem' }} data-testid="quota-card">
      <div className="row" style={{ flexWrap: 'wrap', gap: '.5rem' }}>
        <b>📈 Quota</b>
        {q.plan && <span className="chip" style={{ cursor: 'default', color: 'var(--muted)' }}>{q.plan}</span>}
        {q.stale && q.mode !== 'off' && <span className="chip" style={{ cursor: 'default', color: 'var(--warn)' }}>no recent round</span>}
      </div>
      <div className="slotbar" data-testid="quota-mode">
        <span className="slotbar-label">Controller</span>
        <div className="slotbar-pick" role="group" aria-label="Quota controller mode">
          {(['off', 'observe', 'on'] as const).map((m) => (
            <button key={m} type="button" className={`slotbtn qmode${q.mode === m ? ' on' : ''}`} aria-pressed={q.mode === m}
                    onClick={() => q.mode !== m && pick(m)}>{m === 'observe' ? 'Observe' : m === 'on' ? 'On' : 'Off'}</button>
          ))}
        </div>
        {err && <span className="slotbar-err">{err}</span>}
      </div>
      {noSource ? (
        <p className="muted qsentence" data-testid="quota-empty">
          {q.state === 'unlimited' ? 'The pool has no slot limit, so there is nothing to control.'
            : 'No usage source yet. Connect a Claude account under Plan limit, or point the app at a usage file (AIWERKSTATT_QUOTA_USAGE_FILE). Until then the controller does nothing.'}
        </p>
      ) : q.mode === 'off' ? (
        <p className="muted qsentence">The controller is off. Slots are set by hand.</p>
      ) : (
        <>
          <p className="qsentence" data-testid="quota-sentence">{q.sentence}</p>
          <div className="qstats">
            <div className="qstat"><span className="muted">Used</span><b>{pctText(w.actual_pct)}</b></div>
            <div className="qstat"><span className="muted">Target now</span><b>{pctText(w.target_pct)}</b></div>
            <div className="qstat"><span className="muted">Gap</span>
              <b style={{ color: ahead ? 'var(--warn)' : 'var(--good)' }}>{pctText(w.gap_pct, true)}</b></div>
            <div className="qstat"><span className="muted">Build slots</span>
              <b>{s.build_active ?? '–'}{s.build_target != null && s.build_target !== s.build_active ? ` → ${s.build_target}` : ''}
                {s.build_max != null ? <span className="muted"> of {s.build_max}</span> : null}</b></div>
          </div>
          {q.curve && <Chart c={q.curve} />}
          <div className="qlegend">
            <span><i className="lg lg-target" />Target</span>
            <span><i className="lg lg-actual" />Used</span>
            {q.curve && q.curve.forecast.length > 1 && <span><i className="lg lg-forecast" />Forecast</span>}
            {q.window && <span className="muted">Short window {pctText(q.window.pct)}{q.window.target_pct != null ? ` (target ${pctText(q.window.target_pct)})` : ''}</span>}
            {s.hand_cap != null && <span className="muted">Hand limit {s.hand_cap}</span>}
            <span className="muted">Measured {age(q.measurement.age_s)} ago{w.estimated ? ', estimated in between' : ''}</span>
          </div>
        </>
      )}
      {q.events.length > 0 && q.mode !== 'off' && !noSource && (
        <ul className="qevents" aria-label="Recent controller events">
          {q.events.slice(0, 3).map((e, i) => (
            <li key={i}><span className="muted">{new Date(e.at).toLocaleString(undefined, { weekday: 'short', hour: '2-digit', minute: '2-digit' })}</span>{' '}
              {e.kind === 'switch' ? `slots ${e.before} → ${e.after}${e.observed_only ? ' (would switch)' : ''}` : `mode ${e.before} → ${e.after}`}
              {e.reason ? <span className="muted"> · {e.reason}</span> : null}</li>
          ))}
        </ul>
      )}
    </div>
  )
}
