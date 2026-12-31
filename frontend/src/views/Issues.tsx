import { useCallback, useEffect, useState } from 'react'
import type { IssueAnalysis, IssueCase, IssueCaseDetail, IssueDraft, IssueProof, IssueLedgerRow, IssueList, IssueReporter } from '../types'
import * as api from '../api'
import { NoAccessCard, ErrMsg } from '../ui'
import { t, fmtAgo, fmtDateTime } from '../i18n'
import { fmtSpan } from '../project/Live'
import {
  ISSUES_TABS, issuesHash, caseHash, issuesPage, STAGES, stageKey, DRAFT_KINDS, draftStage, draftAction, kindOfDraft, canSave,
  deadlineLight, secondsLeft, reporterState, reporterList, oddKey, ledgerKey, ledgerTotal, safeHttps, previewText, MAX_DRAFT, repoId, validRemote,
  classKey, analysisStateKey, analysisBusy, canFileProposal, proofStepKey,
  type DraftKind, type IssuesTab, type Light,
} from '../issues'

const POLL_MS = 15000
const errText = (e: unknown) => String((e as Error)?.message || e)
const isOff = (e: unknown) => (e as { status?: number })?.status === 404

function Tabs({ active }: { active: IssuesTab | null }) {
  return (
    <nav className="bk-actions flowtabs" aria-label={t('issues.tabs')}>
      {ISSUES_TABS.map((x) => (
        <a key={x} className={`btn linkbtn${active === x ? ' primary' : ''}`} href={issuesHash(x)} aria-current={active === x ? 'page' : undefined} data-link={x}>
          {t(`issues.tab.${x}`)}
        </a>
      ))}
    </nav>
  )
}

/** The deadline as a dot plus words: the colour is never the only signal. */
function Due({ c, now }: { c: IssueCase; now: number }) {
  const light: Light = deadlineLight(c, now)
  const left = secondsLeft(c, now)
  let text = t('issues.due.none')
  if (light === 'done') text = t('issues.due.done')
  else if (light === 'red' && left != null) text = t('issues.due.over', { span: fmtSpan(-left) })
  else if ((light === 'green' || light === 'amber') && left != null) text = t('issues.due.left', { span: fmtSpan(left) })
  return (
    <span className={`isdue is-${light}`} data-light={light}>
      <span className="isdot" aria-hidden />
      <span>{text}</span>
      <span className="sr">{' – ' + t(`issues.light.${light}`)}</span>
    </span>
  )
}

function ReporterChip({ c }: { c: IssueCase }) {
  const s = reporterState(c)
  const who = c.reporter_login || t('issues.reporter.unknownName')
  return <span className={`chip nowrap iswho is-${s}`} data-reporter={s}>{who} · {t(`issues.reporter.${s}`)}</span>
}

function CaseCard({ c, now }: { c: IssueCase; now: number }) {
  return (
    <a className="card pad iscard" href={caseHash(c.id)} data-case={c.id} data-stage={c.stage} data-odd={c.human_required ? '1' : undefined}>
      <div className="ishead">
        <span className="muted isref tnum">{c.key}</span>
        <span className="chip nowrap">{t(`issues.kind.${c.kind}`)}</span>
        {c.forge_state === 'closed' && <span className="chip nowrap muted">{t('issues.state.closed')}</span>}
      </div>
      <p className="istitle">{c.title || t('issues.untitled')}</p>
      <div className="ischips">
        <span className="chip nowrap isstage">{t(stageKey(c.stage)) /* i18n-ok: key from issues.ts */}</span>
        <ReporterChip c={c} />
        {c.human_required && <span className="chip nowrap isodd">⚠️ {t('issues.needsPerson')}</span>}
      </div>
      <Due c={c} now={now} />
    </a>
  )
}

// ---------------------------------------------------------------- the list

function Overview({ d }: { d: IssueList }) {
  const o = d.overview
  const items: [string, number][] = [['open', o.open], ['overdue', o.overdue], ['human', o.human_required], ['drafts', o.drafts_pending]]
  return (
    <ul className="isstats" aria-label={t('issues.overview')}>
      {items.map(([k, n]) => (
        <li key={k} className={`chip isstat${k === 'overdue' && n > 0 ? ' is-red' : ''}`} data-stat={k}><b className="tnum">{n}</b> {t(`issues.stat.${k}`)}</li>
      ))}
    </ul>
  )
}

function CaseList() {
  const [repo, setRepo] = useState('')
  const [open, setOpen] = useState(true)
  const [d, setD] = useState<IssueList | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => api.getIssues({ repo: repo || undefined, open }).then((x) => { setD(x); setErr(null) }).catch((e) => setErr(errText(e))), [repo, open])
  useEffect(() => {
    load()
    const iv = setInterval(() => { if (!document.hidden) load() }, POLL_MS)
    return () => clearInterval(iv)
  }, [load])
  if (err) return <div role="alert"><ErrMsg text={err} /></div>
  if (!d) return <p className="muted">{t('app.loading')}</p>
  return (
    <>
      <Overview d={d} />
      <div className="isfilters">
        <select className="input sel-auto" aria-label={t('issues.repoFilter')} value={repo} onChange={(e) => setRepo(e.target.value)} data-testid="repo-filter">
          <option value="">{t('issues.allRepos')}</option>
          {d.repos.map((r) => <option key={r.id} value={r.id}>{r.remote}</option>)}
        </select>
        <div className="flowfilters" role="group" aria-label={t('issues.stateFilter')}>
          {[true, false].map((o) => (
            <button key={String(o)} type="button" className={`chip flowfilter${open === o ? ' on' : ''}`} aria-pressed={open === o} onClick={() => setOpen(o)}>
              {o ? t('issues.filter.open') : t('issues.filter.all')}
            </button>
          ))}
        </div>
      </div>
      {d.cases.length === 0
        ? <div className="card pad"><p className="muted" style={{ margin: 0 }}>{d.repos.length ? t('issues.none') : t('issues.noRepos')}</p>{!d.repos.length && <p style={{ margin: '.6rem 0 0' }}><a className="btn linkbtn" href={issuesHash('repos')}>{t('issues.addFirst')}</a></p>}</div>
        : <div className="isgrid">{d.cases.map((c) => <CaseCard key={c.id} c={c} now={d.now} />)}</div>}
    </>
  )
}

// ---------------------------------------------------------------- one case

function DraftRow({ d, footer, alone, hasProof, onDone, setErr }: { d: IssueDraft; footer: string; alone?: string; hasProof: boolean; onDone: () => void; setErr: (e: string | null) => void }) {
  const [busy, setBusy] = useState(false)
  const kind: DraftKind = d.kind && (DRAFT_KINDS as string[]).includes(d.kind) ? d.kind : kindOfDraft(d)
  const open = d.state === 'pending' || d.state === 'failed'
  const run = (approve: boolean) => {
    setBusy(true); setErr(null)
    api.decideIssueDraft(d.id, approve).then(onDone).catch((e) => setErr(errText(e))).finally(() => setBusy(false))
  }
  return (
    <li className="card pad isdraft" data-draft={d.id} data-state={d.state} data-kind={kind}>
      <div className="between ishead">
        <span className="ischips">
          <span className="chip nowrap">{t(`issues.kind.${kind}`)}</span>
          {d.state === 'posted' && d.way === 'alone' && <span className="chip nowrap muted">{t('issues.drafts.alone')}</span>}
        </span>
        <span className={`chip nowrap isdstate is-${d.state}`}>{t(`issues.draftState.${d.state}`)}</span>
      </div>
      {d.body && <pre className="ispreview">{previewText(d.body, d.way === 'alone' && alone ? `\n\n---\n${alone}` : footer)}</pre>}
      {!d.body && <p className="muted" style={{ margin: 0 }}>{t('issues.closeNoText')}</p>}
      {d.error && <p className="slotbar-err" role="alert">{d.error}</p>}
      <p className="muted isdmeta">{t('issues.draftBy', { name: d.created_by || t('issues.unknownName'), ago: fmtAgo(Date.now() / 1000 - d.created) })}</p>
      {kind === 'final' && d.state === 'pending' && !hasProof && <p className="muted isnote" data-hint="waits-proof">{t('issues.drafts.waitsProof')}</p>}
      {open && (
        <div className="isactions">
          <button type="button" className="btn primary" disabled={busy} onClick={() => run(true)} data-action="approve">
            {kind === 'close' ? t('issues.approveClose') : t('issues.approve')}
          </button>
          {d.state === 'pending' && <button type="button" className="btn danger" disabled={busy} onClick={() => run(false)} data-action="reject">{t('issues.reject')}</button>}
        </div>
      )}
    </li>
  )
}

function Editor({ det, footer, onDone }: { det: IssueCaseDetail; footer: string; onDone: () => void }) {
  const [kind, setKind] = useState<DraftKind>('interim')
  const [body, setBody] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const c = det.case
  const save = () => {
    setBusy(true); setErr(null)
    api.createIssueDraft(c.id, { stage: draftStage(kind, c.stage), body, action: draftAction(kind) })
      .then(() => { setBody(''); onDone() }).catch((e) => setErr(errText(e))).finally(() => setBusy(false))
  }
  return (
    <section className="card pad stack iseditor" aria-labelledby="is-editor-h" data-section="editor">
      <h3 id="is-editor-h" className="issec">{t('issues.editor.title')}</h3>
      <div className="flowfilters" role="group" aria-label={t('issues.editor.kind')}>
        {DRAFT_KINDS.map((k) => (
          <button key={k} type="button" className={`chip flowfilter${kind === k ? ' on' : ''}`} aria-pressed={kind === k} data-kind={k} onClick={() => setKind(k)}>
            {t(`issues.kind.${k}`)}
          </button>
        ))}
      </div>
      <p className="muted isnote">{t(`issues.kindHelp.${kind}`)}</p>
      <textarea className="area" rows={6} maxLength={MAX_DRAFT} value={body} onChange={(e) => setBody(e.target.value)} aria-label={t('issues.editor.text')} placeholder={t('issues.editor.placeholder')} data-testid="draft-text" />
      {body.trim() && (
        <div className="isprev">
          <b className="isprevlabel">{t('issues.editor.preview')}</b>
          <pre className="ispreview" data-testid="draft-preview">{previewText(body, footer)}</pre>
        </div>
      )}
      {err && <div role="alert"><ErrMsg text={err} /></div>}
      <div className="isactions">
        <button type="button" className="btn primary" disabled={busy || !canSave(kind, body)} onClick={save} data-action="save">{t('issues.editor.save')}</button>
      </div>
      <p className="muted isnote">{det.may_act_alone[draftStage(kind, c.stage)] ? t('issues.editor.alone') : t('issues.editor.click')}</p>
    </section>
  )
}

function TaskForm({ c, onDone }: { c: IssueCase; onDone: () => void }) {
  const [title, setTitle] = useState(c.title)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const file = () => {
    setBusy(true); setErr(null)
    api.fileIssueTask(c.id, title, text).then(() => { setText(''); onDone() }).catch((e) => setErr(errText(e))).finally(() => setBusy(false))
  }
  return (
    <div className="stack">
      <input className="input" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} aria-label={t('issues.task.title')} />
      <textarea className="area" rows={3} value={text} onChange={(e) => setText(e.target.value)} aria-label={t('issues.task.text')} placeholder={t('issues.task.placeholder')} />
      {err && <div role="alert"><ErrMsg text={err} /></div>}
      <div className="isactions"><button type="button" className="btn" disabled={busy || !title.trim() || !text.trim()} onClick={file} data-action="file-task">{t('issues.task.file')}</button></div>
    </div>
  )
}

function AnalysisPart({ det, onDone, setErr }: { det: IssueCaseDetail; onDone: () => void; setErr: (e: string | null) => void }) {
  const [busy, setBusy] = useState(false)
  const c = det.case
  const a: IssueAnalysis | null = det.analysis || null
  const open = c.forge_state === 'open'
  const hasOpenTask = det.tasks.some((x) => x.state === 'open')
  const run = (p: Promise<unknown>) => { setBusy(true); setErr(null); p.then(onDone).catch((e) => setErr(errText(e))).finally(() => setBusy(false)) }
  const mode = det.analysis_mode
  return (
    <>
      <p className="isnote" data-analysis-state={a?.state || 'none'}>{a ? t(analysisStateKey(a.state)) /* i18n-ok: key from issues.ts */ : t('issues.analysis.none')}</p>
      {a?.state === 'failed' && a.error && <p className="slotbar-err" role="alert">{a.error}</p>}
      {a?.state === 'done' && (
        <div className="stack" data-section="analysis-result">
          <div className="ischips"><span className="chip nowrap" data-class={a.classification}>{t(classKey(a.classification)) /* i18n-ok: key from issues.ts */}</span></div>
          {a.summary && <p style={{ margin: 0 }}>{a.summary}</p>}
          {a.question && <div className="isprev"><b className="isprevlabel">{t('issues.analysis.question')}</b><p style={{ margin: 0 }} data-testid="analysis-question">{a.question}</p></div>}
          {a.task_title && <p style={{ margin: 0 }}><b>{t('issues.analysis.proposal')}:</b> {a.task_title}</p>}
          {a.fix_path && <p className="muted isnote" style={{ margin: 0 }}>{t('issues.analysis.fix', { path: a.fix_path })}</p>}
        </div>
      )}
      <div className="isactions">
        {open && !analysisBusy(a?.state) && <button type="button" className="btn" disabled={busy} onClick={() => run(api.analyseIssueCase(c.id))} data-action="analyse">{a ? t('issues.analysis.again') : t('issues.analysis.run')}</button>}
        {canFileProposal(a, open, hasOpenTask) && <button type="button" className="btn primary" disabled={busy} onClick={() => run(api.fileIssueTaskFromAnalysis(c.id))} data-action="task-from-analysis">{t('issues.analysis.fileTask')}</button>}
      </div>
      <p className="muted isnote">{t('issues.analysis.note')}</p>
      {mode && <p className="muted isnote">{t('issues.analysis.modeNote', { mode: t(`issues.analysis.mode.${mode}`) })}</p>}
    </>
  )
}

/** One step of a proof check in the reader's language (the server's English line only for an unknown step). */
function stepText(k: { key?: string; what: string }, p: IssueProof): string {
  const key = proofStepKey(k.key)
  return key ? t(key, { tag: p.tag, path: p.path }) /* i18n-ok: key from issues.ts */ : k.what
}

function ProofCard({ det, onDone }: { det: IssueCaseDetail; onDone: () => void }) {
  const c = det.case
  const [path, setPath] = useState(c.fix_path || '')
  const [pattern, setPattern] = useState(c.fix_pattern || '')
  const [version, setVersion] = useState('')
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const run = (p: Promise<unknown>) => { setBusy(true); setErr(null); p.then(() => onDone()).catch((e) => setErr(errText(e))).finally(() => setBusy(false)) }
  const proof: IssueProof | null = det.proof || null
  const newest = (det.proofs || [])[0]
  const failed = !proof && newest && !newest.ok ? newest : null
  const link = proof?.kind === 'release' ? safeHttps(proof.release_url) : null
  const editable = c.forge_state === 'open' && !c.final_at
  return (
    <section className="card pad stack" aria-labelledby="is-proof-h" data-section="proof">
      <h3 id="is-proof-h" className="issec">{t('issues.proof.heading')}</h3>
      <p className="muted isnote">{t('issues.proof.note')}</p>
      {proof && (
        <div className="stack" data-proof={proof.kind}>
          <p style={{ margin: 0 }}>{proof.kind === 'release' ? t('issues.proof.release', { tag: proof.tag }) : t('issues.proof.noFix', { reason: proof.reason })}</p>
          {link && <p style={{ margin: 0 }}><a className="btn linkbtn" href={link} target="_blank" rel="noopener noreferrer">{t('issues.proof.openRelease')}</a></p>}
        </div>
      )}
      {!proof && !failed && <p className="muted isnote">{t('issues.proof.none')}</p>}
      {failed && (
        <div className="stack" data-proof="failed">
          <p className="isodd-head">⚠️ {t('issues.proof.failed')}</p>
          {failed.checks.map((k, i) => <p key={i} className="isnote" style={{ margin: 0 }}><span className={`chip nowrap${k.ok ? '' : ' isodd'}`}>{k.ok ? t('issues.proof.ok') : t('issues.proof.bad')}</span> {stepText(k, failed)}{k.detail ? `: ${k.detail}` : ''}</p>)}
          {failed.reason && <p className="muted isnote" style={{ margin: 0 }}>{failed.reason}</p>}
        </div>
      )}
      {editable && (
        <div className="stack" data-section="proof-forms">
          <input className="input" value={path} maxLength={300} onChange={(e) => setPath(e.target.value)} aria-label={t('issues.proof.fixFile')} placeholder={t('issues.proof.fixFile')} autoCapitalize="none" spellCheck={false} />
          <input className="input" value={pattern} maxLength={200} onChange={(e) => setPattern(e.target.value)} aria-label={t('issues.proof.fixText')} placeholder={t('issues.proof.fixText')} autoCapitalize="none" spellCheck={false} />
          <div className="isactions"><button type="button" className="btn" disabled={busy || !path.trim() || !pattern.trim()} onClick={() => run(api.saveIssueFix(c.id, path.trim(), pattern.trim()))} data-action="save-fix">{t('issues.proof.saveFix')}</button></div>
          <input className="input" value={version} maxLength={80} onChange={(e) => setVersion(e.target.value)} aria-label={t('issues.proof.version')} placeholder={t('issues.proof.version')} autoCapitalize="none" spellCheck={false} />
          <div className="isactions"><button type="button" className="btn primary" disabled={busy || !version.trim()} onClick={() => run(api.checkIssueProof(c.id, { version: version.trim() }))} data-action="check-proof">{t('issues.proof.check')}</button></div>
          <details className="stack">
            <summary className="btn ghost">{t('issues.proof.noFixOpen')}</summary>
            <textarea className="area" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} aria-label={t('issues.proof.reason')} placeholder={t('issues.proof.reason')} />
            <div className="isactions"><button type="button" className="btn" disabled={busy || reason.trim().length < 10} onClick={() => run(api.checkIssueProof(c.id, { no_fix: true, reason: reason.trim() }))} data-action="no-fix">{t('issues.proof.noFixSave')}</button></div>
          </details>
        </div>
      )}
      {err && <div role="alert"><ErrMsg text={err} /></div>}
    </section>
  )
}

function CaseDetailView({ id }: { id: number }) {
  const [det, setDet] = useState<IssueCaseDetail | null>(null)
  const [footer, setFooter] = useState('')
  const [now, setNow] = useState(Date.now() / 1000)
  const [err, setErr] = useState<string | null>(null)
  const [actErr, setActErr] = useState<string | null>(null)
  const load = useCallback(() => {
    api.getIssueCase(id).then((x) => { setDet(x); setErr(null); setNow(Date.now() / 1000) }).catch((e) => setErr(errText(e)))
    api.getIssues({ open: true }).then((x) => setFooter(x.footer)).catch(() => undefined)
  }, [id])
  useEffect(() => { setDet(null); load() }, [load])
  if (err) return <div role="alert"><ErrMsg text={err} /></div>
  if (!det) return <p className="muted">{t('app.loading')}</p>
  const c = det.case
  const link = safeHttps(c.url)
  const openTask = det.tasks.find((x) => x.state === 'open')
  const advance = (stage: string) => { setActErr(null); api.setIssueStage(c.id, stage).then(load).catch((e) => setActErr(errText(e))) }
  const next = c.next_stages[0]
  return (
    <div className="stack iscase" data-view="issue-case" data-case={c.id}>
      <a className="btn linkbtn isback" href={issuesHash('cases')}>{t('issues.back')}</a>
      <section className="card pad stack" data-section="head">
        <div className="ishead">
          <span className="muted isref tnum">{c.key}</span>
          <span className="chip nowrap">{t(`issues.kind.${c.kind}`)}</span>
          {c.forge_state === 'closed' && <span className="chip nowrap muted">{t('issues.state.closed')}</span>}
        </div>
        <h2 className="firmtitle isbig">{c.title || t('issues.untitled')}</h2>
        <div className="ischips"><ReporterChip c={c} /><Due c={c} now={now} /></div>
        {link && <p style={{ margin: 0 }}><a className="btn linkbtn" href={link} target="_blank" rel="noopener noreferrer">{t('issues.openOnForge')}</a></p>}
        <ol className="istrack" aria-label={t('issues.stages')}>
          {STAGES.map((s) => {
            const idx = STAGES.indexOf(s), cur = STAGES.indexOf(c.stage)
            const state = idx < cur ? 'done' : idx === cur ? 'current' : 'todo'
            return <li key={s} className="isstep" data-stage={s} data-state={state} aria-current={state === 'current' ? 'step' : undefined}>{t(stageKey(s)) /* i18n-ok: key from issues.ts */}</li>
          })}
        </ol>
        {next && (
          <div className="isactions">
            <button type="button" className="btn" onClick={() => advance(next)} data-action="advance">{t('issues.advance', { stage: t(stageKey(next)) /* i18n-ok: key from issues.ts */ })}</button>
          </div>
        )}
        {actErr && <div role="alert"><ErrMsg text={actErr} /></div>}
      </section>

      <section className="card pad stack" aria-labelledby="is-analysis-h" data-section="analysis">
        <h3 id="is-analysis-h" className="issec">{t('issues.analysis.title')}</h3>
        <dl className="isfacts">
          <div><dt className="muted">{t('issues.fact.reporter')}</dt><dd>{c.reporter_login || t('issues.reporter.unknownName')}</dd></div>
          <div><dt className="muted">{t('issues.fact.opened')}</dt><dd>{c.opened_ts ? fmtDateTime(c.opened_ts * 1000) : t('issues.noDate')}</dd></div>
          <div><dt className="muted">{t('issues.fact.comments')}</dt><dd className="tnum">{c.comments}</dd></div>
          <div><dt className="muted">{t('issues.fact.contributions')}</dt><dd className="tnum">{ledgerTotal(det.reporter?.ledger) || det.ledger.length}</dd></div>
        </dl>
        {c.odd.length > 0
          ? <div><p className="isodd-head">⚠️ {t('issues.odd.title')}</p><div className="ischips">{c.odd.map((r) => <span key={r} className="chip nowrap isodd" data-odd={r}>{t(oddKey(r)) /* i18n-ok: key from issues.ts */}</span>)}</div></div>
          : <p className="muted isnote">{t('issues.odd.none')}</p>}
        <AnalysisPart det={det} onDone={load} setErr={setActErr} />
      </section>

      <section className="card pad stack" aria-labelledby="is-task-h" data-section="task">
        <h3 id="is-task-h" className="issec">{t('issues.task.heading')}</h3>
        {det.tasks.length === 0 && <p className="muted isnote">{t('issues.task.none')}</p>}
        {det.tasks.map((x) => (
          <p key={x.id} className="istaskrow" style={{ margin: 0 }}>
            {x.thread_id ? <a className="btn linkbtn" href={`#/thread/${x.thread_id}`}>{t('issues.task.openThread')}</a> : <span className="chip nowrap">{t('issues.task.noThread')}</span>}
            <span className="chip nowrap">{t(`issues.task.${x.state}`)}</span>
            {x.notes > 0 && <span className="muted">{t('issues.task.notes', { n: x.notes })}</span>}
          </p>
        ))}
        {!openTask && c.forge_state === 'open' && <TaskForm c={c} onDone={load} />}
      </section>

      <ProofCard det={det} onDone={load} />

      <section className="stack" aria-labelledby="is-drafts-h" data-section="drafts">
        <h3 id="is-drafts-h" className="issec">{t('issues.drafts.heading')}</h3>
        {det.drafts.length === 0 && <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('issues.drafts.none')}</p></div>}
        {det.drafts.length > 0 && <ul className="isdrafts">{det.drafts.map((d) => <DraftRow key={d.id} d={d} footer={footer} alone={det.footers?.alone} hasProof={!!det.proof} onDone={load} setErr={setActErr} />)}</ul>}
      </section>

      {c.forge_state === 'open' && <Editor det={det} footer={footer} onDone={load} />}
    </div>
  )
}

// ---------------------------------------------------------------- reporters and the book per reporter

function ReporterRow({ r, remotes, onChange }: { r: IssueReporter; remotes: Record<string, string>; onChange: () => void }) {
  const [open, setOpen] = useState(false)
  const [rows, setRows] = useState<IssueLedgerRow[] | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [ask, setAsk] = useState(false)
  const set = (body: { trusted?: boolean; alone?: boolean }) => {
    setErr(null)
    setAsk(false)
    api.setIssueReporter(r.forge, r.user_id, body).then(onChange).catch((e) => setErr(errText(e)))
  }
  const toggle = () => {
    const next = !open
    setOpen(next)
    if (next && !rows) api.getIssueLedger(r.forge, r.user_id).then((x) => setRows(x.ledger)).catch((e) => setErr(errText(e)))
  }
  return (
    <li className="card pad isrep" data-reporter-id={r.user_id}>
      <div className="between ishead">
        <b className="isrepname">{r.login || t('issues.reporter.unknownName')}</b>
        {!!r.open_cases && <span className="chip nowrap" data-open-cases={r.open_cases}>{t('issues.rep.openCases', { n: r.open_cases })}</span>}
        <span className="muted tnum">{t('issues.rep.count', { n: ledgerTotal(r.ledger) })}</span>
      </div>
      <div className="isswitches">
        <label className="isswitch"><input type="checkbox" checked={r.trusted} onChange={(e) => set({ trusted: e.target.checked, ...(e.target.checked ? {} : { alone: false }) })} /> <span>{t('issues.rep.trusted')}</span></label>
        <label className="isswitch"><input type="checkbox" checked={r.alone} disabled={!r.trusted} onChange={(e) => (e.target.checked ? setAsk(true) : set({ alone: false }))} /> <span>{t('issues.rep.alone')}</span></label>
      </div>
      {ask && !r.alone && r.trusted && (
        <div className="isask" role="group" aria-label={t('issues.rep.ask.title')} data-section="ask-alone">
          <b>{t('issues.rep.ask.title')}</b>
          <p className="isnote">{t('issues.rep.ask.does')}</p>
          <p className="isnote">{t('issues.rep.ask.stays')}</p>
          {!!r.open_cases && <p className="isnote">{t('issues.rep.ask.open', { n: r.open_cases })}</p>}
          <div className="isactions">
            <button type="button" className="btn primary" onClick={() => set({ alone: true })} data-confirm="alone">{t('issues.rep.ask.go')}</button>
            <button type="button" className="btn ghost" onClick={() => setAsk(false)}>{t('issues.rep.ask.cancel')}</button>
          </div>
        </div>
      )}
      {r.alone && <p className="muted isnote">{t('issues.rep.aloneNote')}</p>}
      {err && <div role="alert"><ErrMsg text={err} /></div>}
      <button type="button" className="btn ghost" aria-expanded={open} onClick={toggle} data-action="ledger">{open ? t('issues.rep.hideBook') : t('issues.rep.showBook')}</button>
      {open && (
        <div className="isbook" data-section="ledger">
          {r.ledger && Object.keys(r.ledger).length > 0 && (
            <div className="ischips">{Object.entries(r.ledger).map(([k, n]) => <span key={k} className="chip nowrap">{t(ledgerKey(k)) /* i18n-ok: key from issues.ts */} <b className="tnum">{n}</b></span>)}</div>
          )}
          {!rows && !err && <p className="muted">{t('app.loading')}</p>}
          {rows && rows.length === 0 && <p className="muted isnote">{t('issues.rep.bookEmpty')}</p>}
          {rows && rows.length > 0 && (
            <ul className="isbooklist">
              {rows.map((x) => (
                <li key={x.id}><span>{t(ledgerKey(x.kind)) /* i18n-ok: key from issues.ts */}</span> <span className="muted tnum">{remotes[x.repo_id] || t('issues.rep.otherRepo')} #{x.number}</span> <span className="muted">{x.at ? fmtDateTime(x.at) : ''}</span></li>
              ))}
            </ul>
          )}
        </div>
      )}
    </li>
  )
}

function Reporters() {
  const [rows, setRows] = useState<IssueReporter[] | null>(null)
  const [remotes, setRemotes] = useState<Record<string, string>>({})
  const [q, setQ] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => {
    api.getIssueReporters().then((x) => { setRows(x.reporters); setErr(null) }).catch((e) => setErr(errText(e)))
    api.getIssues().then((x) => setRemotes(Object.fromEntries(x.repos.map((r) => [r.id, r.remote])))).catch(() => undefined)
  }, [])
  useEffect(() => { load() }, [load])
  if (err) return <div role="alert"><ErrMsg text={err} /></div>
  if (!rows) return <p className="muted">{t('app.loading')}</p>
  const shown = reporterList(rows, q)
  return (
    <>
      <p className="muted orgnote">{t('issues.rep.intro')}</p>
      {rows.length > 1 && <input className="input issearch" type="search" value={q} onChange={(e) => setQ(e.target.value)} aria-label={t('issues.rep.search')} placeholder={t('issues.rep.search')} />}
      {rows.length > 0 && shown.length === 0 && <p className="muted">{t('issues.rep.noMatch')}</p>}
      {rows.length === 0 ? <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('issues.rep.none')}</p></div>
        : <ul className="isgrid isreps">{shown.map((r) => <ReporterRow key={`${r.forge}:${r.user_id}`} r={r} remotes={remotes} onChange={load} />)}</ul>}
    </>
  )
}

// ---------------------------------------------------------------- repos (selection and token)

function Repos() {
  const [d, setD] = useState<IssueList | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [remote, setRemote] = useState('')
  const [forge, setForge] = useState('https://github.com')
  const [token, setToken] = useState('')
  const [tokenHost, setTokenHost] = useState('')
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => api.getIssues().then((x) => { setD(x); setErr(null) }).catch((e) => setErr(errText(e))), [])
  useEffect(() => { load() }, [load])
  const run = (p: Promise<unknown>) => { setBusy(true); setErr(null); p.then(load).catch((e) => setErr(errText(e))).finally(() => setBusy(false)) }
  if (!d) return err ? <div role="alert"><ErrMsg text={err} /></div> : <p className="muted">{t('app.loading')}</p>
  const hosts = [...new Set(d.repos.map((r) => r.forge))]
  const tokenFor = (h: string) => d.tokens.find((x) => x.forge === h)
  return (
    <div className="stack">
      {err && <div role="alert"><ErrMsg text={err} /></div>}
      {d.repos.length === 0 ? <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('issues.noRepos')}</p></div> : (
        <ul className="isgrid isrepos">
          {d.repos.map((r) => (
            <li key={r.id} className="card pad isrepo" data-repo={r.id}>
              <b className="isrepname">{r.remote}</b>
              <div className="ischips">
                <span className="chip nowrap">{r.enabled ? t('issues.repo.on') : t('issues.repo.off')}</span>
                {r.paused && <span className="chip nowrap muted">{t('issues.repo.paused')}</span>}
                <span className="chip nowrap muted">{r.has_token ? t('issues.repo.token') : t('issues.repo.noToken')}</span>
              </div>
              <div className="isactions">
                <button type="button" className="btn" disabled={busy} onClick={() => run(api.pollIssueRepo(r.id))}>{t('issues.repo.poll')}</button>
                <button type="button" className="btn danger" disabled={busy} onClick={() => run(api.deleteIssueRepo(r.id))}>{t('issues.repo.remove')}</button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <section className="card pad stack" data-section="add-repo" aria-labelledby="is-add-h">
        <h3 id="is-add-h" className="issec">{t('issues.repo.add')}</h3>
        <input className="input" value={remote} onChange={(e) => setRemote(e.target.value)} placeholder={t('issues.repo.remotePlaceholder')} aria-label={t('issues.repo.remote')} autoCapitalize="none" spellCheck={false} />
        <input className="input" value={forge} onChange={(e) => setForge(e.target.value)} aria-label={t('issues.repo.forge')} autoCapitalize="none" spellCheck={false} />
        <div className="isactions">
          <button type="button" className="btn primary" disabled={busy || !validRemote(remote)} onClick={() => run(api.saveIssueRepo(repoId(remote.trim()), { remote: remote.trim(), forge_url: forge.trim(), enabled: true }).then(() => setRemote('')))}>{t('issues.repo.watch')}</button>
        </div>
      </section>
      {hosts.length > 0 && (
        <section className="card pad stack" data-section="token" aria-labelledby="is-token-h">
          <h3 id="is-token-h" className="issec">{t('issues.token.title')}</h3>
          <p className="muted orgnote">{t('issues.token.note')}</p>
          {hosts.map((h) => <p key={h} className="muted isnote" style={{ margin: 0 }}>{h}: {tokenFor(h) ? t('issues.token.set', { fp: tokenFor(h)?.fingerprint || '' }) : t('issues.token.unset')}</p>)}
          <select className="input" aria-label={t('issues.token.forge')} value={tokenHost || hosts[0]} onChange={(e) => setTokenHost(e.target.value)}>
            {hosts.map((h) => <option key={h} value={h}>{h}</option>)}
          </select>
          <input className="input" type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} aria-label={t('issues.token.value')} placeholder={t('issues.token.placeholder')} />
          <div className="isactions">
            <button type="button" className="btn primary" disabled={busy || token.length < 8} onClick={() => run(api.putIssueToken(tokenHost || hosts[0], token).then(() => setToken('')))}>{t('issues.token.save')}</button>
          </div>
        </section>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- the area

/** `#/issues`: cases with stage, deadline and reporter; one case with drafts and the editor; reporters; repos. Admins only. */
export function Issues({ isAdmin, sub }: { isAdmin: boolean; sub: string[] }) {
  const page = issuesPage(sub)
  const [off, setOff] = useState(false)
  useEffect(() => { api.getIssues({ open: true }).then(() => setOff(false)).catch((e) => setOff(isOff(e))) }, [])
  return (
    <div className="wrap fadein" data-view="issues">
      <div className="stack orgpage">
        <div className="between orgtop">
          <h2 className="firmtitle"><span aria-hidden>🐞</span> {t('issues.title')}</h2>
          {isAdmin && !off && <Tabs active={page.page === 'tab' ? page.tab : null} />}
        </div>
        {!isAdmin && <NoAccessCard text={t('issues.adminOnly')} />}
        {isAdmin && off && <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('issues.off')}</p></div>}
        {isAdmin && !off && page.page === 'case' && <CaseDetailView id={page.id} />}
        {isAdmin && !off && page.page === 'tab' && page.tab === 'cases' && <><p className="muted orgnote">{t('issues.intro')}</p><CaseList /></>}
        {isAdmin && !off && page.page === 'tab' && page.tab === 'reporters' && <Reporters />}
        {isAdmin && !off && page.page === 'tab' && page.tab === 'repos' && <Repos />}
      </div>
    </div>
  )
}
