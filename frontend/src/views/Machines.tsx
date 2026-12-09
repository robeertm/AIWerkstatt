import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../api'
import type { AuditLine, Machine, MachineKind, MachineLevel, MachinePairing, MachineSystem, Project } from '../types'
import { ErrMsg, NoAccessPage } from '../ui'
import { t, fmtDateTime, fmtNum, fmtClock } from '../i18n'
import { Overlay } from '../overlay/Overlay'
import {
  ALL_PROJECTS, KINDS, KIND_ICON, LEVELS, SYSTEMS, addRow, addressText, auditTime, createBody, downloadLink, draftProblem,
  freeProjects, grantsBody, guessSystem, levelsUpTo, oneLiner, originIsLocal, pairingOver, parseActor, removedOnMachine,
  resultColor, resultName, rowProblem, rowsFromGrants, setRowLevel, stateColor, stateName, type Draft, type GrantRow,
} from '../machines'

const when = (iso: string | null | undefined) => (iso ? fmtDateTime(iso) : t('machines.never'))
const projectName = (projects: Project[], id: string) => (id === ALL_PROJECTS ? t('machines.allProjects') : projects.find((p) => p.id === id)?.name ?? t('machines.unknownProject'))

function StateChip({ state }: { state: string }) {
  return <span className="chip nowrap" style={{ color: stateColor(state) }} data-state={state}><span aria-hidden>●</span> {t(`machines.state.${stateName(state)}`)}</span>
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="mach-field"><span>{label}</span>{children}</label>
}

/** Copy to the clipboard; plain-HTTP pages have no clipboard API, so fall back to a hidden selection. */
async function copyText(text: string): Promise<boolean> {
  try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true } } catch { /* fall through */ }
  const ta = document.createElement('textarea')
  ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0'
  document.body.appendChild(ta); ta.select()
  let ok = false
  try { ok = document.execCommand('copy') } catch { ok = false }
  document.body.removeChild(ta)
  return ok
}

function LevelCards({ value, onChange, name, allowed = LEVELS }: { value: MachineLevel; onChange: (l: MachineLevel) => void; name: string; allowed?: MachineLevel[] }) {
  return (
    <div className="mach-opts" role="radiogroup" aria-label={t('machines.level')}>
      {allowed.map((l) => (
        <label key={l} className={`mach-opt${value === l ? ' on' : ''}`} data-level={l}>
          <input type="radio" name={name} checked={value === l} onChange={() => onChange(l)} />
          <span className="stack" style={{ gap: '.2rem' }}>
            <b>{t(`machines.level.${l}`)}</b>
            <span className="muted">{t(`machines.levelNote.${l}`)}</span>
          </span>
        </label>
      ))}
    </div>
  )
}

/** Step 2 of "Add machine" and the "New pairing link" of the detail view: download, one line, reply field, live status. */
function PairingBlock({ machine, pairing, onMachine }: { machine: Machine; pairing: MachinePairing; onMachine: (m: Machine) => void }) {
  const [system, setSystem] = useState<MachineSystem>(machine.system)
  const [now, setNow] = useState(Date.now())
  const [deadline] = useState(() => Date.now() + pairing.code_expires_in * 1000)
  const [copied, setCopied] = useState(false)
  const [reply, setReply] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [startPaired] = useState(machine.paired_at)
  const id = machine.id
  const state = machine.state
  // a first pairing ends when the machine left 'pairing'; pairing again ends when the machine paired anew
  const over = state === 'revoked' || (pairingOver(state) && machine.paired_at !== startPaired)
  useEffect(() => {
    if (over) return
    const iv = setInterval(() => {
      setNow(Date.now())
      api.getMachine(id).then((r) => onMachine(r.machine)).catch(() => { /* keep polling */ })
    }, 3000)
    return () => clearInterval(iv)
  }, [id, over, onMachine])
  const line = oneLiner(pairing, system)
  const left = Math.max(0, Math.round((deadline - now) / 1000))
  const expired = !over && left === 0
  const sendReply = async () => {
    if (!reply.trim()) return
    setBusy(true); setErr(null)
    try { const r = await api.machineReply(id, reply.trim()); onMachine(r.machine); setReply('') } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <div className="stack" data-step="pairing">
      <div className="mach-sys" role="group" aria-label={t('machines.system')}>
        {SYSTEMS.map((s) => (
          <button key={s} type="button" className={`chip${system === s ? ' mach-on' : ''}`} aria-pressed={system === s} onClick={() => setSystem(s)}>{t(`machines.system.${s}`)}</button>
        ))}
      </div>
      <a className="btn primary linkbtn mach-download" href={downloadLink(pairing, system)} download>⬇️ {t(`machines.download.${system}`)}</a>
      <p className="muted" style={{ margin: 0 }}>{t(`machines.runHint.${system}`)}</p>
      <div className="stack" style={{ gap: '.4rem' }}>
        <b className="mach-sub">{t('machines.orLine')}</b>
        <code className="mach-code" data-line>{line}</code>
        <div><button type="button" className="btn" onClick={async () => { setCopied(await copyText(line)); setTimeout(() => setCopied(false), 2000) }}>{copied ? `✅ ${t('machines.copied')}` : `📋 ${t('machines.copy')}`}</button></div>
      </div>
      {!over && (
        <p className="muted" style={{ margin: 0 }} role="status">
          {expired ? t('machines.codeExpired') : t('machines.codeUntil', { time: fmtClock(Math.round(deadline / 1000), false), min: fmtNum(Math.max(1, Math.ceil(left / 60))) })}
        </p>
      )}
      <div className="stack" style={{ gap: '.4rem' }}>
        <b className="mach-sub">{t('machines.replyTitle')}</b>
        <span className="muted">{t('machines.replyHint')}</span>
        <textarea className="area mach-mono" rows={3} value={reply} onChange={(e) => setReply(e.target.value)} placeholder={t('machines.replyPlaceholder')} aria-label={t('machines.replyTitle')} />
        <div><button type="button" className="btn" disabled={busy || !reply.trim()} onClick={sendReply}>{t('machines.replySend')}</button></div>
      </div>
      {err && <div className="wzerr" role="alert"><ErrMsg text={err} /></div>}
      <div className={`mach-live ${over ? state : 'pairing'}`} role="status" aria-live="polite" data-live={over ? state : 'pairing'}>
        {!over && <span><span aria-hidden>⏳</span> {t('machines.waiting')}</span>}
        {over && state === 'ready' && <span><span aria-hidden>✅</span> {t('machines.nowReady', { name: machine.name })}</span>}
        {over && state === 'unreachable' && <span><span aria-hidden>⚠️</span> {t('machines.pairedUnreachable', { name: machine.name })}{machine.last_error ? <> <span className="muted">{machine.last_error}</span></> : null}</span>}
        {over && state === 'revoked' && <span>{t('machines.accessRemoved')}</span>}
      </div>
      {over && machine.fingerprints.length > 0 && (
        <div className="stack" style={{ gap: '.3rem' }}>
          <b className="mach-sub">{t('machines.fingerprints')}</b>
          <span className="muted">{t('machines.fingerprintsHint')}</span>
          {machine.fingerprints.map((f) => <code key={f} className="mach-code">{f}</code>)}
        </div>
      )}
    </div>
  )
}

function AddDialog({ projects, onClose }: { projects: Project[]; onClose: (changed: boolean) => void }) {
  const [draft, setDraft] = useState<Draft>(() => ({
    name: '', kind: 'desktop', system: guessSystem(navigator.platform), level: 'read', foldersText: '',
    allProjects: true, projects: [], origin: location.origin,
  }))
  const [created, setCreated] = useState<Machine | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [tried, setTried] = useState(false)
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setDraft((d) => ({ ...d, [k]: v }))
  const problem = draftProblem(draft)
  const submit = async () => {
    setTried(true)
    if (problem) return
    setBusy(true); setErr(null)
    try { const r = await api.createMachine(createBody(draft)); setCreated(r.machine) } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const onMachine = useCallback((m: Machine) => setCreated((c) => (c ? { ...m, pairing: c.pairing } : c)), [])
  const toggleProject = (id: string) => set('projects', draft.projects.includes(id) ? draft.projects.filter((x) => x !== id) : [...draft.projects, id])
  return (
    <Overlay onClose={() => onClose(!!created)}>
      <div className="card modal pad stack fadein mach-modal mach" role="dialog" aria-label={t('machines.add')} onClick={(e) => e.stopPropagation()}>
        <div className="between">
          <b>🖥️ {t('machines.add')}</b>
          <button type="button" className="chip" onClick={() => onClose(!!created)}>{created ? t('machines.done') : t('machines.cancel')}</button>
        </div>
        <div className="muted tnum" aria-live="polite">{t('machines.stepOf', { n: created ? 2 : 1, total: 2 })}</div>
        {!created ? (
          <div className="stack" data-step="details">
            <h3 className="wzhead">{t('machines.step1')}</h3>
            <Field label={t('machines.name')}>
              <input className="input" value={draft.name} maxLength={60} placeholder={t('machines.namePlaceholder')} onChange={(e) => set('name', e.target.value)} aria-invalid={tried && problem === 'name'} />
            </Field>
            <div className="mach-two">
              <Field label={t('machines.kind')}>
                <select className="input" value={draft.kind} onChange={(e) => set('kind', e.target.value as MachineKind)}>
                  {KINDS.map((k) => <option key={k} value={k}>{KIND_ICON[k]} {t(`machines.kind.${k}`)}</option>)}
                </select>
              </Field>
              <Field label={t('machines.system')}>
                <select className="input" value={draft.system} onChange={(e) => set('system', e.target.value as MachineSystem)}>
                  {SYSTEMS.map((s) => <option key={s} value={s}>{t(`machines.system.${s}`)}</option>)}
                </select>
              </Field>
            </div>
            <div className="stack" style={{ gap: '.4rem' }}>
              <b className="mach-sub">{t('machines.level')}</b>
              <LevelCards value={draft.level} onChange={(l) => set('level', l)} name="mach-level" />
              {draft.level === 'folders' && <p className="banner warn" style={{ margin: 0 }} data-note="no-commands"><span aria-hidden>ℹ️</span><span style={{ flex: 1, minWidth: 0 }}>{t('machines.noCommands')}</span></p>}
            </div>
            <Field label={draft.level === 'full' ? t('machines.foldersOptional') : t('machines.folders')}>
              <textarea className="area mach-mono" rows={3} value={draft.foldersText} onChange={(e) => set('foldersText', e.target.value)}
                placeholder={t(`machines.foldersPlaceholder.${draft.system}`)} aria-invalid={tried && (problem === 'folders' || problem === 'foldersTooMany' || problem === 'folderLong')} />
              <span className="muted mach-hint">{t('machines.foldersHint')}</span>
            </Field>
            <div className="stack" style={{ gap: '.4rem' }}>
              <b className="mach-sub">{t('machines.projects')}</b>
              <label className="mach-check"><input type="radio" name="mach-proj" checked={draft.allProjects} onChange={() => set('allProjects', true)} /><span>{t('machines.allProjects')}</span></label>
              <label className="mach-check"><input type="radio" name="mach-proj" checked={!draft.allProjects} onChange={() => set('allProjects', false)} /><span>{t('machines.selectedProjects')}</span></label>
              {!draft.allProjects && (
                <div className="stack mach-projects" style={{ gap: '.1rem' }}>
                  {projects.length === 0 && <span className="muted">{t('machines.noProjects')}</span>}
                  {projects.map((p) => (
                    <label key={p.id} className="mach-check"><input type="checkbox" checked={draft.projects.includes(p.id)} onChange={() => toggleProject(p.id)} /><span><span aria-hidden>{p.emoji}</span> {p.name}</span></label>
                  ))}
                </div>
              )}
            </div>
            <Field label={t('machines.origin')}>
              <input className="input" inputMode="url" autoCapitalize="off" autoCorrect="off" spellCheck={false} value={draft.origin} onChange={(e) => set('origin', e.target.value)} aria-invalid={tried && problem === 'origin'} />
              <span className="muted mach-hint">{t('machines.originHint')}</span>
            </Field>
            {originIsLocal(draft.origin) && <div className="banner warn" role="status" data-note="localhost"><span aria-hidden>⚠️</span><span style={{ flex: 1, minWidth: 0 }}>{t('machines.localhostHint')}</span></div>}
            {tried && problem && <div className="wzerr" role="alert"><ErrMsg text={t(`machines.problem.${problem}`)} /></div>}
            {err && <div className="wzerr" role="alert"><ErrMsg text={err} /></div>}
            <div className="mach-actions">
              <button type="button" className="btn primary" disabled={busy} onClick={submit}>{busy ? t('machines.creating') : t('machines.next')}</button>
              <button type="button" className="btn ghost" onClick={() => onClose(false)}>{t('machines.cancel')}</button>
            </div>
          </div>
        ) : (
          <div className="stack">
            <h3 className="wzhead">{t('machines.step2', { name: created.name })}</h3>
            {created.pairing && <PairingBlock machine={created} pairing={created.pairing} onMachine={onMachine} />}
            <div className="mach-actions"><button type="button" className="btn" onClick={() => onClose(true)}>{t('machines.done')}</button></div>
          </div>
        )}
      </div>
    </Overlay>
  )
}

function GrantsEditor({ machine, projects, onSaved }: { machine: Machine; projects: Project[]; onSaved: () => void }) {
  const ceiling = machine.ceiling
  const [rows, setRows] = useState<GrantRow[]>(() => rowsFromGrants(machine.grants))
  const [pick, setPick] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const free = freeProjects(rows, projects.map((p) => p.id))
  const upd = (key: number, f: (r: GrantRow) => GrantRow) => { setSaved(false); setRows((rs) => rs.map((r) => (r.key === key ? f(r) : r))) }
  const bad = rows.some((r) => rowProblem(r))
  const save = async () => {
    setBusy(true); setErr(null); setSaved(false)
    try { await api.setMachineGrants(machine.id, grantsBody(rows)); setSaved(true); onSaved() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <div className="stack" data-section="grants">
      <b className="mach-sub">{t('machines.grants')}</b>
      <span className="muted">{t('machines.grantsHint', { level: ceiling ? t(`machines.level.${ceiling}`) : t('machines.level.full') })}</span>
      {rows.length === 0 && <p className="muted" style={{ margin: 0 }}>{t('machines.noGrants')}</p>}
      {rows.map((r) => {
        const p = rowProblem(r)
        return (
          <div key={r.key} className="mach-grant" data-project={r.project}>
            <div className="between" style={{ gap: '.5rem' }}>
              <b style={{ overflowWrap: 'anywhere' }}>{projectName(projects, r.project)}</b>
              <button type="button" className="chip" onClick={() => { setSaved(false); setRows((rs) => rs.filter((x) => x.key !== r.key)) }}>{t('machines.removeRow')}</button>
            </div>
            <Field label={t('machines.level')}>
              <select className="input" value={r.level} onChange={(e) => upd(r.key, (x) => setRowLevel(x, e.target.value as MachineLevel, ceiling))}>
                {levelsUpTo(ceiling).map((l) => <option key={l} value={l}>{t(`machines.level.${l}`)}</option>)}
              </select>
            </Field>
            {r.level !== 'full' && (
              <Field label={t('machines.folders')}>
                <textarea className="area mach-mono" rows={2} value={r.foldersText} onChange={(e) => upd(r.key, (x) => ({ ...x, foldersText: e.target.value }))} aria-invalid={!!p} />
              </Field>
            )}
            {p && <span style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert">{t(`machines.grantProblem.${p}`)}</span>}
          </div>
        )
      })}
      {free.length > 0 && (
        <div className="mach-addrow">
          <select className="input" value={pick} onChange={(e) => setPick(e.target.value)} aria-label={t('machines.addProject')}>
            <option value="">{t('machines.addProject')}</option>
            {free.map((id) => <option key={id} value={id}>{projectName(projects, id)}</option>)}
          </select>
          <button type="button" className="btn" disabled={!pick} onClick={() => { setSaved(false); setRows(addRow(rows, pick, machine.roots, ceiling)); setPick('') }}>{t('machines.addGrant')}</button>
        </div>
      )}
      {err && <div className="wzerr" role="alert"><ErrMsg text={err} /></div>}
      <div className="mach-actions">
        <button type="button" className="btn primary" disabled={busy || bad} onClick={save}>{busy ? t('machines.saving') : t('machines.saveGrants')}</button>
        {saved && <span role="status" style={{ color: 'var(--good)' }}>✅ {t('machines.saved')}</span>}
      </div>
    </div>
  )
}

function Actor({ actor, projects }: { actor: string; projects: Project[] }) {
  const a = parseActor(actor)
  if (a.kind === 'user') return <>{a.name}</>
  if (a.kind === 'task') return <>{t('machines.actor.task', { n: a.thread, project: projectName(projects, a.project) })}</>
  if (a.kind === 'machine') return <>{t('machines.actor.machine')}</>
  return <>{a.text}</>
}

function AuditList({ lines, chainOk, projects }: { lines: AuditLine[]; chainOk: boolean | null; projects: Project[] }) {
  return (
    <div className="stack" data-section="audit">
      <b className="mach-sub">{t('machines.audit')}</b>
      {chainOk === false && <div className="banner warn" role="alert"><span aria-hidden>⚠️</span><span style={{ flex: 1, minWidth: 0 }}>{t('machines.chainBroken')}</span></div>}
      {lines.length === 0 ? <p className="muted" style={{ margin: 0 }}>{t('machines.auditEmpty')}</p> : (
        <table className="mach-tbl">
          <thead><tr>
            <th>{t('machines.audit.time')}</th><th>{t('machines.audit.who')}</th><th>{t('machines.audit.op')}</th>
            <th>{t('machines.audit.target')}</th><th>{t('machines.audit.result')}</th><th className="num">{t('machines.audit.ms')}</th>
          </tr></thead>
          <tbody>
            {lines.map((l) => (
              <tr key={l.id}>
                <td data-label={t('machines.audit.time')} className="tnum">{fmtDateTime(auditTime(l.ts))}</td>
                <td data-label={t('machines.audit.who')}><Actor actor={l.actor} projects={projects} /></td>
                <td data-label={t('machines.audit.op')}><code>{l.op}</code></td>
                <td data-label={t('machines.audit.target')} className="mach-target">{l.target || '–'}</td>
                <td data-label={t('machines.audit.result')} title={l.detail || undefined}><span className="chip nowrap" style={{ color: resultColor(l.result) }}>{t(`machines.result.${resultName(l.result)}`)}</span></td>
                <td data-label={t('machines.audit.ms')} className="num tnum">{t('machines.ms', { n: fmtNum(l.ms || 0) })}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

function Detail({ id, projects, onClose, onChanged }: { id: string; projects: Project[]; onClose: () => void; onChanged: () => void }) {
  const [m, setM] = useState<Machine | null>(null)
  const [lines, setLines] = useState<AuditLine[]>([])
  const [chainOk, setChainOk] = useState<boolean | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState('')
  const [checkMsg, setCheckMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [removal, setRemoval] = useState<{ remote_removed: boolean; reason: string } | null>(null)
  const [edit, setEdit] = useState({ name: '', address: '', port: '' })
  const [pairing, setPairing] = useState<Machine | null>(null)
  const [change, setChange] = useState<{ level: MachineLevel; foldersText: string } | null>(null)
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])
  const load = useCallback(async (fresh = true) => {
    try {
      const [a, b] = await Promise.all([api.getMachine(id), api.machineAudit(id, 200)])
      if (!alive.current) return
      setM(a.machine); setLines(b.lines); setChainOk(b.chain.ok); setErr(null)
      if (fresh) setEdit({ name: a.machine.name, address: a.machine.address || '', port: a.machine.port ? String(a.machine.port) : '' })
    } catch (e) { if (alive.current) setErr(String((e as Error).message)) }
  }, [id])
  useEffect(() => { load() }, [load])
  const run = async (what: string, fn: () => Promise<void>) => {
    setBusy(what); setErr(null)
    try { await fn() } catch (e) { setErr(String((e as Error).message)) } finally { if (alive.current) setBusy('') }
  }
  const onPairingMachine = useCallback((x: Machine) => {
    setPairing((p) => (p ? { ...x, pairing: p.pairing } : p)); setM((cur) => (cur ? { ...cur, ...x, audit: cur.audit } : cur))
  }, [])
  if (!m) return (
    <Overlay onClose={onClose}>
      <div className="card modal pad stack fadein mach-modal mach" role="dialog" aria-label={t('machines.title')} onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>🖥️ {t('machines.title')}</b><button type="button" className="chip" onClick={onClose}>{t('machines.close')}</button></div>
        {err ? <div className="wzerr" role="alert"><ErrMsg text={err} /></div> : <p className="muted">{t('machines.loading')}</p>}
      </div>
    </Overlay>
  )
  const revoked = m.state === 'revoked'
  const info = m.info || {}
  const check = () => run('check', async () => {
    const r = await api.checkMachine(id)
    setCheckMsg(r.ok ? { ok: true, text: t('machines.checkOk') } : { ok: false, text: r.error || t('machines.checkFail') })
    await load(false); onChanged()
  })
  const save = () => run('save', async () => {
    const body: { name?: string; address?: string; port?: number } = {}
    if (edit.name.trim() && edit.name.trim() !== m.name) body.name = edit.name.trim()
    if (edit.address.trim() !== (m.address || '')) body.address = edit.address.trim()
    if (edit.port.trim() && Number(edit.port) !== m.port) body.port = Number(edit.port)
    if (Object.keys(body).length) { await api.updateMachine(id, body); await load(); onChanged() }
  })
  const newLink = (body: { level?: string; folders?: string[] } = {}) => run('pairing', async () => {
    const r = await api.machinePairing(id, body)
    setPairing(r.machine); setChange(null); await load(false); onChanged()
  })
  const revoke = () => run('revoke', async () => {
    const r = await api.revokeMachine(id)
    setRemoval(r); setPairing(null); await load(); onChanged()
  })
  return (
    <Overlay onClose={onClose}>
      <div className={`card modal pad stack fadein mach-modal wide mach${revoked ? ' revoked' : ''}`} role="dialog" aria-label={m.name} onClick={(e) => e.stopPropagation()} data-machine-detail={m.state}>
        <div className="between" style={{ alignItems: 'flex-start' }}>
          <div className="row mach-head"><span className="emoji" aria-hidden>{KIND_ICON[m.kind]}</span><b className="mach-title">{m.name}</b></div>
          <button type="button" className="chip" onClick={onClose}>{t('machines.close')}</button>
        </div>
        <div className="mach-chips"><StateChip state={m.state} />{m.ceiling && <span className="chip nowrap muted">{t(`machines.level.${m.ceiling}`)}</span>}</div>
        {err && <div className="wzerr" role="alert"><ErrMsg text={err} /></div>}
        {revoked && <div className="banner warn" role="status"><span aria-hidden>🔒</span><span style={{ flex: 1, minWidth: 0 }}>{t('machines.accessRemoved')}</span></div>}
        {removal && (
          <div className={`banner ${removal.remote_removed ? 'info' : 'warn'}`} role="status" data-removal={removal.remote_removed ? 'done' : 'left'}>
            <span aria-hidden>{removal.remote_removed ? '✅' : '⚠️'}</span>
            <span style={{ flex: 1, minWidth: 0 }}>
              {removal.remote_removed ? t('machines.removedOnMachine') : t('machines.notRemovedOnMachine')}
              {removal.reason ? <> <span className="muted">{removal.reason}</span></> : null}
            </span>
            {!removal.remote_removed && <a className="btn linkbtn" href={api.machineRemovalUrl(id)} download>⬇️ {t('machines.removalFile')}</a>}
          </div>
        )}
        {revoked && !removal && m.remote_removed !== undefined && !removedOnMachine(m.remote_removed) && m.paired_at && (
          <div className="banner warn" role="status"><span aria-hidden>⚠️</span><span style={{ flex: 1, minWidth: 0 }}>{t('machines.notRemovedOnMachine')}</span>
            <a className="btn linkbtn" href={api.machineRemovalUrl(id)} download>⬇️ {t('machines.removalFile')}</a></div>
        )}

        <dl className="mach-facts">
          <dt>{t('machines.system')}</dt><dd>{t(`machines.system.${m.system}`)}{info.os ? ` · ${info.os}` : ''}</dd>
          <dt>{t('machines.kind')}</dt><dd>{t(`machines.kind.${m.kind}`)}</dd>
          {info.hostname && <><dt>{t('machines.hostname')}</dt><dd>{info.hostname}</dd></>}
          <dt>{t('machines.address')}</dt><dd>{addressText(m.address, m.port) || t('machines.addressUnknown')}</dd>
          {m.user && <><dt>{t('machines.user')}</dt><dd>{m.user}</dd></>}
          <dt>{t('machines.folders')}</dt><dd>{m.roots.length ? m.roots.map((r) => <code key={r} className="mach-path">{r}</code>) : t('machines.everywhere')}</dd>
          <dt>{t('machines.lastSeen')}</dt><dd>{when(m.last_seen)}</dd>
          {m.fingerprints.length > 0 && <><dt>{t('machines.fingerprints')}</dt><dd>{m.fingerprints.map((f) => <code key={f} className="mach-path">{f}</code>)}</dd></>}
          {m.last_error && m.state !== 'ready' && <><dt>{t('machines.lastError')}</dt><dd>{m.last_error}</dd></>}
        </dl>

        {!revoked && (
          <div className="stack" data-section="actions">
            <div className="mach-actions">
              {m.has_key && <button type="button" className="btn" disabled={!!busy} onClick={check}>{busy === 'check' ? t('machines.checking') : `🔎 ${t('machines.check')}`}</button>}
              <button type="button" className="btn" disabled={!!busy} onClick={() => newLink()}>🔗 {t('machines.newLink')}</button>
              <button type="button" className="btn" disabled={!!busy} onClick={() => setChange(change ? null : { level: m.ceiling || 'read', foldersText: m.roots.join('\n') })}>🛠️ {t('machines.changeLevel')}</button>
            </div>
            {checkMsg && <div className={`mach-live ${checkMsg.ok ? 'ready' : 'unreachable'}`} role="status">{checkMsg.ok ? '✅ ' : '⚠️ '}{checkMsg.text}</div>}
          </div>
        )}

        {change && !revoked && (
          <div className="stack mach-box" data-section="change">
            <b className="mach-sub">{t('machines.changeLevel')}</b>
            <span className="muted">{t('machines.changeHint')}</span>
            <LevelCards value={change.level} onChange={(l) => setChange({ ...change, level: l })} name="mach-change" />
            <Field label={change.level === 'full' ? t('machines.foldersOptional') : t('machines.folders')}>
              <textarea className="area mach-mono" rows={3} value={change.foldersText} onChange={(e) => setChange({ ...change, foldersText: e.target.value })} />
            </Field>
            <div className="mach-actions">
              <button type="button" className="btn primary" disabled={!!busy || (change.level !== 'full' && !change.foldersText.trim())}
                onClick={() => newLink({ level: change.level, folders: change.foldersText.split(/\r?\n/).map((x) => x.trim()).filter(Boolean) })}>{t('machines.changeRun')}</button>
              <button type="button" className="btn ghost" onClick={() => setChange(null)}>{t('machines.cancel')}</button>
            </div>
          </div>
        )}

        {pairing?.pairing && !revoked && (
          <div className="stack mach-box" data-section="pairing"><b className="mach-sub">{t('machines.newLink')}</b>
            <PairingBlock key={pairing.pairing.links.linux} machine={m} pairing={pairing.pairing} onMachine={onPairingMachine} /></div>
        )}

        {!revoked && (
          <div className="stack" data-section="edit">
            <b className="mach-sub">{t('machines.edit')}</b>
            <Field label={t('machines.name')}><input className="input" value={edit.name} maxLength={60} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></Field>
            <div className="mach-two">
              <Field label={t('machines.address')}><input className="input" value={edit.address} autoCapitalize="off" spellCheck={false} onChange={(e) => setEdit({ ...edit, address: e.target.value })} /></Field>
              <Field label={t('machines.port')}><input className="input" inputMode="numeric" value={edit.port} onChange={(e) => setEdit({ ...edit, port: e.target.value.replace(/\D/g, '') })} /></Field>
            </div>
            <div className="mach-actions"><button type="button" className="btn" disabled={!!busy || !edit.name.trim()} onClick={save}>{busy === 'save' ? t('machines.saving') : t('machines.save')}</button></div>
          </div>
        )}

        {!revoked && <GrantsEditor key={JSON.stringify(m.grants)} machine={m} projects={projects} onSaved={() => { load(false); onChanged() }} />}

        <AuditList lines={lines} chainOk={chainOk} projects={projects} />

        {!revoked && (
          <div className="stack mach-danger" data-section="remove">
            <span className="muted">{t('machines.removeHint')}</span>
            <div><button type="button" className="btn danger" disabled={!!busy} onClick={revoke}>🔒 {busy === 'revoke' ? t('machines.removing') : t('machines.remove')}</button></div>
          </div>
        )}
      </div>
    </Overlay>
  )
}

function MachineCard({ m, onOpen }: { m: Machine; onOpen: () => void }) {
  const revoked = m.state === 'revoked'
  return (
    <div className={`card pad mach-card${revoked ? ' revoked' : ''}`} data-machine={m.state}>
      <div className="mach-cardhead">
        <span className="emoji" aria-hidden>{KIND_ICON[m.kind]}</span>
        <b className="mach-title">{m.name}</b>
      </div>
      <div className="mach-chips">
        <StateChip state={m.state} />
        {m.ceiling && !revoked && <span className="chip nowrap muted">{t(`machines.level.${m.ceiling}`)}</span>}
      </div>
      {revoked ? <p className="muted" style={{ margin: 0 }}>{t('machines.accessRemoved')}</p> : (
        <dl className="mach-facts">
          <dt>{t('machines.system')}</dt><dd>{t(`machines.system.${m.system}`)}</dd>
          <dt>{t('machines.address')}</dt><dd>{addressText(m.address, m.port) || t('machines.addressUnknown')}</dd>
          <dt>{t('machines.folders')}</dt><dd>{m.roots.length ? m.roots.map((r) => <code key={r} className="mach-path">{r}</code>) : t('machines.everywhere')}</dd>
          <dt>{t('machines.lastSeen')}</dt><dd>{when(m.last_seen)}</dd>
        </dl>
      )}
      <div className="mach-cardfoot"><button type="button" className="btn" onClick={onOpen}>{t('machines.details')}</button></div>
    </div>
  )
}

/** Remote machines (`#/machines`, admins): your own computers an agent may work on, with the level, folders, projects and audit. */
export function Machines({ isAdmin }: { isAdmin: boolean }) {
  const [list, setList] = useState<Machine[] | null>(null)
  const [projects, setProjects] = useState<Project[]>([])
  const [err, setErr] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  const load = useCallback(() => api.listMachines().then((r) => { setList(r.machines); setErr(null) }).catch((e) => setErr(String((e as Error).message))), [])
  useEffect(() => {
    if (!isAdmin) return
    load(); api.getProjects().then((r) => setProjects(r.projects)).catch(() => {})
    const iv = setInterval(load, 15000)
    return () => clearInterval(iv)
  }, [isAdmin, load])
  if (!isAdmin) return <NoAccessPage icon="🖥️" title={t('machines.title')} text={t('machines.adminOnly')} />
  const live = (list || []).filter((m) => m.state !== 'revoked')
  const gone = (list || []).filter((m) => m.state === 'revoked')
  return (
    <div className="wrap fadein">
      <div className="stack orgpage mach">
        <div className="between orgtop">
          <h2 className="firmtitle"><span aria-hidden>🖥️</span> {t('machines.title')}</h2>
          <div className="between orgtopact"><button type="button" className="btn primary" onClick={() => setAdding(true)}>➕ {t('machines.add')}</button></div>
        </div>
        <p className="muted" style={{ margin: 0 }}>{t('machines.intro')}</p>
        {err && <div className="card pad wzerr" role="alert"><ErrMsg text={err} /></div>}
        {!list && !err && <p className="muted">{t('machines.loading')}</p>}
        {list && list.length === 0 && (
          <div className="card pad stack" style={{ textAlign: 'center', alignItems: 'center' }} data-empty>
            <div style={{ fontSize: '1.6rem' }} aria-hidden>🖥️</div>
            <b>{t('machines.emptyTitle')}</b>
            <span className="muted">{t('machines.emptyText')}</span>
            <button type="button" className="btn primary" onClick={() => setAdding(true)}>➕ {t('machines.add')}</button>
          </div>
        )}
        {live.length > 0 && <div className="grid mach-grid">{live.map((m) => <MachineCard key={m.id} m={m} onOpen={() => setOpen(m.id)} />)}</div>}
        {gone.length > 0 && (
          <>
            <b className="muted">{t('machines.removedTitle')}</b>
            <div className="grid mach-grid">{gone.map((m) => <MachineCard key={m.id} m={m} onOpen={() => setOpen(m.id)} />)}</div>
          </>
        )}
      </div>
      {adding && <AddDialog projects={projects} onClose={(changed) => { setAdding(false); if (changed) load() }} />}
      {open && <Detail id={open} projects={projects} onClose={() => { setOpen(null); load() }} onChanged={load} />}
    </div>
  )
}
