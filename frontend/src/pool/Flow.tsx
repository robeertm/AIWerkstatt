import { useCallback, useEffect, useState } from 'react'
import type { Project, FlowItem, FlowStage, ReviewFlow } from '../types'
import * as api from '../api'
import { parts } from '../friendly'

import { ErrMsg } from '../ui'

// ---------- Build → review flow (admins; build/review split, part 2) ----------
export const FLOW_STAGES: { id: FlowStage; label: string; hint: string }[] = [
  { id: 'plan', label: 'Plan', hint: 'waiting in the queue' },
  { id: 'build', label: 'Build', hint: 'a builder is working' },
  { id: 'review', label: 'Review', hint: 'checks and reviewer' },
  { id: 'rework', label: 'Rework', hint: 'back to the builder' },
  { id: 'release', label: 'Release', hint: 'green, not live yet' },
  { id: 'live', label: 'Live', hint: 'deployed after green' },
]
export const STAGE_LABEL: Record<FlowStage, string> = { plan: 'Plan', build: 'Build', review: 'Review', rework: 'Rework', release: 'Release', live: 'Live', escalated: 'Escalated' }
export function sinceText(ts: number | null): string {
  if (!ts) return ''
  const m = Math.max(0, Math.floor((Date.now() / 1000 - ts) / 60))
  return m < 1 ? 'since <1 min' : m < 60 ? `since ${m} min` : m < 1440 ? `since ${Math.floor(m / 60)} h ${m % 60} min` : `since ${Math.floor(m / 1440)} d`
}
export function flowDetail(it: FlowItem): string {
  const parts: string[] = []
  if (it.round) parts.push(`round ${it.round} of ${it.rounds_max}`)
  if (it.stage === 'review') {
    parts.push(it.job_phase === 'waiting_runner' ? 'checks waiting' : it.job_phase === 'running' ? 'checks running'
      : it.job_phase === 'in_review' ? 'reviewer deciding' : it.checks_green ? 'checks green, reviewer next' : 'checks red, reviewer next')
  } else if (it.stage === 'rework') {
    parts.push(`${it.findings} finding${it.findings === 1 ? '' : 's'}`)
    parts.push(it.working ? 'builder fixing' : 'waiting for the builder')
  } else if (it.stage === 'release') parts.push(it.release && it.release !== 'none' ? `release: ${it.release}` : 'ready to release')
  else if (it.stage === 'escalated') parts.push('a human decides')
  const s = sinceText(it.since)
  if (s) parts.push(s)
  return parts.join(' · ')
}
// Polls only while the tab is visible; hidden while the switch is off and nothing is in the flow.
export function FlowCard({ names, onOpenThread }: { names: Record<string, string>; onOpenThread: (tid: number) => void }) {
  const [flow, setFlow] = useState<ReviewFlow | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => {
    if (document.visibilityState !== 'visible') return
    api.getReviewFlow().then(setFlow).catch(() => {})
  }, [])
  useEffect(() => {
    load(); const t = setInterval(load, 8000)
    document.addEventListener('visibilitychange', load)
    return () => { clearInterval(t); document.removeEventListener('visibilitychange', load) }
  }, [load])
  if (!flow || !Array.isArray(flow.items)) return null
  const jobsTotal = Object.values(flow.jobs || {}).reduce((a, b) => a + b, 0)
  if (flow.mode === 'off' && !flow.items.length && !jobsTotal) return null
  const max = flow.slots?.active ?? flow.slots?.max ?? 0
  const pickSlots = (n: number) => {
    if (busy) return
    setBusy(true); setErr(null)
    api.setReviewSettings({ review_slots: n }).then(load).catch((e) => setErr(String(e?.message || e))).finally(() => setBusy(false))
  }
  const escalated = flow.items.filter((it) => it.stage === 'escalated')
  const shown = flow.items.slice(0, 8)
  return (
    <div className="card pad flowcard" data-testid="flow-card">
      <div className="row" style={{ flexWrap: 'wrap', gap: '.5rem' }}>
        <b>🔀 Build → review flow</b>
        <span className="chip" style={{ cursor: 'default', color: flow.mode === 'off' ? 'var(--muted)' : 'var(--good)' }}>
          {flow.mode === 'off' ? 'switch off' : flow.mode === 'probe' ? 'probe' : 'on'}</span>
        <span className="muted flow-sub">rework up to {flow.settings.rounds_max} rounds, then a human decides</span>
      </div>
      <div className="flowstages" role="list">
        {FLOW_STAGES.map((st) => (
          <div key={st.id} className={`flowstage st-${st.id}${flow.counts[st.id] ? ' has' : ''}`} role="listitem" data-testid={`flow-stage-${st.id}`}>
            <span className="fs-label">{st.label}</span>
            <span className="fs-count">{flow.counts[st.id] || 0}</span>
            <span className="fs-hint">{st.hint}</span>
          </div>
        ))}
      </div>
      {escalated.length > 0 && (
        <div className="flow-alert" role="alert" data-testid="flow-escalated">🛑 {escalated.length} escalated after {flow.settings.rounds_max} rounds — a human decides</div>
      )}
      {shown.length > 0 && (
        <ul className="flowlist">
          {shown.map((it) => (
            <li key={it.thread_id}>
              <button type="button" className="flowrow" onClick={() => onOpenThread(it.thread_id)} data-testid="flow-row">
                <span className={`flowchip st-${it.stage}`}>{STAGE_LABEL[it.stage]}</span>
                <span className="fr-main">
                  <span className="fr-title">{(it.project && names[it.project]) || 'Project'}{it.title ? ` — ${it.title}` : ''}</span>
                  <span className="fr-meta muted">{flowDetail(it) || '\u00a0'}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {!shown.length && <div className="muted" style={{ fontSize: '.8rem' }}>Nothing in the flow right now. Builders hand over with a commit and checks; the review decides.</div>}
      {max > 1 && (
        <div className="slotbar" data-testid="review-slotbar" style={{ margin: 0 }}>
          <span className="slotbar-label">Reviewer slots</span>
          <div className="slotbar-pick" role="group" aria-label="Reviewer slots">
            {Array.from({ length: Math.min(4, max - 1) + 1 }, (_, n) => (
              <button key={n} type="button" className={`slotbtn${n === flow.settings.review_slots ? ' on' : ''}`} disabled={busy}
                      aria-pressed={n === flow.settings.review_slots} onClick={() => n !== flow.settings.review_slots && pickSlots(n)}>{n}</button>
            ))}
          </div>
          <span className="muted" style={{ fontSize: '.75rem' }}>{flow.mode === 'off' ? 'used once the switch is on' : `of ${max} active slots`}</span>
          {err && <span className="slotbar-err"><ErrMsg text={err} /></span>}
        </div>
      )}
    </div>
  )
}

