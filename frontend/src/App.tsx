import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import type {
  Me, User, Provider, Project, ThreadSummary, ThreadDetail, FileEntry, FileListing,
  UsageSummary, LimitStatus, UpdateInfo, UpdateGuard, GithubStatus, ActivityItem, ScanResult, PublishStatus,
  LiveEntry, LiveFeed, PlanLimit, PoolRun, PoolSnapshot, QueueAction, QueueRow, TestRunnerLoad,
  FlowItem, FlowStage, ReviewFlow,
} from './types'
import * as api from './api'
import QuotaCard from './QuotaCard'
import { explainFailed, parts, EMPTY_PROJECTS, RUNNER_STALE, OFFLINE } from './friendly'
import { focusInField, hasDraft, loopGuard, reloadAllowed } from './updateReload'
import { parseNotes } from './releaseNotes'

// Friendly error: what happened (bold) + "What now?" on its own line. Text comes from friendly.ts, never raw.
function ErrMsg({ text }: { text: string }) {
  const { what, now } = parts(text)
  return <span className="errmsg">{now ? <b>{what}</b> : what}{now && <span className="errnow">{now}</span>}</span>
}

// Shown on every page while the server doesn't answer; leaves by itself with the next answer.
function OfflineBanner() {
  const off = useSyncExternalStore(api.subscribeOffline, api.isOffline)
  if (!off) return null
  return <div className="banner offline" role="alert"><span>📡</span><ErrMsg text={OFFLINE} /></div>
}

// ---------- helpers ----------
function relTime(iso: string): string {
  const s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000))
  if (s < 60) return 'just now'
  const m = Math.round(s / 60); if (m < 60) return `${m} min ago`
  const h = Math.round(m / 60); if (h < 24) return `${h} h ago`
  return `${Math.round(h / 24)} d ago`
}
const STATUS: Record<string, { label: string; color: string }> = {
  working: { label: 'working', color: 'var(--warn)' },
  retrying: { label: 'retrying…', color: 'var(--warn)' },
  queued: { label: 'queued', color: 'var(--muted)' },
  waiting: { label: 'waiting for limit', color: 'var(--warn)' },
  review: { label: 'awaiting review', color: 'var(--warn)' },
  done: { label: 'done', color: 'var(--good)' },
  stopped: { label: 'stopped', color: 'var(--bad)' },
  failed: { label: 'failed', color: 'var(--bad)' },
}
function Pill({ status }: { status: string }) {
  const s = STATUS[status] || STATUS.done
  return <span className="pill" style={{ color: s.color, background: 'currentColor' }}>
    <span style={{ color: 'var(--on-status)', mixBlendMode: 'normal' }}>{s.label}</span></span>
}
// Service token that created a task ("api:<name>" → "via <name>"); nothing for ordinary tasks.
function OriginBadge({ origin }: { origin?: string | null }) {
  if (!origin) return null
  const name = origin.startsWith('api:') ? origin.slice(4) : origin
  return <span className="origin-badge" title={`Created through the service token "${name}"`}>🤖 <span className="origin-name">via {name}</span></span>
}
function Working({ color }: { color: string }) {
  return <span className="dots" style={{ color }}><span /><span /><span /></span>
}

// ---------- Login ----------
function Login({ users, onDone, version }: { users: { name: string; emoji: string }[]; onDone: () => void; version?: string }) {
  const [name, setName] = useState<string | null>(users.length === 1 ? users[0].name : null)
  const [pin, setPin] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const submit = async (p: string) => {
    if (!name) return
    try { await api.login(name, p); onDone() } catch (e) { setErr(String((e as Error).message)); setPin('') }
  }
  return (
    <div className="center">
      <div className="card pad stack fadein" style={{ width: 340 }}>
        <div style={{ textAlign: 'center' }}>
          <div style={{ fontSize: '2.2rem' }}>🛠️</div>
          <div className="brand" style={{ fontSize: '1.3rem' }}>AIWerkstatt{version ? <small style={{ fontWeight: 500, color: 'var(--muted)' }}> v{version}</small> : null}</div>
          <div className="muted" style={{ fontSize: '.85rem' }}>Sign in</div>
        </div>
        {!name ? (
          <div className="tiles">
            {users.map((u) => (
              <button key={u.name} className="tile" onClick={() => setName(u.name)}>
                <span style={{ fontSize: '1.6rem' }}>{u.emoji}</span><span>{u.name}</span>
              </button>
            ))}
          </div>
        ) : (
          <>
            <div className="between"><b>{name}</b><button className="chip" onClick={() => { setName(null); setPin('') }}>change</button></div>
            <div style={{ textAlign: 'center', letterSpacing: '.4rem', fontSize: '1.4rem', minHeight: '1.6rem' }}>
              {'•'.repeat(pin.length)}
            </div>
            <div className="pinpad">
              {['1', '2', '3', '4', '5', '6', '7', '8', '9'].map((k) => (
                <button key={k} className="btn key" onClick={() => setPin((p) => (p + k).slice(0, 12))}>{k}</button>
              ))}
              <button className="btn key" onClick={() => setPin((p) => p.slice(0, -1))}>⌫</button>
              <button className="btn key" onClick={() => setPin((p) => (p + '0').slice(0, 12))}>0</button>
              <button className="btn key primary" onClick={() => submit(pin)}>→</button>
            </div>
          </>
        )}
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem', textAlign: 'center' }} role="alert"><ErrMsg text={err} /></div>}
        <div className="muted" style={{ fontSize: '.72rem', textAlign: 'center' }}>First run? Default is admin / PIN 1234.</div>
      </div>
    </div>
  )
}

// ---------- Providers modal ----------
function ProvidersModal({ onClose, isAdmin }: { onClose: () => void; isAdmin: boolean }) {
  const [list, setList] = useState<Provider[]>([])
  const [busy, setBusy] = useState<string | null>(null)
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const load = useCallback(() => api.getProviders().then((r) => setList(r.providers)).catch(() => {}), [])
  useEffect(() => { load() }, [load])
  const connect = async (id: string, mode: string) => {
    setBusy(id)
    try { await api.connectProvider(id, mode, drafts[id] || ''); setDrafts((d) => ({ ...d, [id]: '' })); await load() }
    catch (e) { alert(String((e as Error).message)) } finally { setBusy(null) }
  }
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>AI providers</b><button className="chip" onClick={onClose}>✕ close</button></div>
        <div className="muted" style={{ fontSize: '.85rem' }}>Connect at least one. Keys are stored privately on this machine, never in the repo.</div>
        {list.filter((p) => p.id !== 'demo' || p.available).map((p) => (
          <div key={p.id} className="card pad stack" style={{ background: 'var(--surface-2)' }}>
            <div className="between">
              <b>{p.label}</b>
              <span className="chip" style={{ color: p.connected ? 'var(--good)' : 'var(--muted)', borderColor: p.connected ? 'color-mix(in srgb, var(--good) 33%, transparent)' : 'var(--border)' }}>
                {p.connected ? '● connected' : '○ not connected'}
              </span>
            </div>
            {p.auth_modes.length === 0 ? (
              <div className="muted" style={{ fontSize: '.85rem' }}>{p.key_help}</div>
            ) : isAdmin ? (
              <>
                <input className="input" type="password" placeholder={p.auth_modes.includes('api_key') ? 'Paste API key' : 'Paste token'}
                  value={drafts[p.id] || ''} onChange={(e) => setDrafts((d) => ({ ...d, [p.id]: e.target.value }))} />
                <div className="row" style={{ flexWrap: 'wrap' }}>
                  {p.auth_modes.includes('api_key') &&
                    <button className="btn primary" disabled={busy === p.id} onClick={() => connect(p.id, 'api_key')}>Connect key</button>}
                  {p.auth_modes.includes('oauth') &&
                    <button className="btn" disabled={busy === p.id} onClick={() => connect(p.id, 'oauth')}>Connect token</button>}
                  {p.key_help_url && <a className="chip nowrap" href={p.key_help_url} target="_blank" rel="noreferrer">Where do I get a key? ↗</a>}
                </div>
                <div className="muted" style={{ fontSize: '.78rem' }}>{p.key_help}</div>
              </>
            ) : <div className="muted" style={{ fontSize: '.82rem' }}>Ask an admin to connect this provider.</div>}
          </div>
        ))}
      </div>
    </div>
  )
}

// ---------- File browser ----------
const IMG = /\.(png|jpe?g|gif|webp|svg|ico|avif)$/i
const TXT = /\.(txt|md|py|js|ts|tsx|jsx|json|css|scss|html?|xml|ya?ml|toml|ini|cfg|sh|env|sql|csv|vue|svelte|rs|go|rb|php|gitignore|dockerignore)$/i
function icon(e: FileEntry) {
  if (e.dir) return '📁'; const n = e.name.toLowerCase()
  if (IMG.test(n)) return '🖼️'; if (/\.(html?|css|jsx?|tsx?)$/.test(n)) return '🌐'
  if (/\.(py|rs|go|rb|php|sh)$/.test(n)) return '📜'; return '📄'
}
function FileBrowser({ id, name, onClose }: { id: string; name: string; onClose: () => void }) {
  const [path, setPath] = useState(''); const [ls, setLs] = useState<FileListing | null>(null)
  const [preview, setPreview] = useState<{ name: string; path: string } | null>(null); const [text, setText] = useState<string | null>(null)
  const load = useCallback((p: string) => api.getFiles(id, p).then((d) => { setLs(d); setPath(d.path || '') }).catch(() => {}), [id])
  useEffect(() => { load('') }, [load])
  const open = (e: FileEntry) => {
    const child = path ? `${path}/${e.name}` : e.name
    if (e.dir) return load(child)
    if (IMG.test(e.name)) { setPreview({ name: e.name, path: child }); setText(null); return }
    if (TXT.test(e.name)) { setPreview({ name: e.name, path: child }); setText(null); fetch(api.fileRawUrl(id, child)).then((r) => r.text()).then(setText).catch(() => setText('—')); return }
    window.open(api.fileRawUrl(id, child), '_blank', 'noopener')
  }
  const crumbs = path ? path.split('/') : []
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>📁 Files · {name}</b><button className="chip" onClick={onClose}>✕ close</button></div>
        <div className="row" style={{ flexWrap: 'wrap', fontSize: '.85rem' }}>
          <button className="chip" onClick={() => load('')}>🏠 root</button>
          {crumbs.map((c, i) => <button key={i} className="chip" onClick={() => load(crumbs.slice(0, i + 1).join('/'))}>{c}</button>)}
        </div>
        <div className="stack" style={{ gap: '.1rem' }}>
          {!ls?.available && <div className="muted pad">{ls?.reason || 'Loading…'}</div>}
          {ls?.available && ls.entries.length === 0 && <div className="muted pad">Empty.</div>}
          {ls?.entries.map((e) => (
            <div key={e.name} className="filerow" onClick={() => open(e)}>
              <span>{icon(e)}</span><span style={{ flex: 1, fontWeight: e.dir ? 700 : 400 }}>{e.name}</span>
              {!e.dir && <a className="chip" href={api.fileRawUrl(id, path ? `${path}/${e.name}` : e.name)} target="_blank" rel="noreferrer" onClick={(ev) => ev.stopPropagation()}>↗</a>}
            </div>
          ))}
        </div>
      </div>
      {preview && (
        <div className="scrim" onClick={() => setPreview(null)}>
          <div className="card modal pad stack" onClick={(e) => e.stopPropagation()}>
            <div className="between"><b>{preview.name}</b>
              <span className="row"><a className="chip" href={api.fileRawUrl(id, preview.path)} target="_blank" rel="noreferrer">↗ open</a>
                <button className="chip" onClick={() => setPreview(null)}>✕</button></span></div>
            {IMG.test(preview.name)
              ? <img src={api.fileRawUrl(id, preview.path)} alt={preview.name} style={{ maxWidth: '100%' }} />
              : <pre className="code">{text ?? 'Loading…'}</pre>}
          </div>
        </div>
      )}
    </div>
  )
}

// ---------- Live link ----------
function LiveLink({ project, building }: { project: { live_port: number | null; live_ready: boolean }; building: boolean }) {
  const url = api.liveUrl(project.live_port)
  if (project.live_ready && url) return <a className="btn primary" style={{ whiteSpace: 'nowrap' }} href={url} target="_blank" rel="noreferrer">▶ Open live</a>
  if (building) return <span className="chip" style={{ color: 'var(--warn)' }}><Working color="var(--warn)" /> building…</span>
  return <span className="chip muted">preview appears after the first build</span>
}

// ---------- Vital signs: is the agent alive? (0.16.0) ----------
// Times arrive as Unix seconds and are shown in the viewer's own time zone.
const clock = (t?: number): string =>
  t ? new Date(t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }) : ''
const span = (s: number): string => {
  s = Math.max(0, Math.round(s))
  if (s < 60) return `${s} s`
  if (s < 3600) return `${Math.floor(s / 60)} min`
  const m = Math.floor((s % 3600) / 60)
  return `${Math.floor(s / 3600)} h${m ? ` ${m} min` : ''}`
}
// Thresholds MIRRORED from backend/engine.py (THINKING_S / QUIET_YELLOW_S / QUIET_RED_S) so the state keeps counting
// between two polls. 90 s: a model turn rarely takes longer. 10 min with no output and no open command is unusual
// (yellow), 30 min practically certain to be stuck (red). A hint only — no button, no abort.
const THINKING_S = 90, QUIET_YELLOW_S = 600, QUIET_RED_S = 1800

/** Own component with its own 1 s timer, so the (long) feed list is not re-rendered every second. */
function LiveVitals({ v, at, working }: { v: LiveFeed; at: number; working: boolean }) {
  const [, tick] = useState(0)
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(t) }, [])
  if (!v.last_activity) return null
  const now = (v.now ?? Date.now() / 1000) + (Date.now() - at) / 1000      // server clock + time since the poll
  const quiet = Math.max(0, now - v.last_activity)
  let st: string = v.state || 'quiet'
  if (st !== 'command' && st !== 'subagent' && st !== 'api_error' && st !== 'waiting_background')
    st = quiet >= QUIET_RED_S ? 'stalled_red' : quiet >= QUIET_YELLOW_S ? 'stalled_yellow' : quiet < THINKING_S ? 'thinking' : 'quiet'
  let head: { icon: string; text: string; color: string } | null = null
  if (working) {
    if (st === 'api_error' && v.api_error) head = { icon: '🔁', text: 'API error', color: 'var(--warn)' }
    else if (st === 'waiting_background') head = { icon: '⏳', text: 'waiting for background run', color: 'var(--accent)' }
    else if (st === 'command' && v.command_since) head = { icon: '⚙️', text: `command running for ${span(now - v.command_since)}`, color: 'var(--accent)' }
    else if (st === 'subagent' && v.command_since) head = { icon: '🧩', text: `subagent working for ${span(now - v.command_since)}`, color: 'var(--warn)' }
    else if (st === 'thinking') head = { icon: '💭', text: 'thinking', color: 'var(--violet)' }
    else if (st === 'stalled_yellow') head = { icon: '⚠️', text: `no sign of life for ${span(quiet)}`, color: 'var(--warn)' }
    else if (st === 'stalled_red') head = { icon: '🛑', text: `no sign of life for ${span(quiet)}`, color: 'var(--bad)' }
    else head = { icon: '💤', text: 'quiet', color: 'var(--muted)' }
  }
  const warn = st === 'stalled_yellow' || st === 'stalled_red'
  // Two clocks (0.18.0): the task since its first start, and the current run — shown only when the run began later
  // (after a follow-up, a restart or an API error), so the two never contradict each other.
  const taskSince = working ? (v.task_since || v.started || 0) : 0
  const runSince = working && v.run_since && taskSince && v.run_since - taskSince >= 60 ? v.run_since : 0
  const ae = working && st === 'api_error' ? v.api_error : undefined
  return (
    <div className="stack" style={{ gap: '.1rem', fontSize: '.7rem' }} data-vitals={working ? st : 'idle'}>
      {head && <div className="row" style={{ gap: '.35rem', color: head.color, fontWeight: 700 }}><span aria-hidden>{head.icon}</span><span>{head.text}</span>
        {st === 'command' && v.command_since && <span className="muted tnum" style={{ fontWeight: 400 }}>(since {clock(v.command_since)})</span>}</div>}
      <div className="row tnum" style={{ gap: '.1rem 1rem', flexWrap: 'wrap', color: warn && head ? head.color : 'var(--muted)' }}>
        <span>last activity {clock(v.last_activity)} · {span(quiet)} ago</span>
        {taskSince > 0 && <span>task since {clock(taskSince).slice(0, 5)} ({span(now - taskSince)})</span>}
        {runSince > 0 && <span>run since {clock(runSince).slice(0, 5)}</span>}
      </div>
      {ae && <div className="tnum" style={{ color: 'var(--warn)' }}>
        {ae.next_attempt ? `retrying at ${clock(ae.next_attempt).slice(0, 5)}` : 'retrying'} · attempt {ae.attempt}/{ae.max}{ae.reason ? ` · ${ae.reason}` : ''}</div>}
    </div>
  )
}

// ---------- Live agent feed (watch what it's doing, step by step) ----------
// Entry + stable client id: the list grows and is trimmed at the front (`slice`), so
// array indices shift. The per-row "expanded" state hangs off a stable id, not the
// index — otherwise a reload would expand the wrong row.
type LiveRowT = LiveEntry & { _id: number }

const stamp = (e: LiveEntry) => e.at ? <span className="livetime tnum" title={`${clock(e.at)} (local time)`}>{clock(e.at)}</span> : <span className="livetime tnum">··:··:··</span>

function LiveRow({ e, showFull, onToggle }: { e: LiveRowT; showFull: boolean; onToggle: () => void }) {
  if (showFull && e.full) {
    const cls = e.act === 'think' ? 'think' : e.act === 'result' ? 'result' : e.act === 'tool' ? 'tool' : 'say'
    return <div className="liveline">{stamp(e)}<pre className={`livefull ${cls}`}>{e.full}</pre></div>
  }
  const more = e.full ? '  ▸' : ''
  const click = e.full ? { onClick: onToggle, style: { cursor: 'pointer' as const }, title: 'show in full' } : {}
  if (e.act === 'tool') {
    const bash = e.text.startsWith('$ ')
    return <div className={`liverow tool${bash ? ' bash' : ''}`} {...click}>{stamp(e)}{bash ? e.text : `🔧 ${e.text}`}{more}</div>
  }
  if (e.act === 'think') return <div className="liverow think" {...click}>{stamp(e)}💭 {e.text}{more}</div>
  if (e.act === 'plan') return <div className="liverow say" {...click}>{stamp(e)}📋 {e.text}{more}</div>
  if (e.act === 'result') return <div className="liverow result" {...click}>{stamp(e)}↳ {e.text}{more}</div>
  return <div className="liverow say" {...click}>{stamp(e)}💬 {e.text}{more}</div>
}

// Short labels for the "which model / intensity" chip in the live view. Unknown ids fall
// back to the raw id (other providers), effort '' → nothing.
const MODEL_LABEL: Record<string, string> = {
  auto: '🤖 Auto', 'claude-opus-5-5': 'Opus 5.5', 'claude-sonnet-5-5': 'Sonnet 5.5',
  'claude-haiku-5-5': 'Haiku 5.5', 'claude-fable-5-1': 'Fable 5.1',
  'claude-opus-4-8': 'Opus 4.8', 'claude-opus-5': 'Opus 5', 'claude-sonnet-5': 'Sonnet 5',
  'claude-haiku-4-5': 'Haiku 4.5', 'claude-haiku-4-5-20251001': 'Haiku 4.5', 'claude-fable-5': 'Fable 5',
}
const EFFORT_LABEL: Record<string, string> = {
  low: 'low', medium: 'medium', high: 'high', xhigh: 'very high', max: 'max',
}

function AgentLive({ tid, working }: { tid: number; working: boolean }) {
  const [entries, setEntries] = useState<LiveRowT[]>([])
  const [vit, setVit] = useState<{ v: LiveFeed; at: number } | null>(null)
  const [live, setLive] = useState(false)
  // model · intensity — and on 🤖 Auto also the reason + plan behind the pick
  const [meta, setMeta] = useState<
    { model: string; effort: string; auto?: boolean; reason?: string;
      plan?: { tier: string; steps: string[]; note?: string } | null } | null>(null)
  const [planOpen, setPlanOpen] = useState(false)
  // "Full text" persists — flip it on once and every line stays ungated
  // (for when you want to see every last bit of what the agent did).
  const [full, setFull] = useState<boolean>(() => {
    try { return localStorage.getItem('aiw-live-full') === '1' } catch { return false }
  })
  const [big, setBig] = useState(false)                    // full-screen overlay open?
  const [openIds, setOpenIds] = useState<Set<number>>(() => new Set())
  const offset = useRef(0)
  const nextId = useRef(0)
  const box = useRef<HTMLDivElement>(null)
  const bigBox = useRef<HTMLDivElement>(null)
  useEffect(() => { setEntries([]); offset.current = 0; nextId.current = 0; setOpenIds(new Set()); setMeta(null); setVit(null) }, [tid])
  useEffect(() => {
    let alive = true; let timer: ReturnType<typeof setTimeout>
    const tick = () => api.getLive(tid, offset.current).then((d) => {
      if (!alive) return
      setLive(d.live)
      setVit(d.last_activity ? { v: d, at: Date.now() } : null)
      // Which model / intensity this run uses (comes with every poll from the status file).
      if (d.model || d.auto) setMeta({
        model: MODEL_LABEL[d.model || ''] || d.model || '', effort: d.effort ? (EFFORT_LABEL[d.effort] || d.effort) : '',
        auto: d.auto, reason: d.auto_reason, plan: d.auto_plan,
      })
      if (d.entries.length) {
        offset.current = d.offset
        const tagged: LiveRowT[] = d.entries.map((e) => ({ ...e, _id: nextId.current++ }))
        setEntries((prev) => [...prev, ...tagged].slice(-2000))
      }
      timer = setTimeout(tick, d.live ? 1200 : 5000)
    }).catch(() => { timer = setTimeout(tick, 5000) })
    tick(); return () => { alive = false; clearTimeout(timer) }
  }, [tid])
  useEffect(() => {
    box.current?.scrollTo({ top: box.current.scrollHeight })
    bigBox.current?.scrollTo({ top: bigBox.current.scrollHeight })
  }, [entries.length, full, big])
  useEffect(() => {
    if (!big) return
    const onKey = (ev: KeyboardEvent) => { if (ev.key === 'Escape') setBig(false) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [big])
  const persistFull = (v: boolean) => {
    setFull(v)
    try { localStorage.setItem('aiw-live-full', v ? '1' : '0') } catch { /* private mode */ }
  }
  const toggleId = (id: number) => setOpenIds((s) => {
    const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n
  })
  const rows = (force: boolean) => entries.map((e) => (
    <LiveRow key={e._id} e={e} showFull={!!e.full && (force || full || openIds.has(e._id))}
             onToggle={() => toggleId(e._id)} />
  ))
  const fullBtn = (
    <button type="button" className="chip" aria-pressed={full} onClick={() => persistFull(!full)}
            title="Show every line in full (stays on)"
            style={full ? { color: 'var(--good)', borderColor: 'color-mix(in srgb, var(--good) 33%, transparent)' } : undefined}>
      📜 {full ? 'Full text on' : 'Full text'}
    </button>
  )
  // "Which model / intensity is the agent using right now" — own line so the header row
  // (toggle / full-screen) does not overflow on a phone.
  const metaRow = meta && (
    <div className="stack" style={{ gap: '.3rem', fontSize: '.66rem' }}>
      <div className="row" style={{ gap: '.35rem', flexWrap: 'wrap' }}>
        {meta.auto && (
          <button type="button" className="chip" aria-pressed={planOpen} onClick={() => setPlanOpen((v) => !v)}
                  title="Show the auto-choice plan" style={{ color: 'var(--good)', borderColor: 'color-mix(in srgb, var(--good) 33%, transparent)' }}>
            🤖 Auto {meta.plan ? (planOpen ? '▾' : '▸') : ''}
          </button>
        )}
        <span className="chip" style={{ color: 'var(--violet)', borderColor: 'color-mix(in srgb, var(--violet) 33%, transparent)' }}>🧠 {meta.model}</span>
        {meta.effort && <span className="chip" style={{ color: 'var(--amber)', borderColor: 'color-mix(in srgb, var(--amber) 33%, transparent)' }}>⚡ {meta.effort}</span>}
      </div>
      {meta.auto && meta.reason && <div className="muted">💡 {meta.reason}</div>}
      {meta.auto && planOpen && meta.plan && (
        <div className="card pad stack" style={{ gap: '.2rem' }}>
          {meta.plan.steps.map((s, i) => <div key={i}>{i + 1}. {s}</div>)}
          {meta.plan.note && <div className="muted" style={{ marginTop: '.25rem' }}>{meta.plan.note}</div>}
        </div>
      )}
    </div>
  )
  if (entries.length === 0) return null
  return (
    <div className="card pad stack live">
      <div className="between" style={{ fontSize: '.78rem' }}>
        <span className="row">{live ? <Working color="var(--accent)" /> : <span>🔎</span>}
          <b>What the agent is doing</b></span>
        <span className="row" style={{ gap: '.4rem' }}>
          <span className="muted">{entries.length} steps</span>
          {fullBtn}
          <button type="button" className="chip" onClick={() => setBig(true)}
                  title="Full screen — scroll through everything" aria-label="Full screen">⤢</button>
        </span>
      </div>
      {metaRow}
      {vit && <LiveVitals v={vit.v} at={vit.at} working={working} />}
      <div className={`livebox${full ? ' full' : ''}`} ref={box}>{rows(false)}</div>
      {big && (
        <div className="liveoverlay" role="dialog" aria-modal="true" aria-label="What the agent is doing — full text">
          <div className="between" style={{ fontSize: '.82rem', marginBottom: '.5rem' }}>
            <span className="row">{live ? <Working color="var(--accent)" /> : <span>🔎</span>}
              <b>What the agent is doing</b></span>
            <span className="row" style={{ gap: '.4rem' }}>
              {fullBtn}
              <button type="button" className="chip" onClick={() => setBig(false)}
                      title="close (Esc)" aria-label="close">✕</button>
            </span>
          </div>
          {metaRow}
          {vit && <LiveVitals v={vit.v} at={vit.at} working={working} />}
          <div className="liveoverlay-box" ref={bigBox}>{rows(true)}</div>
        </div>
      )}
    </div>
  )
}

// Restricted task (created with a service token) that finished: nothing went live yet.
function ReviewCard({ tid, isAdmin, onDone }: { tid: number; isAdmin: boolean; onDone: () => void }) {
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const decide = async (d: 'approve' | 'reject') => {
    const q = d === 'approve'
      ? 'Approve these changes and deploy them live now?'
      : 'Reject these changes? The project files go back to the state before this task started.'
    if (!confirm(q)) return
    setBusy(true); setErr(null)
    try { await api.reviewThread(tid, d); onDone() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <div className="card pad stack review-card">
      <div>
        <div className="review-title">⏸️ Awaiting review — nothing went live</div>
        <div className="muted review-text">This task came in through a service token. Its changes stay in the
          workspace, but nothing of this project is deployed, published or released until an admin decides.</div>
      </div>
      {err && <div className="b-bad bub" style={{ maxWidth: '100%' }} role="alert"><ErrMsg text={err} /></div>}
      {isAdmin
        ? <div className="review-actions">
            <button className="btn primary" disabled={busy} onClick={() => decide('approve')}>✅ Approve &amp; deploy</button>
            <button className="btn danger" disabled={busy} onClick={() => decide('reject')}>↩️ Reject (restore previous state)</button>
          </div>
        : <div className="muted review-text">An admin approves or rejects it.</div>}
    </div>
  )
}

// ---------- Thread view ----------
function ThreadView({ tid, accent, isAdmin, onBack }: { tid: number; accent: string; isAdmin: boolean; onBack: () => void }) {
  const [t, setT] = useState<ThreadDetail | null>(null)
  const [text, setText] = useState(''); const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null); const [files, setFiles] = useState(false)
  const bottom = useRef<HTMLDivElement>(null)
  const working = t ? (t.status === 'working' || t.status === 'queued') : false
  useEffect(() => {
    let alive = true; let timer: ReturnType<typeof setTimeout>
    const tick = () => api.getThread(tid).then((d) => { if (alive) { setT(d); setErr(null) } }).catch((e) => { if (alive) setErr(String(e.message)) })
      .finally(() => { if (alive) { const fast = t ? (t.status === 'working' || t.status === 'queued' || !!t.session?.alive) : true; timer = setTimeout(tick, fast ? 3000 : 10000) } })
    tick(); return () => { alive = false; clearTimeout(timer) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tid, t?.status, t?.session?.alive])
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: 'smooth' }) }, [t?.timeline.length])
  useEffect(() => { if (t) api.markSeen(tid).catch(() => {}) }, [tid, t?.timeline.length])
  const send = async () => {
    if (!text.trim()) return; setBusy(true); setErr(null)
    try { await api.addComment(tid, text.trim()); setText(''); setT(await api.getThread(tid)) }
    catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const stop = async () => {
    if (!confirm('Stop this task? The running agent is terminated.')) return
    setBusy(true); try { await api.stopThread(tid); setT(await api.getThread(tid)) } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const compact = async () => { setBusy(true); try { await api.compactThread(tid); setT(await api.getThread(tid)) } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) } }
  if (!t) return <div className="wrap"><div className="muted pad">{err ? <ErrMsg text={err} /> : 'Loading…'}</div></div>
  const s = t.session
  return (
    <div className="wrap fadein">
      <div className="row" style={{ marginBottom: '.8rem', flexWrap: 'wrap' }}>
        <button className="chip" onClick={onBack}>← back</button>
        <Pill status={t.status} />
        <OriginBadge origin={t.origin} />
        <div className="spacer" />
        <LiveLink project={t} building={working} />
      </div>
      <h2 style={{ color: accent, margin: '.2rem 0 1rem' }}>{t.title}</h2>
      {err && <div className="b-bad bub" style={{ maxWidth: '100%' }} role="alert"><ErrMsg text={err} /></div>}
      <div className="bubbles">
        {t.timeline.map((e) => {
          if (e.type === 'user') return <div key={e.id} className="bub b-user">{e.text}</div>
          if (e.type === 'ack') return <div key={e.id} className="bub b-sys">🛠️ {e.text}</div>
          if (e.type === 'failed') return <div key={e.id} className="bub b-bad"><ErrMsg text={explainFailed(e.text)} /></div>
          if (e.type === 'stopped') return <div key={e.id} className="bub b-sys" style={{ color: 'var(--bad)' }}>⏹️ {e.text}</div>
          if (e.type === 'limited') return <div key={e.id} className="bub b-sys" style={{ color: 'var(--warn)' }}>⏸️ {e.text}</div>
          if (e.type === 'hung') return <div key={e.id} className="bub b-sys" style={{ color: 'var(--warn)' }}>{e.text}</div>
          if (e.type === 'review') return <div key={e.id} className="bub b-sys b-review" data-testid="review-event">{e.text}</div>
          return <div key={e.id}><div className="b-label">🤖 Agent</div><div className="bub b-agent">{e.text}</div></div>
        })}
        {working && <div className="bub b-agent"><Working color={STATUS[t.status].color} /> <span className="muted">Agent {STATUS[t.status].label}…</span></div>}
        <div ref={bottom} />
      </div>
      {t.review?.state === 'pending' && !working &&
        <ReviewCard tid={tid} isAdmin={isAdmin} onDone={() => { api.getThread(tid).then(setT).catch(() => {}) }} />}

      <div className="stack" style={{ position: 'sticky', bottom: '.6rem', marginTop: '1rem' }}>
        <AgentLive tid={tid} working={working} />
        {s?.alive && (
          <div className="card pad" style={{ background: '#12162a' }}>
            <div className="between" style={{ fontSize: '.78rem' }}>
              <span style={{ color: 'var(--good)', fontWeight: 700 }}>● session open — type to add to it</span>
              <span className="row">
                <span style={{ color: s.ctx_pct >= 80 ? 'var(--bad)' : s.ctx_pct >= 50 ? 'var(--warn)' : 'var(--good)' }}>
                  {s.compacting ? 'summarizing…' : `context ${s.ctx_pct}%`}</span>
                {s.ctx_pct >= 50 && <button className="chip" disabled={busy || s.compacting} onClick={compact}>🧹 summarize</button>}
              </span>
            </div>
            <div className="bar" style={{ marginTop: '.5rem' }}>
              <div style={{ width: `${s.ctx_pct}%`, background: s.ctx_pct >= 80 ? 'var(--bad)' : s.ctx_pct >= 50 ? 'var(--warn)' : 'var(--good)' }} />
            </div>
          </div>
        )}
        <div className="card pad stack">
          <textarea className="area" rows={2} placeholder="Follow up or add a new point…" value={text} onChange={(e) => setText(e.target.value)} />
          <div className="between">
            <button className="chip" onClick={() => setFiles(true)}>📁 Files</button>
            {(working || s?.alive) && !text.trim()
              ? <button className="btn danger" disabled={busy} onClick={stop}>⏹️ Stop</button>
              : <button className="btn primary" disabled={busy || !text.trim()} onClick={send}>{busy ? 'sending…' : 'Send'}</button>}
          </div>
        </div>
      </div>
      {files && <FileBrowser id={t.project_id} name={t.title} onClose={() => setFiles(false)} />}
    </div>
  )
}

// ---------- Project view ----------
function ProjectView({ id, isAdmin, onBack, onOpenThread }: { id: string; isAdmin: boolean; onBack: () => void; onOpenThread: (tid: number) => void }) {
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

// ---------- Agents at work (admins) ----------
function runTime(iso: string | null): string {
  if (!iso) return ''
  const t = Date.parse(iso.endsWith('Z') || /[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z')
  if (isNaN(t)) return ''
  const m = Math.max(0, Math.floor((Date.now() - t) / 60000))
  return m < 1 ? '<1 min' : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`
}
// One line for the optional second test machine: "37 % CPU · load 3.4 / 8 cores · 2 of 2 runs · 1 waiting in the queue"
// (+ "no data" when stale).
function testRunnerLine(t: TestRunnerLoad): string {
  const parts: string[] = []
  if (t.cpu_percent != null) parts.push(`${Math.round(t.cpu_percent)} % CPU`)
  if (t.load && t.load.length && t.cores) parts.push(`load ${t.load[0].toFixed(1)} / ${t.cores} cores`)
  if (t.test_runs != null && t.max_runs) parts.push(`${t.test_runs} of ${t.max_runs} runs`)
  if (t.queue_waiting) parts.push(`${t.queue_waiting} waiting in the queue`)
  return parts.join(' · ') || 'no data'
}
// Remaining time of a busy slot: bold "done in ~X", phase · phase i/n · tests · then ..., slim bar. Nothing without the fields.
function EtaBlock({ r }: { r: PoolRun }) {
  const l = r.run
  const text = r.eta_text || l?.eta_text
  if (!text && !l) return null
  const f = l?.progress
  const share = f && f.share != null ? f.share : null
  const parts: string[] = []
  if (l?.phase || r.phase) parts.push((l?.phase || r.phase) as string)
  if (l?.phase_index && l.phase_count) parts.push(`phase ${l.phase_index}/${l.phase_count}`)
  if (f && f.done != null && f.total) parts.push(`${f.done}/${f.total} tests`)
  if (l?.after && l.after.length) parts.push(`then ${l.after.join(' + ')}`)
  const unknown = !!text && /unknown/i.test(text)
  const overdue = !!r.eta_overdue_since
  const guard = r.stall_guard?.text || ''
  return (
    <div className="pt-eta" data-testid="eta" style={{ marginTop: '.35rem' }}>
      {text ? <div style={{ fontWeight: 800, fontSize: '.85rem', color: overdue ? 'var(--warn)' : unknown ? 'var(--muted)' : 'var(--text)' }} data-overdue={overdue ? '1' : undefined}>⏱ {text}</div> : null}
      {guard ? <div className="muted" style={{ fontSize: '.7rem', color: (r.stall_guard?.stage || 0) >= 1 ? 'var(--warn)' : undefined }}>🩺 {guard}</div> : null}
      {parts.length > 0 ? <div className="muted" style={{ fontSize: '.7rem' }}>{parts.join(' · ')}</div> : null}
      {share != null ? (
        <div style={{ height: 4, borderRadius: 99, background: 'var(--border)', overflow: 'hidden', marginTop: '.3rem' }}
             role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(share * 100)}>
          <div style={{ width: `${Math.max(0, Math.min(100, Math.round(share * 100)))}%`, height: '100%', borderRadius: 99,
                        background: 'var(--accent)', opacity: f?.estimated ? 0.55 : 1, transition: 'width .4s' }} />
        </div>
      ) : null}
    </div>
  )
}
// Waiting orders in start order with the priority controls (0.48.0). Urgent stands before normal; up / down / next / drag act
// inside the own class only; a running order never shows up here. Drag and drop is for a mouse, the buttons work everywhere.
function QueueList({ pool, names, reload }: { pool: PoolSnapshot; names: Record<string, string>; reload: () => void }) {
  const rows = pool.queue || []
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [drag, setDrag] = useState<number | null>(null)
  const start = (r: QueueRow) => (pool.waiting_list || []).find((w) => String(w.thread_id) === String(r.thread_id))?.start_text
  const act = (r: QueueRow, action: QueueAction, position?: number) => {
    if (busy) return
    setErr(null); setBusy(true)
    api.setQueuePriority(r.thread_id, action, position).then(reload).catch((e) => { setErr(String(e?.message || e)); reload() }).finally(() => setBusy(false))
  }
  const dragged = rows.find((r) => r.thread_id === drag) || null
  return (
    <div className="queue" data-testid="queue">
      <div className="queue-head"><b>Queue</b><span className="muted">{rows.length} waiting · starts at the top</span></div>
      <ol className="queue-list">
        {rows.map((r) => {
          const sameClass = !!dragged && dragged.urgent === r.urgent && dragged.thread_id !== r.thread_id
          return (
            <li key={r.thread_id} className={`qrow${r.urgent ? ' urgent' : ''}${drag === r.thread_id ? ' dragging' : ''}${sameClass ? ' droppable' : ''}`}
                data-testid="queue-row" draggable
                onDragStart={(e) => { setDrag(r.thread_id); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(r.thread_id)) }}
                onDragEnd={() => setDrag(null)}
                onDragOver={(e) => { if (sameClass) { e.preventDefault(); e.dataTransfer.dropEffect = 'move' } }}
                onDrop={(e) => { e.preventDefault(); const d = dragged; setDrag(null); if (d && d.urgent === r.urgent && d.thread_id !== r.thread_id) act(d, 'position', r.class_position) }}>
              <span className="qgrip" aria-hidden="true" title="Drag to reorder (inside the same class)">⠿</span>
              <span className="qpos">{r.position}</span>
              <span className="qmain">
                <span className="qtitle">{names[r.slug] || r.slug}{r.title ? ` — ${r.title}` : ''}</span>
                <span className="qmeta muted">
                  {r.urgent && <span className="chip qchip" style={{ cursor: 'default', color: 'var(--warn)' }}>⚡ urgent</span>}
                  {r.followups > 0 && <span>{r.followups} follow-up{r.followups > 1 ? 's' : ''}</span>}
                  {start(r) && <span>{start(r)}</span>}
                </span>
              </span>
              <span className="qbtns" role="group" aria-label="Priority">
                <button type="button" className="qbtn" disabled={busy} aria-pressed={r.urgent} title={r.urgent ? 'Back to normal' : 'Mark urgent: starts before every normal order'}
                        onClick={() => act(r, r.urgent ? 'normal' : 'urgent')}>⚡</button>
                <button type="button" className="qbtn" disabled={busy || !r.can_up} title="Next: to the front of its class" aria-label="Next" onClick={() => act(r, 'front')}>⏫</button>
                <button type="button" className="qbtn" disabled={busy || !r.can_up} title="Move up" aria-label="Move up" onClick={() => act(r, 'up')}>▲</button>
                <button type="button" className="qbtn" disabled={busy || !r.can_down} title="Move down" aria-label="Move down" onClick={() => act(r, 'down')}>▼</button>
              </span>
            </li>
          )
        })}
      </ol>
      {err && <div className="slotbar-err" role="alert"><ErrMsg text={err} /></div>}
    </div>
  )
}
// Polls only while the tab is visible; rendered for admins only, so everyone else never calls /api/pool.
function PoolStrip({ names }: { names: Record<string, string> }) {
  const [pool, setPool] = useState<PoolSnapshot | null>(null)
  useEffect(() => {
    let alive = true
    const f = () => {
      if (document.visibilityState !== 'visible') return
      api.getPool().then((d) => { if (alive) setPool(d) }).catch(() => {})
    }
    f(); const t = setInterval(f, 5000)
    document.addEventListener('visibilitychange', f)
    return () => { alive = false; clearInterval(t); document.removeEventListener('visibilitychange', f) }
  }, [])
  const [slotErr, setSlotErr] = useState<string | null>(null)
  const pickSlots = (n: number) => {
    setSlotErr(null)
    api.setPoolSlots(n).then(() => api.getPool().then(setPool)).catch((e) => setSlotErr(String(e?.message || e)))
  }
  if (!pool) return null
  const active = pool.active == null ? pool.max : pool.active
  const slots = pool.max > 0 ? pool.max : Math.max(pool.busy, 5)
  // build/review split, part 2: the last `review_slots` active slots belong to reviewers (0 = one shared pool)
  const rs = Math.max(0, Math.min(pool.review_slots || 0, Math.max(0, active - 1)))
  const reviewRuns = rs > 0 ? pool.runs.filter((r) => r.role === 'review') : []
  const buildRuns = rs > 0 ? pool.runs.filter((r) => r.role !== 'review') : pool.runs
  type Tile = { run: PoolRun | null; kind: 'build' | 'review' | 'off' }
  const fill = (runs: PoolRun[], n: number, kind: 'build' | 'review'): Tile[] =>
    Array.from({ length: Math.max(n, runs.length) }, (_, i) => ({ run: runs[i] || null, kind }))
  const tiles: Tile[] = [...fill(buildRuns, Math.max(0, active - rs), 'build'), ...fill(reviewRuns, rs, 'review'),
    ...Array.from({ length: Math.max(0, slots - active) }, () => ({ run: null, kind: 'off' as const }))]
  return (
    <div className="card pad poolstrip" style={{ marginBottom: '1.2rem' }}>
      <div className="row" style={{ flexWrap: 'wrap', gap: '.5rem' }}>
        <b>🤖 Agents at work</b>
        <span className="chip" style={{ cursor: 'default', color: pool.busy ? 'var(--warn)' : 'var(--muted)' }}>
          {pool.max > 0 ? `${pool.busy}/${pool.max}` : pool.busy} busy</span>
        {pool.waiting > 0 && <span className="chip" style={{ cursor: 'default', color: 'var(--muted)' }}>{pool.waiting} waiting</span>}
        {rs > 0 && <span className="chip" style={{ cursor: 'default', color: 'var(--review)' }} data-testid="review-slots-chip">🔍 {rs} for review</span>}
      </div>
      {pool.configurable && pool.max > 0 && (
        <div className="slotbar" data-testid="slotbar">
          <span className="slotbar-label">{active} of {pool.max} slots active</span>
          <div className="slotbar-pick" role="group" aria-label="Active slots">
            {Array.from({ length: pool.max + 1 }, (_, n) => (
              <button key={n} type="button" className={`slotbtn${n === active ? ' on' : ''}`}
                      aria-pressed={n === active} onClick={() => n !== active && pickSlots(n)}>{n}</button>
            ))}
          </div>
          {slotErr && <span className="slotbar-err">{slotErr}</span>}
        </div>
      )}
      <div className="pooltiles">
        {tiles.map(({ run: r, kind }, i) => r ? (
          <div key={r.project} className={`pooltile busy${r.api_error ? ' apierr' : ''}${kind === 'review' ? ' review' : ''}`}
               title={r.api_error ? `${r.title} — API error${r.api_error.reason ? ` (${r.api_error.reason})` : ''}` : r.title}>
            <div className="pt-name">{names[r.project] || r.project}</div>
            {/* An API error replaces the step line: short head, the time on its own line (never cut off) */}
            <div className="pt-sub" style={r.api_error ? { color: 'var(--warn)', fontWeight: 700 } : undefined}>
              {r.api_error ? '🔁 API error' : r.background_wait ? '⏳ waiting for background run' : (r.title || '—')}</div>
            <div className="pt-meta">{r.api_error
              ? (r.api_error.gave_up ? 'gave up' : r.api_error.next_attempt ? `retry ${new Date(r.api_error.next_attempt * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })} · ${r.api_error.attempt}/${r.api_error.max}` : 'retrying')
              : ([r.model, runTime(r.started_at)].filter(Boolean).join(' · ') || '—')}</div>
            <EtaBlock r={r} />
          </div>
        ) : (
          <div key={'free' + i} className={`pooltile free${kind === 'off' ? ' off' : ''}${kind === 'review' ? ' review' : ''}`}>
            <div className="pt-name">{kind === 'off' ? 'switched off' : kind === 'review' ? 'free · review' : 'free'}</div></div>
        ))}
      </div>
      {pool.waiting_reason && <div className="muted" style={{ fontSize: '.75rem', marginTop: '.5rem' }} data-testid="waiting-reason">⏸ {pool.waiting_reason}</div>}
      {(pool.queue || []).length > 0 && <QueueList pool={pool} names={names} reload={() => api.getPool().then(setPool).catch(() => {})} />}
      {!(pool.queue || []).length && (pool.waiting_list || []).some((w) => w.start_text) && (
        <div className="muted" style={{ fontSize: '.75rem', marginTop: '.5rem' }} data-testid="waiting-starts">
          {(pool.waiting_list || []).filter((w) => w.start_text).map((w, i) => (
            <div key={i}>{names[w.project || ''] || w.project || 'task'}: {w.start_text}</div>
          ))}
        </div>
      )}
      {pool.test_runner && (
        <div className="testrunner-line muted" title={pool.test_runner.fresh ? 'Second test machine' : parts(RUNNER_STALE).what + ' ' + parts(RUNNER_STALE).now}>
          <b>Test runner</b>{!pool.test_runner.fresh && <span className="chip" style={{ cursor: 'default', color: 'var(--warn)' }}>stale</span>}
          <span>{testRunnerLine(pool.test_runner)}</span>
          {!pool.test_runner.fresh && <span className="errnow" style={{ flexBasis: '100%' }}><ErrMsg text={RUNNER_STALE} /></span>}
        </div>
      )}
    </div>
  )
}

// ---------- Build → review flow (admins; build/review split, part 2) ----------
const FLOW_STAGES: { id: FlowStage; label: string; hint: string }[] = [
  { id: 'plan', label: 'Plan', hint: 'waiting in the queue' },
  { id: 'build', label: 'Build', hint: 'a builder is working' },
  { id: 'review', label: 'Review', hint: 'checks and reviewer' },
  { id: 'rework', label: 'Rework', hint: 'back to the builder' },
  { id: 'release', label: 'Release', hint: 'green, not live yet' },
  { id: 'live', label: 'Live', hint: 'deployed after green' },
]
const STAGE_LABEL: Record<FlowStage, string> = { plan: 'Plan', build: 'Build', review: 'Review', rework: 'Rework', release: 'Release', live: 'Live', escalated: 'Escalated' }
function sinceText(ts: number | null): string {
  if (!ts) return ''
  const m = Math.max(0, Math.floor((Date.now() / 1000 - ts) / 60))
  return m < 1 ? 'since <1 min' : m < 60 ? `since ${m} min` : m < 1440 ? `since ${Math.floor(m / 60)} h ${m % 60} min` : `since ${Math.floor(m / 1440)} d`
}
function flowDetail(it: FlowItem): string {
  const parts: string[] = []
  if (it.round) parts.push(`round ${it.round} of ${it.rounds_max}`)
  if (it.stage === 'review') {
    parts.push(it.job_phase === 'waiting_runner' ? 'checks waiting' : it.job_phase === 'running' ? 'checks running'
      : it.job_phase === 'in_review' ? 'reviewer deciding' : it.checks_green ? 'checks green, reviewer next' : 'checks red, reviewer next')
  } else if (it.stage === 'rework') {
    parts.push(`${it.findings} finding${it.findings === 1 ? '' : 's'}`)
    parts.push(it.working ? 'builder fixing' : 'waiting for the builder')
  } else if (it.stage === 'release') parts.push(it.release && it.release !== 'none' ? `release: ${it.release}` : 'ready to release')
  else if (it.stage === 'escalated') parts.push('a human decides')
  const s = sinceText(it.since)
  if (s) parts.push(s)
  return parts.join(' · ')
}
// Polls only while the tab is visible; hidden while the switch is off and nothing is in the flow.
function FlowCard({ names, onOpenThread }: { names: Record<string, string>; onOpenThread: (tid: number) => void }) {
  const [flow, setFlow] = useState<ReviewFlow | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => {
    if (document.visibilityState !== 'visible') return
    api.getReviewFlow().then(setFlow).catch(() => {})
  }, [])
  useEffect(() => {
    load(); const t = setInterval(load, 8000)
    document.addEventListener('visibilitychange', load)
    return () => { clearInterval(t); document.removeEventListener('visibilitychange', load) }
  }, [load])
  if (!flow || !Array.isArray(flow.items)) return null
  const jobsTotal = Object.values(flow.jobs || {}).reduce((a, b) => a + b, 0)
  if (flow.mode === 'off' && !flow.items.length && !jobsTotal) return null
  const max = flow.slots?.active ?? flow.slots?.max ?? 0
  const pickSlots = (n: number) => {
    if (busy) return
    setBusy(true); setErr(null)
    api.setReviewSettings({ review_slots: n }).then(load).catch((e) => setErr(String(e?.message || e))).finally(() => setBusy(false))
  }
  const escalated = flow.items.filter((it) => it.stage === 'escalated')
  const shown = flow.items.slice(0, 8)
  return (
    <div className="card pad flowcard" data-testid="flow-card">
      <div className="row" style={{ flexWrap: 'wrap', gap: '.5rem' }}>
        <b>🔀 Build → review flow</b>
        <span className="chip" style={{ cursor: 'default', color: flow.mode === 'off' ? 'var(--muted)' : 'var(--good)' }}>
          {flow.mode === 'off' ? 'switch off' : flow.mode === 'probe' ? 'probe' : 'on'}</span>
        <span className="muted flow-sub">rework up to {flow.settings.rounds_max} rounds, then a human decides</span>
      </div>
      <div className="flowstages" role="list">
        {FLOW_STAGES.map((st) => (
          <div key={st.id} className={`flowstage st-${st.id}${flow.counts[st.id] ? ' has' : ''}`} role="listitem" data-testid={`flow-stage-${st.id}`}>
            <span className="fs-label">{st.label}</span>
            <span className="fs-count">{flow.counts[st.id] || 0}</span>
            <span className="fs-hint">{st.hint}</span>
          </div>
        ))}
      </div>
      {escalated.length > 0 && (
        <div className="flow-alert" role="alert" data-testid="flow-escalated">🛑 {escalated.length} escalated after {flow.settings.rounds_max} rounds — a human decides</div>
      )}
      {shown.length > 0 && (
        <ul className="flowlist">
          {shown.map((it) => (
            <li key={it.thread_id}>
              <button type="button" className="flowrow" onClick={() => onOpenThread(it.thread_id)} data-testid="flow-row">
                <span className={`flowchip st-${it.stage}`}>{STAGE_LABEL[it.stage]}</span>
                <span className="fr-main">
                  <span className="fr-title">{(it.project && names[it.project]) || 'Project'}{it.title ? ` — ${it.title}` : ''}</span>
                  <span className="fr-meta muted">{flowDetail(it) || '\u00a0'}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {!shown.length && <div className="muted" style={{ fontSize: '.8rem' }}>Nothing in the flow right now. Builders hand over with a commit and checks; the review decides.</div>}
      {max > 1 && (
        <div className="slotbar" data-testid="review-slotbar" style={{ margin: 0 }}>
          <span className="slotbar-label">Reviewer slots</span>
          <div className="slotbar-pick" role="group" aria-label="Reviewer slots">
            {Array.from({ length: Math.min(4, max - 1) + 1 }, (_, n) => (
              <button key={n} type="button" className={`slotbtn${n === flow.settings.review_slots ? ' on' : ''}`} disabled={busy}
                      aria-pressed={n === flow.settings.review_slots} onClick={() => n !== flow.settings.review_slots && pickSlots(n)}>{n}</button>
            ))}
          </div>
          <span className="muted" style={{ fontSize: '.75rem' }}>{flow.mode === 'off' ? 'used once the switch is on' : `of ${max} active slots`}</span>
          {err && <span className="slotbar-err"><ErrMsg text={err} /></span>}
        </div>
      )}
    </div>
  )
}

// ---------- Gallery ----------
function Gallery({ onOpen, onOpenThread, isAdmin }: { onOpen: (id: string) => void; onOpenThread: (tid: number) => void; isAdmin: boolean }) {
  const [projects, setProjects] = useState<Project[]>([])
  const [providers, setProviders] = useState<Provider[]>([])
  const [creating, setCreating] = useState(false)
  const [name, setName] = useState(''); const [emoji, setEmoji] = useState('✨'); const [idea, setIdea] = useState('')
  const [provider, setProvider] = useState('demo'); const [model, setModel] = useState(''); const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => {
    api.getProjects().then((r) => setProjects(r.projects)).catch(() => {})
    api.getProviders().then((r) => setProviders(r.providers)).catch(() => {})
  }, [])
  useEffect(() => {
    load(); const t = setInterval(load, 6000); return () => clearInterval(t)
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
      {isAdmin && <QuotaCard />}
      {isAdmin && <FlowCard names={Object.fromEntries(projects.map((p) => [p.id, p.name]))} onOpenThread={onOpenThread} />}
      <button className="btn primary" style={{ width: '100%', padding: '.9rem', marginBottom: '1.2rem' }} onClick={() => setCreating((v) => !v)}>➕ New project</button>
      {creating && (
        <div className="card pad stack" style={{ marginBottom: '1.2rem' }}>
          <div className="row">
            <input className="input" style={{ width: '4rem', textAlign: 'center' }} value={emoji} maxLength={2} onChange={(e) => setEmoji(e.target.value)} />
            <input className="input" placeholder="Project name" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <select className="input" value={provider} onChange={(e) => setProvider(e.target.value)}>
            {providers.filter((p) => p.id !== 'demo' || p.available)
              .map((p) => <option key={p.id} value={p.id} disabled={!p.connected}>{p.label}{p.connected ? '' : ' (connect first)'}</option>)}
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
                    🤖 The AI picks model + intensity for every task. You can change this anytime in the project.
                  </div>
                )}
              </>
            )
          })()}
          <textarea className="area" rows={3} placeholder="First idea (optional) — the agent starts on it right away" value={idea} onChange={(e) => setIdea(e.target.value)} />
          {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
          <div className="row"><button className="btn primary" disabled={busy || !name.trim()} onClick={create}>{busy ? 'creating…' : 'Create'}</button>
            <button className="btn ghost" onClick={() => setCreating(false)}>Cancel</button></div>
        </div>
      )}
      {projects.length === 0 && <div className="card pad muted" style={{ textAlign: 'center' }}>🎈 <ErrMsg text={EMPTY_PROJECTS} /></div>}
      <div className="grid">
        {projects.map((p) => (
          <button key={p.id} className="card pad proj" style={{ borderColor: `${p.accent}44` }} onClick={() => onOpen(p.id)}>
            <div className="top"><span className="emoji">{p.emoji}</span>
              <div style={{ flex: 1 }}><div style={{ fontWeight: 800 }}>{p.name}</div><div className="muted" style={{ fontSize: '.8rem' }}>{p.descr || '—'}</div></div>
              {!!p.unread && <span className="badge" title="new agent replies">{p.unread}</span>}</div>
            <div className="row" style={{ marginTop: '.7rem', fontSize: '.78rem' }}>
              {p.active ? <span className="chip" style={{ color: 'var(--warn)' }}><Working color="var(--warn)" /> working</span>
                : p.live_ready ? <span className="chip" style={{ color: 'var(--good)' }}>● live</span> : <span className="chip muted">new</span>}
              <span className="muted">· {p.threads || 0} {p.threads === 1 ? 'task' : 'tasks'}</span>
            </div>
          </button>
        ))}
      </div>
    </div>
  )
}

// ---------- Change PIN (also the forced first-run flow) ----------
function ChangePin({ forced, onDone, onClose }: { forced: boolean; onDone: () => void; onClose?: () => void }) {
  const [pin, setPin] = useState(''); const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const digits = (v: string) => v.replace(/\D/g, '').slice(0, 12)
  const save = async () => {
    if (pin.length < 4) { setErr('PIN must be 4–12 digits.'); return }
    if (pin !== confirm) { setErr("The two PINs don't match."); return }
    setBusy(true); setErr(null)
    try { await api.changePin(pin); onDone() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <div className="scrim" onClick={forced ? undefined : onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()} style={{ maxWidth: 360 }}>
        <div className="between"><b>{forced ? '🔒 Set your PIN' : '🔒 Change PIN'}</b>
          {!forced && <button className="chip" onClick={onClose}>✕ close</button>}</div>
        {forced && <div className="muted" style={{ fontSize: '.85rem' }}>You're on the default PIN. Choose your own to continue.</div>}
        <input className="input" type="password" inputMode="numeric" placeholder="New PIN (4–12 digits)"
          value={pin} onChange={(e) => setPin(digits(e.target.value))} />
        <input className="input" type="password" inputMode="numeric" placeholder="Repeat new PIN"
          value={confirm} onChange={(e) => setConfirm(digits(e.target.value))} />
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
        <button className="btn primary" disabled={busy || !pin} onClick={save}>{busy ? 'saving…' : 'Save PIN'}</button>
      </div>
    </div>
  )
}

// ---------- Admin: user management ----------
function AdminUsersModal({ meName, onClose }: { meName: string; onClose: () => void }) {
  const [users, setUsers] = useState<User[]>([])
  const [name, setName] = useState(''); const [pin, setPin] = useState('')
  const [emoji, setEmoji] = useState('🙂'); const [role, setRole] = useState('member')
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => api.getUsers().then((r) => setUsers(r.users)).catch(() => {}), [])
  useEffect(() => { load() }, [load])
  const add = async () => {
    setBusy(true); setErr(null)
    try { await api.addUser(name.trim(), pin, role, emoji); setName(''); setPin(''); setEmoji('🙂'); setRole('member'); await load() }
    catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const remove = async (n: string) => {
    if (!confirm(`Remove ${n}?`)) return
    try { await api.removeUser(n); await load() } catch (e) { alert(String((e as Error).message)) }
  }
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>👥 Users</b><button className="chip" onClick={onClose}>✕ close</button></div>
        <div className="stack" style={{ gap: '.25rem' }}>
          {users.map((u) => (
            <div key={u.name} className="between filerow">
              <span className="row"><span>{u.emoji}</span><b>{u.name}</b>
                <span className="chip muted">{u.role}</span>
                {u.must_change && <span className="chip" style={{ color: 'var(--warn)' }}>default PIN</span>}</span>
              {u.name.toLowerCase() !== meName.toLowerCase()
                ? <button className="chip" style={{ color: 'var(--bad)' }} onClick={() => remove(u.name)}>remove</button>
                : <span className="chip muted">you</span>}
            </div>
          ))}
        </div>
        <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
          <b style={{ fontSize: '.9rem' }}>Add a user</b>
          <div className="row">
            <input className="input" style={{ width: '3.6rem', textAlign: 'center' }} value={emoji} maxLength={2} onChange={(e) => setEmoji(e.target.value)} />
            <input className="input" placeholder="Name" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="row">
            <input className="input" type="password" inputMode="numeric" placeholder="PIN (4–12 digits)"
              value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 12))} />
            <select className="input" style={{ width: 'auto' }} value={role} onChange={(e) => setRole(e.target.value)}>
              <option value="member">member</option><option value="admin">admin</option>
            </select>
          </div>
          {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
          <button className="btn primary" disabled={busy || !name.trim() || pin.length < 4} onClick={add}>{busy ? 'adding…' : 'Add user'}</button>
        </div>
      </div>
    </div>
  )
}

// ---------- real plan-limit status (per-user Claude account connect) ----------
function fmtResetTime(r: string | null | undefined): string | null {
  if (!r) return null
  const d = new Date(r)
  return isNaN(d.getTime()) ? null : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

function PlanLimitSection() {
  const [pl, setPl] = useState<PlanLimit | null>(null)
  const [connecting, setConnecting] = useState(false)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const load = () => api.getPlanLimit().then(setPl).catch(() => setPl({ connected: false }))
  useEffect(() => { load() }, [])

  const start = async () => {
    setErr('')
    try {
      const { url } = await api.planLimitStart()
      window.open(url, '_blank', 'noopener')
      setConnecting(true)
    } catch { setErr('Could not start — try again.') }
  }
  const finish = async () => {
    setBusy(true); setErr('')
    try { await api.planLimitFinish(code.trim()); setConnecting(false); setCode(''); await load() }
    catch (e: any) { setErr(e?.message || 'Could not connect — check the code.') }
    finally { setBusy(false) }
  }
  const disconnect = async () => { await api.planLimitDisconnect().catch(() => {}); await load() }

  if (!pl) return null
  const box = { background: 'var(--surface-2)' }

  if (pl.connected && pl.available) {
    const r = fmtResetTime(pl.session?.resets_at)
    return (
      <div className="card pad stack" style={{ ...box, gap: '.3rem' }}>
        <div className="between">
          <b style={{ fontSize: '.85rem' }}>Your Claude plan</b>
          <button className="chip" onClick={disconnect} title="Disconnect this Claude account">Disconnect</button>
        </div>
        <div className="row" style={{ gap: '.6rem', flexWrap: 'wrap' }}>
          {pl.session?.pct != null &&
            <span>Session <b>{pl.session.pct}%</b>{r ? <span className="muted"> · resets {r}</span> : null}</span>}
          {pl.weekly?.pct != null && <span className="muted">Week <b>{pl.weekly.pct}%</b></span>}
        </div>
      </div>
    )
  }
  return (
    <div className="card pad stack" style={{ ...box, gap: '.35rem' }}>
      <b style={{ fontSize: '.85rem' }}>Your Claude plan {pl.connected && <span className="muted">· connected (usage unavailable right now)</span>}</b>
      {!connecting ? (
        <>
          <div className="muted" style={{ fontSize: '.78rem' }}>
            Connect your Claude account to see your live session &amp; weekly usage. Read-only; you can disconnect anytime.
          </div>
          <button className="chip" onClick={start} style={{ alignSelf: 'flex-start' }}>🔗 Connect Claude account</button>
        </>
      ) : (
        <>
          <div className="muted" style={{ fontSize: '.78rem' }}>Authorize in the opened tab, then paste the code shown there:</div>
          <input className="input" placeholder="Paste code here" value={code} onChange={(e) => setCode(e.target.value)} />
          <div className="row" style={{ gap: '.4rem' }}>
            <button className="chip primary" disabled={busy || !code.trim()} onClick={finish}>{busy ? '…' : 'Connect'}</button>
            <button className="chip" onClick={() => { setConnecting(false); setCode(''); setErr('') }}>Cancel</button>
          </div>
        </>
      )}
      {err && <div className="muted" style={{ color: 'var(--bad)', fontSize: '.76rem' }} role="alert"><ErrMsg text={err} /></div>}
    </div>
  )
}

// ---------- Usage ----------
function UsageModal({ onClose }: { onClose: () => void }) {
  const [u, setU] = useState<UsageSummary | null>(null)
  const [mu, setMu] = useState<import('./types').ModelUsage | null>(null)
  useEffect(() => { api.getUsage().then(setU).catch(() => {}); api.getModelUsage().then(setMu).catch(() => {}) }, [])
  const fmt = (n: number) => n.toLocaleString()
  const money = (n: number) => `$${n.toFixed(n < 1 ? 4 : 2)}`
  const Stat = ({ label, s }: { label: string; s: { tokens: number; cost: number; runs: number } }) => (
    <div className="card pad" style={{ flex: 1, background: 'var(--surface-2)' }}>
      <div className="muted" style={{ fontSize: '.72rem' }}>{label}</div>
      <div style={{ fontWeight: 800, fontSize: '1.2rem' }}>{money(s.cost)}</div>
      <div className="muted" style={{ fontSize: '.76rem' }}>{fmt(s.tokens)} tokens · {s.runs} runs</div>
    </div>
  )
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>📊 Usage</b><button className="chip" onClick={onClose}>✕ close</button></div>
        <PlanLimitSection />
        {!u ? <div className="muted pad">Loading…</div> : (
          <>
            <div className="row" style={{ gap: '.6rem', alignItems: 'stretch' }}>
              <Stat label="Today" s={u.today} /><Stat label="All time" s={u.total} />
            </div>
            {u.by_provider.length > 0 && (
              <div className="stack" style={{ gap: '.2rem' }}>
                <div className="muted" style={{ fontSize: '.76rem' }}>By provider</div>
                {u.by_provider.map((p) => (
                  <div key={p.provider} className="between filerow">
                    <b>{p.provider}</b>
                    <span className="muted" style={{ fontSize: '.82rem' }}>{fmt(p.tokens)} tok · {money(p.cost)} · {p.runs} runs</span>
                  </div>
                ))}
              </div>
            )}
            <div className="muted" style={{ fontSize: '.72rem' }}>Output-token usage as reported by each provider. Demo runs are free.</div>
          </>
        )}
        {/* 🤖 Auto-mode overview: which model·intensity combo ran most */}
        {mu?.available && mu.rows.length > 0 && (() => {
          const maxN = Math.max(1, ...mu.rows.map((r) => r.count))
          return (
            <div className="stack" style={{ gap: '.3rem' }}>
              <div className="between" style={{ fontSize: '.76rem' }}>
                <span className="muted">🧠 Model usage (tasks)</span>
                <span className="muted">{mu.top && <b>{mu.top.label}</b>} · {mu.total} total
                  {mu.auto_total > 0 && ` · ${Math.round((mu.auto_total / mu.total) * 100)}% 🤖`}</span>
              </div>
              {mu.rows.slice(0, 6).map((r) => (
                <div key={r.model + r.effort} className="row" style={{ gap: '.5rem', fontSize: '.8rem' }}>
                  <span style={{ width: '8rem', flex: '0 0 auto' }} title={r.label}>{r.label}</span>
                  <div style={{ flex: 1, height: 12, borderRadius: 6, background: 'var(--surface-2)', overflow: 'hidden' }}>
                    <div style={{ width: `${(r.count / maxN) * 100}%`, height: '100%', background: 'var(--accent, #8b5cf6)' }} />
                  </div>
                  <span className="muted" style={{ width: '4rem', textAlign: 'right', flex: '0 0 auto' }}>
                    {r.count}{r.auto > 0 ? ` · ${r.auto}🤖` : ''}</span>
                </div>
              ))}
            </div>
          )
        })()}
      </div>
    </div>
  )
}

// ---------- Banners ----------
function LimitBanner() {
  const [l, setL] = useState<LimitStatus | null>(null)
  useEffect(() => {
    let alive = true; const f = () => api.getLimit().then((d) => { if (alive) setL(d) }).catch(() => {})
    f(); const t = setInterval(f, 30000); return () => { alive = false; clearInterval(t) }
  }, [])
  if (!l?.active) return null
  const when = l.reset_known && l.resumes_at ? ` at ${l.resumes_at}` : ' once the limit resets'
  return <div className="banner warn">⏸️ Usage limit reached — agents pause and resume automatically{when}.</div>
}

function plural(n: number, one: string, many: string) { return `${n} ${n === 1 ? one : many}` }

/** Release notes as plain blocks (no HTML from the notes ever reaches the page). */
function ReleaseNotes({ notes, url }: { notes?: string; url: string }) {
  const { blocks, more } = parseNotes(notes || '')
  return (
    <div className="notes" aria-label="Release notes">
      {blocks.length === 0
        ? <div className="muted">This release has no notes. <a href={url} target="_blank" rel="noreferrer">Open the release page ↗</a></div>
        : <>
          {blocks.map((b, i) => b.kind === 'heading'
            ? <div key={i} className="notes-h">{b.text}</div>
            : <div key={i} className={b.kind === 'item' ? 'notes-li' : 'notes-p'}>{b.text}</div>)}
          {more > 0 && <div className="muted notes-p">…and {plural(more, 'more line', 'more lines')}. <a href={url} target="_blank" rel="noreferrer">Full release notes ↗</a></div>}
        </>}
    </div>
  )
}

type Busy = { message: string; running: number; waiting: number }

/** The updater's result in plain words (code 10 = rolled back, 8 = compose problem, 11 = rollback incomplete). */
function updateFailText(last: { code: string; text: string }): string {
  if (last.code === '10') return 'The new version did not start, so AIWerkstatt went back to the previous version by itself. Nothing is lost.'
  if (last.code === '11') return 'The update failed and the previous version could not be restarted by itself. What now? Run “docker compose up -d --build” in the install folder.'
  if (last.code === 'timeout') return 'The updater did not report back in time. What now? Reload the page; if the old version is still shown, see “Update” in the README.'
  return `${last.text.replace(/;? ?nothing changed\.?$/, '')}. Nothing was changed.`
}

function UpdateDialog({ u, onClose, onStarted, onScheduled }: {
  u: UpdateInfo; onClose: () => void; onStarted: () => void; onScheduled: () => void
}) {
  const [busy, setBusy] = useState<Busy | null>(null)
  const [sending, setSending] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const go = async (when: 'now' | 'after_tasks') => {
    setSending(true); setErr(null)
    try {
      const r = await api.installUpdate(when)
      if (!r.ok) { setBusy({ message: r.message, running: r.running, waiting: r.waiting }); return }
      if (when === 'after_tasks') onScheduled(); else onStarted()
    } catch (e) { setErr(String((e as Error).message)) }
    finally { setSending(false) }
  }
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" role="dialog" aria-modal="true" aria-label={`Update to ${u.latest}`} onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>⤴️ Update to v{u.latest}</b><button className="chip" onClick={onClose}>✕ close</button></div>
        <div className="muted" style={{ fontSize: '.82rem' }}>You have v{u.current}. What’s new in v{u.latest}:</div>
        <ReleaseNotes notes={u.notes} url={u.url} />
        <div className="muted" style={{ fontSize: '.8rem' }}>
          Your projects, data and settings stay untouched. If the new version does not start, the previous one comes back by itself.
        </div>
        {busy && (
          <div className="update-busy">
            <b>{plural(busy.running, 'task is', 'tasks are')} still working.</b>{' '}
            Updating now would interrupt {busy.running === 1 ? 'it' : 'them'}. With “Update after current tasks”, new tasks wait,
            the running ones finish, then the update starts by itself. You can cancel it until then.
            {busy.waiting > 0 && <> {plural(busy.waiting, 'task waits', 'tasks wait')} in the queue already.</>}
          </div>
        )}
        {err && <div style={{ color: 'var(--bad)', fontSize: '.82rem' }}>{err}</div>}
        <div className="update-actions">
          {busy
            ? <button className="btn primary" disabled={sending} onClick={() => go('after_tasks')}>⏳ Update after current tasks</button>
            : <button className="btn primary" disabled={sending} onClick={() => go('now')}>⤴️ Update now</button>}
          <button className="btn" onClick={onClose}>Cancel</button>
          <a className="update-link" href={u.url} target="_blank" rel="noreferrer">Release page ↗</a>
        </div>
      </div>
    </div>
  )
}

function UpdateBanner() {
  const [u, setU] = useState<UpdateInfo | null>(null)
  const [hidden, setHidden] = useState(false)
  const [state, setState] = useState<'idle' | 'checking' | 'updating' | 'error'>('idle')
  const [failed, setFailed] = useState<string | null>(null)
  const [checked, setChecked] = useState(false)
  const [dialog, setDialog] = useState(false)
  const [guard, setGuard] = useState<UpdateGuard | null>(null)
  const target = useRef<string | null>(null)
  useEffect(() => {
    api.getUpdate().then((d) => { setU(d); setGuard(d.guard || null); if (d.guard?.phase === 'install') startWatching(d.guard.target || d.latest) }).catch(() => {})
  }, [])
  // While an update is scheduled, follow its state: it starts by itself once the running tasks are done.
  useEffect(() => {
    if (guard?.phase !== 'drain') return
    const t = setInterval(() => {
      api.getUpdateStatus().then((g) => {
        setGuard(g)
        if (g.phase === 'install') startWatching(g.target || u?.latest || null)
        else if (!g.phase && g.last && g.last.code !== '0') setFailed(updateFailText(g.last))
      }).catch(() => {})
    }, 5000)
    return () => clearInterval(t)
  }, [guard?.phase])
  const check = async () => {
    setState('checking'); setHidden(false)
    try { const d = await api.getUpdate(true); setU(d); setGuard(d.guard || null); setChecked(true); setState('idle') }
    catch { setState('error') }
  }
  function startWatching(version: string | null) {
    target.current = version
    setDialog(false); setState('updating'); setFailed(null)
    let tries = 0
    const poll = () => Promise.all([api.getHealth(), api.getUpdateStatus().catch(() => null)]).then(([h, g]) => {
      if (!target.current || h.version === target.current) { location.reload(); return }
      // the updater reported back without the new version: it rolled back (or refused) — the old one keeps running
      if (g && !g.phase && g.last && g.last.code !== '0') { setGuard(g); setFailed(updateFailText(g.last)); setState('idle'); return }
      if (++tries > 200) { setState('error'); return }
      setTimeout(poll, 3000)
    }).catch(() => { if (++tries > 200) { setState('error'); return } setTimeout(poll, 3000) })
    setTimeout(poll, 6000)
  }
  const cancelScheduled = async () => {
    try { await api.cancelUpdate() } catch { /* already started or gone: the status poll shows it */ }
    api.getUpdateStatus().then(setGuard).catch(() => setGuard(null))
  }
  if (state === 'updating')
    return <div className="banner info"><Working color="var(--accent)" /><span>Updating to {target.current || u?.latest}… AIWerkstatt is rebuilding and will reload automatically (a few minutes). New tasks wait until it is back.</span></div>
  if (guard?.phase === 'drain')
    return (
      <div className="banner info" data-layout-ok="the cancel button sits at the right edge of the banner on purpose (flex spacer)">
        <span>⏳ Update to v{guard.target || u?.latest} is scheduled. It starts by itself once {guard.running > 0 ? plural(guard.running, 'running task finishes', 'running tasks finish') : 'the running tasks finish'}; new tasks wait until the update is done.</span>
        <span className="spacer" />
        <button className="chip" onClick={cancelScheduled}>Cancel scheduled update</button>
      </div>
    )
  const failNote = failed && <span style={{ color: 'var(--bad)' }}>The update did not go through. {failed}</span>
  if (!hidden && u?.update_available)
    return (
      <>
        <div className="banner info" data-layout-ok="dismiss sits at the right edge of the banner on purpose (flex spacer)">
          <span>🎉 AIWerkstatt {u.latest} is available (you have {u.current}).</span>
          <button className="btn primary" style={{ padding: '.3rem .8rem' }} onClick={() => setDialog(true)}>What’s new &amp; update</button>
          {state === 'error' && <span style={{ color: 'var(--bad)' }}>The update did not finish in time. What now? Reload the page; if the old version is still shown, see “Update” in the README.</span>}
          {failNote}
          <span className="spacer" />
          <button className="chip" onClick={() => setHidden(true)}>dismiss</button>
        </div>
        {dialog && <UpdateDialog u={u} onClose={() => setDialog(false)}
          onStarted={() => startWatching(u.latest)}
          onScheduled={() => {
            setDialog(false)
            api.getUpdateStatus().then((g) => { setGuard(g); if (g.phase === 'install') startWatching(g.target || u.latest) }).catch(() => {})
          }} />}
      </>
    )
  // No update pending (fresh, dismissed, or not yet checked): always offer an active,
  // live check — a plain reload uses the 1-hour cache, this asks GitHub right now.
  return (
    <div style={{ maxWidth: 940, margin: '0 auto', display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '.6rem', padding: '.45rem 1rem .5rem', fontSize: '.85rem' }}>
      <button className="chip" onClick={check} disabled={state === 'checking'} title="Ask GitHub for the latest release right now">
        {state === 'checking' ? 'Checking…' : '⟳ Check for updates'}
      </button>
      {state === 'error'
        ? <span style={{ color: 'var(--bad)' }}>Couldn’t reach GitHub. What now? Check the internet connection and try again in a minute.</span>
        : checked && u && !u.update_available
          ? <span style={{ color: 'var(--good)' }}>✓ You’re on the latest{u.current ? ` (v${u.current})` : ''}.</span>
          : u?.current ? <span style={{ color: 'var(--muted)' }}>Running v{u.current}.</span> : null}
      {failNote}
    </div>
  )
}

// ---------- Self-reload after an update ----------
// A new build is detected without any backend support: Vite hashes the bundle (`index-<hash>.js`), so a
// freshly fetched index.html that names a different bundle means a new version is live. The page then
// reloads itself — but never over an unsent draft, a focused field or a running write — and shows a
// banner only as a fallback when it could not reload for a while.
const BUNDLE_RE = /index-([A-Za-z0-9_-]+)\.js/
const RELOAD_POLL_MS = 60000
const RELOAD_CHECK_MS = 3000
const RELOAD_BANNER_MS = 45000
const watch = { lastInput: Date.now(), writes: 0, installed: false }
function installWatch() {
  if (watch.installed) return
  watch.installed = true
  const touch = () => { watch.lastInput = Date.now() }
  for (const ev of ['pointerdown', 'keydown', 'touchstart', 'wheel', 'scroll', 'input'])
    window.addEventListener(ev, touch, { capture: true, passive: true })
  // Every non-GET request (sending a task, an upload) counts until it has finished.
  const orig = window.fetch.bind(window)
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const m = (init?.method || (input instanceof Request ? input.method : 'GET')).toUpperCase()
    if (m === 'GET' || m === 'HEAD') return orig(input, init)
    watch.writes++
    return orig(input, init).finally(() => { watch.writes = Math.max(0, watch.writes - 1) })
  }
}
function pageState() {
  return {
    visible: document.visibilityState === 'visible',
    idleMs: Date.now() - watch.lastInput,
    focusInField: focusInField(document as never),
    draft: hasDraft(document as never),
    pendingWrites: watch.writes,
  }
}
function AutoReload() {
  const [next, setNext] = useState<string | null>(null)   // hash of the new bundle
  const [banner, setBanner] = useState(false)
  // 1) detect a new version: every 60 s and right when the tab becomes visible again
  useEffect(() => {
    installWatch()
    let own: string | null = null
    for (const s of Array.from(document.querySelectorAll('script[src]'))) {
      const m = (s as HTMLScriptElement).src.match(BUNDLE_RE)
      if (m) { own = m[1]; break }
    }
    if (!own) return                      // dev server etc. → nothing to compare
    let alive = true, found = false
    let timer: number
    const check = async () => {
      if (found) return
      try {
        const html = await fetch(`/?_v=${Date.now()}`, { cache: 'no-store' }).then((r) => r.text())
        const m = html.match(BUNDLE_RE)
        if (alive && m && m[1] !== own) { found = true; setNext(m[1]) }
      } catch { /* offline or restarting → try again next time */ }
    }
    const tick = () => { check().finally(() => { if (alive && !found) timer = window.setTimeout(tick, RELOAD_POLL_MS) }) }
    timer = window.setTimeout(tick, RELOAD_POLL_MS)
    const vis = () => { if (document.visibilityState === 'visible') check() }
    document.addEventListener('visibilitychange', vis)
    return () => { alive = false; clearTimeout(timer); document.removeEventListener('visibilitychange', vis) }
  }, [])
  // 2) new version found → reload as soon as it is safe; otherwise fall back to the banner
  useEffect(() => {
    if (!next) return
    if (loopGuard(sessionStorage, next)) { setBanner(true); return }   // this version was already tried once
    const go = (immediate: boolean) => {
      if (!reloadAllowed(pageState(), { immediate })) return
      try { sessionStorage.setItem('aiw_autoreload', next) } catch { /* private mode → fine */ }
      location.reload()
    }
    go(false)
    const iv = window.setInterval(() => go(false), RELOAD_CHECK_MS)
    const vis = () => go(true)            // to the background or back: at once, if there is no draft
    document.addEventListener('visibilitychange', vis)
    const bt = window.setTimeout(() => setBanner(true), RELOAD_BANNER_MS)
    return () => { clearInterval(iv); clearTimeout(bt); document.removeEventListener('visibilitychange', vis) }
  }, [next])
  if (!next || !banner) return null
  return (
    <div className="banner info">
      <span>✨ A new version is available.</span>
      <button className="btn primary" style={{ padding: '.3rem .8rem' }} onClick={() => {
        if (hasDraft(document as never) && !window.confirm('You have unsent text. Reload anyway?')) return
        location.reload()
      }}>🔄 Reload</button>
    </div>
  )
}

// ---------- Onboarding ----------
function Onboarding({ onClose }: { onClose: () => void }) {
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()} style={{ maxWidth: 470 }}>
        <div className="between"><b>👋 Welcome to AIWerkstatt</b><button className="chip" onClick={onClose}>✕</button></div>
        <ol className="stack" style={{ paddingLeft: '1.1rem', gap: '.5rem', margin: 0 }}>
          <li><b>Connect a provider.</b> Open <b>⚙️ Providers</b> and add a Claude, OpenAI or Gemini key — or just use the zero-key <b>Demo</b>.</li>
          <li><b>Create a project.</b> Give it a name and a first idea; the agent starts building right away.</li>
          <li><b>Chat with it.</b> Follow up in plain words, watch the live activity, open the app it builds.</li>
          <li><b>Publish when ready.</b> Leak-scan a project and push it to GitHub — or download it as a zip — from its page.</li>
        </ol>
        <button className="btn primary" onClick={onClose}>Let's go 🚀</button>
      </div>
    </div>
  )
}

// ---------- Live activity strip (project view) ----------
function ActivityStrip({ id }: { id: string }) {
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
function VaultPanel({ id }: { id: string }) {
  const [open, setOpen] = useState(false)
  const [data, setData] = useState<import('./types').VaultData | null>(null)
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
function PublishPanel({ id, initial, isAdmin }: { id: string; initial: PublishStatus; isAdmin: boolean }) {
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

// ---------- App shell ----------
type View = { v: 'gallery' } | { v: 'project'; id: string } | { v: 'thread'; tid: number; accent: string }

export default function App() {
  const [me, setMe] = useState<Me | null>(null)
  const [view, setView] = useState<View>({ v: 'gallery' })
  const [showProviders, setShowProviders] = useState(false)
  const [showUsage, setShowUsage] = useState(false)
  const [showUsers, setShowUsers] = useState(false)
  const [showAccount, setShowAccount] = useState(false)
  const [showHelp, setShowHelp] = useState(false)
  const [onboard, setOnboard] = useState(() => !localStorage.getItem('aiw_onboarded'))
  const [version, setVersion] = useState('')
  const [down, setDown] = useState(false)
  // A dead server is not "signed out": keep the screen, say what's wrong, retry by itself.
  const refreshMe = useCallback(() => api.getMe().then((m) => { setDown(false); setMe(m) })
    .catch((e) => { if ((e as { network?: boolean }).network || ((e as { status?: number }).status ?? 0) >= 500) setDown(true); else setMe({ logged_in: false, users: [] }) }), [])
  useEffect(() => { refreshMe() }, [refreshMe])
  useEffect(() => { if (!down) return; const t = setInterval(refreshMe, 5000); return () => clearInterval(t) }, [down, refreshMe])
  useEffect(() => { api.getHealth().then((h) => setVersion(h.version)).catch(() => {}) }, [])

  if (!me) return down
    ? <div className="center"><div className="card pad stack" style={{ maxWidth: 420, textAlign: 'center' }} role="alert"><div style={{ fontSize: '1.6rem' }}>📡</div><ErrMsg text={OFFLINE} /></div></div>
    : <div className="center muted">Loading…</div>
  if (!me.logged_in) return <Login users={me.users} onDone={refreshMe} version={version} />

  const user: User = me.user
  const isAdmin = user.role === 'admin'
  const closeOnboard = () => { setOnboard(false); setShowHelp(false); localStorage.setItem('aiw_onboarded', '1') }
  return (
    <>
      <div className="hdr">
        <span className="emoji" style={{ fontSize: '1.4rem', cursor: 'pointer' }} onClick={() => setView({ v: 'gallery' })}>🛠️</span>
        <div className="brand" style={{ cursor: 'pointer' }} onClick={() => setView({ v: 'gallery' })}>AIWerkstatt<small>self-hosted AI app workshop</small></div>
        <div className="spacer" />
        <button className="chip" onClick={() => setShowProviders(true)}>⚙️ Providers</button>
        <button className="chip" onClick={() => setShowUsage(true)}>📊 Usage</button>
        {isAdmin && <button className="chip" onClick={() => setShowUsers(true)}>👥 Users</button>}
        <button className="chip" title="Help" onClick={() => setShowHelp(true)}>❔</button>
        <button className="chip" title="Account · change PIN" onClick={() => setShowAccount(true)}>{user.emoji} {user.name}</button>
        {version && <span className="chip muted" title="Running version">v{version}</span>}
        <button className="chip" onClick={() => api.logout().then(refreshMe)}>Sign out</button>
      </div>
      {isAdmin && <UpdateBanner />}
      <OfflineBanner />
      <AutoReload />
      <LimitBanner />
      {view.v === 'gallery' && <Gallery isAdmin={isAdmin} onOpen={(id) => setView({ v: 'project', id })}
        onOpenThread={(tid) => setView({ v: 'thread', tid, accent: '#7c6cf0' })} />}
      {view.v === 'project' && <ProjectView id={view.id} isAdmin={isAdmin} onBack={() => setView({ v: 'gallery' })}
        onOpenThread={(tid) => setView({ v: 'thread', tid, accent: '#7c6cf0' })} />}
      {view.v === 'thread' && <ThreadView tid={view.tid} accent={view.accent} isAdmin={isAdmin} onBack={() => { const cur = view; setView({ v: 'gallery' }); void cur }} />}
      {showProviders && <ProvidersModal onClose={() => setShowProviders(false)} isAdmin={isAdmin} />}
      {showUsage && <UsageModal onClose={() => setShowUsage(false)} />}
      {showUsers && isAdmin && <AdminUsersModal meName={user.name} onClose={() => setShowUsers(false)} />}
      {showAccount && <ChangePin forced={false} onDone={() => { setShowAccount(false); refreshMe() }} onClose={() => setShowAccount(false)} />}
      {(onboard || showHelp) && !user.must_change && <Onboarding onClose={closeOnboard} />}
      {user.must_change && <ChangePin forced onDone={refreshMe} />}
    </>
  )
}
