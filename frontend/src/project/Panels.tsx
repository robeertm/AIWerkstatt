import { useCallback, useEffect, useState } from 'react'
import type { Project, GithubStatus, ActivityItem, ScanResult, PublishStatus } from '../types'
import * as api from '../api'

import { ErrMsg, STATUS, Working } from '../ui'

// ---------- Live activity strip (project view) ----------
export function ActivityStrip({ id }: { id: string }) {
  const [items, setItems] = useState<ActivityItem[]>([])
  useEffect(() => {
    let alive = true
    const f = () => api.getActivity(id).then((r) => { if (alive) setItems(r.activity) }).catch(() => {})
    f(); const t = setInterval(f, 3000); return () => { alive = false; clearInterval(t) }
  }, [id])
  const live = items.filter((i) => i.status === 'working' || i.status === 'queued' || i.session?.alive)
  if (live.length === 0) return null
  return (
    <div className="card pad stack" style={{ marginBottom: '1rem', borderColor: '#fbbf2455', gap: '.4rem' }}>
      <div className="row" style={{ fontSize: '.8rem' }}><Working color="var(--warn)" /><b style={{ color: 'var(--warn)' }}>Live now</b></div>
      {live.map((i) => (
        <div key={i.thread_id} className="between" style={{ fontSize: '.82rem' }}>
          <span className="row"><b>{i.title}</b>
            {i.session?.alive && <span className="muted">· context {i.session.ctx_pct}%</span>}</span>
          <span className="muted ticker">{i.last ? i.last.text : (STATUS[i.status]?.label || '')}</span>
        </div>
      ))}
    </div>
  )
}

// ---------- 📚 Project vault (knowledge the agents accumulate across runs) ----------
export function VaultPanel({ id }: { id: string }) {
  const [open, setOpen] = useState(false)
  const [data, setData] = useState<import('../types').VaultData | null>(null)
  const [sel, setSel] = useState(0)
  useEffect(() => {
    if (!open) return
    let alive = true
    const f = () => api.getVault(id).then((d) => { if (alive) setData(d) }).catch(() => {})
    f(); const t = setInterval(f, 5000); return () => { alive = false; clearInterval(t) }
  }, [open, id])
  const files = data?.files || []
  const cur = files[Math.min(sel, Math.max(0, files.length - 1))]
  return (
    <div className="card pad stack" style={{ marginBottom: '1rem', gap: '.5rem' }}>
      <button type="button" className="row between kbhead" onClick={() => setOpen((v) => !v)}
              style={{ background: 'none', border: 0, cursor: 'pointer', width: '100%', textAlign: 'left' }}>
        <span className="row" style={{ gap: '.4rem' }}><span>{open ? '▾' : '▸'}</span>
          <b style={{ fontSize: '.9rem', whiteSpace: 'nowrap' }}>📚 Project knowledge</b>
          <span className="muted kbhint" style={{ fontSize: '.74rem' }}>· what the AI remembers across runs</span></span>
        {files.length > 0 && <span className="chip">{files.length} file{files.length !== 1 ? 's' : ''}</span>}
      </button>
      {open && (
        files.length === 0 ? (
          <div className="muted" style={{ fontSize: '.78rem' }}>
            Empty for now — the AI reads and appends to this knowledge base as it works on the project,
            so future runs remember the architecture, decisions and gotchas.
          </div>
        ) : (
          <>
            {files.length > 1 && (
              <div className="row" style={{ gap: '.3rem', flexWrap: 'wrap' }}>
                {files.map((f, i) => (
                  <button key={f.name} type="button" className="chip" aria-pressed={i === sel}
                          onClick={() => setSel(i)}
                          style={i === sel ? { color: 'var(--good)', borderColor: 'color-mix(in srgb, var(--good) 33%, transparent)' } : undefined}>
                    {f.name}
                  </button>
                ))}
              </div>
            )}
            {cur && <pre className="vault-md" style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word',
                          fontSize: '.76rem', maxHeight: '22rem', overflowY: 'auto', margin: 0 }}>{cur.content}</pre>}
          </>
        )
      )}
    </div>
  )
}

// ---------- Publish & release (project view) ----------
export function PublishPanel({ id, initial, isAdmin }: { id: string; initial: PublishStatus; isAdmin: boolean }) {
  const [open, setOpen] = useState(false)
  const [gh, setGh] = useState<GithubStatus | null>(null)
  const [pub, setPub] = useState<PublishStatus>(initial || {})
  const [scan, setScan] = useState<ScanResult | null>(null)
  const [repo, setRepo] = useState(id)
  const [priv, setPriv] = useState(false)
  const [token, setToken] = useState('')
  const [version, setVersion] = useState('v1.0.0')
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const loadGh = useCallback(() => api.getGithub().then(setGh).catch(() => {}), [])
  useEffect(() => { if (open) loadGh() }, [open, loadGh])
  const wrap = (k: string, fn: () => Promise<void>) => async () => {
    setBusy(k); setErr(null); setMsg(null)
    try { await fn() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(null) }
  }
  const doScan = wrap('scan', async () => { const r = await api.scanPublish(id); setScan(r.scan) })
  const connect = wrap('gh', async () => { await api.connectGithub(token.trim()); setToken(''); await loadGh() })
  const publishNow = wrap('publish', async () => { const r = await api.publishProject(id, repo.trim(), priv); setPub(r.status); setMsg(`Published → ${r.html_url}`) })
  const releaseNow = wrap('release', async () => { const r = await api.releaseProject(id, version.trim(), ''); setPub(r.status); setMsg(`Released ${r.tag}`) })
  return (
    <div className="card pad stack" style={{ marginTop: '1.4rem' }}>
      <button className="between" style={{ background: 'transparent', border: 0, color: 'var(--text)', cursor: 'pointer', font: 'inherit', width: '100%', padding: 0 }} onClick={() => setOpen((v) => !v)}>
        <b>🌐 Publish &amp; release</b>
        <span className="chip muted">{pub.html_url ? `published · ${pub.visibility || ''}` : (open ? 'hide' : 'open')}</span>
      </button>
      {open && (
        <>
          <div className="muted" style={{ fontSize: '.82rem' }}>Share the app this project built — as a zip, or straight to GitHub. It's leak-scanned first so secrets never ship.</div>

          <div className="row" style={{ flexWrap: 'wrap' }}>
            <button className="btn" disabled={busy === 'scan'} onClick={doScan}>{busy === 'scan' ? 'scanning…' : '🔍 Scan for secrets'}</button>
            <a className="btn ghost" href={api.exportUrl(id)}>⬇️ Download .zip</a>
          </div>
          {scan && (
            <div className="card pad" style={{ background: 'var(--surface-2)', fontSize: '.82rem' }}>
              {scan.blocking === 0
                ? <span style={{ color: 'var(--good)' }}>✓ Clean — no blocking secrets found{scan.review ? ` (${scan.review} to review)` : ''}.</span>
                : <span style={{ color: 'var(--bad)' }}>✕ {scan.blocking} blocking issue(s) — fix before publishing:</span>}
              {scan.findings.slice(0, 6).map((f, i) => (
                <div key={i} className="muted" style={{ marginTop: '.2rem' }}>{f.severity === 'block' ? '🔴' : '🟡'} {f.file}:{f.line} · {f.rule}</div>
              ))}
            </div>
          )}

          <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
            <div className="between"><b style={{ fontSize: '.9rem' }}>GitHub</b>
              <span className="chip" style={{ color: gh?.connected ? 'var(--good)' : 'var(--muted)' }}>{gh?.connected ? `● ${gh.login}` : '○ not connected'}</span></div>
            {!gh?.connected ? (
              isAdmin ? (
                <>
                  <input className="input" type="password" placeholder="Paste a GitHub token (repo scope)" value={token} onChange={(e) => setToken(e.target.value)} />
                  <div className="row">
                    <button className="btn primary" disabled={busy === 'gh' || token.length < 20} onClick={connect}>{busy === 'gh' ? 'connecting…' : 'Connect GitHub'}</button>
                    <a className="chip" href="https://github.com/settings/tokens/new?scopes=repo&description=AIWerkstatt" target="_blank" rel="noreferrer">Create a token ↗</a>
                  </div>
                </>
              ) : <div className="muted" style={{ fontSize: '.82rem' }}>Ask an admin to connect a GitHub account, then you can publish here.</div>
            ) : (
              <>
                <div className="row" style={{ flexWrap: 'wrap' }}>
                  <input className="input" style={{ width: 'auto', flex: 1 }} placeholder="repository name" value={repo} onChange={(e) => setRepo(e.target.value)} />
                  <label className="row" style={{ fontSize: '.82rem' }}><input type="checkbox" checked={priv} onChange={(e) => setPriv(e.target.checked)} /> private</label>
                </div>
                <button className="btn primary" disabled={busy === 'publish'} onClick={publishNow}>{busy === 'publish' ? 'publishing…' : (pub.html_url ? '⤴️ Push update to GitHub' : '🚀 Publish to GitHub')}</button>
              </>
            )}
          </div>

          {pub.html_url && (
            <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
              <div className="between"><b style={{ fontSize: '.9rem' }}>Release</b>
                {pub.version && <span className="chip" style={{ color: 'var(--good)' }}>{pub.version}</span>}</div>
              <a className="chip" href={pub.html_url} target="_blank" rel="noreferrer">📦 {pub.repo} ↗</a>
              <div className="row">
                <input className="input" style={{ width: 'auto' }} value={version} onChange={(e) => setVersion(e.target.value)} />
                <button className="btn" disabled={busy === 'release'} onClick={releaseNow}>{busy === 'release' ? 'releasing…' : '🏷️ Tag a release'}</button>
              </div>
              {pub.release_url && <a className="chip" href={pub.release_url} target="_blank" rel="noreferrer">latest release ↗</a>}
            </div>
          )}

          {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
          {msg && <div style={{ color: 'var(--good)', fontSize: '.85rem' }}>{msg}</div>}
          <div className="muted" style={{ fontSize: '.72rem' }}>The app you built is yours. Publishing pushes your project's files to a repository you own.</div>
        </>
      )}
    </div>
  )
}

