import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import * as api from '../api'
import { ErrMsg, NoAccessPage } from '../ui'
import { Overlay } from '../overlay/Overlay'
import { fmtDateTime, t } from '../i18n'
import { useGuest } from '../security/role'
import { refreshChatUnread } from '../chatUnread'
import { SETUP_LATER_KEY, setupLaterActive, type WorkView } from '../chiefWork'
import { SetupCard, WorkList, WorkPanel } from './ChiefWork'
import {
  ATTACH_MAX, actionId, canWrite, checkAttachment, fmtBytes, groupStarts, guessMime, isCritical, keyboardInset, lastId,
  modeId, msgStateId, previewable, proposalStateId, stateId, type ChatAttachment, type ChatMessage, type ChatView, type ProposalCard, type QuestionCard,
} from '../chat'

const POLL_MS = 4000
type Pending = { name: string; mime: string; data: string; size: number }

/** "Later" on the setup card: remembered in this browser for a week (docs/chief-central.md). */
const setupHidden = (now: number): boolean => { try { return setupLaterActive(localStorage.getItem(SETUP_LATER_KEY), now) } catch { return false } }
const hideSetup = (now: number) => { try { localStorage.setItem(SETUP_LATER_KEY, String(now)) } catch { /* private mode: hidden for this visit only */ } }

const clock = (iso: string) => fmtDateTime(iso, { hour: '2-digit', minute: '2-digit' })
const dayTime = (iso: string) => fmtDateTime(iso, { dateStyle: 'medium', timeStyle: 'short' })

function fileData(f: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(String(r.result).split(',', 2)[1] || '')
    r.onerror = () => reject(new Error(t('chat.attach.read')))
    r.readAsDataURL(f)
  })
}

/** An image preview; a tiny or broken image falls back to a clean file tile with the name (never an empty box). */
function ImageAttachment({ a }: { a: ChatAttachment }) {
  const [plain, setPlain] = useState(false)
  if (plain) return <a className="chatfile" href={a.url} target="_blank" rel="noopener noreferrer" data-image="plain"><span aria-hidden>🖼️</span><span className="chatfname">{a.name}</span><span className="muted tnum">{fmtBytes(a.size)}</span></a>
  return (
    <a className="chatimg" href={a.url} target="_blank" rel="noopener noreferrer" aria-label={a.name} title={a.name}>
      <img src={a.url} alt={a.name} loading="lazy" onError={() => setPlain(true)}
        onLoad={(e) => { if (!previewable(e.currentTarget.naturalWidth, e.currentTarget.naturalHeight)) setPlain(true) }} />
    </a>
  )
}

function Attachments({ m }: { m: ChatMessage }) {
  if (!m.attachments.length) return null
  return (
    <div className="chatatts">
      {m.attachments.map((a) => a.image
        ? <ImageAttachment key={a.id} a={a} />
        : <a key={a.id} className="chatfile" href={a.url} target="_blank" rel="noopener noreferrer"><span aria-hidden>📄</span><span className="chatfname">{a.name}</span><span className="muted tnum">{fmtBytes(a.size)}</span></a>)}
    </div>
  )
}

/** The Chief's settings (admins): mode, model, effort and whether members may write, in a sheet behind the gear. */
function ChiefSettings({ view, onClose, onMode, onModel, onMemberWrite }: {
  view: ChatView; onClose: () => void; onMode: (m: string) => void; onModel: (model: string, effort: string) => void; onMemberWrite: (on: boolean) => void
}) {
  // the shared overlay stack (overlay/Overlay.tsx): portal, page lock, inert background, focus, Escape, swipe down
  return (
    <Overlay className="chiefscrim" onClose={onClose}>
      <section className="card modal stack chiefsheet" role="dialog" aria-modal="true" aria-label={t('chief.home.settings')} data-sheet="chief">
        <div className="between">
          <b>⚙️ {t('chief.home.settings')}</b>
          <button type="button" className="chip chatgearclose" onClick={onClose}>✕ {t('company.sheet.close')}</button>
        </div>
        <label className="chatchip"><span className="muted">{t('chat.mode.label')}</span>
          <select className="input sel-auto" value={view.mode} onChange={(e) => onMode(e.target.value)} aria-label={t('chat.mode.label')}>
            {view.modes.map((m) => <option key={m} value={m}>{t(`chat.mode.${modeId(m)}`)}</option>)}
          </select></label>
        <p className="muted chathint">{t(`chat.mode.${modeId(view.mode)}.hint`)}</p>
        <label className="chatchip"><span className="muted">{t('chat.model.label')}</span>
          <select className="input sel-auto" value={view.chief.model} onChange={(e) => onModel(e.target.value, view.chief.effort)} aria-label={t('chat.model.label')}>
            {!view.chief.models.some((m) => m.id === view.chief.model) && <option value={view.chief.model}>{view.chief.model}</option>}
            {view.chief.models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
          </select></label>
        {view.chief.efforts.length > 0 && (
          <label className="chatchip"><span className="muted">{t('chat.effort.label')}</span>
            <select className="input sel-auto" value={view.chief.effort} onChange={(e) => onModel(view.chief.model, e.target.value)} aria-label={t('chat.effort.label')}>
              <option value="">{t('chat.effort.default')}</option>
              {view.chief.efforts.map((x) => <option key={x} value={x}>{x}</option>)}
            </select></label>
        )}
        <label className="chatchip chatcheck">
          <input type="checkbox" checked={view.member_write} onChange={(e) => onMemberWrite(e.target.checked)} />
          <span>{t('chat.member.setting')}</span></label>
      </section>
    </Overlay>
  )
}

function QuestionBox({ m, q, write, onDone }: { m: ChatMessage; q: QuestionCard; write: boolean; onDone: () => void }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [hold, setHold] = useState(false)
  const send = async (answer: string, force = false) => {
    setBusy(true); setErr('')
    try {
      const r = await api.answerQuestion(q.id, answer, force)
      if (r.secret) setHold(true); else { setHold(false); onDone() }
    } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <section className="chatcard" data-card="question" data-state={q.state} aria-label={t('chat.question.label')}>
      <div className="chatcardhead"><span aria-hidden>❓</span><b>{t('chat.question.label')}</b></div>
      <p className="chatq">{m.text}</p>
      {q.state === 'answered' ? <p className="chatanswered">{t('chat.question.answered', { answer: q.answer })}</p>
        : !write ? null
        : q.options.length ? (
          <div className="chatopts">{q.options.map((o) => <button key={o} type="button" className="btn" disabled={busy} onClick={() => send(o)}>{o}</button>)}</div>
        ) : (
          <div className="chatfree">
            <input className="input" value={text} maxLength={2000} aria-label={t('chat.question.free')} placeholder={t('chat.question.free')} onChange={(e) => setText(e.target.value)} />
            <button type="button" className="btn primary" disabled={busy || !text.trim()} onClick={() => send(text)}>{t('chat.question.send')}</button>
          </div>
        )}
      {hold && <div className="chathold" role="alert"><b>{t('chat.secret.title')}</b>
        <div className="chatopts"><button type="button" className="btn" onClick={() => send(text, true)}>{t('chat.secret.sendAnyway')}</button></div></div>}
      {err && <p className="chaterr" role="alert"><ErrMsg text={err} /></p>}
    </section>
  )
}

function ProposalBox({ m, p, admin, onDone }: { m: ChatMessage; p: ProposalCard; admin: boolean; onDone: () => void }) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const decide = async (approve: boolean) => {
    setBusy(true); setErr('')
    try {
      if (approve && isCritical(p.action)) await api.approveProposal(p.id)
      else await api.decideChiefProposal(p.id, approve)
      onDone()
    } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }
  const st = proposalStateId(p.state)
  return (
    <section className="chatcard" data-card="proposal" data-state={st} aria-label={t('chat.proposal.label')}>
      <div className="between chatcardhead">
        <span><span aria-hidden>📝</span> <b>{t('chat.proposal.label')}</b> · {t(`chat.action.${actionId(p.action)}`)}</span>
        <span className="chip nowrap" data-state={st}>{t(`chat.proposal.${st}`)}</span>
      </div>
      <p className="chatq">{p.summary}</p>
      {(m.text || p.reason) && <p className="muted chatreason">{m.text || p.reason}</p>}
      {st === 'pending' && (admin ? (
        <>
          <div className="chatopts">
            <button type="button" className="btn primary" disabled={busy} onClick={() => decide(true)}>{t('chat.proposal.approve')}</button>
            <button type="button" className="btn ghost" disabled={busy} onClick={() => decide(false)}>{t('chat.proposal.reject')}</button>
          </div>
          {p.critical && <p className="muted chatreason">{t('chat.proposal.critical')}</p>}
        </>
      ) : <p className="muted">{t('chat.proposal.adminOnly')}</p>)}
      {err && <p className="chaterr" role="alert"><ErrMsg text={err} /></p>}
    </section>
  )
}

function Bubble({ m, all, me, head, write, admin, onChanged }: {
  m: ChatMessage; all: ChatMessage[]; me: string; head: boolean; write: boolean; admin: boolean; onChanged: () => void
}) {
  if (m.kind === 'question' && m.card) return <li className="chatrow chief" data-id={m.id}><QuestionBox m={m} q={m.card as QuestionCard} write={write} onDone={onChanged} /></li>
  if (m.kind === 'proposal' && m.card) return <li className="chatrow chief" data-id={m.id}><ProposalBox m={m} p={m.card as ProposalCard} admin={admin} onDone={onChanged} /></li>
  const mine = m.author === 'human' && m.by === me
  const quoted = m.reply_to ? all.find((x) => x.id === m.reply_to) : undefined
  const who = m.author === 'chief' ? t('chat.chief') : mine ? t('chat.you') : m.by
  const st = m.author === 'human' ? msgStateId(m.state) : null
  return (
    <li className={`chatrow ${m.author === 'chief' ? 'chief' : mine ? 'mine' : 'other'}`} data-id={m.id} data-author={m.author} data-open={m.open ? 'true' : undefined} data-msg-state={st || undefined}>
      <div className="chatstack">
      <div className="chatbubble">
        {head && <div className="chathead"><b>{who}</b><span className="muted tnum" title={dayTime(m.at)}>{clock(m.at)}</span></div>}
        {quoted && <div className="chatquote muted">{t('chat.replyTo', { text: quoted.text.length > 60 ? quoted.text.slice(0, 59) + '…' : quoted.text })}</div>}
        {m.text && <p className="chattext">{m.text}</p>}
        <Attachments m={m} />
        {st && (
          <div className="chatmeta" data-state={st}>
            {m.open && <span className="chatopen" role="status">{t('chat.msg.open')}</span>}
            <span className="muted">{st === 'sent' ? '✓' : '✓✓'} {t(`chat.msg.${st}`)}</span>
          </div>
        )}
      </div>
      {m.work && m.work.length > 0 && <WorkList rows={m.work} />}
      </div>
    </li>
  )
}

/** `#/chat`: the conversation with the Chief. Phone first: the composer sits at the bottom above the keyboard. */
export function Chat({ me, isAdmin, onOpenMask }: { me: string; isAdmin: boolean; onOpenMask: () => void }) {
  const guest = useGuest()
  const [view, setView] = useState<ChatView | null>(null)
  const [work, setWork] = useState<WorkView | null>(null)
  const [err, setErr] = useState('')
  const [denied, setDenied] = useState(false)
  const [text, setText] = useState('')
  const [files, setFiles] = useState<Pending[]>([])
  const [busy, setBusy] = useState(false)
  const [hold, setHold] = useState(false)
  const [note, setNote] = useState('')
  const [kb, setKb] = useState(0)
  const [composerH, setComposerH] = useState(120)
  const [settings, setSettings] = useState(false)
  const [setupLater, setSetupLater] = useState(() => setupHidden(Date.now()))
  const listEnd = useRef<HTMLDivElement>(null)
  const page = useRef<HTMLDivElement>(null)
  const composer = useRef<HTMLFormElement>(null)
  const stick = useRef(true)
  const pageH = useRef(0)
  const fileInput = useRef<HTMLInputElement>(null)

  const load = useCallback(() => {
    api.getChiefWork().then(setWork).catch(() => { /* the side panel waits for the next poll */ })
    return api.getChat(0, 100).then((v) => { setView(v); setErr('') }).catch((e) => { setErr((e as Error).message); setDenied((e as { status?: number }).status === 403) })
  }, [])
  useEffect(() => { load(); const iv = setInterval(load, POLL_MS); return () => clearInterval(iv) }, [load])

  // read marker: everything shown counts as read while this page is open and visible
  const newest = view ? lastId(view.messages) : 0
  useEffect(() => {
    if (!view || !view.unread || document.visibilityState !== 'visible') return
    api.readChat(newest).then(() => { refreshChatUnread(); return load() }).catch(() => { /* a failed marker is retried by the next poll */ })
  }, [view, newest, load])

  // keep the composer above the on-screen keyboard (visual viewport) and measure its height for the list padding
  useEffect(() => {
    const vv = window.visualViewport
    if (!vv) return
    const on = () => setKb(keyboardInset(window.innerHeight, vv))
    on()
    vv.addEventListener('resize', on); vv.addEventListener('scroll', on)
    return () => { vv.removeEventListener('resize', on); vv.removeEventListener('scroll', on) }
  }, [])
  useLayoutEffect(() => {
    const el = composer.current
    if (!el) return
    const measure = () => setComposerH(Math.ceil(el.getBoundingClientRect().height))
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [view === null])
  useEffect(() => {
    // a scroll that comes with a grown page (anchoring, clamping) is not the person scrolling away: the observer below
    // brings the view back to the end; only a scroll at an unchanged height decides whether the view sticks to the end
    const onScroll = () => {
      const h = document.documentElement.scrollHeight
      if (h !== pageH.current) { pageH.current = h; return }
      stick.current = window.innerHeight + window.scrollY >= h - 160
    }
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])
  // stay at the newest message while the page grows (the work panel, images and task rows arrive after the messages);
  // the page padding keeps the last entry above the composer, so the end of the document is the right place
  const toEnd = () => { pageH.current = document.documentElement.scrollHeight; window.scrollTo(0, pageH.current) }
  useEffect(() => { if (stick.current) toEnd() }, [view?.messages.length, composerH])
  useLayoutEffect(() => {
    const el = page.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => { if (stick.current) toEnd() })
    ro.observe(el)
    return () => ro.disconnect()
  }, [view === null])

  // a guest (or a refused request) gets the same page shape as every other closed page: title, card, way back
  if (!view && (guest || denied)) return <NoAccessPage icon="🧑‍✈️" title={t('chat.title')} text={t('chat.noAccess')} />
  if (!view) return <div className="wrap chatpage">{err ? <p className="chaterr" role="alert"><ErrMsg text={err} /></p> : <p className="muted">{t('app.loading')}</p>}</div>

  const role = guest ? 'guest' : isAdmin ? 'admin' : 'member'
  const write = canWrite(role, view.member_write) && view.mode !== 'off'
  const msgs = view.messages
  const starts = groupStarts(msgs)

  const addFiles = async (list: FileList | null) => {
    if (!list) return
    setNote('')
    let next = [...files]
    for (const f of Array.from(list)) {
      const mime = guessMime(f.name, f.type)
      const ck = checkAttachment(f.name, mime, f.size, next.length)
      if (!ck.ok) { setNote(ck.reason === 'type' ? t('chat.attach.errType') : ck.reason === 'size' ? t('chat.attach.errSize') : t('chat.attach.errCount', { n: ATTACH_MAX })); continue }
      try { next = [...next, { name: f.name, mime, size: f.size, data: await fileData(f) }] } catch (e) { setNote((e as Error).message) }
    }
    setFiles(next)
    if (fileInput.current) fileInput.current.value = ''
  }

  const send = async (force = false) => {
    if (busy || (!text.trim() && !files.length)) return
    setBusy(true); setErr(''); setNote('')
    try {
      const r = await api.postChat({ text, attachments: files.map(({ name, mime, data }) => ({ name, mime, data })), force })
      if (!r.ok) { setHold(true); return }
      setHold(false); setText(''); setFiles([]); stick.current = true
      await load()
    } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }

  const changeMode = (m: string) => api.setChiefMode(m).then(load).catch((e) => setErr((e as Error).message))
  const changeModel = (model: string, effort: string) => api.setChiefModel(model, effort).then(load).catch((e) => setErr((e as Error).message))
  const st = stateId(view.state)

  return (
    <div ref={page} className="wrap chatpage" data-chat-state={st} style={{ ['--kb' as string]: `${kb}px`, ['--composer-h' as string]: `${composerH}px` }}>
      <header className="chathdr">
        <div className="chathdrrow" data-layout-ok="the title stands left, state and settings right on purpose (flex spacer)">
          <div className="chathdrtitle">
            <h2 className="firmtitle"><span aria-hidden>🧑‍✈️</span> {t('chief.home.title')}</h2>
            <span className="nowrap chatstate" data-state={st} role="status" aria-label={t('chat.state.label')}>
              <span aria-hidden>●</span> {t(`chat.state.${st}`)}
            </span>
          </div>
          <span className="spacer" />
          {view.open > 0 && <span className="chip nowrap chatopencount" role="status" title={t('chat.open.title')}>{t('chat.open.count', { n: view.open })}</span>}
          {isAdmin ? (
            <button type="button" className="btn ghost chatgear chatmode" data-chip="mode" data-mode={modeId(view.mode)} title={t(`chat.mode.${modeId(view.mode)}.hint`)}
              aria-label={`${t('chief.home.settings')}: ${t(`chat.mode.${modeId(view.mode)}`)}`} aria-haspopup="dialog" aria-expanded={settings}
              onClick={() => setSettings(true)}><span aria-hidden>⚙️</span><span className="gearlabel">{t(`chat.mode.${modeId(view.mode)}`)}</span></button>
          ) : (
            <span className="chip nowrap chatmode" data-chip="mode" data-mode={modeId(view.mode)} title={t(`chat.mode.${modeId(view.mode)}.hint`)}>{t(`chat.mode.${modeId(view.mode)}`)}</span>
          )}
        </div>
        {msgs.length === 0 && <p className="muted chathint">{t('chief.home.lead')}</p>}
        {view.chief.connected === false && view.mode !== 'off' && (
          <div className="banner warn chatnoprov" role="status" data-notice="no-provider">
            <span aria-hidden>⚠️</span>
            <span style={{ flex: '1 1 14rem', minWidth: 0 }}><b>{t('chat.noProvider.title')}</b><br />{isAdmin ? t('chat.noProvider.admin') : t('chat.noProvider.member')}</span>
            {isAdmin && <button type="button" className="btn primary" onClick={onOpenMask}>{t('chat.noProvider.connect')}</button>}
          </div>
        )}
        {isAdmin && view.setup?.needed && !setupLater && <SetupCard setup={view.setup} onDone={load} onLater={() => { hideSetup(Date.now()); setSetupLater(true) }} />}
      </header>
      {settings && isAdmin && (
        <ChiefSettings view={view} onClose={() => setSettings(false)} onMode={changeMode} onModel={changeModel}
          onMemberWrite={(on) => api.setChatMemberWrite(on).then(load).catch((er) => setErr((er as Error).message))} />
      )}

      <WorkPanel work={work} now={Date.now()} />

      <div className="chatmain">
      {msgs.length === 0 ? <p className="muted chatempty">{t('chat.empty')}</p> : (
        <ul className="chatlist" role="log" aria-live="polite" aria-label={t('chat.title')}>
          {msgs.map((m) => <Bubble key={m.id} m={m} all={msgs} me={me} head={starts.has(m.id)} write={write} admin={isAdmin} onChanged={load} />)}
        </ul>
      )}
      <div ref={listEnd} className="chatend" aria-hidden />

      <form ref={composer} className="chatcomposer" onSubmit={(e) => { e.preventDefault(); send() }} data-kb={kb > 0 ? 'open' : 'closed'}>
        {err && <p className="chaterr" role="alert"><ErrMsg text={err} /></p>}
        {hold && (
          <div className="chathold" role="alert" data-hold="secret">
            <b>{t('chat.secret.title')}</b>
            <span className="muted">{t('chat.secret.note')}</span>
            <div className="chatopts">
              <button type="button" className="btn primary" onClick={onOpenMask}>{t('chat.secret.openMask')}</button>
              <button type="button" className="btn ghost" disabled={busy} onClick={() => send(true)}>{t('chat.secret.sendAnyway')}</button>
            </div>
          </div>
        )}
        {!write ? (
          <p className="muted chatreadonly">{view.mode === 'off' ? t('chat.offNote') : t('chat.readonly.member')}</p>
        ) : (
          <>
            {files.length > 0 && (
              <div className="chatpending">
                {files.map((f) => (
                  <span key={f.name} className="chip chatpend"><span className="chatfname">{f.name}</span><span className="muted tnum">{fmtBytes(f.size)}</span>
                    <button type="button" className="chatx" aria-label={t('chat.attach.remove', { name: f.name })} onClick={() => setFiles(files.filter((x) => x !== f))}>✕</button></span>
                ))}
              </div>
            )}
            {note && <p className="chaterr" role="status">{note}</p>}
            <div className="chatinput">
              <button type="button" className="btn ghost chatattach" aria-label={t('chat.attach')} title={t('chat.attach')} onClick={() => fileInput.current?.click()}>📎</button>
              <input ref={fileInput} type="file" hidden multiple accept={view.limits.types.join(',') + ',.txt,.md,.csv,.json,.log'} onChange={(e) => addFiles(e.target.files)} />
              <textarea className="area chattext-in" rows={1} value={text} maxLength={view.limits.text} aria-label={t('chat.compose.label')} placeholder={t('chat.compose.placeholder')}
                onChange={(e) => { setText(e.target.value); setHold(false) }}
                onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); send() } }} />
              <button type="submit" className="btn primary chatsend" disabled={busy || (!text.trim() && !files.length)}>{t('chat.send')}</button>
            </div>
          </>
        )}
      </form>
      </div>
    </div>
  )
}
