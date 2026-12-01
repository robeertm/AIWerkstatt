import { useCallback, useEffect, useState } from 'react'
import type { Project, GithubStatus, ActivityItem, ScanResult, PublishStatus } from '../types'
import * as api from '../api'

import { ErrMsg, STATUS, statusLabel, Working } from '../ui'
import { t } from '../i18n'

// ---------- Live activity strip (project view) ----------
export function ActivityStrip({ id }: { id: string }) {
  const [items, setItems] = useState<ActivityItem[]>([])
  useEffect(() => {
    let alive = true
    const f = () => api.getActivity(id).then((r) => { if (alive) setItems(r.activity) }).catch(() => {})
    f(); const iv = setInterval(f, 3000); return () => { alive = false; clearInterval(iv) }
  }, [id])
  const live = items.filter((i) => i.status === 'working' || i.status === 'queued' || i.session?.alive)
  if (live.length === 0) return null
  return (
    <div className="card pad stack" style={{ marginBottom: '1rem', borderColor: '#fbbf2455', gap: '.4rem' }}>
      <div className="row" style={{ fontSize: '.8rem' }}><Working color="var(--warn)" /><b style={{ color: 'var(--warn)' }}>{t('panels.liveNow')}</b></div>
      {live.map((i) => (
        <div key={i.thread_id} className="between" style={{ fontSize: '.82rem' }}>
          <span className="row"><b>{i.title}</b>
            {i.session?.alive && <span className="muted">· {t('panels.context', { pct: i.session.ctx_pct })}</span>}</span>
          <span className="muted ticker">{i.last ? i.last.text : (STATUS[i.status] ? statusLabel(i.status) : '')}</span>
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
    f(); const iv = setInterval(f, 5000); return () => { alive = false; clearInterval(iv) }
  }, [open, id])
  const files = data?.files || []
  const cur = files[Math.min(sel, Math.max(0, files.length - 1))]
  return (
    <div className="card pad stack" style={{ marginBottom: '1rem', gap: '.5rem' }}>
      <button type="button" className="row between kbhead" onClick={() => setOpen((v) => !v)}
              style={{ background: 'none', border: 0, cursor: 'pointer', width: '100%', textAlign: 'left' }}>
        <span className="row" style={{ gap: '.4rem' }}><span>{open ? '▾' : '▸'}</span>
          <b style={{ fontSize: '.9rem', whiteSpace: 'nowrap' }}>📚 {t('panels.knowledge')}</b>
          <span className="muted kbhint" style={{ fontSize: '.74rem' }}>· {t('panels.knowledgeHint')}</span></span>
        {files.length > 0 && <span className="chip">{t('panels.fileCount', { n: files.length })}</span>}
      </button>
      {open && (
        files.length === 0 ? (
          <div className="muted" style={{ fontSize: '.78rem' }}>
            {t('panels.knowledgeEmpty')}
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
  const publishNow = wrap('publish', async () => { const r = await api.publishProject(id, repo.trim(), priv); setPub(r.status); setMsg(t('panels.msgPublished', { url: r.html_url })) })
  const releaseNow = wrap('release', async () => { const r = await api.releaseProject(id, version.trim(), ''); setPub(r.status); setMsg(t('panels.msgReleased', { tag: r.tag })) })
  return (
    <div className="card pad stack" style={{ marginTop: '1.4rem' }}>
      <button className="between" style={{ background: 'transparent', border: 0, color: 'var(--text)', cursor: 'pointer', font: 'inherit', width: '100%', padding: 0 }} onClick={() => setOpen((v) => !v)}>
        <b>🌐 {t('panels.publishTitle')}</b>
        <span className="chip muted">{pub.html_url ? t('panels.publishedChip', { visibility: pub.visibility || '' }) : (open ? t('panels.hide') : t('panels.open'))}</span>
      </button>
      {open && (
        <>
          <div className="muted" style={{ fontSize: '.82rem' }}>{t('panels.publishIntro')}</div>

          <div className="row" style={{ flexWrap: 'wrap' }}>
            <button className="btn" disabled={busy === 'scan'} onClick={doScan}>{busy === 'scan' ? t('panels.scanning') : `🔍 ${t('panels.scanForSecrets')}`}</button>
            <a className="btn ghost" href={api.exportUrl(id)}>⬇️ {t('panels.downloadZip')}</a>
          </div>
          {scan && (
            <div className="card pad" style={{ background: 'var(--surface-2)', fontSize: '.82rem' }}>
              {scan.blocking === 0
                ? <span style={{ color: 'var(--good)' }}>✓ {scan.review ? t('panels.scanCleanReview', { n: scan.review }) : t('panels.scanClean')}</span>
                : <span style={{ color: 'var(--bad)' }}>✕ {t('panels.scanBlocking', { n: scan.blocking })}</span>}
              {scan.findings.slice(0, 6).map((f, i) => (
                <div key={i} className="muted" style={{ marginTop: '.2rem' }}>{f.severity === 'block' ? '🔴' : '🟡'} {f.file}:{f.line} · {f.rule}</div>
              ))}
            </div>
          )}

          <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
            <div className="between"><b style={{ fontSize: '.9rem' }}>GitHub</b>
              <span className="chip" style={{ color: gh?.connected ? 'var(--good)' : 'var(--muted)' }}>{gh?.connected ? `● ${gh.login}` : `○ ${t('panels.notConnected')}`}</span></div>
            {!gh?.connected ? (
              isAdmin ? (
                <>
                  <input className="input" type="password" placeholder={t('panels.tokenPlaceholder')} value={token} onChange={(e) => setToken(e.target.value)} />
                  <div className="row">
                    <button className="btn primary" disabled={busy === 'gh' || token.length < 20} onClick={connect}>{busy === 'gh' ? t('panels.connecting') : t('panels.connectGithub')}</button>
                    <a className="chip" href="https://github.com/settings/tokens/new?scopes=repo&description=AIWerkstatt" target="_blank" rel="noreferrer">{t('panels.createToken')} ↗</a>
                  </div>
                </>
              ) : <div className="muted" style={{ fontSize: '.82rem' }}>{t('panels.askAdmin')}</div>
            ) : (
              <>
                <div className="row" style={{ flexWrap: 'wrap' }}>
                  <input className="input" style={{ width: 'auto', flex: 1 }} placeholder={t('panels.repoPlaceholder')} value={repo} onChange={(e) => setRepo(e.target.value)} />
                  <label className="row" style={{ fontSize: '.82rem' }}><input type="checkbox" checked={priv} onChange={(e) => setPriv(e.target.checked)} /> {t('panels.private')}</label>
                </div>
                <button className="btn primary" disabled={busy === 'publish'} onClick={publishNow}>{busy === 'publish' ? t('panels.publishing') : (pub.html_url ? `⤴️ ${t('panels.pushUpdate')}` : `🚀 ${t('panels.publishToGithub')}`)}</button>
              </>
            )}
          </div>

          {pub.html_url && (
            <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
              <div className="between"><b style={{ fontSize: '.9rem' }}>{t('panels.release')}</b>
                {pub.version && <span className="chip" style={{ color: 'var(--good)' }}>{pub.version}</span>}</div>
              <a className="chip" href={pub.html_url} target="_blank" rel="noreferrer">📦 {pub.repo} ↗</a>
              <div className="row">
                <input className="input" style={{ width: 'auto' }} value={version} onChange={(e) => setVersion(e.target.value)} />
                <button className="btn" disabled={busy === 'release'} onClick={releaseNow}>{busy === 'release' ? t('panels.releasing') : `🏷️ ${t('panels.tagRelease')}`}</button>
              </div>
              {pub.release_url && <a className="chip" href={pub.release_url} target="_blank" rel="noreferrer">{t('panels.latestRelease')} ↗</a>}
            </div>
          )}

          {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
          {msg && <div style={{ color: 'var(--good)', fontSize: '.85rem' }}>{msg}</div>}
          <div className="muted" style={{ fontSize: '.72rem' }}>{t('panels.ownership')}</div>
        </>
      )}
    </div>
  )
}

