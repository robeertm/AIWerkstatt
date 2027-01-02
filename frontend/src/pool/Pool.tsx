import { useEffect, useState } from 'react'
import type { PoolRun, PoolSnapshot, QueueAction, QueueRow, TestRunnerLoad } from '../types'
import * as api from '../api'
import { parts, runnerStaleText } from '../friendly'

import { ErrMsg } from '../ui'
import { t, fmtNum, fmtClock } from '../i18n'

// ---------- Agents at work (admins) ----------
export function runTime(iso: string | null): string {
  if (!iso) return ''
  const ts = Date.parse(iso.endsWith('Z') || /[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z')
  if (isNaN(ts)) return ''
  const m = Math.max(0, Math.floor((Date.now() - ts) / 60000))
  return m < 1 ? t('pool.runUnderMin') : m < 60 ? t('pool.runMin', { m }) : t('pool.runHourMin', { h: Math.floor(m / 60), m: m % 60 })
}
// One line for the optional second test machine: "37 % CPU · load 3.4 / 8 cores · 2 of 2 runs · 1 waiting in the queue"
// (+ "no data" when stale).
export function testRunnerLine(tr: TestRunnerLoad): string {
  const parts: string[] = []
  if (tr.cpu_percent != null) parts.push(t('pool.runnerCpu', { n: Math.round(tr.cpu_percent) }))
  if (tr.load && tr.load.length && tr.cores) parts.push(t('pool.runnerLoad', { load: fmtNum(tr.load[0], { minimumFractionDigits: 1, maximumFractionDigits: 1 }), cores: tr.cores }))
  if (tr.test_runs != null && tr.max_runs) parts.push(t('pool.runnerRuns', { n: tr.test_runs, max: tr.max_runs }))
  if (tr.queue_waiting) parts.push(t('pool.runnerWaiting', { n: tr.queue_waiting }))
  return parts.join(' · ') || t('pool.noData')
}
// Remaining time of a busy slot: bold "done in ~X", phase · phase i/n · tests · then ..., slim bar. Nothing without the fields.
export function EtaBlock({ r }: { r: PoolRun }) {
  const l = r.run
  const text = r.eta_text || l?.eta_text
  if (!text && !l) return null
  const f = l?.progress
  const share = f && f.share != null ? f.share : null
  const parts: string[] = []
  if (l?.phase || r.phase) parts.push((l?.phase || r.phase) as string)
  if (l?.phase_index && l.phase_count) parts.push(t('pool.etaPhase', { i: l.phase_index, n: l.phase_count }))
  if (f && f.done != null && f.total) parts.push(t('pool.etaTests', { done: f.done, total: f.total }))
  if (l?.after && l.after.length) parts.push(t('pool.etaThen', { list: l.after.join(' + ') }))
  const unknown = !!text && /unknown/i.test(text)
  const overdue = !!r.eta_overdue_since
  const guard = r.stall_guard?.text || ''
  return (
    <div className="pt-eta" data-testid="eta" style={{ marginTop: '.35rem' }}>
      {text ? <div style={{ fontWeight: 800, fontSize: '.85rem', color: overdue ? 'var(--warn)' : unknown ? 'var(--muted)' : 'var(--text)' }} data-overdue={overdue ? '1' : undefined}>⏱ {text}</div> : null}
      {guard ? <div className="muted" style={{ fontSize: '.7rem', color: (r.stall_guard?.stage || 0) >= 1 ? 'var(--warn)' : undefined }}>🩺 {guard}</div> : null}
      {parts.length > 0 ? <div className="muted" style={{ fontSize: '.7rem' }}>{parts.join(' · ')}</div> : null}
      {share != null ? (
        <div style={{ height: 4, borderRadius: 99, background: 'var(--border)', overflow: 'hidden', marginTop: '.3rem' }}
             role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(share * 100)}>
          <div style={{ width: `${Math.max(0, Math.min(100, Math.round(share * 100)))}%`, height: '100%', borderRadius: 99,
                        background: 'var(--accent)', opacity: f?.estimated ? 0.55 : 1, transition: 'width .4s' }} />
        </div>
      ) : null}
    </div>
  )
}
// Waiting orders in start order with the priority controls (0.48.0). Urgent stands before normal; up / down / next / drag act
// inside the own class only; a running order never shows up here. Drag and drop is for a mouse, the buttons work everywhere.
export function QueueList({ pool, names, reload }: { pool: PoolSnapshot; names: Record<string, string>; reload: () => void }) {
  const rows = pool.queue || []
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [drag, setDrag] = useState<number | null>(null)
  const start = (r: QueueRow) => (pool.waiting_list || []).find((w) => String(w.thread_id) === String(r.thread_id))?.start_text
  const act = (r: QueueRow, action: QueueAction, position?: number) => {
    if (busy) return
    setErr(null); setBusy(true)
    api.setQueuePriority(r.thread_id, action, position).then(reload).catch((e) => { setErr(String(e?.message || e)); reload() }).finally(() => setBusy(false))
  }
  const dragged = rows.find((r) => r.thread_id === drag) || null
  return (
    <div className="queue" data-testid="queue">
      <div className="queue-head"><b>{t('pool.queue')}</b><span className="muted">{t('pool.queueMeta', { n: rows.length })}</span></div>
      <ol className="queue-list">
        {rows.map((r) => {
          const sameClass = !!dragged && dragged.urgent === r.urgent && dragged.thread_id !== r.thread_id
          return (
            <li key={r.thread_id} className={`qrow${r.urgent ? ' urgent' : ''}${drag === r.thread_id ? ' dragging' : ''}${sameClass ? ' droppable' : ''}`}
                data-testid="queue-row" draggable
                onDragStart={(e) => { setDrag(r.thread_id); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(r.thread_id)) }}
                onDragEnd={() => setDrag(null)}
                onDragOver={(e) => { if (sameClass) { e.preventDefault(); e.dataTransfer.dropEffect = 'move' } }}
                onDrop={(e) => { e.preventDefault(); const d = dragged; setDrag(null); if (d && d.urgent === r.urgent && d.thread_id !== r.thread_id) act(d, 'position', r.class_position) }}>
              <span className="qgrip" aria-hidden="true" title={t('pool.dragTitle')}>⠿</span>
              <span className="qpos">{r.position}</span>
              <span className="qmain">
                <span className="qtitle">{names[r.slug] || r.slug}{r.title ? ` — ${r.title}` : ''}</span>
                <span className="qmeta muted">
                  {r.urgent && <span className="chip qchip" style={{ cursor: 'default', color: 'var(--warn)' }}>⚡ {t('pool.urgent')}</span>}
                  {r.followups > 0 && <span>{t('pool.followups', { n: r.followups })}</span>}
                  {start(r) && <span>{start(r)}</span>}
                </span>
              </span>
              <span className="qbtns" role="group" aria-label={t('pool.priority')}>
                <button type="button" className="qbtn" disabled={busy} aria-pressed={r.urgent} title={r.urgent ? t('pool.backToNormal') : t('pool.markUrgent')}
                        onClick={() => act(r, r.urgent ? 'normal' : 'urgent')}>⚡</button>
                <button type="button" className="qbtn qbtn-next" disabled={busy || !r.can_up} title={t('pool.nextTitle')} aria-label={t('pool.next')} onClick={() => act(r, 'front')}>⏫<span className="qbtn-label">{t('pool.next')}</span></button>
                <button type="button" className="qbtn" disabled={busy || !r.can_up} title={t('pool.moveUp')} aria-label={t('pool.moveUp')} onClick={() => act(r, 'up')}>▲</button>
                <button type="button" className="qbtn" disabled={busy || !r.can_down} title={t('pool.moveDown')} aria-label={t('pool.moveDown')} onClick={() => act(r, 'down')}>▼</button>
              </span>
            </li>
          )
        })}
      </ol>
      {err && <div className="slotbar-err" role="alert"><ErrMsg text={err} /></div>}
    </div>
  )
}
// Polls only while the tab is visible; rendered for admins only, so everyone else never calls /api/pool.
export function PoolStrip({ names }: { names: Record<string, string> }) {
  const [pool, setPool] = useState<PoolSnapshot | null>(null)
  useEffect(() => {
    let alive = true
    const f = () => {
      if (document.visibilityState !== 'visible') return
      api.getPool().then((d) => { if (alive) setPool(d) }).catch(() => {})
    }
    f(); const iv = setInterval(f, 5000)
    document.addEventListener('visibilitychange', f)
    return () => { alive = false; clearInterval(iv); document.removeEventListener('visibilitychange', f) }
  }, [])
  const [slotErr, setSlotErr] = useState<string | null>(null)
  const pickSlots = (n: number) => {
    setSlotErr(null)
    api.setPoolSlots(n).then(() => api.getPool().then(setPool)).catch((e) => setSlotErr(String(e?.message || e)))
  }
  if (!pool) return null
  const active = pool.active == null ? pool.max : pool.active
  const slots = pool.max > 0 ? pool.max : Math.max(pool.busy, 5)
  // build/review split, part 2: the last `review_slots` active slots belong to reviewers (0 = one shared pool)
  const rs = Math.max(0, Math.min(pool.review_slots || 0, Math.max(0, active - 1)))
  const reviewRuns = rs > 0 ? pool.runs.filter((r) => r.role === 'review') : []
  const buildRuns = rs > 0 ? pool.runs.filter((r) => r.role !== 'review') : pool.runs
  type Tile = { run: PoolRun | null; kind: 'build' | 'review' | 'off' }
  const fill = (runs: PoolRun[], n: number, kind: 'build' | 'review'): Tile[] =>
    Array.from({ length: Math.max(n, runs.length) }, (_, i) => ({ run: runs[i] || null, kind }))
  const tiles: Tile[] = [...fill(buildRuns, Math.max(0, active - rs), 'build'), ...fill(reviewRuns, rs, 'review'),
    ...Array.from({ length: Math.max(0, slots - active) }, () => ({ run: null, kind: 'off' as const }))]
  return (
    <div className="card pad poolstrip" style={{ marginBottom: '1.2rem' }}>
      <div className="row" style={{ flexWrap: 'wrap', gap: '.5rem' }}>
        <b>🤖 {t('pool.title')}</b>
        <span className="chip" style={{ cursor: 'default', color: pool.busy ? 'var(--warn)' : 'var(--muted)' }}>
          {t('pool.busy', { count: pool.max > 0 ? `${pool.busy}/${pool.max}` : pool.busy })}</span>
        {pool.waiting > 0 && <span className="chip" style={{ cursor: 'default', color: 'var(--muted)' }}>{t('pool.waiting', { n: pool.waiting })}</span>}
        {rs > 0 && <span className="chip" style={{ cursor: 'default', color: 'var(--review)' }} data-testid="review-slots-chip">🔍 {t('pool.forReview', { n: rs })}</span>}
      </div>
      {pool.configurable && pool.max > 0 && (
        <div className="slotbar" data-testid="slotbar">
          <span className="slotbar-label">{t('pool.slotsActive', { active, max: pool.max })}</span>
          <div className="slotbar-pick" role="group" aria-label={t('pool.activeSlots')}>
            {Array.from({ length: pool.max + 1 }, (_, n) => (
              <button key={n} type="button" className={`slotbtn${n === active ? ' on' : ''}`}
                      aria-pressed={n === active} onClick={() => n !== active && pickSlots(n)}>{n}</button>
            ))}
          </div>
          {slotErr && <span className="slotbar-err">{slotErr}</span>}
        </div>
      )}
      <div className="pooltiles">
        {tiles.map(({ run: r, kind }, i) => r ? (
          <div key={r.project} className={`pooltile busy${r.api_error ? ' apierr' : ''}${kind === 'review' ? ' review' : ''}`}
               title={r.api_error ? (r.api_error.reason ? t('pool.apiErrorTitleReason', { title: r.title, reason: r.api_error.reason }) : t('pool.apiErrorTitle', { title: r.title })) : r.title}>
            <div className="pt-name">{names[r.project] || r.project}</div>
            {/* An API error replaces the step line: short head, the time on its own line (never cut off) */}
            <div className="pt-sub" style={r.api_error ? { color: 'var(--warn)', fontWeight: 700 } : undefined}>
              {r.api_error ? `🔁 ${t('pool.apiError')}` : r.background_wait ? `⏳ ${t('pool.backgroundWait')}` : (r.title || '—')}</div>
            <div className="pt-meta">{r.api_error
              ? (r.api_error.gave_up ? t('pool.gaveUp') : r.api_error.next_attempt ? t('pool.retryAt', { time: fmtClock(r.api_error.next_attempt, false), attempt: r.api_error.attempt, max: r.api_error.max }) : t('pool.retrying'))
              : ([r.model, runTime(r.started_at)].filter(Boolean).join(' · ') || '—')}</div>
            <EtaBlock r={r} />
          </div>
        ) : (
          <div key={'free' + i} className={`pooltile free${kind === 'off' ? ' off' : ''}${kind === 'review' ? ' review' : ''}`}>
            <div className="pt-name">{kind === 'off' ? t('pool.switchedOff') : kind === 'review' ? t('pool.freeReview') : t('pool.free')}</div></div>
        ))}
      </div>
      {pool.waiting_reason && <div className="muted" style={{ fontSize: '.75rem', marginTop: '.5rem' }} data-testid="waiting-reason">⏸ {pool.waiting_reason}</div>}
      {(pool.queue || []).length > 0 && <QueueList pool={pool} names={names} reload={() => api.getPool().then(setPool).catch(() => {})} />}
      {!(pool.queue || []).length && (pool.waiting_list || []).some((w) => w.start_text) && (
        <div className="muted" style={{ fontSize: '.75rem', marginTop: '.5rem' }} data-testid="waiting-starts">
          {(pool.waiting_list || []).filter((w) => w.start_text).map((w, i) => (
            <div key={i}>{names[w.project || ''] || w.project || t('pool.taskFallback')}: {w.start_text}</div>
          ))}
        </div>
      )}
      {pool.test_runner && (
        <div className="testrunner-line muted" title={pool.test_runner.fresh ? t('pool.secondMachine') : parts(runnerStaleText()).what + ' ' + parts(runnerStaleText()).now}>
          <b>{t('pool.testRunner')}</b>{!pool.test_runner.fresh && <span className="chip" style={{ cursor: 'default', color: 'var(--warn)' }}>{t('pool.stale')}</span>}
          <span>{testRunnerLine(pool.test_runner)}</span>
          {!pool.test_runner.fresh && <span className="errnow" style={{ flexBasis: '100%' }}><ErrMsg text={runnerStaleText()} /></span>}
        </div>
      )}
    </div>
  )
}

