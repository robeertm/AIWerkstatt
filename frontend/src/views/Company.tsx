import { useCallback, useEffect, useState } from 'react'
import type { FirmDepartment, FirmService, FirmTile, FirmView, RelatedItem, RelatedView } from '../types'
import * as api from '../api'
import { ErrMsg, relTime } from '../ui'
import { t } from '../i18n'
import { svcText, svcLine } from '../firmText'
import { AgentLive, MODEL_LABEL, fmtSpan } from '../project/Live'
import { runTime } from '../pool/Pool'
import { go } from '../useRoute'

const POLL_MS = 5000

type BusyTile = Extract<FirmTile, { state: 'busy' }>
type Selected = { tid: number; title: string | null; project: string | null; model: string | null; started: string | null }

const modelName = (m: string | null) => (m ? MODEL_LABEL[m] || m : '')

const STATE_COLOR: Record<string, string> = {
  ok: 'var(--good)', running: 'var(--accent)', error: 'var(--bad)', off: 'var(--muted)', stale: 'var(--warn)', idle: 'var(--muted)',
}
const effectiveState = (s: FirmService) => (s.off ? 'off' : s.stale ? 'stale' : STATE_COLOR[s.state] ? s.state : 'idle')

function StateChip({ state }: { state: string }) {
  return (
    <span className="chip nowrap" data-state={state} style={{ color: STATE_COLOR[state] || 'var(--muted)' }}>
      <span aria-hidden>●</span>{' '}{t(`company.state.${state}`)}
    </span>
  )
}

function Tile({ tile, onOpen }: { tile: FirmTile; onOpen: (b: BusyTile) => void }) {
  if (tile.state === 'idle') return <div className="orgtile idle" data-tile="idle"><span className="muted">{t('company.tile.free')}</span></div>
  const meta = [tile.project, modelName(tile.model), runTime(tile.started_at)].filter(Boolean).join(' · ')
  return (
    <button type="button" className="orgtile busy" data-tile="busy" onClick={() => onOpen(tile)}
            aria-label={t('company.tile.open', { title: tile.title || t('company.tile.untitled') })}>
      <span className="orgtile-title">{tile.title || t('company.tile.untitled')}</span>
      {meta && <span className="orgtile-meta muted">{meta}</span>}
    </button>
  )
}

function Department({ d, onOpen }: { d: FirmDepartment; onOpen: (b: BusyTile) => void }) {
  const icon = d.id === 'build' ? '🔨' : '🔍'
  const count = d.total == null ? t('company.dept.busyOnly', { n: d.busy }) : t('company.dept.busyOf', { busy: d.busy, total: d.total })
  return (
    <section className="card pad orgcard" data-node={d.id} aria-labelledby={`dept-${d.id}`}>
      <div className="between orghead">
        <h3 id={`dept-${d.id}`} className="orgname"><span aria-hidden>{icon}</span> {t(`company.dept.${d.id}`)}</h3>
        <span className="chip nowrap tnum">{count}</span>
      </div>
      <p className="muted orgnote">{t(`company.dept.${d.id}.note`)}</p>
      {d.tiles.length > 0
        ? <div className="orgtiles">{d.tiles.map((x, i) => <Tile key={x.state === 'busy' ? `t${x.thread_id}` : `i${i}`} tile={x} onOpen={onOpen} />)}</div>
        : <p className="muted orgempty">{t('company.dept.none')}</p>}
      {d.more > 0 && <p className="muted orgmore">{t('company.dept.more', { n: d.more })}</p>}
    </section>
  )
}

function ServiceCard({ s, canControl, onKill }: { s: FirmService; canControl: boolean; onKill: (s: FirmService) => void }) {
  const now = Date.now()
  const next = s.next_run ? Date.parse(s.next_run) : NaN
  const lastLine = s.last_run ? t('company.svc.last', { ago: relTime(s.last_run) }) : t('company.svc.never')
  const nextLine = s.off || isNaN(next) ? '' : next <= now ? t('company.svc.due') : t('company.svc.next', { span: fmtSpan((next - now) / 1000) })
  const state = effectiveState(s)
  return (
    <article className="card pad orgsvc" data-service={s.name} data-state={state}>
      <div className="between orghead">
        <h4 className="orgname">{svcText(s, 'title')}</h4>
        <StateChip state={state} />
      </div>
      {s.purpose && <p className="muted orgnote">{svcText(s, 'purpose')}</p>}
      <p className="orgrun tnum">{[lastLine, nextLine].filter(Boolean).join(' · ')}</p>
      {svcLine(s) && <p className="orgline">{svcLine(s)}</p>}
      {s.state === 'error' && s.detail && <p className="orgdetail" role="status">{s.detail}</p>}
      {canControl && (
        <div className="orgactions">
          <button type="button" className="btn ghost" onClick={() => onKill(s)}>
            {s.off ? t('company.kill.switchOn') : t('company.kill.switchOff')}
          </button>
        </div>
      )}
    </article>
  )
}

function ChiefCard({ v }: { v: FirmView }) {
  const c = v.chief
  const setUp = c.state !== 'not_set_up'
  return (
    <section className="card pad orgcard orgchief" data-node="chief" aria-labelledby="chief-name">
      <div className="between orghead">
        <h3 id="chief-name" className="orgname"><span aria-hidden>🧑‍✈️</span> {t('company.chief.title')}</h3>
        <span className="chip nowrap" data-state={setUp ? 'ready' : 'not_set_up'} style={{ color: setUp ? 'var(--good)' : 'var(--muted)' }}>
          {setUp ? t('company.chief.ready') : t('company.chief.notSetUp')}
        </span>
      </div>
      {setUp ? (
        <dl className="orgfacts">
          <div><dt className="muted">{t('company.chief.mode')}</dt><dd>{c.mode ? t(`company.chief.mode.${c.mode}`) : t('company.none')}</dd></div>
          <div><dt className="muted">{t('company.chief.model')}</dt><dd>{modelName(c.model) || t('company.none')}</dd></div>
          <div><dt className="muted">{t('company.chief.lastRun')}</dt><dd>{c.last_run ? relTime(c.last_run) : t('company.none')}</dd></div>
          <div><dt className="muted">{t('company.chief.questions')}</dt><dd className="tnum">{c.open_questions}</dd></div>
        </dl>
      ) : <p className="muted orgnote">{t('company.chief.hint')}</p>}
      <div className="orgactions"><a className="btn linkbtn" href="#/chat" data-link="chat">{t('chat.company.open')}</a></div>
    </section>
  )
}

/** Side sheet with the live feed of one running task (the same feed as the task page, with its full screen view). */
function Sheet({ sel, working, onClose }: { sel: Selected; working: boolean; onClose: () => void }) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [onClose])
  const meta = [sel.project, modelName(sel.model), working ? runTime(sel.started) : ''].filter(Boolean).join(' · ')
  return (
    <div className="scrim sheetscrim" onClick={onClose}>
      <aside className="card sheet stack fadein" role="dialog" aria-modal="true" aria-label={t('company.sheet.label')} data-sheet={sel.tid}
             onClick={(e) => e.stopPropagation()}>
        <div className="between sheethead">
          <div className="stack" style={{ gap: '.15rem', minWidth: 0 }}>
            <b className="orgname">{sel.title || t('company.tile.untitled')}</b>
            {meta && <span className="muted orgnote">{meta}</span>}
          </div>
          <button type="button" className="chip" onClick={onClose} aria-label={t('company.sheet.close')}>✕ {t('company.sheet.close')}</button>
        </div>
        {!working && <p className="muted orgnote" role="status">{t('company.sheet.ended')}</p>}
        <AgentLive tid={sel.tid} working={working} empty={<p className="muted">{t('company.sheet.noActivity')}</p>} />
        <div><button type="button" className="btn" onClick={() => go({ page: 'thread', tid: sel.tid })}>{t('company.sheet.openTask')}</button></div>
      </aside>
    </div>
  )
}

/** Fresh confirmation for the kill switch: the admin types the own PIN again. */
function KillDialog({ svc, onDone, onClose }: { svc: FirmService; onDone: () => void; onClose: () => void }) {
  const [pin, setPin] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const off = !svc.off
  const submit = async () => {
    setBusy(true); setErr(null)
    try { await api.setServiceOff(svc.name, off, pin); onDone() }
    catch (e) { setErr((e as { status?: number }).status === 403 ? t('company.kill.wrongPin') : String((e as Error).message)) }
    finally { setBusy(false) }
  }
  return (
    <div className="scrim" onClick={onClose}>
      <form className="card modal pad stack fadein" role="dialog" aria-modal="true" aria-label={t('company.kill.title')} style={{ maxWidth: 380 }}
            onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); if (pin && !busy) submit() }}>
        <b>{off ? t('company.kill.askOff', { name: svcText(svc, 'title') }) : t('company.kill.askOn', { name: svcText(svc, 'title') })}</b>
        <span className="muted orgnote">{t('company.kill.pinHint')}</span>
        <input className="input" type="password" inputMode="numeric" autoComplete="current-password" autoFocus
               placeholder={t('company.kill.pin')} aria-label={t('company.kill.pin')}
               value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 12))} />
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
        <div className="row" style={{ justifyContent: 'flex-end', flexWrap: 'wrap' }}>
          <button type="button" className="btn ghost" onClick={onClose}>{t('company.kill.cancel')}</button>
          <button type="submit" className={`btn ${off ? 'danger' : 'primary'}`} disabled={busy || !pin}>
            {off ? t('company.kill.switchOff') : t('company.kill.switchOn')}
          </button>
        </div>
      </form>
    </div>
  )
}

const REL_COLOR: Record<string, string> = { up: 'var(--good)', down: 'var(--bad)', unknown: 'var(--muted)' }

/** Related apps: plain links to sister applications. No shared sign-in or code; the health dot is the server's probe. */
function RelatedSection({ r, onEdit }: { r: RelatedView; onEdit: () => void }) {
  return (
    <section className="orgwatch" data-node="related" aria-labelledby="rel-title">
      <div className="between orghead">
        <h3 id="rel-title" className="orgname"><span aria-hidden>🔗</span> {t('company.rel.title')}</h3>
        {r.can_edit && <button type="button" className="chip" onClick={onEdit}>{t('company.rel.edit')}</button>}
      </div>
      <p className="muted orgnote">{t('company.rel.note')}</p>
      {r.apps.length > 0
        ? <div className="orgsvcs">{r.apps.map((a) => (
            <a key={a.name} className="card pad orgsvc relapp" href={a.url} target="_blank" rel="noopener noreferrer"
               data-related={a.name} data-health={a.health} aria-label={t('company.rel.open', { name: a.name })}>
              <div className="between orghead">
                <b className="orgname">{a.name}</b>
                <span className="chip nowrap" style={{ color: REL_COLOR[a.health] }}><span aria-hidden>●</span> {t(`company.rel.${a.health}`)}</span>
              </div>
            </a>))}</div>
        : <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('company.rel.none')}</p></div>}
    </section>
  )
}

function RelatedDialog({ items, onDone, onClose }: { items: RelatedItem[]; onDone: () => void; onClose: () => void }) {
  const [rows, setRows] = useState<RelatedItem[]>(items.length ? items : [{ name: '', url: '', health_url: '' }])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const set = (i: number, k: keyof RelatedItem, v: string) => setRows(rows.map((x, j) => (j === i ? { ...x, [k]: v } : x)))
  const save = async () => {
    setBusy(true); setErr(null)
    try { await api.setRelated(rows.filter((x) => x.name.trim() || x.url.trim())); onDone() }
    catch (e) { setErr(String((e as Error).message)) }
    finally { setBusy(false) }
  }
  return (
    <div className="scrim" onClick={onClose}>
      <form className="card modal pad stack fadein" role="dialog" aria-modal="true" aria-label={t('company.rel.title')} style={{ maxWidth: 460 }}
            onClick={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); if (!busy) save() }}>
        <b>{t('company.rel.title')}</b>
        {rows.map((x, i) => (
          <div key={i} className="stack relrow">
            <input className="input" placeholder={t('company.rel.name')} aria-label={t('company.rel.name')} value={x.name} maxLength={40} onChange={(e) => set(i, 'name', e.target.value)} />
            <input className="input" type="url" placeholder={t('company.rel.url')} aria-label={t('company.rel.url')} value={x.url} onChange={(e) => set(i, 'url', e.target.value)} />
            <input className="input" type="url" placeholder={t('company.rel.health')} aria-label={t('company.rel.health')} value={x.health_url} onChange={(e) => set(i, 'health_url', e.target.value)} />
            <button type="button" className="btn ghost" aria-label={t('company.rel.remove', { name: x.name || String(i + 1) })} onClick={() => setRows(rows.filter((_, j) => j !== i))}>✕</button>
          </div>
        ))}
        {rows.length < 8 && <button type="button" className="btn ghost" onClick={() => setRows([...rows, { name: '', url: '', health_url: '' }])}>+ {t('company.rel.add')}</button>}
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
        <div className="row" style={{ justifyContent: 'flex-end', flexWrap: 'wrap' }}>
          <button type="button" className="btn ghost" onClick={onClose}>{t('company.rel.cancel')}</button>
          <button type="submit" className="btn primary" disabled={busy}>{t('company.rel.save')}</button>
        </div>
      </form>
    </div>
  )
}

/** `#/company`: the org chart. Desktop: a tree (Chief, then the two departments, then the watchers); phone: the same cards stacked. */
export function Company({ book = false, flow = false }: { book?: boolean; flow?: boolean }) {
  const [v, setV] = useState<FirmView | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [sel, setSel] = useState<Selected | null>(null)
  const [kill, setKill] = useState<FirmService | null>(null)
  const [rel, setRel] = useState<RelatedView | null>(null)
  const [editRel, setEditRel] = useState(false)
  const loadRel = useCallback(() => { api.getRelated().then(setRel).catch(() => setRel(null)) }, [])
  useEffect(() => { loadRel() }, [loadRel])
  const load = useCallback(() => api.getFirm().then((d) => { setV(d); setErr(null) }).catch((e) => setErr(String((e as Error).message))), [])
  useEffect(() => {
    load()
    const iv = setInterval(load, POLL_MS)
    return () => clearInterval(iv)
  }, [load])
  const open = (b: BusyTile) => setSel({ tid: b.thread_id, title: b.title, project: b.project, model: b.model, started: b.started_at })
  const working = !!sel && !!v && v.departments.some((d) => d.tiles.some((x) => x.state === 'busy' && x.thread_id === sel.tid))
  const pool = v?.pool
  // the sheet and the dialog sit next to the page, not inside it: the page's fade-in animation would make them
  // position against the page column instead of the screen
  return (
    <>
    <div className="wrap fadein" data-view="company">
      <div className="stack orgpage">
        <div className="between orgtop">
          <h2 className="firmtitle"><span aria-hidden>🏢</span> {t('nav.company')}</h2>
          <div className="row orgtopact">
            {book && (
              <nav className="bk-actions" aria-label={t('book.title')}>
                <a className="btn linkbtn" href="#/company/decisions">{t('book.tab.decisions')}</a>
                <a className="btn linkbtn" href="#/company/requests">{t('book.tab.requests')}</a>
              </nav>
            )}
            {flow && (
              <nav className="bk-actions" aria-label={t('reqflow.tabs')}>
                <a className="btn linkbtn" href="#/company/flow" data-link="flow">🔀 {t('reqflow.tab.flow')}</a>
                <a className="btn linkbtn" href="#/company/capacity" data-link="capacity">📊 {t('reqflow.tab.capacity')}</a>
              </nav>
            )}
            {v?.can_control && <a className="btn linkbtn" href="#/company/quota" data-link="quota">📈 {t('quotaAcc.link')}</a>}
            {v?.can_control && <a className="btn linkbtn" href="#/reports" data-link="reports">🌙 {t('reports.link')}</a>}
            {pool && pool.max != null && pool.active != null && (
              <span className="chip nowrap tnum">{t('company.pool', { active: pool.active, max: pool.max, waiting: pool.waiting })}</span>
            )}
          </div>
        </div>
        {err && <div role="alert"><ErrMsg text={err} /></div>}
        {!v && !err && <p className="muted">{t('app.loading')}</p>}
        {v && !v.content && <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('company.noAccess')}</p></div>}
        {v && v.content && (
          <div className="orgtree" data-org="tree">
            <ChiefCard v={v} />
            <div className="orgtrunk" aria-hidden />
            <div className="orgrow">{v.departments.map((d) => <Department key={d.id} d={d} onOpen={open} />)}</div>
            <div className="orgtrunk" aria-hidden />
            <section className="orgwatch" data-node="services" aria-labelledby="watch-title">
              <div className="between orghead">
                <h3 id="watch-title" className="orgname"><span aria-hidden>🛡️</span> {t('company.watch.title')}</h3>
                <span className="chip nowrap tnum">{t('company.watch.count', { n: v.services.length })}</span>
              </div>
              {v.services.length > 0
                ? <div className="orgsvcs">{v.services.map((s) => <ServiceCard key={s.name} s={s} canControl={v.can_control} onKill={setKill} />)}</div>
                : <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('company.watch.none')}</p></div>}
            </section>
            {rel && v.content && (<><div className="orgtrunk" aria-hidden /><RelatedSection r={rel} onEdit={() => setEditRel(true)} /></>)}
          </div>
        )}
      </div>
    </div>
    {sel && <Sheet sel={sel} working={working} onClose={() => setSel(null)} />}
    {editRel && rel && <RelatedDialog items={rel.items || []} onClose={() => setEditRel(false)} onDone={() => { setEditRel(false); loadRel() }} />}
    {kill && <KillDialog svc={kill} onClose={() => setKill(null)} onDone={() => { setKill(null); load() }} />}
    </>
  )
}
