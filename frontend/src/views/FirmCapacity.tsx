import { useCallback, useEffect, useState } from 'react'
import type { CapacityAccount, CapacityDept, CapacityRun, FirmCapacity, PoolSnapshot } from '../types'
import * as api from '../api'
import { ErrMsg } from '../ui'
import { t } from '../i18n'
import { runTime, QueueList } from '../pool/Pool'
import { MODEL_LABEL } from '../project/Live'
import { go } from '../useRoute'
import { holdId } from '../flow'
import { pctText, stateId, stateLabelKey, kindLabelKey } from '../quotaText'
import { FlowTabs } from './FlowTabs'

const POLL_MS = 5000
const modelName = (m: string | null) => (m ? MODEL_LABEL[m] || m : '')

function stateColor(state: string): string {
  const s = stateId(state)
  if (s === 'on_plan' || s === 'behind_plan') return 'var(--good)'
  if (s === 'ahead_of_plan' || s === 'window_guard' || s === 'unreadable') return 'var(--warn)'
  if (s === 'emergency_brake' || s === 'budget_spent') return 'var(--bad)'
  return 'var(--muted)'
}

function RunTile({ r }: { r: CapacityRun }) {
  const meta = [r.project, modelName(r.model), runTime(r.started_at)].filter(Boolean).join(' · ')
  const body = (
    <>
      <span className="orgtile-title">{r.title || t('company.tile.untitled')}</span>
      {meta && <span className="orgtile-meta muted">{meta}</span>}
      {r.eta_text && <span className="orgtile-meta capeta" data-testid="run-eta">⏱ {r.eta_text}</span>}
    </>
  )
  return r.thread_id != null
    ? <button type="button" className="orgtile busy" data-tile="busy" onClick={() => go({ page: 'thread', tid: r.thread_id as number })}>{body}</button>
    : <div className="orgtile busy" data-tile="busy">{body}</div>
}

function Dept({ d, canControl, onSwitch }: { d: CapacityDept; canControl: boolean; onSwitch: (d: CapacityDept) => void }) {
  const icon = d.id === 'build' ? '🔨' : '🔍'
  const count = d.total == null ? t('company.dept.busyOnly', { n: d.busy }) : t('company.dept.busyOf', { busy: d.busy, total: d.total })
  const free = d.idle ?? 0
  return (
    <section className="card pad orgcard capdept" data-dept={d.id} data-on={d.on ? '1' : '0'} aria-labelledby={`cap-${d.id}`}>
      <div className="between orghead">
        <h3 id={`cap-${d.id}`} className="orgname"><span aria-hidden>{icon}</span> {t(`company.dept.${d.id}`)}</h3>
        <span className="row" style={{ gap: '.4rem', flexWrap: 'wrap' }}>
          {!d.on && <span className="chip nowrap" style={{ color: 'var(--warn)' }} data-state="off">{t('capacity.switchedOff')}</span>}
          <span className="chip nowrap tnum">{count}</span>
        </span>
      </div>
      <p className="muted orgnote">{t(`capacity.dept.${d.id}.${d.on ? 'note' : 'noteOff'}`)}</p>
      {(d.runs.length > 0 || free > 0) && (
        <div className="orgtiles">
          {d.runs.map((r, i) => <RunTile key={r.thread_id ?? `r${i}`} r={r} />)}
          {Array.from({ length: Math.min(free, 12) }, (_, i) => <div key={`i${i}`} className="orgtile idle" data-tile="idle"><span className="muted">{t('company.tile.free')}</span></div>)}
        </div>
      )}
      {d.more > 0 && <p className="muted orgmore">{t('company.dept.more', { n: d.more })}</p>}
      {canControl && (
        <div className="orgactions">
          {d.switchable
            ? <button type="button" className={`btn ${d.on ? 'ghost' : 'primary'}`} data-action={d.on ? 'off' : 'on'} onClick={() => onSwitch(d)}>
                {d.on ? t('capacity.switchOff') : t('capacity.switchOn')}
              </button>
            : <p className="muted orgnote">{t('capacity.unlimited')}</p>}
        </div>
      )}
    </section>
  )
}

/** Fresh confirmation: the admin types the own PIN again before a department is switched. */
function SwitchDialog({ d, onDone, onClose }: { d: CapacityDept; onDone: () => void; onClose: () => void }) {
  const [pin, setPin] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const off = d.on
  const submit = async () => {
    setBusy(true); setErr(null)
    try { await api.setDepartmentOn(d.id, !off, pin); onDone() }
    catch (e) { setErr((e as { status?: number }).status === 403 ? t('company.kill.wrongPin') : String((e as Error).message)) }
    finally { setBusy(false) }
  }
  const name = t(`company.dept.${d.id}`)
  return (
    <div className="scrim" onClick={onClose}>
      <form className="card modal pad stack fadein" role="dialog" aria-modal="true" aria-label={t('capacity.dialog')} style={{ maxWidth: 380 }}
            onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); if (pin && !busy) submit() }}>
        <b>{off ? t('capacity.askOff', { name }) : t('capacity.askOn', { name })}</b>
        <span className="muted orgnote">{off ? t(`capacity.effectOff.${d.id}`) : t('capacity.effectOn')}</span>
        <span className="muted orgnote">{t('capacity.pinHint')}</span>
        <input className="input" type="password" inputMode="numeric" autoComplete="current-password" autoFocus
               placeholder={t('company.kill.pin')} aria-label={t('company.kill.pin')}
               value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 12))} />
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
        <div className="row" style={{ justifyContent: 'flex-end', flexWrap: 'wrap' }}>
          <button type="button" className="btn ghost" onClick={onClose}>{t('company.kill.cancel')}</button>
          <button type="submit" className={`btn ${off ? 'danger' : 'primary'}`} disabled={busy || !pin}>{off ? t('capacity.switchOff') : t('capacity.switchOn')}</button>
        </div>
      </form>
    </div>
  )
}

function Account({ a }: { a: CapacityAccount }) {
  const st = stateId(a.state)
  const figures = st === 'on_plan' || st === 'behind_plan' || st === 'ahead_of_plan' || st === 'emergency_brake' || st === 'window_guard' || st === 'budget_spent'
  const s = a.slots
  return (
    <article className="card pad orgsvc capacc" data-account={a.id} data-account-kind={a.kind}>
      <div className="between orghead">
        <div className="stack" style={{ gap: '.1rem', minWidth: 0 }}>
          <h4 className="orgname">{a.name}</h4>
          <span className="muted orgnote">{a.provider_label} · {t(kindLabelKey(a.kind)) /* i18n-ok: key from quotaText */}</span>
        </div>
        <span className="chip nowrap" style={{ color: stateColor(a.state) }}>{t(stateLabelKey(a.state)) /* i18n-ok: key from quotaText */}</span>
      </div>
      <div className="orgrun"><span className="chip nowrap">{t('quota.controller')}: {t(`quota.mode.${a.mode}`)}</span>{a.stale && a.mode !== 'off' && <span className="chip nowrap" style={{ color: 'var(--warn)', marginLeft: '.4rem' }}>{t('quota.noRecentRound')}</span>}</div>
      {figures && (
        <div className="qstats">
          <div className="qstat"><span className="muted">{t('quota.used')}</span><b>{pctText(a.actual_pct)}</b></div>
          <div className="qstat"><span className="muted">{t('quota.targetNow')}</span><b>{pctText(a.target_pct)}</b></div>
          <div className="qstat"><span className="muted">{t('quota.gap')}</span><b>{pctText(a.gap_pct, true)}</b></div>
          <div className="qstat"><span className="muted">{t('quotaAcc.slots')}</span><b>{s.cap ?? '–'}{s.max != null ? <span className="muted"> {t('quota.of', { max: s.max })}</span> : null}</b></div>
        </div>
      )}
      {!figures && (s.max_concurrent != null || s.busy > 0) && (
        <div className="qstats">
          {s.max_concurrent != null && <div className="qstat"><span className="muted">{t('quotaAcc.maxConcurrent')}</span><b>{s.max_concurrent}</b></div>}
          <div className="qstat"><span className="muted">{t('quotaAcc.busy')}</span><b>{s.busy}</b></div>
        </div>
      )}
    </article>
  )
}

/** Read-only queue for people who may not change the order (members). Admins get the full list with the priority buttons. */
function QueueRead({ d }: { d: FirmCapacity }) {
  const start = (id: number) => d.pool.waiting_list.find((w) => String(w.thread_id) === String(id))?.start_text
  return (
    <div className="queue" data-testid="queue">
      <div className="queue-head"><b>{t('pool.queue')}</b><span className="muted">{t('pool.queueMeta', { n: d.pool.queue.length })}</span></div>
      <ol className="queue-list">
        {d.pool.queue.map((r) => (
          <li key={r.thread_id} className="qrow" data-testid="queue-row">
            <span className="qpos">{r.position}</span>
            <span className="qmain">
              <span className="qtitle">{r.project_name || t('company.tile.untitled')}{r.title ? ` — ${r.title}` : ''}</span>
              <span className="qmeta muted">{r.urgent && <span>⚡ {t('pool.urgent')}</span>}{start(r.thread_id) && <span>{start(r.thread_id)}</span>}</span>
            </span>
          </li>
        ))}
      </ol>
    </div>
  )
}

/** `#/company/capacity`: slots per department, quota per provider account, the waiting queue with priority buttons. */
export function FirmCapacityView() {
  const [d, setD] = useState<FirmCapacity | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [sw, setSw] = useState<CapacityDept | null>(null)
  const load = useCallback(() => api.getFirmCapacity().then((x) => { setD(x); setErr(null) }).catch((e) => setErr(String((e as Error).message))), [])
  useEffect(() => {
    load()
    const iv = setInterval(() => { if (!document.hidden) load() }, POLL_MS)
    return () => clearInterval(iv)
  }, [load])
  const hold = d ? holdId(d.pool.active, d.pool.max, d.pool.waiting) : 'none'
  const names: Record<string, string> = {}
  for (const q of d?.pool.queue || []) names[q.slug] = q.project_name || t('company.tile.untitled')
  return (
    <>
      <div className="wrap fadein" data-view="capacity">
        <div className="stack orgpage">
          <div className="between orgtop">
            <h2 className="firmtitle"><span aria-hidden>📊</span> {t('capacity.title')}</h2>
            <FlowTabs active="capacity" />
          </div>
          <p className="muted orgnote">{t('capacity.intro')}</p>
          {err && <div role="alert"><ErrMsg text={err} /></div>}
          {!d && !err && <p className="muted">{t('app.loading')}</p>}
          {d && !d.content && <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('company.noAccess')}</p></div>}
          {d && d.content && (
            <>
              <div className="orgrow capdepts">{d.departments.map((x) => <Dept key={x.id} d={x} canControl={d.can_control} onSwitch={setSw} />)}</div>
              <section className="orgwatch" data-node="queue" aria-label={t('capacity.queue')}>
                {hold !== 'none' && <p className="orgnote caphold" role="status" style={{ color: 'var(--warn)' }}>{t(`capacity.hold.${hold}`, { active: d.pool.active ?? 0, max: d.pool.max ?? 0 })}</p>}
                {d.pool.queue.length > 0
                  ? <div className="card pad">
                      {d.can_control
                        ? <QueueList pool={{ max: d.pool.max ?? 0, busy: 0, waiting: d.pool.waiting, runs: [], queue: d.pool.queue, waiting_list: d.pool.waiting_list } as PoolSnapshot} names={names} reload={load} />
                        : <QueueRead d={d} />}
                    </div>
                  : <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('capacity.queueEmpty')}</p></div>}
              </section>
              {d.accounts && (
                <section className="orgwatch" data-node="accounts" aria-labelledby="cap-acc">
                  <div className="between orghead">
                    <h3 id="cap-acc" className="orgname"><span aria-hidden>📈</span> {t('capacity.accounts')}</h3>
                    <a className="btn linkbtn" href="#/company/quota" data-link="quota">{t('capacity.manage')}</a>
                  </div>
                  {d.accounts.length > 0
                    ? <div className="orgsvcs">{d.accounts.map((a) => <Account key={a.id} a={a} />)}</div>
                    : <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('capacity.noAccounts')}</p></div>}
                </section>
              )}
              {d.can_control && !d.accounts && (
                <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('capacity.quotaOff')}</p></div>
              )}
            </>
          )}
        </div>
      </div>
      {sw && <SwitchDialog d={sw} onClose={() => setSw(null)} onDone={() => { setSw(null); load() }} />}
    </>
  )
}
