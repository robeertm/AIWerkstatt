import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { BookRequest, Decision, DecisionList, Proposal, RequestList } from './types'
import * as api from './api'
import { t } from './i18n'
import { ErrMsg, relTime } from './ui'
import { askFor, BOOK_TABS, debounce, knownState, proposalSummary, STATE_COLOR, tabHash, type BookTab } from './book'

// Decision register and request book (#/company/decisions, #/company/requests). Admins only; docs/firm-book.md.

function Err({ text }: { text: string }) {
  return <div role="alert" style={{ color: 'var(--ink-bad)' }}><ErrMsg text={text} /></div>
}

const ago = (iso: string | null | undefined): string => (iso ? relTime(iso) : '')
const stateWord = (kind: 'decision' | 'request', state: string): string => t(`book.state.${kind}.${knownState(kind, state)}`)

function StatePill({ kind, state }: { kind: 'decision' | 'request'; state: string }) {
  return <span className="bk-pill" style={{ ['--pill' as string]: STATE_COLOR[state] || 'var(--muted)' }}>{stateWord(kind, state)}</span>
}

// The search box keeps its own text and reports the settled value after a short pause.
function Search({ onChange, placeholder }: { onChange: (q: string) => void; placeholder: string }) {
  const [v, setV] = useState('')
  const send = useMemo(() => debounce(onChange, 250), [onChange])
  useEffect(() => () => send.cancel(), [send])
  return <input className="input bk-search" type="search" placeholder={placeholder} aria-label={placeholder} value={v}
    onChange={(e) => { setV(e.target.value); send(e.target.value.trim()) }} />
}

function Proposals({ onApplied }: { onApplied: () => void }) {
  const [rows, setRows] = useState<Proposal[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => { api.getProposals().then((r) => setRows(r.proposals)).catch(() => {}) }, [])
  useEffect(() => { load() }, [load])
  if (!rows.length) return null
  const decide = (p: Proposal, approve: boolean) => {
    setBusy(true); setErr(null)
    api.decideProposal(p.id, approve).then(() => { load(); if (approve) onApplied() })
      .catch((e) => setErr(String(e?.message || e))).finally(() => setBusy(false))
  }
  return (
    <section className="card pad stack" aria-label={t('book.proposals.title')}>
      <div className="bk-h">{t('book.proposals.title')} <span className="badge">{rows.length}</span></div>
      {rows.map((p) => {
        const sum = proposalSummary(p)
        const text = t(`book.sum.${sum.id}`, { ...sum.params, state: sum.state ? stateWord(sum.kind, sum.state) : '' })
        return (
          <div key={p.id} className="bk-prop">
            <div className="bk-prop-text"><div>{text}</div><div className="muted bk-meta">{t('book.proposals.from', { who: p.proposed_by, when: ago(p.created) })}</div></div>
            <div className="bk-actions">
              <button className="btn primary" disabled={busy} onClick={() => decide(p, true)}>{t('book.proposals.approve')}</button>
              <button className="btn" disabled={busy} onClick={() => decide(p, false)}>{t('book.proposals.reject')}</button>
            </div>
          </div>
        )
      })}
      {err && <Err text={err} />}
    </section>
  )
}

// ---------- requests ----------

function RequestCard({ r, onChanged }: { r: BookRequest; onChanged: (r: BookRequest) => void }) {
  const [pending, setPending] = useState<string | null>(null)   // next state that still needs an answer
  const [answer, setAnswer] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const ask = pending ? askFor(pending) : null
  const go = (state: string, text = '') => {
    const a = askFor(state)
    setBusy(true); setErr(null)
    api.setRequestState(r.id, { state, ...(a && text ? { [a.field]: text } : {}) })
      .then((x) => { setPending(null); setAnswer(''); onChanged(x.request) })
      .catch((e) => setErr(String(e?.message || e))).finally(() => setBusy(false))
  }
  const click = (s: string) => { if (askFor(s)) { setPending(s); setAnswer('') } else go(s) }
  const refs = [...r.refs.tasks.map((n) => t('book.req.task', { n })), ...r.refs.plans.map((name) => t('book.req.plan', { name }))]
  return (
    <article className="card pad stack bk-card" aria-label={t('book.req.aria', { id: r.id })}>
      <div className="between bk-top">
        <div className="bk-ids"><b>R-{r.id}</b>{r.project && <span className="chip nowrap bk-chip">{r.project}</span>}</div>
        <StatePill kind="request" state={r.state} />
      </div>
      <div className="bk-text">{r.quote}</div>
      {r.waiting_for && r.state === 'waiting_for_human' && <div className="bk-note">{t('book.req.waitingFor', { text: r.waiting_for })}</div>}
      {r.acceptance_proof && <div className="bk-proof">{r.accepted_by
        ? t('book.req.acceptedBy', { when: ago(r.accepted_at), who: r.accepted_by, proof: r.acceptance_proof })
        : t('book.req.accepted', { when: ago(r.accepted_at), proof: r.acceptance_proof })}</div>}
      {r.note && r.state === 'dropped' && <div className="muted">{t('book.req.reason', { text: r.note })}</div>}
      {refs.length > 0 && <div className="bk-refs">{refs.map((x) => <span key={x} className="chip nowrap bk-chip">{x}</span>)}</div>}
      <div className="muted bk-meta">{r.release
          ? t('book.req.metaRelease', { release: r.release, changed: ago(r.updated), state: stateWord('request', r.state), since: ago(r.state_since) })
          : t('book.req.meta', { changed: ago(r.updated), state: stateWord('request', r.state), since: ago(r.state_since) })}</div>
      {r.next.length > 0 && !pending && (
        <div className="bk-actions" role="group" aria-label={t('book.req.move')}>
          {r.next.map((s) => <button key={s} className={`btn${s === 'accepted' ? ' primary' : ''}`} disabled={busy} onClick={() => click(s)}>{stateWord('request', s)}</button>)}
        </div>
      )}
      {pending && ask && (
        <form className="stack" onSubmit={(e) => { e.preventDefault(); go(pending, answer.trim()) }}>
          <label className="bk-ask">{stateWord('request', pending)}: {t(`book.ask.${ask.id}`)}
            <textarea className="area" value={answer} autoFocus onChange={(e) => setAnswer(e.target.value)} maxLength={ask.field === 'proof' ? 1000 : 300} />
          </label>
          <div className="bk-actions">
            <button className="btn primary" type="submit" disabled={busy || (ask.required && !answer.trim())}>{t('book.confirm')}</button>
            <button className="btn" type="button" disabled={busy} onClick={() => setPending(null)}>{t('book.cancel')}</button>
          </div>
        </form>
      )}
      {err && <Err text={err} />}
    </article>
  )
}

function Requests() {
  const [state, setState] = useState(''); const [project, setProject] = useState(''); const [q, setQ] = useState('')
  const [openOnly, setOpenOnly] = useState(false)
  const [data, setData] = useState<RequestList | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [quote, setQuote] = useState(''); const [proj, setProj] = useState(''); const [busy, setBusy] = useState(false)
  const seq = useRef(0)
  const load = useCallback(() => {
    const n = ++seq.current
    api.getBookRequests({ state, project, q, open: openOnly }).then((d) => { if (n === seq.current) { setData(d); setErr(null) } })
      .catch((e) => { if (n === seq.current) setErr(String(e?.message || e)) })
  }, [state, project, q, openOnly])
  useEffect(() => { load() }, [load])
  const submit = (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(null)
    api.createBookRequest({ quote: quote.trim(), project: proj.trim() })
      .then(() => { setQuote(''); setProj(''); setAdding(false); load() })
      .catch((x) => setErr(String(x?.message || x))).finally(() => setBusy(false))
  }
  return (
    <div className="stack">
      <Proposals onApplied={load} />
      <div className="bk-filters">
        <Search onChange={setQ} placeholder={t('book.search.requests')} />
        <select className="input" aria-label={t('book.filter.state')} value={state} onChange={(e) => setState(e.target.value)}>
          <option value="">{t('book.filter.allStates')}</option>
          {(data?.states || []).map((s) => <option key={s} value={s}>{t('book.filter.stateCount', { state: stateWord('request', s), n: data?.counts[s] || 0 })}</option>)}
        </select>
        <select className="input" aria-label={t('book.filter.project')} value={project} onChange={(e) => setProject(e.target.value)}>
          <option value="">{t('book.filter.allProjects')}</option>
          {(data?.projects || []).map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
        <label className="bk-check"><input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} /> {t('book.openOnly')}</label>
        <button className="btn primary" onClick={() => setAdding((v) => !v)}>{adding ? t('book.close') : t('book.newRequest')}</button>
      </div>
      {adding && (
        <form className="card pad stack" onSubmit={submit}>
          <label className="bk-ask">{t('book.form.quote')}
            <textarea className="area" value={quote} onChange={(e) => setQuote(e.target.value)} maxLength={2000} autoFocus />
          </label>
          <label className="bk-ask">{t('book.form.project')}
            <input className="input" value={proj} onChange={(e) => setProj(e.target.value)} maxLength={80} />
          </label>
          <div className="bk-actions"><button className="btn primary" type="submit" disabled={busy || !quote.trim()}>{t('book.form.addRequest')}</button></div>
        </form>
      )}
      {err && <Err text={err} />}
      {data && !data.requests.length && <div className="card pad muted">{q || state || project || openOnly ? t('book.empty.requestsFiltered') : t('book.empty.requests')}</div>}
      {data?.requests.map((r) => <RequestCard key={r.id} r={r} onChanged={load} />)}
      {data && data.total > data.requests.length && <div className="muted">{t('book.showing', { shown: data.requests.length, total: data.total })}</div>}
    </div>
  )
}

// ---------- decisions ----------

const EMPTY = { topic: '', key: '', state: 'approved', text: '' }
const DECISION_STATES = ['approved', 'running', 'declined', 'done', 'info']

// the demo company writes as "demo" — show a name, never the raw word
const who = (a: string) => (a === 'demo' ? t('book.author.demo') : a)

function Decisions() {
  const [state, setState] = useState(''); const [topic, setTopic] = useState(''); const [q, setQ] = useState('')
  const [data, setData] = useState<DecisionList | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [form, setForm] = useState<typeof EMPTY | null>(null)
  const [busy, setBusy] = useState(false)
  const seq = useRef(0)
  const load = useCallback(() => {
    const n = ++seq.current
    api.getDecisions({ state, topic, q }).then((d) => { if (n === seq.current) { setData(d); setErr(null) } })
      .catch((e) => { if (n === seq.current) setErr(String(e?.message || e)) })
  }, [state, topic, q])
  useEffect(() => { load() }, [load])
  const submit = (e: React.FormEvent) => {
    e.preventDefault(); if (!form) return
    setBusy(true); setErr(null)
    api.saveDecision({ ...form, topic: form.topic.trim(), key: form.key.trim(), text: form.text.trim() })
      .then(() => { setForm(null); load() }).catch((x) => setErr(String(x?.message || x))).finally(() => setBusy(false))
  }
  const edit = (d: Decision) => setForm({ topic: d.topic, key: d.key, state: d.state, text: d.text })
  const allowed = (key: string, current: string) => {
    const d = data?.decisions.find((x) => x.key === key)
    return d ? [d.state, ...d.next] : (current ? [current] : DECISION_STATES)
  }
  return (
    <div className="stack">
      <Proposals onApplied={load} />
      <div className="bk-filters">
        <Search onChange={setQ} placeholder={t('book.search.decisions')} />
        <select className="input" aria-label={t('book.filter.state')} value={state} onChange={(e) => setState(e.target.value)}>
          <option value="">{t('book.filter.allStates')}</option>
          {(data?.states || []).map((s) => <option key={s} value={s}>{stateWord('decision', s)}</option>)}
        </select>
        <select className="input" aria-label={t('book.filter.topic')} value={topic} onChange={(e) => setTopic(e.target.value)}>
          <option value="">{t('book.filter.allTopics')}</option>
          {(data?.topics || []).map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        <button className="btn primary" onClick={() => setForm(form ? null : { ...EMPTY })}>{form ? t('book.close') : t('book.newDecision')}</button>
      </div>
      {form && (
        <form className="card pad stack" onSubmit={submit}>
          <label className="bk-ask">{t('book.form.topic')}<input className="input" value={form.topic} maxLength={120} onChange={(e) => setForm({ ...form, topic: e.target.value })} autoFocus /></label>
          <label className="bk-ask">{t('book.form.key')}
            <input className="input" value={form.key} maxLength={120} onChange={(e) => setForm({ ...form, key: e.target.value })} /></label>
          <label className="bk-ask">{t('book.form.state')}
            <select className="input" value={form.state} onChange={(e) => setForm({ ...form, state: e.target.value })}>
              {allowed(form.key.trim(), form.state).map((s) => <option key={s} value={s}>{stateWord('decision', s)}</option>)}
            </select></label>
          <label className="bk-ask">{t('book.form.text')}<textarea className="area" value={form.text} maxLength={4000} onChange={(e) => setForm({ ...form, text: e.target.value })} /></label>
          <div className="bk-actions">
            <button className="btn primary" type="submit" disabled={busy || !form.topic.trim() || !form.key.trim() || !form.text.trim()}>{t('book.form.save')}</button>
            <button className="btn" type="button" disabled={busy} onClick={() => setForm(null)}>{t('book.cancel')}</button>
          </div>
        </form>
      )}
      {err && <Err text={err} />}
      {data && !data.decisions.length && <div className="card pad muted">{q || state || topic ? t('book.empty.decisionsFiltered') : t('book.empty.decisions')}</div>}
      {data?.decisions.map((d) => (
        <article key={d.id} className="card pad stack bk-card" aria-label={t('book.dec.aria', { key: d.key })}>
          <div className="between bk-top">
            <div className="bk-ids"><span className="chip nowrap bk-chip">{d.topic}</span>{d.source !== 'demo' && <span className="muted bk-key">{d.key}</span>}</div>
            <StatePill kind="decision" state={d.state} />
          </div>
          <div className="bk-text">{d.text}</div>
          <div className="bk-foot">
            <div className="muted bk-meta">{d.revision > 1 ? t('book.dec.metaRevision', { author: who(d.author), when: ago(d.updated), n: d.revision }) : t('book.dec.meta', { author: who(d.author), when: ago(d.updated) })}</div>
            <button className="btn" onClick={() => edit(d)}>{t('book.edit')}</button>
          </div>
        </article>
      ))}
      {data && data.total > data.decisions.length && <div className="muted">{t('book.showing', { shown: data.decisions.length, total: data.total })}</div>}
    </div>
  )
}

export default function Book({ tab }: { tab: BookTab }) {
  return (
    <div className="wrap fadein">
      <h1 className="bk-title">{t('book.title')}</h1>
      <div className="bk-tabs" role="tablist">
        {BOOK_TABS.map((k) => (
          <a key={k} role="tab" aria-selected={tab === k} href={tabHash(k)} className={`btn linkbtn${tab === k ? ' primary' : ''}`}>
            {t(`book.tab.${k}`)}
          </a>
        ))}
      </div>
      {tab === 'decisions' ? <Decisions /> : <Requests />}
    </div>
  )
}
