import { useEffect, useState } from 'react'
import type { Provider, Project, ThreadSummary, PublishStatus, MachineChoice } from '../types'
import * as api from '../api'
import { FileBrowser } from '../dialogs/FileBrowser'
import { LiveLink } from '../project/Live'
import { ActivityStrip, PublishPanel, VaultPanel } from '../project/Panels'
import { ErrMsg, OriginBadge, Pill, relTime } from '../ui'
import { t } from '../i18n'
import { useGuest } from '../security/role'
import { defaultFolder, stateName } from '../machines'

// ---------- Project view ----------
export function ProjectView({ id, isAdmin, onBack, onOpenThread }: { id: string; isAdmin: boolean; onBack: () => void; onOpenThread: (tid: number) => void }) {
  const guest = useGuest()
  const [project, setProject] = useState<Project | null>(null)
  const [threads, setThreads] = useState<ThreadSummary[]>([])
  const [providers, setProviders] = useState<Provider[]>([])
  const [title, setTitle] = useState(''); const [body, setBody] = useState(''); const [composing, setComposing] = useState(false)
  const [taskModel, setTaskModel] = useState('')   // '' = as the project setting
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null); const [files, setFiles] = useState(false)
  const [pub, setPub] = useState<PublishStatus>({})
  const [choices, setChoices] = useState<MachineChoice[]>([])
  const [taskMachine, setTaskMachine] = useState('')   // '' = no machine
  const [taskFolder, setTaskFolder] = useState('')
  useEffect(() => {
    let alive = true; let timer: ReturnType<typeof setTimeout>
    const tick = () => api.getProject(id).then((d) => { if (!alive) return; setProject(d.project); setThreads(d.threads); setPub(d.publish || {}); const busyP = !d.project.live_ready || d.threads.some((th) => th.status === 'working' || th.status === 'queued'); timer = setTimeout(tick, busyP ? 3500 : 10000) }).catch(() => { timer = setTimeout(tick, 10000) })
    tick(); return () => { alive = false; clearTimeout(timer) }
  }, [id])
  useEffect(() => { if (!guest) api.getProviders().then((r) => setProviders(r.providers)).catch(() => {}) }, [guest])
  useEffect(() => { if (!guest) api.machineChoices(id).then((r) => setChoices(r.machines)).catch(() => setChoices([])) }, [id, guest])
  const chosen = choices.find((c) => c.id === taskMachine)
  const pickMachine = (mid: string) => { setTaskMachine(mid); setTaskFolder(defaultFolder(choices.find((c) => c.id === mid))) }
  const submit = async () => {
    if (!title.trim() || !body.trim()) return; setBusy(true); setErr(null)
    try { const r = await api.createThread(id, title.trim(), body.trim(), isAdmin ? (taskModel || undefined) : undefined, chosen ? chosen.id : undefined, chosen ? taskFolder.trim() || undefined : undefined); setTitle(''); setBody(''); setTaskModel(''); setTaskMachine(''); setTaskFolder(''); setComposing(false); onOpenThread(r.id) }
    catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const changeSettings = async (provider: string, model: string, effort: string) => {
    try { const r = await api.setProjectSettings(id, provider, model, effort); setProject(r.project) } catch (e) { alert(String((e as Error).message)) }
  }
  const changeReading = async (v: 'default' | 'on' | 'off') => {
    try { const r = await api.setReadingProof(id, v); setProject(r.project) } catch (e) { alert(String((e as Error).message)) }
  }
  const del = async () => {
    if (!project || !confirm(t('project.deleteConfirm', { name: project.name }))) return
    try { await api.deleteProject(id); onBack() } catch (e) { setErr(String((e as Error).message)) }
  }
  if (!project) return <div className="wrap"><div className="muted pad">{err ? <ErrMsg text={err} /> : t('project.loading')}</div></div>
  const active = threads.some((th) => th.status === 'working' || th.status === 'queued')
  const spec = providers.find((p) => p.id === project.provider)
  const taskModels = (spec?.models || []).filter((m) => m.id !== 'auto')
  return (
    <div className="wrap fadein">
      <button className="chip" onClick={onBack}>← {t('project.allProjects')}</button>
      <div className="card pad" style={{ margin: '.8rem 0 1.2rem', borderColor: `${project.accent}55` }}>
        <div className="between">
          <div className="row"><span className="emoji">{project.emoji}</span>
            <div><div style={{ fontWeight: 800, fontSize: '1.2rem' }}>{project.name}</div>
              <div className="muted" style={{ fontSize: '.85rem' }}>{project.descr}</div></div></div>
          <LiveLink project={project} building={active || !project.live_ready} />
        </div>
      </div>

      <ActivityStrip id={id} />

      {!guest && <VaultPanel id={id} />}

      {!guest && (isAdmin || project.mine) && (
        <div className="card pad stack" style={{ marginBottom: '1rem' }}>
          <div className="row" style={{ flexWrap: 'wrap' }} data-layout-ok="the files button sits at the right edge of the settings row on purpose (flex spacer)">
            <label className="lbl">{t('project.provider')}</label>
            <select className="input sel-auto" value={project.provider}
              onChange={(e) => { const p = providers.find((x) => x.id === e.target.value); changeSettings(e.target.value, p?.default_model || '', '') }}>
              {providers.filter((p) => p.id !== 'demo' || p.available || p.id === project.provider)
                .map((p) => <option key={p.id} value={p.id} disabled={!p.connected}>{p.connected ? p.label : t('project.notConnected', { label: p.label })}</option>)}
            </select>
            {spec && spec.models.length > 1 && (
              <>
                <label className="lbl">{t('project.model')}</label>
                <select className="input sel-auto" value={project.model} onChange={(e) => changeSettings(project.provider, e.target.value, project.effort)}>
                  {spec.models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
                </select>
              </>
            )}
            {/* On 🤖 Auto the AI picks the intensity per task → hide the effort control. */}
            {spec && spec.efforts.length > 0 && project.model !== 'auto' && (
              <select className="input sel-auto" value={project.effort} onChange={(e) => changeSettings(project.provider, project.model, e.target.value)}>
                <option value="">{t('project.defaultEffort')}</option>
                {spec.efforts.map((x) => <option key={x} value={x}>{x}</option>)}
              </select>
            )}
            <div className="spacer" />
            <button className="chip" onClick={() => setFiles(true)}>📁 {t('project.files')}</button>
          </div>
          {project.reading_proof_setting && (
            <div className="row" style={{ flexWrap: 'wrap' }}>
              <label className="lbl" htmlFor="reading-proof">{t('project.readingProof')}</label>
              <select id="reading-proof" className="input sel-auto" value={project.reading_proof || 'default'}
                onChange={(e) => changeReading(e.target.value as 'default' | 'on' | 'off')}>
                <option value="default">{t('project.readingProofDefault')}</option>
                <option value="on">{t('project.readingProofOn')}</option>
                <option value="off">{t('project.readingProofOff')}</option>
              </select>
              <span className="muted" style={{ fontSize: '.72rem' }}>{t('project.readingProofHint')}</span>
            </div>
          )}
          {project.model === 'auto' && (
            <div className="muted" style={{ fontSize: '.72rem' }}>
              🤖 <b>{t('project.autoLabel')}</b> {t('project.autoText')}
            </div>
          )}
        </div>
      )}

      {guest ? null : !composing
        ? <button className="btn primary" style={{ width: '100%', padding: '.9rem' }} onClick={() => setComposing(true)}>✏️ {t('project.newTask')}</button>
        : (
          <div className="card pad stack">
            <input className="input" placeholder={t('project.titlePlaceholder')} value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} />
            <textarea className="area" rows={4} placeholder={t('project.bodyPlaceholder')} value={body} onChange={(e) => setBody(e.target.value)} />
            {isAdmin && taskModels.length > 1 && (
              <label className="row" style={{ gap: '.5rem', alignItems: 'center' }}>
                <span className="muted" style={{ fontSize: '.85rem' }}>{t('project.model')}</span>
                <select className="input" style={{ flex: 1, minWidth: 0 }} value={taskModel} onChange={(e) => setTaskModel(e.target.value)}>
                  <option value="">{t('project.asProjectSetting')}</option>
                  {taskModels.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
                </select>
              </label>
            )}
            {choices.length > 0 && (
              <div className="stack" style={{ gap: '.5rem' }} data-machine-picker>
                <label className="row" style={{ gap: '.5rem', alignItems: 'center' }}>
                  <span className="muted" style={{ fontSize: '.85rem' }}>{t('machines.taskMachine')}</span>
                  <select className="input" style={{ flex: 1, minWidth: 0 }} value={taskMachine} onChange={(e) => pickMachine(e.target.value)}>
                    <option value="">{t('machines.taskNone')}</option>
                    {choices.map((c) => <option key={c.id} value={c.id}>{c.state === 'ready' ? c.name : `${c.name} (${t(`machines.state.${stateName(c.state)}`)})`}</option>)}
                  </select>
                </label>
                {chosen && (
                  <>
                    <label className="row" style={{ gap: '.5rem', alignItems: 'center' }}>
                      <span className="muted" style={{ fontSize: '.85rem' }}>{t('machines.taskFolder')}</span>
                      <input className="input" style={{ flex: 1, minWidth: 0 }} value={taskFolder} spellCheck={false} autoCapitalize="off" onChange={(e) => setTaskFolder(e.target.value)} placeholder={t('machines.taskFolderPlaceholder')} />
                    </label>
                    <span className="muted" style={{ fontSize: '.78rem' }}>{t('machines.taskHint', { level: t(`machines.level.${chosen.level}`) })}</span>
                  </>
                )}
              </div>
            )}
            {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
            <div className="row">
              <button className="btn primary" disabled={busy || !title.trim() || !body.trim()} onClick={submit}>{busy ? t('project.sending') : `🚀 ${t('project.sendTask')}`}</button>
              <button className="btn ghost" onClick={() => setComposing(false)}>{t('project.cancel')}</button>
            </div>
          </div>
        )}

      <div className="between" style={{ margin: '1.4rem 0 .6rem' }}><b className="muted">{t('project.tasks')}</b></div>
      {threads.length === 0 && <div className="card pad muted" style={{ textAlign: 'center' }}>{guest ? t('project.noTasksGuest') : t('project.noTasks')} 🎈</div>}
      <div className="stack">
        {threads.map((th) => (
          <button key={th.id} className="card pad proj" onClick={() => onOpenThread(th.id)}>
            <div className="between"><b>{th.title}</b>
              <span className="row">{!!th.unread && <span className="badge">{th.unread}</span>}<Pill status={th.status} /></span></div>
            {th.snippet && <div className="muted" style={{ fontSize: '.88rem', marginTop: '.2rem' }}>{th.snippet}</div>}
            <div className="row muted" style={{ fontSize: '.75rem', marginTop: '.4rem', gap: '.5rem' }}>
              <span>{relTime(th.created_at)}</span><OriginBadge origin={th.origin} /></div>
          </button>
        ))}
      </div>

      {!guest && (isAdmin || project.mine) && <PublishPanel id={id} initial={pub} isAdmin={isAdmin} />}

      {!guest && (isAdmin || project.mine) && (
        <div style={{ textAlign: 'center', marginTop: '2.5rem' }}>
          <button className="btn danger" onClick={del}>🗑️ {t('project.deleteProject')}</button>
        </div>
      )}
      {files && !guest && <FileBrowser id={id} name={project.name} onClose={() => setFiles(false)} />}
    </div>
  )
}

