import { useCallback, useEffect, useState } from 'react'
import type { UpdateInfo, UpdateWatchView, WatchItem, WatchProtocol, WatchSample } from '../types'
import * as api from '../api'
import { ErrMsg } from '../ui'
import { t, fmtNum, fmtDateTime, fmtAgo } from '../i18n'
import {
  FILTERS, HOLD_CHOICES, OPEN_UPDATER_EVENT, applyFilter, canApplyNow, canHold, canSkip, canSwitchMode, compareRows, countOf, hasWorse, healthKey,
  imageName, itemFromSub, maturity, phaseKey, phaseTone, runsOf, shortDigest, sortItems, stateKey, stateTone, stepKey, tagOf,
  updatesHash, watched, type Compare, type Filter,
} from '../updates'

const POLL_MS = 10000

const ago = (ts: number) => fmtAgo(Math.max(0, Date.now() / 1000 - ts))
const when = (ts: number | null | undefined) => (ts ? fmtDateTime(ts * 1000) : t('updates.never'))

function StateChip({ id }: { id: string }) {
  return <span className="chip nowrap updstate" data-tone={stateTone(id)} data-state={id}>{t(stateKey(id)) /* i18n-ok: key from updates.ts */}</span>
}
function ModeChip({ mode }: { mode: string }) {
  return <span className="chip nowrap muted updmode" data-mode={mode}>{t(`updates.mode.${mode === 'apply' ? 'apply' : 'observe'}`)}</span>
}

// ---------------------------------------------------------------------------------------------- own stack and kill switch

function OwnCard({ version, isAdmin }: { version: string; isAdmin: boolean }) {
  const [u, setU] = useState<UpdateInfo | null>(null)
  useEffect(() => { api.getUpdate().then(setU).catch(() => {}) }, [])
  const open = () => window.dispatchEvent(new CustomEvent(OPEN_UPDATER_EVENT))
  const available = !!u?.update_available
  return (
    <section className="card pad stack updown" data-section="own" aria-label={t('updates.own.title')}>
      <div className="between updownhead">
        <h3 className="plh">{t('updates.own.title')}</h3>
        <StateChip id="own" />
      </div>
      <p className="orgnote"><b className="tnum">{t('updates.own.version', { version })}</b>{u && <> · <span className={available ? '' : 'muted'}>{available ? t('updates.own.available', { latest: String(u.latest) }) : t('updates.own.current')}</span></>}</p>
      <p className="muted orgnote">{t('updates.own.note')}</p>
      {isAdmin && <div className="row plactrow"><button type="button" className={`btn${available ? ' primary' : ''}`} data-action="open-updater" onClick={open}>{t('updates.own.open')}</button></div>}
    </section>
  )
}

function KillAsk({ off, onDone, onClose }: { off: boolean; onDone: () => void; onClose: () => void }) {
  const [pin, setPin] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const submit = async () => {
    setBusy(true); setErr(null)
    try { await api.setServiceOff('update-watch', off, pin); onDone() }
    catch (e) { setErr((e as { status?: number }).status === 403 ? t('company.kill.wrongPin') : String((e as Error).message)) }
    finally { setBusy(false) }
  }
  return (
    <div className="scrim" onClick={onClose}>
      <form className="card modal pad stack fadein" role="dialog" aria-modal="true" aria-label={t('company.kill.title')} style={{ maxWidth: 380 }}
            onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); if (pin && !busy) submit() }}>
        <b>{off ? t('updates.kill.askOff') : t('updates.kill.askOn')}</b>
        <span className="muted orgnote">{t('company.kill.pinHint')}</span>
        <input className="input" type="password" inputMode="numeric" autoComplete="current-password" autoFocus
               placeholder={t('company.kill.pin')} aria-label={t('company.kill.pin')}
               value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 12))} />
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
        <div className="row" style={{ justifyContent: 'flex-end', flexWrap: 'wrap' }}>
          <button type="button" className="btn ghost" onClick={onClose}>{t('updates.ask.cancel')}</button>
          <button type="submit" className={`btn ${off ? 'danger' : 'primary'}`} disabled={busy || !pin} data-confirm="kill">{off ? t('updates.kill.stop') : t('updates.kill.resume')}</button>
        </div>
      </form>
    </div>
  )
}

function KillBar({ on, isAdmin, reload }: { on: boolean; isAdmin: boolean; reload: () => void }) {
  const [ask, setAsk] = useState(false)
  return (
    <>
      <div className={`banner ${on ? 'warn' : 'info'} updkill`} role={on ? 'alert' : 'status'} data-kill={on ? 'on' : 'off'}>
        <span aria-hidden>{on ? '⏸' : '▶'}</span>
        <span style={{ flex: 1, minWidth: 0 }}>{on ? t('updates.kill.on') : t('updates.kill.off')}</span>
        {isAdmin && <button type="button" className={`btn${on ? ' primary' : ' danger'}`} data-action="kill" onClick={() => setAsk(true)}>{on ? t('updates.kill.resume') : t('updates.kill.stop')}</button>}
      </div>
      {ask && <KillAsk off={!on} onClose={() => setAsk(false)} onDone={() => { setAsk(false); reload() }} />}
    </>
  )
}

// ---------------------------------------------------------------------------------------------- list

function availableText(i: WatchItem): string {
  if (i.candidate_digest && ['maturing', 'ready', 'held', 'skipped', 'blocked', 'applying', 'verifying'].includes(i.state)) return t('updates.newBuild', { tag: tagOf(i.image) || 'latest' })
  if (i.newer_tag && !i.skipped_tag) return t('updates.newerTag', { tag: i.newer_tag })
  return t('updates.noCandidate')
}
function matureText(i: WatchItem): string {
  const m = maturity(i, Date.now())
  if (m.kind === 'none') return t('updates.noCandidate')
  return m.kind === 'ready' ? t('updates.matureReady') : t('updates.matureWait', { when: fmtDateTime(m.atMs as number) })
}
function lastText(i: WatchItem): string {
  const r = i.last_run
  return r ? t('updates.lastRun', { phase: t(phaseKey(r.phase)) /* i18n-ok: key from updates.ts */, when: ago(r.finished || r.started) }) : t('updates.noRun')
}

function CompareMini({ i }: { i: WatchItem }) {
  const r = i.last_run
  if (!r || !r.before) return null
  const rows = compareRows(r.before, r.after)
  const worse = hasWorse(rows)
  return (
    <div className="muted updmini" data-worse={worse ? '1' : '0'}>
      {t('updates.run.title')}: {rows.filter((x) => x.id === 'health' || x.id === 'errors').map((x) => `${t(`updates.cmp.${x.id}`)} ${cellText(x.before, x.id)} → ${cellText(x.after, x.id)}`).join(' · ') /* i18n-ok: key from the id list */}
    </div>
  )
}

function Card({ i }: { i: WatchItem }) {
  return (
    <a className="card pad plcard updcard" href={updatesHash(i.id)} data-item={i.name} data-state={i.state}>
      <div className="plhead">
        <StateChip id={i.state} />
        <ModeChip mode={i.mode} />
      </div>
      <h3 className="pltitle">{i.name}</h3>
      <span className="muted orgnote updimg">{i.project && i.service ? `${i.project} · ${i.service}` : imageName(i.image)}</span>
      <dl className="updfacts">
        <div><dt className="muted">{t('updates.factCurrent')}</dt><dd className="tnum">{tagOf(i.image) || '–'}</dd></div>
        <div><dt className="muted">{t('updates.factAvailable')}</dt><dd>{availableText(i)}</dd></div>
        <div><dt className="muted">{t('updates.factMature')}</dt><dd className="tnum">{matureText(i)}</dd></div>
        <div><dt className="muted">{t('updates.factLast')}</dt><dd>{lastText(i)}</dd></div>
      </dl>
      <CompareMini i={i} />
    </a>
  )
}

function UpdatesList({ d, filter, setFilter, isAdmin, reload }: { d: UpdateWatchView; filter: Filter; setFilter: (f: Filter) => void; isAdmin: boolean; reload: () => void }) {
  const real = watched(d.items)
  const shown = sortItems(applyFilter(real, filter))
  const [note, setNote] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const checkAll = async () => {
    setErr(null)
    try { await api.watchCheck(); setNote(t('updates.checkRequested')); reload() } catch (e) { setErr(String((e as Error).message)) }
  }
  return (
    <>
      <KillBar on={d.kill_switch} isAdmin={isAdmin} reload={reload} />
      <OwnCard version={d.own.version} isAdmin={isAdmin} />
      <div className="between plsechead">
        <div className="flowfilters" role="group" aria-label={t('updates.filter')}>
          {FILTERS.map((f) => (
            <button key={f} type="button" className={`chip flowfilter${filter === f ? ' on' : ''}`} aria-pressed={filter === f} data-filter={f} onClick={() => setFilter(f)}>
              {t(`updates.filter.${f}`)} <span className="tnum">{countOf(real, f)}</span>
            </button>
          ))}
        </div>
        {isAdmin && real.length > 0 && <button type="button" className="btn" data-action="check-all" onClick={checkAll}>{t('updates.checkAll')}</button>}
      </div>
      {note && <p className="muted orgnote" role="status">{note}</p>}
      {err && <div role="alert"><ErrMsg text={err} /></div>}
      {shown.length > 0
        ? <div className="plgrid updgrid">{shown.map((i) => <Card key={i.id} i={i} />)}</div>
        : <div className="card pad"><p className="muted" style={{ margin: 0 }}>{real.length ? t('updates.noneHere') : t('updates.none')}</p></div>}
    </>
  )
}

// ---------------------------------------------------------------------------------------------- detail

function cellText(v: string | number | null, id: Compare['id']): string {
  if (v === null || v === undefined) return t('updates.cmp.waiting')
  if (id === 'health') return t(healthKey(v)) /* i18n-ok: key from updates.ts */
  if (id === 'probe') return t(`updates.probe.${v === 'ok' ? 'ok' : 'fail'}`)
  return fmtNum(Number(v), { maximumFractionDigits: 2 })
}

function CompareTable({ before, after }: { before: WatchSample | null; after: WatchSample | null }) {
  const rows = compareRows(before, after)
  return (
    <table className="pltable updcmp" data-section="compare">
      <thead><tr><th scope="col">{t('updates.run.title')}</th><th scope="col">{t('updates.run.before')}</th><th scope="col">{t('updates.run.after')}</th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.id} data-cmp={r.id} data-worse={r.worse ? '1' : '0'} data-layout-ok="before and after may legitimately read the same">
            <td data-label={t('updates.run.title')}>{t(`updates.cmp.${r.id}`)}</td>
            <td data-label={t('updates.run.before')} className="tnum">{cellText(r.before, r.id)}</td>
            <td data-label={t('updates.run.after')} className="tnum">
              {cellText(r.after, r.id)}{r.worse && <span className="chip nowrap updworse">{t('updates.cmp.worse')}</span>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function RunPanel({ i, mine }: { i: WatchItem; mine: UpdateWatchView['runs'] }) {
  const [rid, setRid] = useState<string | null>(null)
  const [proto, setProto] = useState<WatchProtocol | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const current = rid || mine[0]?.id || i.last_run?.id || null
  useEffect(() => {
    if (!current) return
    let alive = true
    api.getWatchRun(current).then((p) => { if (alive) { setProto(p); setErr(null) } }).catch((e) => { if (alive) setErr(String((e as Error).message)) })
    return () => { alive = false }
  }, [current, i.last_run?.phase])
  if (!current) return <section className="card pad stack" data-section="run"><h3 className="plh">{t('updates.run.title')}</h3><p className="muted orgnote">{t('updates.run.none')}</p></section>
  return (
    <section className="card pad stack" data-section="run" aria-label={t('updates.run.title')}>
      <div className="between plsechead">
        <h3 className="plh">{t('updates.run.title')}</h3>
        {mine.length > 1 && (
          <label className="row plslots">
            <span className="muted">{t('updates.run.pick')}</span>
            <select className="input sel-auto" value={current} onChange={(e) => setRid(e.target.value)} aria-label={t('updates.run.pick')}>
              {mine.map((r) => <option key={r.id} value={r.id}>{`${when(r.started)} · ${t(phaseKey(r.phase)) /* i18n-ok: key from updates.ts */}`}</option>)}
            </select>
          </label>
        )}
      </div>
      {err && <div role="alert"><ErrMsg text={err} /></div>}
      {proto && (
        <>
          <div className="plhead">
            <span className="chip nowrap updstate" data-tone={phaseTone(proto.phase)}>{t(phaseKey(proto.phase)) /* i18n-ok: key from updates.ts */}</span>
            <span className="muted orgnote">{when(proto.started)}</span>
          </div>
          <p className="muted orgnote tnum">{t('updates.run.from', { digest: shortDigest(proto.from_digest) })} → {t('updates.run.to', { digest: shortDigest(proto.to_digest) })}</p>
          <CompareTable before={proto.before} after={proto.after} />
          {proto.reasons.length > 0 && (
            <div className="stack" style={{ gap: '.3rem' }} data-section="reasons">
              <b>{t('updates.reasons')}</b>
              <ul className="pldiff">{proto.reasons.map((x, k) => <li key={k}>{x}</li>)}</ul>
            </div>
          )}
          <div className="stack" style={{ gap: '.3rem' }} data-section="protocol">
            <b>{t('updates.protocol')}</b>
            {proto.steps.length > 0
              ? <ul className="pldiff updsteps">{proto.steps.map((s, k) => (
                  <li key={k} data-step={s.kind}><span className="tnum muted">{when(s.at)}</span> · {t(stepKey(s.kind)) /* i18n-ok: key from updates.ts */}{s.detail ? ` — ${s.detail}` : ''}</li>
                ))}</ul>
              : <p className="muted orgnote">{t('updates.protocol.empty')}</p>}
            {proto.detail && <p className="muted orgnote updlog">{proto.detail}</p>}
            <p className="muted orgnote">{t('updates.protocolNote')}</p>
          </div>
        </>
      )}
    </section>
  )
}

function ApplyAsk({ i, onDone, onClose }: { i: WatchItem; onDone: (it: WatchItem | null) => void; onClose: () => void }) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const go = async () => {
    setBusy(true); setErr(null)
    try { const r = await api.watchApplyNow(i.id, i.candidate_digest); onDone(r.item) }
    catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" role="dialog" aria-modal="true" aria-label={t('updates.ask.apply.title')} style={{ maxWidth: 420 }} onClick={(e) => e.stopPropagation()}>
        <b>{t('updates.ask.apply.title')}</b>
        <span className="muted orgnote">{t('updates.ask.apply.text', { name: i.name, min: 10 })}</span>
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
        <div className="row" style={{ justifyContent: 'flex-end', flexWrap: 'wrap' }}>
          <button type="button" className="btn ghost" onClick={onClose}>{t('updates.ask.cancel')}</button>
          <button type="button" className="btn primary" disabled={busy} data-confirm="apply" onClick={go}>{busy ? t('updates.ask.working') : t('updates.ask.apply.go')}</button>
        </div>
      </div>
    </div>
  )
}

function Actions({ i, reload }: { i: WatchItem; reload: () => void }) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [ask, setAsk] = useState(false)
  const [days, setDays] = useState<number>(HOLD_CHOICES[1])
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(null)
    try { await fn(); reload() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const skipOn = i.skipped || i.skipped_tag
  const why = i.apply_now.blocker
  return (
    <section className="card pad stack plactions updactions" data-section="actions" aria-label={t('updates.actions')}>
      <h3 className="plh">{t('updates.actions')}</h3>
      <div className="row plactrow">
        <button type="button" className="btn primary" data-action="apply-now" disabled={busy || !canApplyNow(i)} onClick={() => setAsk(true)}>{t('updates.applyNow')}</button>
        {skipOn
          ? <button type="button" className="btn" data-action="unskip" disabled={busy} onClick={() => run(() => api.watchSkip(i.id, false))}>{t('updates.unskip')}</button>
          : <button type="button" className="btn" data-action="skip" disabled={busy || !canSkip(i)} onClick={() => run(() => api.watchSkip(i.id, true))}>{t('updates.skip')}</button>}
        <button type="button" className="btn ghost" data-action="check-item" disabled={busy} onClick={() => run(() => api.watchCheck(i.id))}>{t('updates.checkItem')}</button>
      </div>
      {i.apply_now.pending && <p className="orgnote" role="status">{t('updates.applyPending')}</p>}
      {!canApplyNow(i) && !i.apply_now.pending && why && <p className="muted orgnote">{t('updates.whyNot', { why })}</p>}
      <div className="row plactrow updhold">
        {i.hold.on
          ? <button type="button" className="btn" data-action="release" disabled={busy} onClick={() => run(() => api.watchHold(i.id, false))}>{t('updates.release')}</button>
          : (
            <>
              <button type="button" className="btn" data-action="hold" disabled={busy || !canHold(i)} onClick={() => run(() => api.watchHold(i.id, true, days || undefined))}>{t('updates.hold')}</button>
              <label className="row plprioctl updholdfor">
                <span className="muted">{t('updates.holdFor')}</span>
                <select className="input sel-auto" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label={t('updates.holdFor')} data-action="hold-days">
                  {HOLD_CHOICES.map((n) => <option key={n} value={n}>{n === 0 ? t('updates.holdOpen') : n === 1 ? t('updates.holdDay') : t('updates.holdDays', { n })}</option>)}
                </select>
              </label>
            </>
          )}
        <label className="row plprioctl">
          <span className="muted">{t('updates.switchMode')}</span>
          <select className="input sel-auto" value={i.mode} disabled={busy || !canSwitchMode(i)} aria-label={t('updates.switchMode')} data-action="mode"
                  onChange={(e) => run(() => api.watchMode(i.id, e.target.value))}>
            <option value="observe">{t('updates.mode.observe')}</option>
            <option value="apply">{t('updates.mode.apply')}</option>
          </select>
        </label>
      </div>
      {i.hold.on && <p className="muted orgnote" role="status">{i.hold.until ? t('updates.holdUntil', { when: when(i.hold.until) }) : t('updates.holdOpenNote')}</p>}
      {skipOn && <p className="muted orgnote" role="status">{t('updates.skippedNote')}</p>}
      <p className="muted orgnote">{i.mode === 'apply' ? t('updates.modeHintApply') : t('updates.modeHintObserve')}</p>
      {err && <div role="alert"><ErrMsg text={err} /></div>}
      {ask && <ApplyAsk i={i} onClose={() => setAsk(false)} onDone={() => { setAsk(false); reload() }} />}
    </section>
  )
}

function Detail({ i, runs, isAdmin, reload }: { i: WatchItem; runs: UpdateWatchView['runs']; isAdmin: boolean; reload: () => void }) {
  return (
    <div className="stack orgpage pldetail" data-item={i.name} data-state={i.state}>
      <div className="between orgtop"><a className="btn linkbtn" href={updatesHash()} data-link="updates">← {t('updates.back')}</a></div>
      <header className="stack" style={{ gap: '.5rem' }}>
        <div className="plhead"><StateChip id={i.state} /><ModeChip mode={i.mode} /></div>
        <h2 className="firmtitle plname">{i.name}</h2>
        {i.detail && <p className="muted orgnote">{i.detail}</p>}
      </header>
      <section className="card pad plfactsrow" data-section="facts">
        <dl className="plfactgrid">
          <div><dt className="muted">{t('updates.factImage')}</dt><dd>{imageName(i.image)}</dd></div>
          <div><dt className="muted">{t('updates.factProject')}</dt><dd>{i.project && i.service ? `${i.project} · ${i.service}` : '–'}</dd></div>
          <div><dt className="muted">{t('updates.factCurrent')}</dt><dd className="tnum">{tagOf(i.image) || '–'}{i.current_digest ? ` · ${shortDigest(i.current_digest)}` : ''}</dd></div>
          <div><dt className="muted">{t('updates.factAvailable')}</dt><dd className="tnum">{availableText(i)}{i.candidate_digest ? ` · ${shortDigest(i.candidate_digest)}` : ''}</dd></div>
          <div><dt className="muted">{t('updates.factMature')}</dt><dd className="tnum">{matureText(i)}</dd></div>
          <div><dt className="muted">{t('updates.factMaturity')}</dt><dd className="tnum">{t('updates.days', { n: fmtNum(i.effective.maturity_days, { maximumFractionDigits: 1 }) })}</dd></div>
          <div><dt className="muted">{t('updates.factWindow')}</dt><dd className="tnum">{i.effective.window} · <span className="muted">{i.window_open ? t('updates.windowOpen') : t('updates.windowClosed')}</span></dd></div>
          <div><dt className="muted">{t('updates.factHealth')}</dt><dd>{t(healthKey(i.health || i.status)) /* i18n-ok: key from updates.ts */}</dd></div>
          <div><dt className="muted">{t('updates.factProbe')}</dt><dd className="tnum">{i.effective.probe || '–'}</dd></div>
          <div><dt className="muted">{t('updates.factChecked')}</dt><dd>{when(i.check.last)}</dd></div>
        </dl>
        {i.check.error && <p className="muted orgnote">{i.check.error}</p>}
      </section>
      {isAdmin && <Actions i={i} reload={reload} />}
      <RunPanel i={i} mine={runsOf(runs, i.id)} />
    </div>
  )
}

// ---------------------------------------------------------------------------------------------- page

/** `#/updates` (list) and `#/updates/<id>` (one container): installed, available, maturity, before/after, and the actions. */
export function Updates({ isAdmin, sub }: { isAdmin: boolean; sub: string[] }) {
  const [d, setD] = useState<UpdateWatchView | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const load = useCallback(() => api.getUpdateWatch().then((x) => { setD(x); setErr(null) }).catch((e) => setErr(String((e as Error).message))), [])
  useEffect(() => {
    if (!isAdmin) return
    load()
    const iv = setInterval(() => { if (!document.hidden) load() }, POLL_MS)
    return () => clearInterval(iv)
  }, [load, isAdmin])
  const id = itemFromSub(sub)
  const item = d && id ? d.items.find((x) => x.id === id && x.kind !== 'own') : null
  return (
    <div className="wrap fadein" data-view="updates">
      {!isAdmin && <div className="stack orgpage"><h2 className="firmtitle"><span aria-hidden>🔄</span> {t('nav.updates')}</h2><div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('updates.adminOnly')}</p></div></div>}
      {isAdmin && (
        <div className="stack orgpage">
          {!id && <div className="between orgtop"><h2 className="firmtitle"><span aria-hidden>🔄</span> {t('nav.updates')}</h2></div>}
          {!id && <p className="muted orgnote">{t('updates.intro')}</p>}
          {err && <div role="alert"><ErrMsg text={err} /></div>}
          {!d && !err && <p className="muted">{t('app.loading')}</p>}
          {d && !id && <UpdatesList d={d} filter={filter} setFilter={setFilter} isAdmin={isAdmin} reload={load} />}
          {d && id && item && <Detail key={item.id} i={item} runs={d.runs} isAdmin={isAdmin} reload={load} />}
          {d && id && !item && (
            <div className="card pad stack"><p className="muted" style={{ margin: 0 }}>{t('updates.unknown')}</p>
              <div><a className="btn linkbtn" href={updatesHash()}>← {t('updates.back')}</a></div></div>
          )}
        </div>
      )}
    </div>
  )
}
