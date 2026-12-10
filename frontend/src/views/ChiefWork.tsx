import { useState } from 'react'
import * as api from '../api'
import { ErrMsg } from '../ui'
import { t } from '../i18n'
import {
  allAccepted, defaultBudget, forYou, minutesSince, tierId, tierLine, workStateId, workTone,
  type ChiefSetup, type WorkRow, type WorkView,
} from '../chiefWork'

// The Chief as the one entry point (docs/chief-central.md): what the Chief made of a message, who works on what, and
// the setup card that proposes leading mode.

function StateChip({ r }: { r: WorkRow }) {
  const st = workStateId(r.status)
  const acc = !!r.accepted
  return (
    <span className="chip nowrap workstate" data-tone={workTone(st, acc)} data-state={acc ? 'accepted' : st}>
      {acc ? t('chief.work.accepted') : t(`chief.work.state.${st}`)}
    </span>
  )
}

/** Under a person's message: one line per task the Chief made of it (number, project, slot, tier, live state). */
export function WorkList({ rows }: { rows: WorkRow[] }) {
  if (!rows.length) return null
  return (
    <div className="worklist" data-work={rows.length} data-accepted={allAccepted(rows) ? 'true' : undefined}>
      <div className="workhead muted">{t('chief.work.made', { n: rows.length })}</div>
      {rows.map((r) => {
        const tier = tierId(r.tier)
        const line = tierLine(r)
        return (
          <a key={r.thread} className="workrow" href={`#/thread/${r.thread}`} data-thread={r.thread}>
            <span className="workmain">
              <span className="worktitle" title={r.title_full || undefined}><b className="tnum">#{r.thread}</b> {r.title || t('chief.work.untitled')}</span>
              <span className="workmeta muted">
                {r.project_name || r.project}
                {r.slot ? <> · {t('chief.work.slot', { n: r.slot })}</> : null}
                {tier ? <> · {t(`chief.tier.${tier}`)}</> : null}
                {line ? <> · {line}</> : null}
              </span>
              {r.accepted && <span className="workaccept">✓ {r.accepted.note}</span>}
            </span>
            <StateChip r={r} />
          </a>
        )
      })}
    </div>
  )
}

/** Who works on what: busy slots, waiting orders, what the Chief distributed lately, what waits for a person. */
export function WorkPanel({ work, now }: { work: WorkView | null; now: number }) {
  const [open, setOpen] = useState(false)
  if (!work) return <aside className="workpanel" aria-label={t('chief.panel.title')}><p className="muted">{t('app.loading')}</p></aside>
  const s = work.slots
  const you = forYou(work.waiting)
  return (
    <aside className="workpanel card" aria-label={t('chief.panel.title')} data-open={open ? 'true' : 'false'}>
      <button type="button" className="worksum" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <span className="worksumtxt">
          <b>{t('chief.panel.title')}</b>
          <span className="muted">{t('chief.panel.summary', { busy: s.busy, max: s.max || s.busy, waiting: s.waiting })}</span>
        </span>
        {you > 0 && <span className="chip nowrap workyou" role="status">{t('chief.panel.forYou', { n: you })}</span>}
        <span className="workcaret" aria-hidden>{open ? '▴' : '▾'}</span>
      </button>
      <div className="workbody">
        <h3 className="workh">{t('chief.panel.slots')}</h3>
        {s.runs.length === 0 ? <p className="muted worknone">{t('chief.panel.idle')}</p> : (
          <ul className="slotlist">
            {s.runs.map((r) => {
              const min = minutesSince(r.started_at, now)
              return (
                <li key={`${r.slot}-${r.thread}`}>
                  <a className="slotrow" href={r.thread ? `#/thread/${r.thread}` : '#/company/capacity'}>
                    <span className="slotno tnum" aria-label={t('chief.work.slot', { n: r.slot })}>{r.slot}</span>
                    <span className="workmain">
                      <span className="worktitle" title={r.title_full || undefined}>{r.title || t('chief.work.untitled')}</span>
                      <span className="workmeta muted">
                        {r.project_name || r.project} · {r.role === 'review' ? t('chief.panel.review') : t('chief.panel.build')}
                        {r.model_label || r.model ? <> · {r.model_label || r.model}</> : null}
                        {min !== null ? <> · {t('chief.panel.since', { n: min })}</> : null}
                      </span>
                    </span>
                  </a>
                </li>
              )
            })}
          </ul>
        )}
        {work.recent.length > 0 && (
          <>
            <h3 className="workh">{t('chief.panel.recent')}</h3>
            <ul className="slotlist">
              {work.recent.slice(0, 6).map((r) => (
                <li key={r.thread}>
                  <a className="slotrow" href={`#/thread/${r.thread}`}>
                    <span className="workmain">
                      <span className="worktitle" title={r.title_full || undefined}><b className="tnum">#{r.thread}</b> {r.title || t('chief.work.untitled')}</span>
                      <span className="workmeta muted">{r.project_name || r.project}{tierLine(r) ? <> · {tierLine(r)}</> : null}</span>
                    </span>
                    <StateChip r={r} />
                  </a>
                </li>
              ))}
            </ul>
          </>
        )}
        <div className="worklinks">
          <a className="chip" href="#/company/capacity">{t('chief.panel.capacity')}</a>
          <a className="chip" href="#/gallery">{t('chief.panel.projects')}</a>
        </div>
        {work.mode === 'leading' && <p className="muted workbudget">{t('chief.panel.budget', { left: work.budget.left, daily: work.budget.daily })}</p>}
      </div>
    </aside>
  )
}

/**
 * Admins, until the choice is made: one sentence and two buttons, "let the Chief lead" (recommended) or keep proposals;
 * "Rules and budget" opens the details with the daily budget, "Later" hides the card in this browser for a week.
 */
export function SetupCard({ setup, onDone, onLater }: { setup: ChiefSetup; onDone: () => void; onLater: () => void }) {
  const [budget, setBudget] = useState(() => defaultBudget(setup))
  const [more, setMore] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const choose = async (mode: 'leading' | 'observer') => {
    setBusy(true); setErr('')
    try { await api.setupChief(mode, budget); onDone() } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <section className="chatcard setupcard" data-card="setup" data-open={more ? 'true' : 'false'} aria-label={t('chief.setup.title')}>
      <p className="setupline"><span aria-hidden>🧭</span> <b>{t('chief.setup.title')}</b> {t('chief.setup.short', { n: budget })}</p>
      {more && (
        <div className="setupmore">
          <p className="chatreason">{t('chief.setup.text')}</p>
          <ul className="setuplist">
            <li>{t('chief.setup.point.budget')}</li>
            <li>{t('chief.setup.point.never')}</li>
            <li>{t('chief.setup.point.confirm')}</li>
          </ul>
          <label className="chatchip setupbudget"><span>{t('chief.setup.budget')}</span>
            <select className="input sel-auto" value={budget} onChange={(e) => setBudget(Number(e.target.value))} aria-label={t('chief.setup.budget')}>
              {setup.choices.map((c) => <option key={c} value={c}>{t('chief.setup.perDay', { n: c })}</option>)}
            </select></label>
        </div>
      )}
      <div className="chatopts setupopts">
        <button type="button" className="btn primary" disabled={busy} onClick={() => choose('leading')}>{t('chief.setup.lead')}</button>
        <button type="button" className="btn ghost" disabled={busy} onClick={() => choose('observer')}>{t('chief.setup.observe')}</button>
      </div>
      <div className="setuplinks">
        <button type="button" className="linkbtn" aria-expanded={more} onClick={() => setMore((v) => !v)}>{more ? t('chief.setup.less') : t('chief.setup.more')}</button>
        <button type="button" className="linkbtn" disabled={busy} onClick={onLater}>{t('chief.setup.later')}</button>
      </div>
      {err && <p className="chaterr" role="alert"><ErrMsg text={err} /></p>}
    </section>
  )
}
