import { useEffect, useMemo, useState } from 'react'
import type { ImportEntry, ImportGroup, ImportRow, ImportSources, Provider } from '../types'
import * as api from '../api'
import { ErrMsg } from '../ui'
import { t } from '../i18n'
import { Overlay } from '../overlay/Overlay'

type Tab = 'repo' | 'folder' | 'workspace'
const key = (e: ImportEntry) => `${e.root}:${e.path}`

/** What the import found in one project, as short tags (no raw identifiers). */
function Tags({ e }: { e: ImportEntry }) {
  return (
    <div className="imp-tags">
      {e.stack.map((s) => <span key={s} className="imp-tag">{s}</span>)}
      {e.git && <span className="imp-tag">🌿 {t('import.tagGit')}</span>}
      {e.readme && <span className="imp-tag">📖 {t('import.tagReadme')}</span>}
      {e.tests && <span className="imp-tag">🧪 {t('import.tagTests')}</span>}
    </div>
  )
}

function Row({ e, on, toggle }: { e: ImportEntry; on: boolean; toggle: () => void }) {
  const blocked = !!e.duplicate?.block
  return (
    <label className={`imp-row${blocked ? ' dis' : ''}`}>
      <input type="checkbox" checked={on && !blocked} disabled={blocked} onChange={toggle} />
      <span className="imp-main">
        <span className="imp-name">{e.name}</span>
        {e.descr && <span className="imp-descr">{e.descr}</span>}
        <Tags e={e} />
        {e.duplicate && (
          <span className={`imp-note${blocked ? ' bad' : ''}`}>
            {blocked ? t('import.dupBlock', { name: e.duplicate.project_name }) : t('import.dupName', { name: e.duplicate.project_name })}
          </span>
        )}
      </span>
    </label>
  )
}

function Done({ rows, onOpen, onClose }: { rows: ImportRow[]; onOpen: (id: string) => void; onClose: () => void }) {
  const ok = rows.filter((r) => r.ok && r.project)
  return (
    <div className="stack">
      <b>✅ {t('import.doneTitle', { n: ok.length })}</b>
      <div className="imp-list">
        {rows.map((r, i) => (
          <div key={i} className="imp-row static">
            <span className="imp-main">
              <span className="imp-name">{r.ok && r.project ? `${r.project.emoji} ${r.project.name}` : r.path}</span>
              {r.ok ? (
                <>
                  <span className="imp-descr">
                    {r.readme ? t('import.hasReadme') : t('import.noReadme')} · {r.tests ? t('import.hasTests', { how: r.test_hint || '—' }) : t('import.noTests')}
                  </span>
                  {!!r.skipped_secrets && <span className="imp-note">{t('import.skipped', { n: r.skipped_secrets })}</span>}
                  {r.branch && <span className="imp-note">{t('import.onBranch', { branch: r.branch })}</span>}
                </>
              ) : <span className="imp-note bad">{r.error}</span>}
            </span>
            {r.ok && r.project && <button className="btn" onClick={() => onOpen(r.project!.id)}>{t('import.open')}</button>}
          </div>
        ))}
      </div>
      <div className="muted imp-hint">🛡️ {t('import.copyNote')}</div>
      <div className="imp-actions"><button className="btn ghost" onClick={onClose}>{t('import.close')}</button></div>
    </div>
  )
}

export function ImportProject({ providers, provider: initial, isAdmin, onClose, onOpen, onDone }: {
  providers: Provider[]; provider: string; isAdmin: boolean; onClose: () => void; onOpen: (id: string) => void; onDone: () => void
}) {
  const [tab, setTab] = useState<Tab>('repo')
  const [sources, setSources] = useState<ImportSources | null>(null)
  const [provider, setProvider] = useState(initial)
  const [url, setUrl] = useState(''); const [token, setToken] = useState(''); const [useGithub, setUseGithub] = useState(false)
  const [entries, setEntries] = useState<ImportEntry[] | null>(null)
  const [groups, setGroups] = useState<ImportGroup[] | null>(null)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const [dupOf, setDupOf] = useState<{ project_id: string; project_name: string } | null>(null)   // the repository is already a project here
  const [rows, setRows] = useState<ImportRow[] | null>(null)
  const visible = providers.filter((p) => p.id !== 'demo' || p.available)
  useEffect(() => { api.getImportSources().then(setSources).catch(() => {}) }, [])
  useEffect(() => {
    setErr(null)
    if (tab === 'folder' && entries === null) api.scanImport().then((r) => setEntries(r.projects)).catch((e) => { setErr(String((e as Error).message)); setEntries([]) })
    if (tab === 'workspace' && groups === null) api.getImportWorkspaces().then((r) => setGroups(r.groups)).catch((e) => { setErr(String((e as Error).message)); setGroups([]) })
  }, [tab, entries, groups])
  const list: ImportEntry[] = useMemo(() => (tab === 'folder' ? entries : (groups || []).flatMap((g) => g.projects)) || [], [tab, entries, groups])
  const toggle = (e: ImportEntry) => setPicked((s) => { const n = new Set(s); const k = key(e); if (n.has(k)) n.delete(k); else n.add(k); return n })
  const chosen = list.filter((e) => picked.has(key(e)) && !e.duplicate?.block)
  const noRoot = !!sources && sources.roots.length === 0

  const run = async () => {
    setBusy(true); setErr(null); setDupOf(null)
    try {
      if (tab === 'repo') {
        const r = await api.importRepo({ url: url.trim(), token: token.trim() || undefined, use_github: useGithub, provider })
        setRows([{ root: '', path: url, ok: true, ...r }])
      } else {
        const r = await api.importFolders(chosen.map((e) => ({ root: e.root, path: e.path })), provider)
        if (!r.data.results) throw new Error(r.data.error || t('import.failed'))
        setRows(r.data.results)
      }
      setToken(''); onDone()
    } catch (e) {
      const dup = (e as { duplicate?: { project_id: string; project_name: string } }).duplicate
      if (dup) setDupOf(dup); else setErr(String((e as Error).message))
    } finally { setBusy(false) }
  }
  const canRun = !busy && (tab === 'repo' ? url.trim().length > 3 : chosen.length > 0)
  const tabs: [Tab, string][] = [['repo', `🔗 ${t('import.tabRepo')}`], ...(isAdmin ? [['folder', `📁 ${t('import.tabFolder')}`], ['workspace', `🧩 ${t('import.tabWorkspace')}`]] as [Tab, string][] : [])]

  return (
    <Overlay onClose={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()} data-testid="import-dialog">
        <div className="between"><b>📥 {t('import.title')}</b><button className="chip" onClick={onClose}>✕ {t('import.close')}</button></div>
        {rows ? <Done rows={rows} onOpen={onOpen} onClose={onClose} /> : (
          <>
            {tabs.length > 1 && (
              <div className="imp-tabs" role="tablist">
                {tabs.map(([id, label]) => <button key={id} role="tab" aria-selected={tab === id} className={`btn${tab === id ? ' primary' : ''}`} onClick={() => setTab(id)}>{label}</button>)}
              </div>
            )}
            {tab === 'repo' && (
              <div className="stack">
                <input className="input" type="url" inputMode="url" autoComplete="off" placeholder={t('import.urlPlaceholder')} value={url} onChange={(e) => setUrl(e.target.value)} />
                <input className="input" type="password" autoComplete="off" placeholder={t('import.tokenPlaceholder')} value={token} onChange={(e) => setToken(e.target.value)} />
                <div className="muted imp-hint">🔒 {t('import.tokenHint')}</div>
                {isAdmin && sources?.github && (
                  <label className="imp-check"><input type="checkbox" checked={useGithub} onChange={(e) => setUseGithub(e.target.checked)} /><span>{t('import.useGithub')}</span></label>
                )}
              </div>
            )}
            {tab !== 'repo' && noRoot && <div className="muted imp-hint">📭 {t('import.noFolder', { path: sources?.folder_hint || '' })}</div>}
            {tab !== 'repo' && !noRoot && (
              <>
                <div className="muted imp-hint">{tab === 'folder' ? t('import.folderHint') : t('import.workspaceHint')}</div>
                {(tab === 'folder' ? entries : groups) === null && <div className="muted">{t('import.searching')}</div>}
                {(tab === 'folder' ? entries : groups) !== null && list.length === 0 && !err && <div className="muted">{tab === 'folder' ? t('import.noneFolder') : t('import.noneWorkspace')}</div>}
                <div className="imp-list">
                  {tab === 'folder' && (entries || []).map((e) => <Row key={key(e)} e={e} on={picked.has(key(e))} toggle={() => toggle(e)} />)}
                  {tab === 'workspace' && (groups || []).map((g, i) => (
                    <div key={i} className="stack" style={{ gap: '.5rem' }}>
                      <div className="imp-group">{g.via === 'workspace' ? t('import.groupWorkspace', { name: g.label }) : t('import.groupRecent')}</div>
                      {g.projects.map((e) => <Row key={key(e)} e={e} on={picked.has(key(e))} toggle={() => toggle(e)} />)}
                    </div>
                  ))}
                </div>
              </>
            )}
            {visible.length > 1 && (
              <select className="input" value={provider} onChange={(e) => setProvider(e.target.value)} aria-label={t('import.provider')}>
                {visible.map((p) => <option key={p.id} value={p.id} disabled={!p.connected}>{p.connected ? p.label : t('gallery.connectFirst', { label: p.label })}</option>)}
              </select>
            )}
            <div className="muted imp-hint">🛡️ {t('import.copyNote')}</div>
            {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
            {dupOf && (
              <div className="imp-dup" role="alert" data-testid="import-dup">
                <span>{t('import.dupRepo', { name: dupOf.project_name })}</span>
                <button type="button" className="btn primary" onClick={() => onOpen(dupOf.project_id)}>{t('import.openIt')}</button>
              </div>
            )}
            <div className="imp-actions">
              <button className="btn primary" disabled={!canRun} onClick={run}>{busy ? t('import.importing') : tab === 'repo' || chosen.length === 0 ? t('import.run') : t('import.runN', { n: chosen.length })}</button>
              <button className="btn ghost" onClick={onClose}>{t('gallery.cancel')}</button>
            </div>
          </>
        )}
      </div>
    </Overlay>
  )
}
