import { useEffect, useRef, useState } from 'react'
import type { QuotaView } from './types'
import * as api from './api'
import { t, fmtNum, fmtDateTime } from './i18n'

const PL = 30, PR = 8, PT = 8, PB = 26

function dayLabel(ts: number): string {
  return fmtDateTime(ts * 1000, { weekday: 'short', hour: '2-digit', minute: '2-digit' })
}
function pctText(v: number | null | undefined, signed = false): string {
  if (v == null) return '–'
  const n = fmtNum(v, { maximumFractionDigits: Math.abs(v) >= 10 ? 0 : 1, minimumFractionDigits: Math.abs(v) >= 10 ? 0 : 1 })
  return (signed && v > 0 ? '+' : '') + n + ' %'
}
function age(s: number | null | undefined): string {
  if (s == null) return '–'
  if (s < 90) return t('quota.ageSec', { n: s })
  if (s < 5400) return t('quota.ageMin', { n: Math.round(s / 60) })
  return t('quota.ageHour', { n: Math.round(s / 3600) })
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
    <svg className="qchart" width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={t('quota.chartLabel')} data-testid="quota-chart">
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
      <text x={PL} y={H - 6} className="qaxis">{t('quota.start', { when: dayLabel(c.start_ts) })}</text>
      <text x={W - PR} y={H - 6} textAnchor="end" className="qaxis">{t('quota.reset', { when: dayLabel(c.reset_ts) })}</text>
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
    f(); const iv = setInterval(f, 15000)
    document.addEventListener('visibilitychange', f)
    return () => { alive = false; clearInterval(iv); document.removeEventListener('visibilitychange', f) }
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
        <b>📈 {t('quota.title')}</b>
        {q.plan && <span className="chip" style={{ cursor: 'default', color: 'var(--muted)' }}>{q.plan}</span>}
        {q.stale && q.mode !== 'off' && <span className="chip" style={{ cursor: 'default', color: 'var(--warn)' }}>{t('quota.noRecentRound')}</span>}
      </div>
      <div className="slotbar" data-testid="quota-mode">
        <span className="slotbar-label">{t('quota.controller')}</span>
        <div className="slotbar-pick" role="group" aria-label={t('quota.modeLabel')}>
          {(['off', 'observe', 'on'] as const).map((m) => (
            <button key={m} type="button" className={`slotbtn qmode${q.mode === m ? ' on' : ''}`} aria-pressed={q.mode === m}
                    onClick={() => q.mode !== m && pick(m)}>{t(`quota.mode.${m}`)}</button>
          ))}
        </div>
        {err && <span className="slotbar-err">{err}</span>}
      </div>
      {noSource ? (
        <p className="muted qsentence" data-testid="quota-empty">
          {q.state === 'unlimited' ? t('quota.unlimited') : t('quota.noSource')}
        </p>
      ) : q.mode === 'off' ? (
        <p className="muted qsentence">{t('quota.off')}</p>
      ) : (
        <>
          <p className="qsentence" data-testid="quota-sentence">{q.sentence}</p>
          <div className="qstats">
            <div className="qstat"><span className="muted">{t('quota.used')}</span><b>{pctText(w.actual_pct)}</b></div>
            <div className="qstat"><span className="muted">{t('quota.targetNow')}</span><b>{pctText(w.target_pct)}</b></div>
            <div className="qstat"><span className="muted">{t('quota.gap')}</span>
              <b style={{ color: ahead ? 'var(--warn)' : 'var(--good)' }}>{pctText(w.gap_pct, true)}</b></div>
            <div className="qstat"><span className="muted">{t('quota.buildSlots')}</span>
              <b>{s.build_active ?? '–'}{s.build_target != null && s.build_target !== s.build_active ? ` → ${s.build_target}` : ''}
                {s.build_max != null ? <span className="muted"> {t('quota.of', { max: s.build_max })}</span> : null}</b></div>
          </div>
          {q.curve && <Chart c={q.curve} />}
          <div className="qlegend">
            <span><i className="lg lg-target" />{t('quota.target')}</span>
            <span><i className="lg lg-actual" />{t('quota.used')}</span>
            {q.curve && q.curve.forecast.length > 1 && <span><i className="lg lg-forecast" />{t('quota.forecast')}</span>}
            {q.window && <span className="muted">{q.window.target_pct != null ? t('quota.shortWindowTarget', { pct: pctText(q.window.pct), target: pctText(q.window.target_pct) }) : t('quota.shortWindow', { pct: pctText(q.window.pct) })}</span>}
            {s.hand_cap != null && <span className="muted">{t('quota.handLimit', { n: s.hand_cap })}</span>}
            <span className="muted">{w.estimated ? t('quota.measuredEstimated', { age: age(q.measurement.age_s) }) : t('quota.measured', { age: age(q.measurement.age_s) })}</span>
          </div>
        </>
      )}
      {q.events.length > 0 && q.mode !== 'off' && !noSource && (
        <ul className="qevents" aria-label={t('quota.events')}>
          {q.events.slice(0, 3).map((e, i) => (
            <li key={i}><span className="muted">{fmtDateTime(e.at, { weekday: 'short', hour: '2-digit', minute: '2-digit' })}</span>{' '}
              {e.kind === 'switch' ? (e.observed_only ? t('quota.eventSwitchObserved', { before: e.before, after: e.after }) : t('quota.eventSwitch', { before: e.before, after: e.after })) : t('quota.eventMode', { before: e.before, after: e.after })}
              {e.reason ? <span className="muted"> · {e.reason}</span> : null}</li>
          ))}
        </ul>
      )}
    </div>
  )
}
