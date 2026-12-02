import { useCallback, useEffect, useState } from 'react'
import type { FirmFlow, FirmFlowItem } from '../types'
import * as api from '../api'
import { ErrMsg, relTime } from '../ui'
import { t } from '../i18n'
import { fmtSpan } from '../project/Live'
import { applyFilter, FILTERS, hoursToSeconds, reasonKey, stationKey, STATION_COLOR, whereLine, whoKey, type FlowFilter } from '../flow'
import { FlowTabs } from './FlowTabs'

const POLL_MS = 10000

/** The seven stations of one request as dots; the state is also a word for assistive technology, never colour alone. */
function Track({ i }: { i: FirmFlowItem }) {
  return (
    <ol className="flowtrack" aria-label={t('reqflow.track')}>
      {i.stations.map((s) => (
        <li key={s.id} className="flowstep" data-station={s.id} data-state={s.state}
            aria-current={s.state === 'current' || s.state === 'blocked' ? 'step' : undefined}>
          <span className="flowdot" style={{ ['--dot' as string]: STATION_COLOR[s.state] }} aria-hidden>{s.state === 'done' ? '✓' : s.state === 'blocked' ? '!' : ''}</span>
          <span className="flowlabel">{t(stationKey(s.id)) /* i18n-ok: key from flow.ts */}<span className="sr">{' – ' + t(`reqflow.stationstate.${s.state}`)}</span></span>
        </li>
      ))}
    </ol>
  )
}

function Links({ i }: { i: FirmFlowItem }) {
  const l = i.links
  if (!l.tasks.length && !l.plans.length && !l.releases) return null
  return (
    <nav className="flowlinks" aria-label={t('reqflow.links')}>
      {l.tasks.map((x) => (
        <a key={x.id} className="btn linkbtn" href={`#/thread/${x.id}`} data-link="task">{x.title || t('reqflow.untitled')}</a>
      ))}
      {l.tasks_more > 0 && <span className="muted flowmore">{t('reqflow.moreTasks', { n: l.tasks_more })}</span>}
      {l.plans.length > 0 && <a className="btn linkbtn" href="#/plans" data-link="plan">{t('reqflow.plan')}</a>}
      {l.releases && <a className="btn linkbtn" href="#/releases" data-link="release">{t('reqflow.release')}</a>}
    </nav>
  )
}

function Card({ i }: { i: FirmFlowItem }) {
  const who = whoKey(i.who)
  const w = whereLine(i)
  const red = !!i.blocked
  return (
    <article className="card pad flowcard" data-request={i.id} data-state={i.state} data-blocked={red ? '1' : undefined} data-who={i.who || undefined}>
      <div className="flowhead">
        <span className="muted flowref tnum">{i.ref}</span>
        {who && <span className="chip nowrap" data-who={i.who}>{t(who) /* i18n-ok: key from flow.ts */}</span>}
        {i.project && <span className="chip nowrap muted">{i.project}</span>}
      </div>
      <p className="flowquote">{i.quote || t('reqflow.noQuote')}</p>
      <Track i={i} />
      <p className={`flowwhere${red ? ' red' : ''}`} role={red ? 'status' : undefined}>
        {t(`reqflow.where.${w.id}`, { station: t(stationKey(w.station)) /* i18n-ok: key from flow.ts */ })}
        {i.since && <span className="muted"> · {t('reqflow.since', { ago: relTime(i.since) })}</span>}
      </p>
      {i.blocked && (
        <p className="flowreason" data-reason={i.blocked.reason}>
          {t(reasonKey(i.blocked.reason) /* i18n-ok: key from flow.ts */, { what: i.waiting_for || t('reqflow.noWhat'), span: fmtSpan(hoursToSeconds(i.blocked.hours)) })}
        </p>
      )}
      <Links i={i} />
    </article>
  )
}

/** `#/company/flow`: every request of the book on its way from the first wording to the accepted result. */
export function FirmFlowView() {
  const [d, setD] = useState<FirmFlow | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [filter, setFilter] = useState<FlowFilter>('all')
  const load = useCallback(() => api.getFirmFlow().then((x) => { setD(x); setErr(null) }).catch((e) => setErr(String((e as Error).message))), [])
  useEffect(() => {
    load()
    const iv = setInterval(() => { if (!document.hidden) load() }, POLL_MS)
    return () => clearInterval(iv)
  }, [load])
  const items = d ? applyFilter(d.items, filter) : []
  const count = (f: FlowFilter) => (!d ? 0 : f === 'all' ? d.counts.total : f === 'blocked' ? d.counts.blocked : d.counts[f])
  return (
    <div className="wrap fadein" data-view="flow">
      <div className="stack orgpage">
        <div className="between orgtop">
          <h2 className="firmtitle"><span aria-hidden>🔀</span> {t('reqflow.title')}</h2>
          <FlowTabs active="flow" />
        </div>
        <p className="muted orgnote">{t('reqflow.intro')}</p>
        {err && <div role="alert"><ErrMsg text={err} /></div>}
        {!d && !err && <p className="muted">{t('app.loading')}</p>}
        {d && !d.content && <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('company.noAccess')}</p></div>}
        {d && d.content && (
          <>
            <div className="flowfilters" role="group" aria-label={t('reqflow.filter')}>
              {FILTERS.map((f) => (
                <button key={f} type="button" className={`chip flowfilter${filter === f ? ' on' : ''}`} aria-pressed={filter === f}
                        data-filter={f} onClick={() => setFilter(f)}>
                  {t(`reqflow.filter.${f}`)} <span className="tnum">{count(f)}</span>
                </button>
              ))}
            </div>
            {items.length > 0
              ? <div className="flowgrid">{items.map((i) => <Card key={i.id} i={i} />)}</div>
              : <div className="card pad"><p className="muted" style={{ margin: 0 }}>{!d.book ? t('reqflow.noBook') : d.items.length ? t('reqflow.noneHere') : t('reqflow.none')}</p></div>}
          </>
        )}
      </div>
    </div>
  )
}
