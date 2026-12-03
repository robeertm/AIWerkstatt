import { useCallback, useEffect, useState } from 'react'
import type { RelRepo, RelTrain, Releases } from '../types'
import * as api from '../api'
import { ErrMsg, relTime } from '../ui'
import { t } from '../i18n'
import { fmtSpan } from '../project/Live'
import { hoursToSeconds } from '../flow'
import { blockerKey, dotState, onItKey, phraseMatches, rank, stateKey, stationKey, stationStateKey, stepKey, STEP_COLOR, trainStateKey } from '../releases'

const POLL_MS = 10000
const DOT_COLOR = { done: 'var(--good)', current: 'var(--accent)', blocked: 'var(--bad)', todo: 'var(--border)' } as const

function Pipeline({ train }: { train: RelTrain }) {
  return (
    <ol className="flowtrack" aria-label={t('rel.pipeline')}>
      {train.pipeline.map((s) => {
        const d = dotState(s.status)
        return (
          <li key={s.id} className="flowstep" data-station={s.id} data-state={d} aria-current={d === 'current' || d === 'blocked' ? 'step' : undefined}>
            <span className="flowdot" style={{ ['--dot' as string]: DOT_COLOR[d] }} aria-hidden>{d === 'done' ? '✓' : d === 'blocked' ? '!' : ''}</span>
            <span className="flowlabel">{t(stationKey(s.id)) /* i18n-ok: key from releases.ts */}<span className="sr">{' – ' + t(stationStateKey(s.status)) /* i18n-ok: key from releases.ts */}</span></span>
          </li>
        )
      })}
    </ol>
  )
}

function Steps({ train }: { train: RelTrain }) {
  if (!train.steps.length) return null
  return (
    <ul className="relsteps" aria-label={t('rel.steps')}>
      {train.steps.map((s, i) => (
        <li key={`${s.nr ?? 'x'}-${i}`} className="relstep" data-status={s.status}>
          <div className="relstephead">
            <span className="bk-pill" style={{ ['--pill' as string]: STEP_COLOR[s.status] }}>{t(stepKey(s.status)) /* i18n-ok: key from releases.ts */}</span>
            <span className="relsteptitle">{s.title}</span>
            {s.seconds != null && <span className="muted tnum relstepsec">{fmtSpan(s.seconds)}</span>}
          </div>
          {s.detail && <p className="muted reldetail">{s.detail}</p>}
          {s.log && <details className="rellog"><summary>{t('rel.log')}</summary><pre>{s.log}</pre></details>}
        </li>
      ))}
    </ul>
  )
}

function Approve({ train, onDone }: { train: RelTrain; onDone: () => void }) {
  const [open, setOpen] = useState(false)
  const [phrase, setPhrase] = useState('')
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const begin = () => { setErr(null); setTyped(''); setPhrase(train.phrase || ''); setOpen(true) }
  const go = () => {
    setBusy(true); setErr(null)
    api.confirmTrain(train.id)
      .then((c) => api.approveTrain(train.id, c.token))
      .then(() => { setOpen(false); onDone() })
      .catch((e) => setErr(String((e as Error).message)))
      .finally(() => setBusy(false))
  }
  if (!open) return <button type="button" className="btn primary relbtn" data-act="approve" onClick={begin}>{t('rel.approve')}</button>
  return (
    <div className="relapprove stack" data-act="approve-panel">
      <p className="muted reldetail">{t('rel.approve.say')}</p>
      <code className="seckey relphrase">{phrase}</code>
      <input className="input" value={typed} onChange={(e) => setTyped(e.target.value)} aria-label={t('rel.approve.field')} autoComplete="off" spellCheck={false} />
      <div className="relactions">
        <button type="button" className="btn primary relbtn" disabled={busy || !phraseMatches(typed, phrase)} onClick={go}>{t('rel.approve.go')}</button>
        <button type="button" className="btn relbtn" disabled={busy} onClick={() => setOpen(false)}>{t('rel.approve.cancel')}</button>
      </div>
      {err && <div role="alert"><ErrMsg text={err} /></div>}
    </div>
  )
}

function Versions({ r }: { r: RelRepo }) {
  const st = r.status
  const u = st?.unreleased
  return (
    <dl className="relvers">
      <div><dt>{t('rel.main')}</dt><dd className="tnum">{st?.main?.version || t('rel.none')}{st?.main?.ahead ? <span className="muted relahead">{t('rel.ahead', { n: st.main.ahead })}</span> : null}</dd></div>
      <div><dt>{t('rel.latest')}</dt><dd className="tnum">{st?.latest?.version || t('rel.none')}</dd></div>
      <div><dt>{t('rel.next')}</dt><dd className="tnum">{u?.next_version || t('rel.none')}</dd></div>
    </dl>
  )
}

function Card({ r, onChange }: { r: RelRepo; onChange: () => void }) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const run = (f: () => Promise<unknown>) => {
    setBusy(true); setErr(null)
    f().then(onChange).catch((e) => setErr(String((e as Error).message))).finally(() => setBusy(false))
  }
  const st = r.status
  const b = r.blocker
  const who = b ? onItKey(b.on_it) : null
  const u = st?.unreleased
  return (
    <article className="card pad flowcard relcard" data-repo={r.id} data-state={st?.state || 'unknown'} data-blocked={b ? '1' : undefined}>
      <div className="flowhead">
        <strong className="relname">{r.name}</strong>
        <span className="chip nowrap muted">{r.branch}</span>
        <span className="chip nowrap" data-state={st?.state || 'unknown'}>{t(stateKey(st?.state)) /* i18n-ok: key from releases.ts */}</span>
        {r.refreshing && <span className="chip nowrap muted">{t('rel.refreshing')}</span>}
      </div>
      <Versions r={r} />
      {b && (
        <p className="flowreason relblock" role="status" data-blocker={b.code}>
          {t(blockerKey(b.code) /* i18n-ok: key from releases.ts */)}
          {b.hours != null && b.hours >= 1 && <span> · {t('rel.blocked.for', { span: fmtSpan(hoursToSeconds(b.hours)) })}</span>}
          {who && <span> · {t('rel.onit', { who: t(who) /* i18n-ok: key from releases.ts */ })}</span>}
          {b.detail && <span className="muted reldetail"> — {b.detail}</span>}
        </p>
      )}
      {st && !st.ok && <p className="flowreason" role="status">{t('rel.lookfailed', { ago: relTime(st.fetched_at) })}{st.error ? ` — ${st.error}` : ''}</p>}
      {u && u.count > 0 && (
        <details className="relunrel">
          <summary>{t('rel.unreleased', { n: u.count })}</summary>
          <ul>
            {u.shown.map((e, i) => <li key={i}>{e.section && <span className="chip nowrap muted relsec">{e.section}</span>} {e.text}</li>)}
          </ul>
          {u.more > 0 && <p className="muted reldetail">{t('rel.more', { n: u.more })}</p>}
        </details>
      )}
      {u && u.count === 0 && st?.ok && <p className="muted reldetail">{t('rel.nothing')}</p>}
      {r.train && (
        <section className="reltrain stack" data-train={r.train.id} data-state={r.train.state} aria-label={t('rel.train')}>
          <div className="relactions reltrainhead">
            <strong>{t('rel.train.title', { id: r.train.id })}</strong>
            <span className="chip nowrap" data-train-state={r.train.state}>{t(trainStateKey(r.train.state)) /* i18n-ok: key from releases.ts */}</span>
            {r.train.version && <span className="muted tnum">{r.train.tag || r.train.version}</span>}
            <span className="muted">{t('rel.train.since', { ago: relTime(r.train.since) })}</span>
          </div>
          <Pipeline train={r.train} />
          <Steps train={r.train} />
          {r.train.error && <p className="flowreason reldetail">{r.train.error}</p>}
          {r.train.release_url && <p className="reldetail muted">{r.train.release_url}</p>}
        </section>
      )}
      {!r.train && st?.ok && <p className="muted reldetail">{t('rel.notrain')}</p>}
      {err && <div role="alert"><ErrMsg text={err} /></div>}
      {(r.actions.start || r.actions.refresh || r.actions.cancel || r.actions.approve) && (
        <div className="relactions relfoot">
          {r.actions.approve && r.train && <Approve train={r.train} onDone={onChange} />}
          {r.actions.start && <button type="button" className="btn primary relbtn" data-act="start" disabled={busy} onClick={() => run(() => api.startTrain(r.id))}>{t('rel.start')}</button>}
          {r.actions.cancel && r.train && <button type="button" className="btn danger relbtn" data-act="cancel" disabled={busy} onClick={() => run(() => api.cancelTrain(r.train!.id))}>{t('rel.cancel')}</button>}
          {r.actions.refresh && <button type="button" className="btn relbtn" data-act="refresh" disabled={busy || r.refreshing} onClick={() => run(() => api.refreshRepo(r.id))}>{t('rel.refresh')}</button>}
        </div>
      )}
    </article>
  )
}

/** `#/releases`: per repo main against the last release, the unreleased entries, the running train with its gate steps and the reason when it is stuck. */
export function ReleasesView({ isAdmin }: { isAdmin: boolean }) {
  const [d, setD] = useState<Releases | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => api.getReleases().then((x) => { setD(x); setErr(null) }).catch((e) => setErr(String((e as Error).message))), [])
  useEffect(() => {
    if (!isAdmin) return
    load()
    const iv = setInterval(() => { if (!document.hidden) load() }, POLL_MS)
    return () => clearInterval(iv)
  }, [load, isAdmin])
  const repos = d ? [...d.repos].sort((a, b) => rank(a) - rank(b)) : []
  return (
    <div className="wrap fadein" data-view="releases">
      <div className="stack orgpage">
        <h2 className="firmtitle"><span aria-hidden>🚀</span> {t('rel.title')}</h2>
        <p className="muted orgnote">{t('rel.intro')}</p>
        {!isAdmin && <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('company.noAccess')}</p></div>}
        {isAdmin && err && <div role="alert"><ErrMsg text={err} /></div>}
        {isAdmin && !d && !err && <p className="muted">{t('app.loading')}</p>}
        {isAdmin && d?.paused && <div className="card pad"><p className="flowreason" role="status" style={{ margin: 0 }}>{t('rel.paused')}</p></div>}
        {isAdmin && d && !repos.length && <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('rel.norepos')}</p></div>}
        {isAdmin && repos.length > 0 && <div className="flowgrid relgrid">{repos.map((r) => <Card key={r.id} r={r} onChange={load} />)}</div>}
      </div>
    </div>
  )
}
