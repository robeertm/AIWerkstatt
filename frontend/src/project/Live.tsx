import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { LiveEntry, LiveFeed } from '../types'
import * as api from '../api'
import { Working } from '../ui'
import { t, fmtClock } from '../i18n'

// ---------- Live link ----------
export function LiveLink({ project, building }: { project: { live_port: number | null; live_ready: boolean }; building: boolean }) {
  const url = api.liveUrl(project.live_port)
  if (project.live_ready && url) return <a className="btn primary" style={{ whiteSpace: 'nowrap' }} href={url} target="_blank" rel="noreferrer">▶ {t('live.open')}</a>
  if (building) return <span className="chip" style={{ color: 'var(--warn)' }}><Working color="var(--warn)" /> {t('live.building')}</span>
  return <span className="chip muted">{t('live.previewSoon')}</span>
}

// ---------- Vital signs: is the agent alive? (0.16.0) ----------
// Times arrive as Unix seconds and are shown in the viewer's own time zone.
export const clock = (unix?: number): string => fmtClock(unix)
export const fmtSpan = (s: number): string => {
  s = Math.max(0, Math.round(s))
  if (s < 60) return t('time.spanSec', { n: s })
  if (s < 3600) return t('time.spanMin', { n: Math.floor(s / 60) })
  const m = Math.floor((s % 3600) / 60)
  const h = Math.floor(s / 3600)
  return m ? t('time.spanHourMin', { h, m }) : t('time.spanHour', { h })
}
// Thresholds MIRRORED from backend/engine.py (THINKING_S / QUIET_YELLOW_S / QUIET_RED_S) so the state keeps counting
// between two polls. 90 s: a model turn rarely takes longer. 10 min with no output and no open command is unusual
// (yellow), 30 min practically certain to be stuck (red). A hint only — no button, no abort.
export const THINKING_S = 90, QUIET_YELLOW_S = 600, QUIET_RED_S = 1800

/** Own component with its own 1 s timer, so the (long) feed list is not re-rendered every second. */
export function LiveVitals({ v, at, working }: { v: LiveFeed; at: number; working: boolean }) {
  const [, tick] = useState(0)
  useEffect(() => { const iv = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(iv) }, [])
  if (!v.last_activity) return null
  const now = (v.now ?? Date.now() / 1000) + (Date.now() - at) / 1000      // server clock + time since the poll
  const quiet = Math.max(0, now - v.last_activity)
  let st: string = v.state || 'quiet'
  if (st !== 'command' && st !== 'subagent' && st !== 'api_error' && st !== 'waiting_background')
    st = quiet >= QUIET_RED_S ? 'stalled_red' : quiet >= QUIET_YELLOW_S ? 'stalled_yellow' : quiet < THINKING_S ? 'thinking' : 'quiet'
  let head: { icon: string; text: string; color: string } | null = null
  if (working) {
    if (st === 'api_error' && v.api_error) head = { icon: '🔁', text: t('live.apiError'), color: 'var(--warn)' }
    else if (st === 'waiting_background') head = { icon: '⏳', text: t('live.waitingBackground'), color: 'var(--accent)' }
    else if (st === 'command' && v.command_since) head = { icon: '⚙️', text: t('live.commandRunning', { span: fmtSpan(now - v.command_since) }), color: 'var(--accent)' }
    else if (st === 'subagent' && v.command_since) head = { icon: '🧩', text: t('live.subagentWorking', { span: fmtSpan(now - v.command_since) }), color: 'var(--warn)' }
    else if (st === 'thinking') head = { icon: '💭', text: t('live.thinking'), color: 'var(--violet)' }
    else if (st === 'stalled_yellow') head = { icon: '⚠️', text: t('live.noSignOfLife', { span: fmtSpan(quiet) }), color: 'var(--warn)' }
    else if (st === 'stalled_red') head = { icon: '🛑', text: t('live.noSignOfLife', { span: fmtSpan(quiet) }), color: 'var(--bad)' }
    else head = { icon: '💤', text: t('live.quiet'), color: 'var(--muted)' }
  }
  const warn = st === 'stalled_yellow' || st === 'stalled_red'
  // Two clocks (0.18.0): the task since its first start, and the current run — shown only when the run began later
  // (after a follow-up, a restart or an API error), so the two never contradict each other.
  const taskSince = working ? (v.task_since || v.started || 0) : 0
  const runSince = working && v.run_since && taskSince && v.run_since - taskSince >= 60 ? v.run_since : 0
  const ae = working && st === 'api_error' ? v.api_error : undefined
  return (
    <div className="stack" style={{ gap: '.1rem', fontSize: '.7rem' }} data-vitals={working ? st : 'idle'}>
      {head && <div className="row" style={{ gap: '.35rem', color: head.color, fontWeight: 700 }}><span aria-hidden>{head.icon}</span><span>{head.text}</span>
        {st === 'command' && v.command_since && <span className="muted tnum" style={{ fontWeight: 400 }}>{t('live.since', { time: clock(v.command_since) })}</span>}</div>}
      <div className="row tnum" style={{ gap: '.1rem 1rem', flexWrap: 'wrap', color: warn && head ? head.color : 'var(--muted)' }}>
        <span>{t('live.lastActivity', { time: clock(v.last_activity), span: fmtSpan(quiet) })}</span>
        {taskSince > 0 && <span>{t('live.taskSince', { time: clock(taskSince).slice(0, 5), span: fmtSpan(now - taskSince) })}</span>}
        {runSince > 0 && <span>{t('live.runSince', { time: clock(runSince).slice(0, 5) })}</span>}
      </div>
      {ae && <div className="tnum" style={{ color: 'var(--warn)' }}>
        {ae.next_attempt ? t('live.retryingAt', { time: clock(ae.next_attempt).slice(0, 5), n: ae.attempt, max: ae.max }) : t('live.retrying', { n: ae.attempt, max: ae.max })}{ae.reason ? ` · ${ae.reason}` : ''}</div>}
    </div>
  )
}

// ---------- Live agent feed (watch what it's doing, step by step) ----------
// Entry + stable client id: the list grows and is trimmed at the front (`slice`), so
// array indices shift. The per-row "expanded" state hangs off a stable id, not the
// index — otherwise a reload would expand the wrong row.
export type LiveRowT = LiveEntry & { _id: number }

export const stamp = (e: LiveEntry) => e.at ? <span className="livetime tnum" title={t('live.localTime', { time: clock(e.at) })}>{clock(e.at)}</span> : <span className="livetime tnum">··:··:··</span>

export function LiveRow({ e, showFull, onToggle }: { e: LiveRowT; showFull: boolean; onToggle: () => void }) {
  if (showFull && e.full) {
    const cls = e.act === 'think' ? 'think' : e.act === 'result' ? 'result' : e.act === 'tool' ? 'tool' : 'say'
    return <div className="liveline">{stamp(e)}<pre className={`livefull ${cls}`}>{e.full}</pre></div>
  }
  const more = e.full ? '  ▸' : ''
  const click = e.full ? { onClick: onToggle, style: { cursor: 'pointer' as const }, title: t('live.showInFull') } : {}
  if (e.act === 'tool') {
    const bash = e.text.startsWith('$ ')
    return <div className={`liverow tool${bash ? ' bash' : ''}`} {...click}>{stamp(e)}{bash ? e.text : `🔧 ${e.text}`}{more}</div>
  }
  if (e.act === 'think') return <div className="liverow think" {...click}>{stamp(e)}💭 {e.text}{more}</div>
  if (e.act === 'plan') return <div className="liverow say" {...click}>{stamp(e)}📋 {e.text}{more}</div>
  if (e.act === 'result') return <div className="liverow result" {...click}>{stamp(e)}↳ {e.text}{more}</div>
  return <div className="liverow say" {...click}>{stamp(e)}💬 {e.text}{more}</div>
}

// Short labels for the "which model / intensity" chip in the live view. Unknown ids fall
// back to the raw id (other providers), effort '' → nothing.
export const MODEL_LABEL: Record<string, string> = {
  auto: '🤖 Auto', 'claude-opus-5-5': 'Opus 5.5', 'claude-sonnet-5-5': 'Sonnet 5.5',
  'claude-haiku-5-5': 'Haiku 5.5', 'claude-fable-5-1': 'Fable 5.1',
  'claude-opus-4-8': 'Opus 4.8', 'claude-opus-5': 'Opus 5', 'claude-sonnet-5': 'Sonnet 5',
  'claude-haiku-4-5': 'Haiku 4.5', 'claude-haiku-4-5-20251001': 'Haiku 4.5', 'claude-fable-5': 'Fable 5',
}
const EFFORT_IDS = ['low', 'medium', 'high', 'xhigh', 'max']
export const effortLabel = (id: string): string => EFFORT_IDS.includes(id) ? t(`live.effort.${id}`) : id

export function AgentLive({ tid, working, empty = null }: { tid: number; working: boolean; empty?: ReactNode }) {
  const [entries, setEntries] = useState<LiveRowT[]>([])
  const [vit, setVit] = useState<{ v: LiveFeed; at: number } | null>(null)
  const [live, setLive] = useState(false)
  // model · intensity — and on 🤖 Auto also the reason + plan behind the pick
  const [meta, setMeta] = useState<
    { model: string; effort: string; auto?: boolean; reason?: string;
      plan?: { tier: string; steps: string[]; note?: string } | null } | null>(null)
  const [planOpen, setPlanOpen] = useState(false)
  // "Full text" persists — flip it on once and every line stays ungated
  // (for when you want to see every last bit of what the agent did).
  const [full, setFull] = useState<boolean>(() => {
    try { return localStorage.getItem('aiw-live-full') === '1' } catch { return false }
  })
  const [big, setBig] = useState(false)                    // full-screen overlay open?
  const [openIds, setOpenIds] = useState<Set<number>>(() => new Set())
  const offset = useRef(0)
  const nextId = useRef(0)
  const box = useRef<HTMLDivElement>(null)
  const bigBox = useRef<HTMLDivElement>(null)
  useEffect(() => { setEntries([]); offset.current = 0; nextId.current = 0; setOpenIds(new Set()); setMeta(null); setVit(null) }, [tid])
  useEffect(() => {
    let alive = true; let timer: ReturnType<typeof setTimeout>
    const tick = () => api.getLive(tid, offset.current).then((d) => {
      if (!alive) return
      setLive(d.live)
      setVit(d.last_activity ? { v: d, at: Date.now() } : null)
      // Which model / intensity this run uses (comes with every poll from the status file).
      if (d.model || d.auto) setMeta({
        model: MODEL_LABEL[d.model || ''] || d.model || '', effort: d.effort || '',
        auto: d.auto, reason: d.auto_reason, plan: d.auto_plan,
      })
      if (d.entries.length) {
        offset.current = d.offset
        const tagged: LiveRowT[] = d.entries.map((e) => ({ ...e, _id: nextId.current++ }))
        setEntries((prev) => [...prev, ...tagged].slice(-2000))
      }
      timer = setTimeout(tick, d.live ? 1200 : 5000)
    }).catch(() => { timer = setTimeout(tick, 5000) })
    tick(); return () => { alive = false; clearTimeout(timer) }
  }, [tid])
  useEffect(() => {
    box.current?.scrollTo({ top: box.current.scrollHeight })
    bigBox.current?.scrollTo({ top: bigBox.current.scrollHeight })
  }, [entries.length, full, big])
  useEffect(() => {
    if (!big) return
    const onKey = (ev: KeyboardEvent) => { if (ev.key === 'Escape') setBig(false) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [big])
  const persistFull = (v: boolean) => {
    setFull(v)
    try { localStorage.setItem('aiw-live-full', v ? '1' : '0') } catch { /* private mode */ }
  }
  const toggleId = (id: number) => setOpenIds((s) => {
    const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n
  })
  const rows = (force: boolean) => entries.map((e) => (
    <LiveRow key={e._id} e={e} showFull={!!e.full && (force || full || openIds.has(e._id))}
             onToggle={() => toggleId(e._id)} />
  ))
  const fullBtn = (
    <button type="button" className="chip" aria-pressed={full} onClick={() => persistFull(!full)}
            title={t('live.fullTextTitle')}
            style={full ? { color: 'var(--good)', borderColor: 'color-mix(in srgb, var(--good) 33%, transparent)' } : undefined}>
      📜 {full ? t('live.fullTextOn') : t('live.fullText')}
    </button>
  )
  // "Which model / intensity is the agent using right now" — own line so the header row
  // (toggle / full-screen) does not overflow on a phone.
  const metaRow = meta && (
    <div className="stack" style={{ gap: '.3rem', fontSize: '.66rem' }}>
      <div className="row" style={{ gap: '.35rem', flexWrap: 'wrap' }}>
        {meta.auto && (
          <button type="button" className="chip" aria-pressed={planOpen} onClick={() => setPlanOpen((v) => !v)}
                  title={t('live.autoPlanTitle')} style={{ color: 'var(--good)', borderColor: 'color-mix(in srgb, var(--good) 33%, transparent)' }}>
            {MODEL_LABEL.auto} {meta.plan ? (planOpen ? '▾' : '▸') : ''}
          </button>
        )}
        <span className="chip" style={{ color: 'var(--violet)', borderColor: 'color-mix(in srgb, var(--violet) 33%, transparent)' }}>🧠 {meta.model}</span>
        {meta.effort && <span className="chip" style={{ color: 'var(--amber)', borderColor: 'color-mix(in srgb, var(--amber) 33%, transparent)' }}>⚡ {effortLabel(meta.effort)}</span>}
      </div>
      {meta.auto && meta.reason && <div className="muted">💡 {meta.reason}</div>}
      {meta.auto && planOpen && meta.plan && (
        <div className="card pad stack" style={{ gap: '.2rem' }}>
          {meta.plan.steps.map((s, i) => <div key={i}>{i + 1}. {s}</div>)}
          {meta.plan.note && <div className="muted" style={{ marginTop: '.25rem' }}>{meta.plan.note}</div>}
        </div>
      )}
    </div>
  )
  if (entries.length === 0) return <>{empty}</>
  return (
    <div className="card pad stack live">
      <div className="between" style={{ fontSize: '.78rem' }}>
        <span className="row">{live ? <Working color="var(--accent)" /> : <span>🔎</span>}
          <b>{t('live.title')}</b></span>
        <span className="row" style={{ gap: '.4rem' }}>
          <span className="muted">{t('live.steps', { n: entries.length })}</span>
          {fullBtn}
          <button type="button" className="chip" onClick={() => setBig(true)}
                  title={t('live.fullScreenTitle')} aria-label={t('live.fullScreen')}>⤢</button>
        </span>
      </div>
      {metaRow}
      {vit && <LiveVitals v={vit.v} at={vit.at} working={working} />}
      <div className={`livebox${full ? ' full' : ''}`} ref={box}>{rows(false)}</div>
      {big && (
        <div className="liveoverlay" role="dialog" aria-modal="true" aria-label={t('live.titleFull')}>
          <div className="between" style={{ fontSize: '.82rem', marginBottom: '.5rem' }}>
            <span className="row">{live ? <Working color="var(--accent)" /> : <span>🔎</span>}
              <b>{t('live.title')}</b></span>
            <span className="row" style={{ gap: '.4rem' }}>
              {fullBtn}
              <button type="button" className="chip" onClick={() => setBig(false)}
                      title={t('live.closeTitle')} aria-label={t('live.close')}>✕</button>
            </span>
          </div>
          {metaRow}
          {vit && <LiveVitals v={vit.v} at={vit.at} working={working} />}
          <div className="liveoverlay-box" ref={bigBox}>{rows(true)}</div>
        </div>
      )}
    </div>
  )
}

// Restricted task (created with a service token) that finished: nothing went live yet.
