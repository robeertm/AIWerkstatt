import { useCallback, useEffect, useMemo, useState } from 'react'
import type { KnowledgeDoc, KnowledgeDocRow, KnowledgeIndex, KnowledgeList, KnowledgeRevision } from '../types'
import * as api from '../api'
import { ErrMsg, relTime } from '../ui'
import { t, fmtDateTime } from '../i18n'
import { Markdown } from './KnowledgeMarkdown'
import {
  KINDS, KIND_FOLDER, kindKey, knowledgePage, hasSelection, canRead, canWrite, docHash, editHash, historyHash, newHash, indexHash,
  knowledgeHash, snippetParts, fmtBytes, parseDoc, composeDoc, lineDiff, diffStats, collapseDiff, canSaveText, fileNameOf,
  type KnowledgeKind, type KnowledgePage, type FrontForm,
} from '../knowledge'

const errText = (e: unknown) => String((e as Error)?.message || e)
const status = (e: unknown) => (e as { status?: number })?.status
const go = (hash: string) => { window.location.hash = hash }
const TYPE_HINTS = ['user', 'feedback', 'project', 'reference']

// ---------------------------------------------------------------- the list (search, kinds, tree)

function Entry({ d, here }: { d: KnowledgeDocRow; here: boolean }) {
  return (
    <a className={`rp-entry kn-entry${here ? ' here' : ''}`} href={docHash(d.path)} aria-current={here ? 'page' : undefined} data-path={d.path}>
      <span className="kn-etitle">{d.title || d.name}</span>
      {d.snippet
        ? <span className="kn-esnip">{snippetParts(d.snippet).map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : p.text))}</span>
        : d.description && <span className="kn-esnip muted">{d.description}</span>}
      <span className="kn-emeta muted">
        {d.type && <span className="chip nowrap kn-chip">{d.type}</span>}
        <span>{relTime(d.updated)}</span>
      </span>
    </a>
  )
}

function DocList({ page, version }: { page: KnowledgePage; version: number }) {
  const [kind, setKind] = useState<KnowledgeKind | ''>('')
  const [q, setQ] = useState('')
  const [term, setTerm] = useState('')
  const [list, setList] = useState<KnowledgeList | null>(null)
  const [hits, setHits] = useState<KnowledgeDocRow[] | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [shut, setShut] = useState<Set<string>>(new Set())
  const here = page.page === 'doc' || page.page === 'edit' || page.page === 'history' ? page.path : ''

  useEffect(() => { const id = setTimeout(() => setTerm(q.trim()), 250); return () => clearTimeout(id) }, [q])
  useEffect(() => {
    let alive = true
    api.getKnowledge(kind || undefined).then((x) => { if (alive) { setList(x); setErr(null) } }).catch((e) => { if (alive) setErr(errText(e)) })
    return () => { alive = false }
  }, [kind, version])
  useEffect(() => {
    if (!term) { setHits(null); return }
    let alive = true
    api.searchKnowledge(term, kind || undefined).then((x) => { if (alive) { setHits(x.results); setErr(null) } }).catch((e) => { if (alive) setErr(errText(e)) })
    return () => { alive = false }
  }, [term, kind, version])

  const byKind = useMemo(() => {
    const m: Record<string, KnowledgeDocRow[]> = {}
    for (const d of list?.docs || []) (m[d.kind] ||= []).push(d)
    return m
  }, [list])
  const toggle = (k: string) => setShut((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n })

  return (
    <nav className="rp-list kn-list" aria-label={t('knowledge.listLabel')} data-testid="knowledge-list">
      <input className="input" type="search" value={q} onChange={(e) => setQ(e.target.value)} aria-label={t('knowledge.search')} placeholder={t('knowledge.searchPlaceholder')} data-testid="knowledge-search" autoComplete="off" />
      <div className="flowfilters kn-kinds" role="group" aria-label={t('knowledge.kindFilter')}>
        <button type="button" className={`chip flowfilter${kind === '' ? ' on' : ''}`} aria-pressed={kind === ''} onClick={() => setKind('')}>
          {t('knowledge.allKinds')}{list ? ` ${list.summary.total}` : ''}
        </button>
        {KINDS.map((k) => (
          <button key={k} type="button" className={`chip flowfilter${kind === k ? ' on' : ''}`} aria-pressed={kind === k} data-kind={k} onClick={() => setKind(kind === k ? '' : k)}>
            {t(kindKey(k)) /* i18n-ok: key from knowledge.ts */}{list ? ` ${list.summary.counts[k] ?? 0}` : ''}
          </button>
        ))}
      </div>
      {err && <div role="alert"><ErrMsg text={err} /></div>}
      {!err && !list && <p className="muted">{t('app.loading')}</p>}
      {!err && list && term && hits && (
        hits.length === 0
          ? <p className="muted kn-none" data-testid="knowledge-nohits">{t('knowledge.noHits', { q: term })}</p>
          : <>
              <p className="muted kn-count">{t('knowledge.hits', { n: hits.length })}</p>
              {hits.map((d) => <Entry key={d.path} d={d} here={d.path === here} />)}
            </>
      )}
      {!err && list && !term && (
        list.total === 0
          ? <p className="muted kn-none" data-testid="knowledge-empty">{t('knowledge.empty')}</p>
          : KINDS.filter((k) => byKind[k]?.length).map((k) => (
              <section key={k} className="kn-group" data-kind={k}>
                <button type="button" className="kn-grouphead" aria-expanded={!shut.has(k)} onClick={() => toggle(k)}>
                  <span aria-hidden>{shut.has(k) ? '▸' : '▾'}</span>
                  <b>{t(kindKey(k)) /* i18n-ok: key from knowledge.ts */}</b>
                  <span className="muted tnum">{list.summary.counts[k] ?? byKind[k].length}</span>
                  <span className="muted kn-folder">{KIND_FOLDER[k]}/</span>
                </button>
                {!shut.has(k) && byKind[k].map((d) => <Entry key={d.path} d={d} here={d.path === here} />)}
              </section>
            ))
      )}
    </nav>
  )
}

// ---------------------------------------------------------------- one document

function Facts({ d }: { d: KnowledgeDoc }) {
  return (
    <div className="ischips kn-facts">
      <span className="chip nowrap kn-chip">{t(kindKey(d.kind)) /* i18n-ok: key from knowledge.ts */}</span>
      {d.type && <span className="chip nowrap kn-chip">{d.type}</span>}
      <span className="chip nowrap kn-chip tnum">{t('knowledge.rev', { n: d.rev })}</span>
      <span className="chip nowrap kn-chip tnum">{fmtBytes(d.size)}</span>
      <span className="muted kn-when">{t('knowledge.updated', { ago: relTime(d.updated), by: d.updated_by || t('knowledge.outside') })}</span>
    </div>
  )
}

function DocView({ path, role }: { path: string; role: string }) {
  const [d, setD] = useState<KnowledgeDoc | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    setD(null); setErr(null)
    api.getKnowledgeDoc(path).then((x) => { if (alive) setD(x) }).catch((e) => { if (alive) setErr(status(e) === 404 ? t('knowledge.gone') : errText(e)) })
    return () => { alive = false }
  }, [path])
  const parsed = useMemo(() => (d ? parseDoc(d.content) : null), [d])
  return (
    <div className="rp-detail kn-detail" data-testid="knowledge-detail" data-page="doc">
      <a className="btn linkbtn rp-back" href={knowledgeHash()}>{t('knowledge.back')}</a>
      {err && <div role="alert" className="card pad"><ErrMsg text={err} /></div>}
      {!d && !err && <p className="muted">{t('app.loading')}</p>}
      {d && parsed && (
        <>
          <div className="card pad stack kn-head">
            <h3 className="kn-title">{d.title || d.name}</h3>
            <p className="muted kn-path">{d.path}</p>
            {parsed.description && <p className="kn-desc">{parsed.description}</p>}
            <Facts d={d} />
            {d.washed.length > 0 && <p className="slotbar-err" role="alert">{t('knowledge.washed')}</p>}
            <div className="isactions">
              {canWrite(role) && d.editable && <a className="btn primary linkbtn" href={editHash(d.path)} data-action="edit">{t('knowledge.edit')}</a>}
              <a className="btn linkbtn" href={historyHash(d.path)} data-action="history">{t('knowledge.history')}</a>
            </div>
          </div>
          <article className="card pad kn-article">
            <Markdown text={parsed.body} base={d.path} links={d.links} skipTitle={d.title} />
          </article>
          <section className="card pad stack" aria-labelledby="kn-back-h" data-section="backlinks">
            <h4 id="kn-back-h" className="issec">{t('knowledge.backlinks')}</h4>
            {d.backlinks.length === 0
              ? <p className="muted isnote">{t('knowledge.noBacklinks')}</p>
              : <ul className="kn-linklist">{d.backlinks.map((b) => (
                  <li key={b.path}><a className="kn-link" href={docHash(b.path)}>{b.title || b.path}</a> <span className="chip nowrap kn-chip">{t(kindKey(b.kind)) /* i18n-ok: key from knowledge.ts */}</span></li>
                ))}</ul>}
            {d.links.some((l) => !l.found) && (
              <>
                <h4 className="issec kn-sub">{t('knowledge.missingLinks')}</h4>
                <ul className="kn-linklist">{d.links.filter((l) => !l.found).map((l) => <li key={l.target + l.style}><span className="kn-missing">{l.target}</span></li>)}</ul>
              </>
            )}
          </section>
        </>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- editor (front matter as a form, preview)

function Editor({ path, kind, onSaved }: { path: string | null; kind: KnowledgeKind; onSaved: () => void }) {
  const [doc, setDoc] = useState<KnowledgeDoc | null>(null)
  const [loadErr, setLoadErr] = useState<string | null>(null)
  const [form, setForm] = useState<FrontForm>({ name: '', description: '', type: '' })
  const [body, setBody] = useState('')
  const [newKind, setNewKind] = useState<KnowledgeKind>(kind)
  const [preview, setPreview] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [conflict, setConflict] = useState(false)
  const [round, setRound] = useState(0)

  useEffect(() => {
    let alive = true
    setLoadErr(null); setErr(null); setConflict(false); setPreview(false)
    if (!path) { setDoc(null); setForm({ name: '', description: '', type: '' }); setBody(''); return }
    api.getKnowledgeDoc(path).then((x) => {
      if (!alive) return
      const p = parseDoc(x.content)
      setDoc(x); setForm({ name: p.name, description: p.description, type: p.type }); setBody(p.body)
    }).catch((e) => { if (alive) setLoadErr(status(e) === 404 ? t('knowledge.gone') : errText(e)) })
    return () => { alive = false }
  }, [path, round])

  const orig = useMemo(() => parseDoc(doc ? doc.content : ''), [doc])
  const text = useMemo(() => composeDoc(orig, form, body), [orig, form, body])
  const target = path || (fileNameOf(form.name) ? `${KIND_FOLDER[newKind]}/${fileNameOf(form.name)}` : '')
  const dirty = doc ? text !== doc.content : !!(form.name.trim() || body.trim())
  const ok = !!target && canSaveText(text) && (path ? dirty : !!form.name.trim())
  const parsed = useMemo(() => parseDoc(text), [text])

  const save = () => {
    if (!target) return
    setBusy(true); setErr(null); setConflict(false)
    api.saveKnowledge({ path: target, content: text, base_rev: doc ? doc.rev : 0 })
      .then((x) => { onSaved(); go(docHash(x.path)) })
      .catch((e) => { setErr(errText(e)); setConflict(status(e) === 409) })
      .finally(() => setBusy(false))
  }
  const set = (k: keyof FrontForm, v: string) => setForm((f) => ({ ...f, [k]: v }))

  if (loadErr) return <div className="rp-detail kn-detail" data-page="edit"><a className="btn linkbtn rp-back" href={knowledgeHash()}>{t('knowledge.back')}</a><div role="alert" className="card pad"><ErrMsg text={loadErr} /></div></div>
  if (path && !doc) return <div className="rp-detail kn-detail" data-page="edit"><p className="muted">{t('app.loading')}</p></div>
  if (doc && !doc.editable) return <div className="rp-detail kn-detail" data-page="edit"><a className="btn linkbtn rp-back" href={docHash(doc.path)}>{t('knowledge.backToDoc')}</a><div className="card pad"><p className="slotbar-err" role="alert">{t('knowledge.notEditable')}</p></div></div>

  return (
    <div className="rp-detail kn-detail" data-testid="knowledge-detail" data-page="edit">
      <a className="btn linkbtn rp-back" href={path ? docHash(path) : knowledgeHash()}>{path ? t('knowledge.backToDoc') : t('knowledge.back')}</a>
      <section className="card pad stack kn-editor" aria-labelledby="kn-ed-h">
        <h3 id="kn-ed-h" className="kn-title">{path ? t('knowledge.editTitle') : t('knowledge.newTitle')}</h3>
        {!path && (
          <div className="flowfilters" role="group" aria-label={t('knowledge.kindPick')}>
            {KINDS.map((k) => (
              <button key={k} type="button" className={`chip flowfilter${newKind === k ? ' on' : ''}`} aria-pressed={newKind === k} data-kind={k} onClick={() => setNewKind(k)}>{t(kindKey(k)) /* i18n-ok: key from knowledge.ts */}</button>
            ))}
          </div>
        )}
        <div className="kn-form">
          <label className="kn-field">
            <span className="muted">{t('knowledge.field.name')}</span>
            <input className="input" value={form.name} onChange={(e) => set('name', e.target.value)} maxLength={120} autoCapitalize="none" spellCheck={false} data-testid="kn-name" />
          </label>
          <label className="kn-field">
            <span className="muted">{t('knowledge.field.type')}</span>
            <input className="input" list="kn-types" value={form.type} onChange={(e) => set('type', e.target.value)} maxLength={40} autoCapitalize="none" spellCheck={false} data-testid="kn-type" />
            <datalist id="kn-types">{TYPE_HINTS.map((x) => <option key={x} value={x} />)}</datalist>
          </label>
          <label className="kn-field kn-wide">
            <span className="muted">{t('knowledge.field.description')}</span>
            <input className="input" value={form.description} onChange={(e) => set('description', e.target.value)} maxLength={300} data-testid="kn-desc" />
          </label>
        </div>
        {!path && <p className="muted isnote kn-target">{target ? t('knowledge.willBeSaved', { path: target }) : t('knowledge.needName')}</p>}
        <div className="flowfilters" role="group" aria-label={t('knowledge.mode')}>
          <button type="button" className={`chip flowfilter${!preview ? ' on' : ''}`} aria-pressed={!preview} onClick={() => setPreview(false)} data-mode="write">{t('knowledge.write')}</button>
          <button type="button" className={`chip flowfilter${preview ? ' on' : ''}`} aria-pressed={preview} onClick={() => setPreview(true)} data-mode="preview">{t('knowledge.preview')}</button>
        </div>
        {!preview
          ? <textarea className="area kn-body" rows={16} value={body} onChange={(e) => setBody(e.target.value)} aria-label={t('knowledge.field.body')} spellCheck data-testid="kn-body" />
          : <div className="kn-previewbox" data-testid="kn-preview"><Markdown text={parsed.body} base={target || 'notes/x.md'} /></div>}
        {err && <div role="alert"><ErrMsg text={err} /></div>}
        {conflict && <div><button type="button" className="btn" onClick={() => setRound((r) => r + 1)}>{t('knowledge.reload')}</button></div>}
        <div className="isactions">
          <button type="button" className="btn primary" disabled={busy || !ok} onClick={save} data-action="save">{t('knowledge.save')}</button>
          <a className="btn linkbtn" href={path ? docHash(path) : knowledgeHash()}>{t('knowledge.cancel')}</a>
        </div>
        <p className="muted isnote">{t('knowledge.saveNote')}</p>
      </section>
    </div>
  )
}

// ---------------------------------------------------------------- history: revisions, diff, restore

type Against = 'current' | 'previous'

function History({ path, role, onChanged }: { path: string; role: string; onChanged: () => void }) {
  const [revs, setRevs] = useState<KnowledgeRevision[] | null>(null)
  const [cur, setCur] = useState<KnowledgeDoc | null>(null)
  const [sel, setSel] = useState<number | null>(null)
  const [against, setAgainst] = useState<Against>('current')
  const [texts, setTexts] = useState<Record<number, string | null>>({})
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)

  const load = useCallback(() => {
    setErr(null)
    return Promise.all([api.getKnowledgeRevisions(path), api.getKnowledgeDoc(path).catch(() => null)])
      .then(([r, d]) => { setRevs(r.revisions); setCur(d) })
      .catch((e) => setErr(status(e) === 404 ? t('knowledge.gone') : errText(e)))
  }, [path])
  useEffect(() => { setRevs(null); setCur(null); setSel(null); setTexts({}); setDone(false); load() }, [load])

  const list = useMemo(() => [...(revs || [])].reverse(), [revs])
  const usable = (r: KnowledgeRevision | undefined) => !!r && r.kept !== false && !r.deleted
  const prevOf = (rev: number) => [...(revs || [])].reverse().find((r) => r.rev < rev && usable(r))
  const need = useMemo(() => {
    if (sel == null) return []
    const n = [sel]
    if (against === 'previous') { const p = prevOf(sel); if (p) n.push(p.rev) }
    return n
  }, [sel, against, revs])  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    need.forEach((rev) => {
      if (rev in texts) return
      api.getKnowledgeRevision(path, rev)
        .then((x) => setTexts((m) => ({ ...m, [rev]: x.content })))
        .catch(() => setTexts((m) => ({ ...m, [rev]: null })))
    })
  }, [need, path, texts])

  const selRev = revs?.find((r) => r.rev === sel)
  const left = sel == null ? undefined : against === 'previous' ? (prevOf(sel) ? texts[prevOf(sel)!.rev] : '') : cur?.content
  const right = sel == null ? undefined : texts[sel]
  const diffReady = sel != null && left !== undefined && right !== undefined
  const rows = useMemo(() => {
    if (!diffReady || left == null || right == null) return null
    // "against current": show what restoring would change (current -> chosen); "against previous": what this revision changed
    return lineDiff(left, right)
  }, [diffReady, left, right])
  const stats = rows ? diffStats(rows) : null
  const isLatest = !!revs && !!selRev && selRev.rev === revs[revs.length - 1]?.rev
  const canRestore = canWrite(role) && !!selRev && usable(selRev) && !isLatest && !!cur && cur.editable

  const restore = () => {
    if (!selRev || !cur) return
    setBusy(true); setErr(null)
    api.restoreKnowledge(path, selRev.rev, cur.rev)
      .then(() => { setDone(true); onChanged(); return load() })
      .catch((e) => setErr(errText(e)))
      .finally(() => setBusy(false))
  }

  return (
    <div className="rp-detail kn-detail" data-testid="knowledge-detail" data-page="history">
      <a className="btn linkbtn rp-back" href={docHash(path)}>{t('knowledge.backToDoc')}</a>
      <div className="card pad stack kn-head">
        <h3 className="kn-title">{t('knowledge.historyTitle')}</h3>
        <p className="muted kn-path">{path}</p>
        <p className="muted isnote">{t('knowledge.historyNote')}</p>
      </div>
      {err && <div role="alert" className="card pad"><ErrMsg text={err} /></div>}
      {done && <p className="chip kn-ok" role="status">{t('knowledge.restored')}</p>}
      {!revs && !err && <p className="muted">{t('app.loading')}</p>}
      {revs && (
        <ul className="kn-revs card" aria-label={t('knowledge.revisions')} data-testid="knowledge-revs">
          {list.map((r) => {
            const on = r.rev === sel
            return (
              <li key={r.rev}>
                <button type="button" className={`kn-rev${on ? ' on' : ''}`} aria-pressed={on} disabled={!usable(r) && !r.deleted} onClick={() => setSel(on ? null : r.rev)} data-rev={r.rev}>
                  <b className="tnum">{t('knowledge.rev', { n: r.rev })}</b>
                  <span className="muted">{r.by || t('knowledge.outside')}</span>
                  <span className="muted">{fmtDateTime(r.at)}</span>
                  <span className="muted tnum">{r.deleted ? '' : fmtBytes(r.size)}</span>
                  {r.rev === revs[revs.length - 1].rev && <span className="chip nowrap kn-chip">{t('knowledge.current')}</span>}
                  {r.deleted && <span className="chip nowrap kn-chip">{t('knowledge.deletedRev')}</span>}
                  {r.kept === false && !r.deleted && <span className="chip nowrap kn-chip">{t('knowledge.notKept')}</span>}
                </button>
              </li>
            )
          })}
        </ul>
      )}
      {selRev && (
        <section className="card pad stack" aria-labelledby="kn-diff-h" data-section="diff">
          <h4 id="kn-diff-h" className="issec">{t('knowledge.diffTitle', { n: selRev.rev })}</h4>
          <div className="flowfilters" role="group" aria-label={t('knowledge.against')}>
            {(['current', 'previous'] as Against[]).map((a) => (
              <button key={a} type="button" className={`chip flowfilter${against === a ? ' on' : ''}`} aria-pressed={against === a} data-against={a} onClick={() => setAgainst(a)}>
                {a === 'current' ? t('knowledge.againstCurrent') : t('knowledge.againstPrevious')}
              </button>
            ))}
          </div>
          <p className="muted isnote">{against === 'current' ? t('knowledge.diffNoteCurrent') : t('knowledge.diffNotePrevious')}</p>
          {!diffReady && !selRev.deleted && selRev.kept !== false && <p className="muted">{t('app.loading')}</p>}
          {diffReady && rows && stats && (
            stats.added + stats.removed === 0
              ? <p className="muted" data-testid="diff-same">{t('knowledge.diffSame')}</p>
              : <>
                  <p className="muted tnum kn-stats" data-testid="diff-stats">{t('knowledge.diffStats', { added: stats.added, removed: stats.removed })}</p>
                  <div className="kn-diff" role="group" aria-label={t('knowledge.diff')} tabIndex={0} data-testid="knowledge-diff">
                    {collapseDiff(rows).map((l, i) => (l.op === 'skip'
                      ? <div key={i} className="kn-dl skip muted">{t('knowledge.diffSkip', { n: l.count })}</div>
                      : <div key={i} className={`kn-dl ${l.op}`} data-op={l.op}><span className="kn-sign" aria-hidden>{l.op === 'add' ? '+' : l.op === 'del' ? '−' : ' '}</span><span className="kn-dtext">{l.text || ' '}</span><span className="sr">{l.op === 'add' ? t('knowledge.diffAdded') : l.op === 'del' ? t('knowledge.diffRemoved') : ''}</span></div>))}
                  </div>
                </>
          )}
          {(selRev.deleted || selRev.kept === false) && <p className="muted">{t('knowledge.noText')}</p>}
          {canRestore && (
            <div className="isactions">
              <button type="button" className="btn primary" disabled={busy} onClick={restore} data-action="restore">{t('knowledge.restore', { n: selRev.rev })}</button>
            </div>
          )}
          {canRestore && <p className="muted isnote">{t('knowledge.restoreNote')}</p>}
        </section>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- index

function IndexView({ kind }: { kind: KnowledgeKind | null }) {
  const [d, setD] = useState<KnowledgeIndex | null>(null)
  const [err, setErr] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    setD(null); setErr(null)
    api.getKnowledgeIndex(kind).then((x) => { if (alive) setD(x) }).catch((e) => { if (alive) setErr(errText(e)) })
    return () => { alive = false }
  }, [kind])
  return (
    <div className="rp-detail kn-detail" data-testid="knowledge-detail" data-page="index">
      <a className="btn linkbtn rp-back" href={knowledgeHash()}>{t('knowledge.back')}</a>
      <div className="card pad stack kn-head">
        <h3 className="kn-title">{t('knowledge.indexTitle')}</h3>
        <div className="flowfilters" role="group" aria-label={t('knowledge.indexPick')}>
          <a className={`chip flowfilter linkchip${kind === null ? ' on' : ''}`} href={indexHash(null)} aria-current={kind === null ? 'page' : undefined}>{t('knowledge.allKinds')}</a>
          {KINDS.map((k) => <a key={k} className={`chip flowfilter linkchip${kind === k ? ' on' : ''}`} href={indexHash(k)} aria-current={kind === k ? 'page' : undefined}>{t(kindKey(k)) /* i18n-ok: key from knowledge.ts */}</a>)}
        </div>
        <p className="muted isnote">{t('knowledge.indexNote')}</p>
      </div>
      {err && <div role="alert" className="card pad"><ErrMsg text={err} /></div>}
      {!d && !err && <p className="muted">{t('app.loading')}</p>}
      {d && <article className="card pad kn-article"><Markdown text={d.content} base={d.path} /></article>}
    </div>
  )
}

// ---------------------------------------------------------------- the area

/** `#/knowledge`: search, tree by kind, documents, history with diff and restore, editor, index. Members read, admins write. */
export function Knowledge({ role, sub }: { role: string; sub: string[] }) {
  const page = knowledgePage(sub)
  const [off, setOff] = useState(false)
  const [version, setVersion] = useState(0)
  useEffect(() => {
    if (!canRead(role)) return
    api.getKnowledge(undefined, 1).then(() => setOff(false)).catch((e) => setOff(status(e) === 404))
  }, [role])
  const bump = () => setVersion((v) => v + 1)
  const newKind: KnowledgeKind = page.page === 'new' ? page.kind : 'note'
  return (
    <div className="wrap fadein" data-view="knowledge">
      <div className="stack orgpage">
        <div className="between orgtop">
          <h2 className="firmtitle"><span aria-hidden>📚</span> {t('knowledge.title')}</h2>
          {canRead(role) && !off && (
            <div className="flowtabs bk-actions">
              <a className={`btn linkbtn${page.page === 'index' ? ' primary' : ''}`} href={indexHash(null)} data-link="index">{t('knowledge.indexLink')}</a>
              {canWrite(role) && <a className={`btn linkbtn${page.page === 'new' ? ' primary' : ''}`} href={newHash(newKind)} data-link="new">{t('knowledge.new')}</a>}
            </div>
          )}
        </div>
        {!canRead(role) && <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('knowledge.noAccess')}</p></div>}
        {canRead(role) && off && <div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('knowledge.off')}</p></div>}
        {canRead(role) && !off && (
          <>
            {page.page === 'list' && <p className="muted orgnote">{t('knowledge.intro')}</p>}
            <div className={`rp-split kn-split${hasSelection(page) ? ' has-sel' : ''}`}>
              <DocList page={page} version={version} />
              {page.page === 'list' && <div className="rp-detail kn-detail kn-hint card pad"><p className="muted" style={{ margin: 0 }}>{t('knowledge.pick')}</p></div>}
              {page.page === 'doc' && <DocView key={`${page.path}:${version}`} path={page.path} role={role} />}
              {page.page === 'edit' && canWrite(role) && <Editor path={page.path} kind="note" onSaved={bump} />}
              {page.page === 'new' && canWrite(role) && <Editor path={null} kind={page.kind} onSaved={bump} />}
              {(page.page === 'edit' || page.page === 'new') && !canWrite(role) && <div className="rp-detail kn-detail card pad"><p className="muted" style={{ margin: 0 }}>{t('knowledge.readOnly')}</p></div>}
              {page.page === 'history' && <History path={page.path} role={role} onChanged={bump} />}
              {page.page === 'index' && <IndexView kind={page.kind} />}
            </div>
          </>
        )}
      </div>
    </div>
  )
}

