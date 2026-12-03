import { useCallback, useEffect, useState } from 'react'
import type { PlanCompare, PlanSchedule, PlanScheduleEntry, PlanSummary, PlansView } from '../types'
import * as api from '../api'
import { ErrMsg, relTime } from '../ui'
import { t, fmtNum } from '../i18n'
import {
  PLAN_FILTERS, PRIORITIES, SLOT_CHOICES, applyFilter, authorKey, axisTicks, barBox, byProject, countOf, diffSize,
  entryId, entryProject, entryStateKey, entryTone, fieldKey, planFromSub, planStateOf, plansHash, progress, runwayLow, sortPlans,
  tierOf, valueText, type PlanFilter, type PlanStateId,
} from '../plans'

const POLL_MS = 10000
const hours = (h: number) => t('plans.hours', { h: fmtNum(h, { maximumFractionDigits: 1 }) })

function StateChip({ id }: { id: PlanStateId }) {
  return <span className="chip nowrap plstate" data-state={id}>{t(`plans.state.${id}`)}</span>
}

function Author({ p }: { p: Pick<PlanSummary, 'drafted_kind' | 'drafted_at'> }) {
  return (
    <span className="chip nowrap muted plauthor" data-author={p.drafted_kind}>
      {t(authorKey(p.drafted_kind)) /* i18n-ok: key from plans.ts */}{p.drafted_at ? ` · ${relTime(p.drafted_at)}` : ''}
    </span>
  )
}

// ---------------------------------------------------------------------------------------------- list

function Bar({ pct }: { pct: number }) {
  return <div className="bar plbar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}><div style={{ width: `${pct}%`, background: 'var(--accent)' }} /></div>
}

function Card({ p }: { p: PlanSummary }) {
  const st = planStateOf(p)
  const pr = progress(p)
  return (
    <a className="card pad plcard" href={plansHash(p.name)} data-plan={p.name} data-state={st}>
      <div className="plhead">
        <StateChip id={st} />
        <Author p={p} />
        {st !== 'draft' && st !== 'withdrawn' && <span className="chip nowrap muted plprio">{t('plans.priorityShort', { n: p.plan_priority })}</span>}
      </div>
      <h3 className="pltitle">{p.title}</h3>
      <div className="plfacts">
        <span><b className="tnum">{hours(p.sum_h)}</b> <span className="muted">{t('plans.factTotal')}</span></span>
        <span><b className="tnum">{hours(pr.reserveH)}</b> <span className="muted">{t('plans.factReserve')}</span></span>
      </div>
      <Bar pct={pr.pct} />
      <div className="muted plprog">{t('plans.progress', { done: pr.done, total: pr.total })}</div>
    </a>
  )
}

function PlansList({ d, filter, setFilter }: { d: PlansView; filter: PlanFilter; setFilter: (f: PlanFilter) => void }) {
  const items = sortPlans(applyFilter(d.plans, filter))
  const r = d.runway
  const low = runwayLow(r)
  return (
    <>
      <section className={`card pad plrunway${low ? ' low' : ''}`} data-runway={low ? 'low' : 'ok'} aria-label={t('plans.runway')}>
        <b>{t('plans.runway')}</b>
        <span className="tnum plrunfig">{hours(r.runway_h)}</span>
        <span className="muted">{t('plans.runwayDetail', { rest: fmtNum(r.rest_h, { maximumFractionDigits: 1 }), slots: r.slots, warn: fmtNum(r.warn_h) })}</span>
        {low && <span role="status" className="plrunwarn">{t('plans.runwayLow')}</span>}
      </section>
      {d.killed && <div className="banner warn" role="alert"><span>⏸</span><span style={{ flex: 1, minWidth: 0 }}>{t('plans.killed')}</span></div>}
      <div className="flowfilters" role="group" aria-label={t('plans.filter')}>
        {PLAN_FILTERS.map((f) => (
          <button key={f} type="button" className={`chip flowfilter${filter === f ? ' on' : ''}`} aria-pressed={filter === f} data-filter={f} onClick={() => setFilter(f)}>
            {t(`plans.filter.${f}`)} <span className="tnum">{countOf(d.plans, f)}</span>
          </button>
        ))}
      </div>
      {items.length > 0
        ? <div className="plgrid">{items.map((p) => <Card key={p.name} p={p} />)}</div>
        : <div className="card pad"><p className="muted" style={{ margin: 0 }}>{d.plans.length ? t('plans.noneHere') : t('plans.none')}</p></div>}
    </>
  )
}

// ---------------------------------------------------------------------------------------------- dialogs

type AskKind = 'approve' | 'withdraw' | 'delete'

/** One small dialog for the three heavy actions: the PIN for approval, a reason for withdrawal, a plain question for delete. */
function Ask({ kind, p, onDone, onClose }: { kind: AskKind; p: PlanSummary; onDone: () => void; onClose: () => void }) {
  const [pin, setPin] = useState('')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const ready = kind !== 'approve' || !!pin
  const submit = async () => {
    setBusy(true); setErr(null)
    try {
      if (kind === 'approve') await api.approvePlan(p.name, p.sha256, pin)
      else if (kind === 'withdraw') await api.withdrawPlan(p.name, reason)
      else await api.deletePlan(p.name)
      onDone()
    } catch (e) {
      const status = (e as { status?: number }).status
      setErr(status === 403 && kind === 'approve' ? t('plans.wrongPin') : status === 409 ? t('plans.changedSince') : String((e as Error).message))
    } finally { setBusy(false) }
  }
  return (
    <div className="scrim" onClick={onClose}>
      <form className="card modal pad stack fadein" role="dialog" aria-modal="true" aria-label={t(`plans.ask.${kind}.title`)} style={{ maxWidth: 420 }}
            onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); if (ready && !busy) submit() }}>
        <b>{t(`plans.ask.${kind}.title`)}</b>
        <span className="muted orgnote">{t(`plans.ask.${kind}.text`, { title: p.title, h: fmtNum(p.sum_h, { maximumFractionDigits: 1 }) })}</span>
        {kind === 'approve' && (
          <>
            <span className="muted orgnote">{t('plans.ask.approve.pinHint')}</span>
            <input className="input" type="password" inputMode="numeric" autoComplete="current-password" autoFocus
                   placeholder={t('plans.pin')} aria-label={t('plans.pin')}
                   value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 12))} />
          </>
        )}
        {kind === 'withdraw' && (
          <input className="input" type="text" maxLength={200} autoFocus placeholder={t('plans.reason')} aria-label={t('plans.reason')}
                 value={reason} onChange={(e) => setReason(e.target.value)} />
        )}
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
        <div className="row" style={{ justifyContent: 'flex-end', flexWrap: 'wrap' }}>
          <button type="button" className="btn ghost" onClick={onClose}>{t('plans.cancel')}</button>
          <button type="submit" className={`btn ${kind === 'approve' ? 'primary' : 'danger'}`} disabled={busy || !ready} data-confirm={kind}>{t(`plans.ask.${kind}.go`)}</button>
        </div>
      </form>
    </div>
  )
}

// ---------------------------------------------------------------------------------------------- detail

function Timeline({ s, rows, slots, setSlots }: { s: PlanSchedule; rows: Map<string, PlanSummary['tasks'][number]>; slots: number; setSlots: (n: number) => void }) {
  const ticks = axisTicks(s.end_h)
  const groups = byProject(s.entries)
  const choices = SLOT_CHOICES.includes(slots) ? SLOT_CHOICES : [...SLOT_CHOICES, slots].sort((a, b) => a - b)
  return (
    <section className="card pad stack pltl" data-section="timeline" aria-label={t('plans.timeline')}>
      <div className="between plsechead">
        <h3 className="plh">{t('plans.timeline')}</h3>
        <label className="row plslots">
          <span className="muted">{t('plans.slots')}</span>
          <select className="input sel-auto" value={slots} onChange={(e) => setSlots(Number(e.target.value))} aria-label={t('plans.slots')}>
            {choices.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </label>
      </div>
      <p className="muted orgnote">{t('plans.simNote', { end: fmtNum(s.end_h, { maximumFractionDigits: 1 }), slots: s.slots })}
        {s.pace_factor && Math.abs(s.pace_factor - 1) > 0.05 ? ' ' + t('plans.simPace', { f: fmtNum(s.pace_factor, { maximumFractionDigits: 2 }), real: fmtNum(s.end_h * s.pace_factor, { maximumFractionDigits: 1 }) }) : ''}</p>
      <div className="plaxis" aria-hidden>
        {ticks.map((x, i) => <span key={i} className="tnum" style={{ left: `${s.end_h ? (x / s.end_h) * 100 : 0}%` }}>{fmtNum(x)}</span>)}
      </div>
      {groups.map((g) => (
        <div key={g.project} className="plgroup" data-project={g.project}>
          {groups.length > 1 && <div className="muted plgname">{g.project}</div>}
          {g.rows.map((e: PlanScheduleEntry) => {
            const box = barBox(e, s.end_h)
            const state = rows.get(e.key)?.state || 'planned'
            return (
              <div key={e.key} className="plgrow" data-entry={e.key} data-optional={e.optional ? '1' : undefined}>
                <div className="pllabel">
                  <span className="plid tnum">{entryId(e.key)}</span> <span className="pltext">{e.title}</span>
                  <span className="muted plspan tnum">{box ? t('plans.span', { from: fmtNum(e.start_h ?? 0, { maximumFractionDigits: 1 }), to: fmtNum(e.end_h ?? 0, { maximumFractionDigits: 1 }) }) : e.optional ? t('plans.optionalHeld') : t('plans.notScheduled')}</span>
                </div>
                <div className="pltrack" aria-hidden>
                  {box && <i className="plbarfill" data-tone={entryTone(state)} style={{ left: `${box.left}%`, width: `${box.width}%` }} />}
                </div>
              </div>
            )
          })}
        </div>
      ))}
    </section>
  )
}

function EntryTable({ p, sched, admin, onOption }: { p: PlanSummary; sched: PlanSchedule | null; admin: boolean; onOption: (key: string) => void }) {
  const meta = new Map((sched?.entries || []).map((e) => [e.key, e]))
  const names = new Map(p.projects.map((x) => [x.id, x.name]))
  const live = planStateOf(p) === 'active' || planStateOf(p) === 'paused'
  const multi = p.projects.length > 1
  return (
    <section className="card pad stack" data-section="entries" aria-label={t('plans.entries')}>
      <h3 className="plh">{t('plans.entries')}</h3>
      <table className="pltable">
        <thead>
          <tr>
            <th scope="col">{t('plans.col.id')}</th><th scope="col">{t('plans.col.title')}</th><th scope="col">{t('plans.col.tier')}</th>
            <th scope="col" className="plnum">{t('plans.col.hours')}</th><th scope="col">{t('plans.col.depends')}</th><th scope="col">{t('plans.col.state')}</th>
          </tr>
        </thead>
        <tbody>
          {p.tasks.map((r) => {
            const m = meta.get(r.key)
            const tier = m ? tierOf(m.model, m.effort) : ''
            return (
              <tr key={r.key} data-entry={r.key} data-state={r.state} data-optional={r.optional ? '1' : undefined}>
                <td data-label={t('plans.col.id')}><span className="tnum plid">{r.id}</span>{multi && <span className="muted plproj"> · {names.get(r.project) || r.project}</span>}</td>
                <td data-label={t('plans.col.title')} className="pltd-title">{r.title}{r.optional && <span className="chip nowrap muted plopt">{t('plans.optional')}</span>}</td>
                <td data-label={t('plans.col.tier')}>{tier || '–'}</td>
                <td data-label={t('plans.col.hours')} className="plnum tnum">{fmtNum(r.hours, { maximumFractionDigits: 1 })}</td>
                <td data-label={t('plans.col.depends')}>{r.depends_on.length
                  ? r.depends_on.map((k) => (entryProject(k) && entryProject(k) !== r.project ? `${entryProject(k)}/` : '') + entryId(k)).join(', ') : '–'}</td>
                <td data-label={t('plans.col.state')}>
                  <span className="plstatewrap">
                    <span className="chip nowrap plentry" data-tone={entryTone(r.state)}>{t(entryStateKey(r.state)) /* i18n-ok: key from plans.ts */}</span>
                    {admin && live && r.optional && r.state === 'held' && (
                      <button type="button" className="btn plbtn" data-action="option" onClick={() => onOption(r.key)}>{t('plans.optionOn')}</button>
                    )}
                  </span>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}

function DiffPanel({ c }: { c: PlanCompare | null }) {
  const yes = t('plans.yes'), no = t('plans.no')
  let body
  if (!c) body = <p className="muted orgnote">{t('app.loading')}</p>
  else if (!c.has_base || !c.diff) body = <p className="muted orgnote">{t('plans.diff.noBase')}</p>
  else if (c.diff.same) body = <p className="muted orgnote">{t('plans.diff.same')}</p>
  else {
    const d = c.diff
    body = (
      <>
        <p className="muted orgnote">{t('plans.diff.summary', { n: diffSize(d), old: fmtNum(d.hours.old, { maximumFractionDigits: 1 }), new: fmtNum(d.hours.new, { maximumFractionDigits: 1 }) })}</p>
        <ul className="pldiff">
          {d.plan.map((f) => (
            <li key={'p' + f.field} data-diff="plan"><b>{t(fieldKey(f.field)) /* i18n-ok: key from plans.ts */}</b> <span className="pldold">{valueText(f.old, yes, no)}</span> → <span className="pldnew">{valueText(f.new, yes, no)}</span></li>
          ))}
          {d.added.map((k) => <li key={'a' + k} data-diff="added"><span className="chip nowrap plddot add">{t('plans.diff.added')}</span> <span className="tnum">{entryId(k)}</span></li>)}
          {d.removed.map((k) => <li key={'r' + k} data-diff="removed"><span className="chip nowrap plddot rem">{t('plans.diff.removed')}</span> <span className="tnum">{entryId(k)}</span></li>)}
          {d.changed.map((x) => (
            <li key={'c' + x.key} data-diff="changed">
              <span className="chip nowrap plddot chg">{t('plans.diff.changed')}</span> <span className="tnum">{entryId(x.key)}</span>
              <ul className="pldfields">
                {x.fields.map((f) => (
                  <li key={f.field}><b>{t(fieldKey(f.field)) /* i18n-ok: key from plans.ts */}</b>{' '}
                    {f.field === 'prompt'
                      ? <span className="muted">{t('plans.diff.promptLines', { old: Number(f.old) || 0, new: Number(f.new) || 0 })}</span>
                      : <><span className="pldold">{valueText(f.old, yes, no)}</span> → <span className="pldnew">{valueText(f.new, yes, no)}</span></>}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      </>
    )
  }
  return (
    <section className="card pad stack" data-section="diff" aria-label={t('plans.diff.title')}>
      <h3 className="plh">{t('plans.diff.title')}</h3>
      {body}
    </section>
  )
}

function Detail({ p, admin, reload, onGone }: { p: PlanSummary; admin: boolean; reload: () => void; onGone: () => void }) {
  const [slots, setSlots] = useState<number | null>(null)
  const [sched, setSched] = useState<PlanSchedule | null>(null)
  const [cmp, setCmp] = useState<PlanCompare | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [ask, setAsk] = useState<AskKind | null>(null)
  const [busy, setBusy] = useState(false)
  const st = planStateOf(p)
  const loadExtra = useCallback(() => {
    api.getPlanSchedule(p.name, slots ?? undefined).then((x) => { setSched(x); setErr(null) }).catch((e) => setErr(String((e as Error).message)))
    api.getPlanDiff(p.name).then(setCmp).catch(() => setCmp(null))
  }, [p.name, slots])
  useEffect(() => { loadExtra() }, [loadExtra, p.sha256, p.state])
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(null)
    try { await fn(); reload(); loadExtra() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const pr = progress(p)
  const rows = new Map(p.tasks.map((r) => [r.key, r]))
  const done = () => { setAsk(null); reload(); loadExtra() }
  return (
    <div className="stack orgpage pldetail" data-plan={p.name} data-state={st}>
      <div className="between orgtop">
        <a className="btn linkbtn" href={plansHash()} data-link="plans">← {t('plans.back')}</a>
      </div>
      <header className="stack" style={{ gap: '.5rem' }}>
        <div className="plhead"><StateChip id={st} /><Author p={p} /></div>
        <h2 className="firmtitle plname">{p.title}</h2>
      </header>
      <section className="card pad plfactsrow" data-section="facts">
        <dl className="plfactgrid">
          <div><dt className="muted">{t('plans.factTotal')}</dt><dd className="tnum">{hours(p.sum_h)}</dd></div>
          <div><dt className="muted">{t('plans.factReserve')}</dt><dd className="tnum">{hours(pr.reserveH)}</dd></div>
          <div><dt className="muted">{t('plans.factDry')}</dt><dd className="tnum">{hours(p.dry_run_end_h)}</dd></div>
          <div><dt className="muted">{t('plans.factPriority')}</dt><dd className="tnum">{p.plan_priority}</dd></div>
          <div><dt className="muted">{t('plans.factApproved')}</dt><dd>{p.approved_by ? `${p.approved_by}${p.approved_at ? ' · ' + relTime(p.approved_at) : ''}` : '–'}</dd></div>
          <div><dt className="muted">{t('plans.factHash')}</dt><dd className="tnum" title={p.sha256}>{p.sha256.slice(0, 10)}</dd></div>
        </dl>
        <Bar pct={pr.pct} />
        <div className="muted plprog">{t('plans.progress', { done: pr.done, total: pr.total })}</div>
        {p.waves.length > 0 && (
          <ul className="plwaves" aria-label={t('plans.waves')}>
            {p.waves.map((w) => (
              <li key={w.plan} className="chip nowrap muted" data-known={w.known ? '1' : '0'}>{w.known ? t('plans.waveKnown', { plan: w.plan }) : t('plans.waveUnknown', { plan: w.plan })}</li>
            ))}
          </ul>
        )}
      </section>
      {admin && (
        <section className="card pad stack plactions" data-section="actions" aria-label={t('plans.actions')}>
          <div className="row plactrow">
            {(st === 'draft' || st === 'withdrawn') && <button type="button" className="btn primary" data-action="approve" disabled={busy} onClick={() => setAsk('approve')}>{t('plans.approve')}</button>}
            {st === 'active' && <button type="button" className="btn" data-action="pause" disabled={busy} onClick={() => run(() => api.pausePlan(p.name, true))}>{t('plans.pause')}</button>}
            {st === 'paused' && <button type="button" className="btn primary" data-action="resume" disabled={busy} onClick={() => run(() => api.pausePlan(p.name, false))}>{t('plans.resume')}</button>}
            {(st === 'active' || st === 'paused') && <button type="button" className="btn danger" data-action="withdraw" disabled={busy} onClick={() => setAsk('withdraw')}>{t('plans.withdraw')}</button>}
            {(st === 'draft' || st === 'withdrawn') && <button type="button" className="btn ghost" data-action="delete" disabled={busy} onClick={() => setAsk('delete')}>{t('plans.delete')}</button>}
            <label className="row plprioctl">
              <span className="muted">{t('plans.factPriority')}</span>
              <select className="input sel-auto" value={p.plan_priority} disabled={busy} aria-label={t('plans.priority')} data-action="priority"
                      onChange={(e) => run(() => api.setPlanPriority(p.name, Number(e.target.value)))}>
                {PRIORITIES.map((n) => <option key={n} value={n}>{n}</option>)}
              </select>
            </label>
          </div>
          <p className="muted orgnote">{t(`plans.hint.${st}`)}</p>
        </section>
      )}
      {err && <div role="alert"><ErrMsg text={err} /></div>}
      <EntryTable p={p} sched={sched} admin={admin} onOption={(key) => run(() => api.planEntryOption(`${p.name}:${key}`))} />
      {sched && <Timeline s={sched} rows={rows} slots={slots ?? sched.slots} setSlots={setSlots} />}
      <DiffPanel c={cmp} />
      {ask && <Ask kind={ask} p={p} onClose={() => setAsk(null)} onDone={ask === 'delete' ? () => { setAsk(null); onGone() } : done} />}
    </div>
  )
}

// ---------------------------------------------------------------------------------------------- page

/** `#/plans` (list) and `#/plans/<name>` (one plan): drafts, entries with dependencies, the time line from the simulation, approval. */
export function Plans({ isAdmin, sub }: { isAdmin: boolean; sub: string[] }) {
  const [d, setD] = useState<PlansView | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [filter, setFilter] = useState<PlanFilter>('all')
  const load = useCallback(() => api.getPlans().then((x) => { setD(x); setErr(null) }).catch((e) => setErr(String((e as Error).message))), [])
  useEffect(() => {
    if (!isAdmin) return
    load()
    const iv = setInterval(() => { if (!document.hidden) load() }, POLL_MS)
    return () => clearInterval(iv)
  }, [load, isAdmin])
  const name = planFromSub(sub)
  const plan = d && name ? d.plans.find((p) => p.name === name) : null
  return (
    <div className="wrap fadein" data-view="plans">
      {!isAdmin && <div className="stack orgpage"><h2 className="firmtitle"><span aria-hidden>🗓️</span> {t('nav.plans')}</h2><div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('plans.adminOnly')}</p></div></div>}
      {isAdmin && (
        <div className="stack orgpage">
          {!name && (
            <div className="between orgtop">
              <h2 className="firmtitle"><span aria-hidden>🗓️</span> {t('nav.plans')}</h2>
            </div>
          )}
          {!name && <p className="muted orgnote">{t('plans.intro')}</p>}
          {err && <div role="alert"><ErrMsg text={err} /></div>}
          {!d && !err && <p className="muted">{t('app.loading')}</p>}
          {d && !name && <PlansList d={d} filter={filter} setFilter={setFilter} />}
          {d && name && plan && <Detail key={plan.name} p={plan} admin={isAdmin} reload={load} onGone={() => { window.location.hash = plansHash(); load() }} />}
          {d && name && !plan && (
            <div className="card pad stack"><p className="muted" style={{ margin: 0 }}>{t('plans.unknown')}</p>
              <div><a className="btn linkbtn" href={plansHash()}>← {t('plans.back')}</a></div></div>
          )}
        </div>
      )}
    </div>
  )
}

