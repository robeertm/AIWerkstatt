import { useEffect, useState } from 'react'
import type { Provider, Project, ThreadSummary, PublishStatus } from '../types'
import * as api from '../api'
import { FileBrowser } from '../dialogs/FileBrowser'
import { LiveLink } from '../project/Live'
import { ActivityStrip, PublishPanel, VaultPanel } from '../project/Panels'
import { ErrMsg, OriginBadge, Pill, relTime } from '../ui'

// ---------- Project view ----------
export function ProjectView({ id, isAdmin, onBack, onOpenThread }: { id: string; isAdmin: boolean; onBack: () => void; onOpenThread: (tid: number) => void }) {
  const [project, setProject] = useState<Project | null>(null)
  const [threads, setThreads] = useState<ThreadSummary[]>([])
  const [providers, setProviders] = useState<Provider[]>([])
  const [title, setTitle] = useState(''); const [body, setBody] = useState(''); const [composing, setComposing] = useState(false)
  const [taskModel, setTaskModel] = useState('')   // '' = as the project setting
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null); const [files, setFiles] = useState(false)
  const [pub, setPub] = useState<PublishStatus>({})
  useEffect(() => {
    let alive = true; let timer: ReturnType<typeof setTimeout>
    const tick = () => api.getProject(id).then((d) => { if (!alive) return; setProject(d.project); setThreads(d.threads); setPub(d.publish || {}); const busyP = !d.project.live_ready || d.threads.some((t) => t.status === 'working' || t.status === 'queued'); timer = setTimeout(tick, busyP ? 3500 : 10000) }).catch(() => { timer = setTimeout(tick, 10000) })
    tick(); return () => { alive = false; clearTimeout(timer) }
  }, [id])
  useEffect(() => { api.getProviders().then((r) => setProviders(r.providers)).catch(() => {}) }, [])
  const submit = async () => {
    if (!title.trim() || !body.trim()) return; setBusy(true); setErr(null)
    try { const r = await api.createThread(id, title.trim(), body.trim(), isAdmin ? (taskModel || undefined) : undefined); setTitle(''); setBody(''); setTaskModel(''); setComposing(false); onOpenThread(r.id) }
    catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const changeSettings = async (provider: string, model: string, effort: string) => {
    try { const r = await api.setProjectSettings(id, provider, model, effort); setProject(r.project) } catch (e) { alert(String((e as Error).message)) }
  }
  const del = async () => {
    if (!project || !confirm(`Delete “${project.name}” and its live app?`)) return
    try { await api.deleteProject(id); onBack() } catch (e) { setErr(String((e as Error).message)) }
  }
  if (!project) return <div className="wrap"><div className="muted pad">{err ? <ErrMsg text={err} /> : 'Loading…'}</div></div>
  const active = threads.some((t) => t.status === 'working' || t.status === 'queued')
  const spec = providers.find((p) => p.id === project.provider)
  const taskModels = (spec?.models || []).filter((m) => m.id !== 'auto')
  return (
    <div className="wrap fadein">
      <button className="chip" onClick={onBack}>← all projects</button>
      <div className="card pad" style={{ margin: '.8rem 0 1.2rem', borderColor: `${project.accent}55` }}>
        <div className="between">
          <div className="row"><span className="emoji">{project.emoji}</span>
            <div><div style={{ fontWeight: 800, fontSize: '1.2rem' }}>{project.name}</div>
              <div className="muted" style={{ fontSize: '.85rem' }}>{project.descr}</div></div></div>
          <LiveLink project={project} building={active || !project.live_ready} />
        </div>
      </div>

      <ActivityStrip id={id} />

      <VaultPanel id={id} />

      {(isAdmin || project.mine) && (
        <div className="card pad stack" style={{ marginBottom: '1rem' }}>
          <div className="row" style={{ flexWrap: 'wrap' }}>
            <label className="lbl">Provider</label>
            <select className="input sel-auto" value={project.provider}
              onChange={(e) => { const p = providers.find((x) => x.id === e.target.value); changeSettings(e.target.value, p?.default_model || '', '') }}>
              {providers.filter((p) => p.id !== 'demo' || p.available || p.id === project.provider)
                .map((p) => <option key={p.id} value={p.id} disabled={!p.connected}>{p.label}{p.connected ? '' : ' (not connected)'}</option>)}
            </select>
            {spec && spec.models.length > 1 && (
              <>
                <label className="lbl">Model</label>
                <select className="input sel-auto" value={project.model} onChange={(e) => changeSettings(project.provider, e.target.value, project.effort)}>
                  {spec.models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
                </select>
              </>
            )}
            {/* On 🤖 Auto the AI picks the intensity per task → hide the effort control. */}
            {spec && spec.efforts.length > 0 && project.model !== 'auto' && (
              <select className="input sel-auto" value={project.effort} onChange={(e) => changeSettings(project.provider, project.model, e.target.value)}>
                <option value="">default effort</option>
                {spec.efforts.map((x) => <option key={x} value={x}>{x}</option>)}
              </select>
            )}
            <div className="spacer" />
            <button className="chip" onClick={() => setFiles(true)}>📁 Files</button>
          </div>
          {project.model === 'auto' && (
            <div className="muted" style={{ fontSize: '.72rem' }}>
              🤖 <b>Auto:</b> the AI picks model + intensity for every task — cheap models for small
              tweaks, the strongest for hard work. You can see each choice (and why) in the live
              “what the agent is doing” view; overall usage in the workshop overview.
            </div>
          )}
        </div>
      )}

      {!composing
        ? <button className="btn primary" style={{ width: '100%', padding: '.9rem' }} onClick={() => setComposing(true)}>✏️ New task</button>
        : (
          <div className="card pad stack">
            <input className="input" placeholder="Short title (e.g. “a habit tracker”)" value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} />
            <textarea className="area" rows={4} placeholder="Describe what you'd like, in plain words…" value={body} onChange={(e) => setBody(e.target.value)} />
            {isAdmin && taskModels.length > 1 && (
              <label className="row" style={{ gap: '.5rem', alignItems: 'center' }}>
                <span className="muted" style={{ fontSize: '.85rem' }}>Model</span>
                <select className="input" style={{ flex: 1, minWidth: 0 }} value={taskModel} onChange={(e) => setTaskModel(e.target.value)}>
                  <option value="">as project setting</option>
                  {taskModels.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
                </select>
              </label>
            )}
            {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
            <div className="row">
              <button className="btn primary" disabled={busy || !title.trim() || !body.trim()} onClick={submit}>{busy ? 'sending…' : '🚀 Send task'}</button>
              <button className="btn ghost" onClick={() => setComposing(false)}>Cancel</button>
            </div>
          </div>
        )}

      <div className="between" style={{ margin: '1.4rem 0 .6rem' }}><b className="muted">Tasks</b></div>
      {threads.length === 0 && <div className="card pad muted" style={{ textAlign: 'center' }}>No tasks yet — send the first one. 🎈</div>}
      <div className="stack">
        {threads.map((t) => (
          <button key={t.id} className="card pad proj" onClick={() => onOpenThread(t.id)}>
            <div className="between"><b>{t.title}</b>
              <span className="row">{!!t.unread && <span className="badge">{t.unread}</span>}<Pill status={t.status} /></span></div>
            {t.snippet && <div className="muted" style={{ fontSize: '.88rem', marginTop: '.2rem' }}>{t.snippet}</div>}
            <div className="row muted" style={{ fontSize: '.75rem', marginTop: '.4rem', gap: '.5rem' }}>
              <span>{relTime(t.created_at)}</span><OriginBadge origin={t.origin} /></div>
          </button>
        ))}
      </div>

      {(isAdmin || project.mine) && <PublishPanel id={id} initial={pub} isAdmin={isAdmin} />}

      {(isAdmin || project.mine) && (
        <div style={{ textAlign: 'center', marginTop: '2.5rem' }}>
          <button className="btn danger" onClick={del}>🗑️ Delete this project</button>
        </div>
      )}
      {files && <FileBrowser id={id} name={project.name} onClose={() => setFiles(false)} />}
    </div>
  )
}

