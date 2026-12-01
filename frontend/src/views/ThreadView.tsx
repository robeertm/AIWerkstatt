import { useEffect, useRef, useState } from 'react'
import type { ThreadDetail } from '../types'
import * as api from '../api'
import { explainFailed } from '../friendly'
import { FileBrowser } from '../dialogs/FileBrowser'
import { AgentLive, LiveLink } from '../project/Live'
import { ErrMsg, OriginBadge, Pill, STATUS, Working } from '../ui'

export function ReviewCard({ tid, isAdmin, onDone }: { tid: number; isAdmin: boolean; onDone: () => void }) {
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
export function ThreadView({ tid, accent, isAdmin, onBack }: { tid: number; accent: string; isAdmin: boolean; onBack: () => void }) {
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

