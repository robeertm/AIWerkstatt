import { useCallback, useEffect, useState } from 'react'
import type { Project, FlowItem, FlowStage, ReviewFlow } from '../types'
import * as api from '../api'
import { parts } from '../friendly'

import { ErrMsg } from '../ui'
import { t } from '../i18n'

// ---------- Build → review flow (admins; build/review split, part 2) ----------
// Labels and hints come from the catalog (flow.stage.<id>, flow.hint.<id>) when rendered, so a language switch applies at once.
export const FLOW_STAGES: { id: Exclude<FlowStage, 'escalated'> }[] = [
  { id: 'plan' }, { id: 'build' }, { id: 'review' }, { id: 'rework' }, { id: 'release' }, { id: 'live' },
]
export const stageLabel = (stage: FlowStage): string => t(`flow.stage.${stage}`)
export function sinceText(ts: number | null): string {
  if (!ts) return ''
  const m = Math.max(0, Math.floor((Date.now() / 1000 - ts) / 60))
  return m < 1 ? t('flow.sinceUnderMin') : m < 60 ? t('flow.sinceMin', { m }) : m < 1440 ? t('flow.sinceHourMin', { h: Math.floor(m / 60), m: m % 60 }) : t('flow.sinceDay', { d: Math.floor(m / 1440) })
}
export function flowDetail(it: FlowItem): string {
  const parts: string[] = []
  if (it.round) parts.push(t('flow.round', { round: it.round, max: it.rounds_max }))
  if (it.stage === 'review') {
    parts.push(it.job_phase === 'waiting_runner' ? t('flow.checksWaiting') : it.job_phase === 'running' ? t('flow.checksRunning')
      : it.job_phase === 'in_review' ? t('flow.reviewerDeciding') : it.checks_green ? t('flow.checksGreen') : t('flow.checksRed'))
  } else if (it.stage === 'rework') {
    parts.push(t('flow.findings', { n: it.findings }))
    parts.push(it.working ? t('flow.builderFixing') : t('flow.waitingBuilder'))
  } else if (it.stage === 'release') parts.push(it.release && it.release !== 'none' ? t('flow.releaseState', { release: it.release }) : t('flow.readyToRelease'))
  else if (it.stage === 'escalated') parts.push(t('flow.humanDecides'))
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
    load(); const iv = setInterval(load, 8000)
    document.addEventListener('visibilitychange', load)
    return () => { clearInterval(iv); document.removeEventListener('visibilitychange', load) }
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
        <b>🔀 {t('flow.title')}</b>
        <span className="chip" style={{ cursor: 'default', color: flow.mode === 'off' ? 'var(--muted)' : 'var(--good)' }}>
          {flow.mode === 'off' ? t('flow.modeOff') : flow.mode === 'probe' ? t('flow.modeProbe') : t('flow.modeOn')}</span>
        <span className="muted flow-sub">{t('flow.reworkNote', { n: flow.settings.rounds_max })}</span>
      </div>
      <div className="flowstages" role="list">
        {FLOW_STAGES.map((st) => (
          <div key={st.id} className={`flowstage st-${st.id}${flow.counts[st.id] ? ' has' : ''}`} role="listitem" data-testid={`flow-stage-${st.id}`}>
            <span className="fs-label">{t(`flow.stage.${st.id}`)}</span>
            <span className="fs-count">{flow.counts[st.id] || 0}</span>
            <span className="fs-hint">{t(`flow.hint.${st.id}`)}</span>
          </div>
        ))}
      </div>
      {escalated.length > 0 && (
        <div className="flow-alert" role="alert" data-testid="flow-escalated">🛑 {t('flow.escalated', { n: escalated.length, rounds: flow.settings.rounds_max })}</div>
      )}
      {shown.length > 0 && (
        <ul className="flowlist">
          {shown.map((it) => (
            <li key={it.thread_id}>
              <button type="button" className="flowrow" onClick={() => onOpenThread(it.thread_id)} data-testid="flow-row">
                <span className={`flowchip st-${it.stage}`}>{stageLabel(it.stage)}</span>
                <span className="fr-main">
                  <span className="fr-title">{(it.project && names[it.project]) || t('flow.projectFallback')}{it.title ? ` — ${it.title}` : ''}</span>
                  <span className="fr-meta muted">{flowDetail(it) || '\u00a0'}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {!shown.length && <div className="muted" style={{ fontSize: '.8rem' }}>{t('flow.empty')}</div>}
      {max > 1 && (
        <div className="slotbar" data-testid="review-slotbar" style={{ margin: 0 }}>
          <span className="slotbar-label">{t('flow.reviewerSlots')}</span>
          <div className="slotbar-pick" role="group" aria-label={t('flow.reviewerSlots')}>
            {Array.from({ length: Math.min(4, max - 1) + 1 }, (_, n) => (
              <button key={n} type="button" className={`slotbtn${n === flow.settings.review_slots ? ' on' : ''}`} disabled={busy}
                      aria-pressed={n === flow.settings.review_slots} onClick={() => n !== flow.settings.review_slots && pickSlots(n)}>{n}</button>
            ))}
          </div>
          <span className="muted" style={{ fontSize: '.75rem' }}>{flow.mode === 'off' ? t('flow.usedWhenOn') : t('flow.ofActive', { max })}</span>
          {err && <span className="slotbar-err"><ErrMsg text={err} /></span>}
        </div>
      )}
    </div>
  )
}

