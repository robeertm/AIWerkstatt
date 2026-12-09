import { useCallback, useEffect, useState } from 'react'
import type { Provider, Project } from '../types'
import * as api from '../api'
import QuotaCard from '../QuotaCard'
import { emptyProjectsText } from '../friendly'
import { FlowCard } from '../pool/Flow'
import { PoolStrip } from '../pool/Pool'
import { ImportProject } from '../dialogs/ImportProject'

import { ErrMsg, Working } from '../ui'
import { t } from '../i18n'
import { useGuest } from '../security/role'

// ---------- Gallery ----------
export function Gallery({ onOpen, onOpenThread, isAdmin, perAccountQuota = false }: { perAccountQuota?: boolean; onOpen: (id: string) => void; onOpenThread: (tid: number) => void; isAdmin: boolean }) {
  const guest = useGuest()
  const [projects, setProjects] = useState<Project[]>([])
  const [providers, setProviders] = useState<Provider[]>([])
  const [creating, setCreating] = useState(false)
  const [importing, setImporting] = useState(false)
  const [name, setName] = useState(''); const [emoji, setEmoji] = useState('✨'); const [idea, setIdea] = useState('')
  const [provider, setProvider] = useState('demo'); const [model, setModel] = useState(''); const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => {
    api.getProjects().then((r) => setProjects(r.projects)).catch(() => {})
    if (!guest) api.getProviders().then((r) => setProviders(r.providers)).catch(() => {})
  }, [guest])
  useEffect(() => {
    load(); const timer = setInterval(load, 6000); return () => clearInterval(timer)
  }, [load])
  // Default the new-project provider to a connected one — never a hidden demo.
  useEffect(() => {
    if (!providers.length) return
    const visible = providers.filter((p) => p.id !== 'demo' || p.available)
    if (!visible.some((p) => p.id === provider && p.connected)) {
      const best = visible.find((p) => p.connected) || visible[0]
      if (best && best.id !== provider) setProvider(best.id)
    }
  }, [providers, provider])
  // Keep the model valid for the chosen provider: default to its default model
  // (users can switch to 🤖 Auto or a specific model right here before creating).
  useEffect(() => {
    const spec = providers.find((p) => p.id === provider)
    if (spec && !spec.models.some((m) => m.id === model)) setModel(spec.default_model || '')
  }, [provider, providers, model])
  const create = async () => {
    if (!name.trim()) return; setBusy(true); setErr(null)
    try { const r = await api.createProject({ name: name.trim(), emoji, desc: '', idea: idea.trim(), provider, model }); setCreating(false); setName(''); setIdea(''); onOpen(r.project.id) }
    catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <div className="wrap fadein">
      {isAdmin && <PoolStrip names={Object.fromEntries(projects.map((p) => [p.id, p.name]))} />}
      {isAdmin && (perAccountQuota
        ? <div className="card pad quotacard row" style={{ marginBottom: '1.2rem', flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: '.6rem' }} data-testid="quota-moved">
            <span style={{ flex: '1 1 16rem' }}>📈 {t('quotaAcc.moved')}</span>
            <a className="btn linkbtn" href="#/company/quota">{t('quotaAcc.link')}</a>
          </div>
        : <QuotaCard />)}
      {isAdmin && <FlowCard names={Object.fromEntries(projects.map((p) => [p.id, p.name]))} onOpenThread={onOpenThread} />}
      {!guest && (
        <div className="newrow">
          <button className="btn primary" onClick={() => setCreating((v) => !v)}>➕ {t('gallery.newProject')}</button>
          <button className="btn" onClick={() => setImporting(true)} data-testid="import-open">📥 {t('gallery.importProject')}</button>
        </div>
      )}
      {importing && !guest && (
        <ImportProject providers={providers} provider={provider} isAdmin={isAdmin} onClose={() => setImporting(false)}
          onOpen={(id) => { setImporting(false); onOpen(id) }} onDone={load} />
      )}
      {creating && !guest && (
        <div className="card pad stack" style={{ marginBottom: '1.2rem' }}>
          <div className="row">
            <input className="input" style={{ width: '4rem', textAlign: 'center' }} value={emoji} maxLength={2} onChange={(e) => setEmoji(e.target.value)} />
            <input className="input" placeholder={t('gallery.projectName')} value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <select className="input" value={provider} onChange={(e) => setProvider(e.target.value)}>
            {providers.filter((p) => p.id !== 'demo' || p.available)
              .map((p) => <option key={p.id} value={p.id} disabled={!p.connected}>{p.connected ? p.label : t('gallery.connectFirst', { label: p.label })}</option>)}
          </select>
          {/* Model — including 🤖 Auto — right at creation. Hidden for the demo (single builder). */}
          {(() => {
            const spec = providers.find((p) => p.id === provider)
            if (!spec || spec.models.length <= 1) return null
            return (
              <>
                <select className="input" value={model} onChange={(e) => setModel(e.target.value)}>
                  {spec.models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
                </select>
                {model === 'auto' && (
                  <div className="muted" style={{ fontSize: '.72rem', marginTop: '-.3rem' }}>
                    🤖 {t('gallery.autoHint')}
                  </div>
                )}
              </>
            )
          })()}
          <textarea className="area" rows={3} placeholder={t('gallery.ideaPlaceholder')} value={idea} onChange={(e) => setIdea(e.target.value)} />
          {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
          <div className="row"><button className="btn primary" disabled={busy || !name.trim()} onClick={create}>{busy ? t('gallery.creating') : t('gallery.create')}</button>
            <button className="btn ghost" onClick={() => setCreating(false)}>{t('gallery.cancel')}</button></div>
        </div>
      )}
      {projects.length === 0 && <div className="card pad muted" style={{ textAlign: 'center' }}>🎈 <ErrMsg text={emptyProjectsText(guest)} /></div>}
      <div className="grid">
        {projects.map((p) => (
          <button key={p.id} className="card pad proj" style={{ borderColor: `${p.accent}44` }} onClick={() => onOpen(p.id)}>
            <div className="top"><span className="emoji">{p.emoji}</span>
              <div style={{ flex: 1 }}><div style={{ fontWeight: 800 }}>{p.name}</div><div className="muted" style={{ fontSize: '.8rem' }}>{p.descr || '—'}</div></div>
              {!!p.unread && <span className="badge" title={t('gallery.newReplies')}>{p.unread}</span>}</div>
            <div className="row" style={{ marginTop: '.7rem', fontSize: '.78rem' }}>
              {p.active ? <span className="chip" style={{ color: 'var(--warn)' }}><Working color="var(--warn)" /> {t('gallery.working')}</span>
                : p.live_ready ? <span className="chip" style={{ color: 'var(--good)' }}>● {t('gallery.live')}</span> : <span className="chip muted">{t('gallery.new')}</span>}
              <span className="muted">· {t('gallery.taskCount', { n: p.threads || 0 })}</span>
            </div>
          </button>
        ))}
      </div>
    </div>
  )
}

