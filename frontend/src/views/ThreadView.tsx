import { useEffect, useRef, useState } from 'react'
import type { ThreadDetail } from '../types'
import * as api from '../api'
import { explainFailed } from '../friendly'
import { FileBrowser } from '../dialogs/FileBrowser'
import { AgentLive, LiveLink } from '../project/Live'
import { ErrMsg, OriginBadge, Pill, STATUS, statusLabel, Working } from '../ui'
import { t } from '../i18n'
import { useGuest } from '../security/role'

export function ReviewCard({ tid, isAdmin, onDone }: { tid: number; isAdmin: boolean; onDone: () => void }) {
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const decide = async (d: 'approve' | 'reject') => {
    const q = d === 'approve' ? t('thread.approveConfirm') : t('thread.rejectConfirm')
    if (!confirm(q)) return
    setBusy(true); setErr(null)
    try { await api.reviewThread(tid, d); onDone() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <div className="card pad stack review-card">
      <div>
        <div className="review-title">⏸️ {t('thread.reviewTitle')}</div>
        <div className="muted review-text">{t('thread.reviewText')}</div>
      </div>
      {err && <div className="b-bad bub" style={{ maxWidth: '100%' }} role="alert"><ErrMsg text={err} /></div>}
      {isAdmin
        ? <div className="review-actions">
            <button className="btn primary" disabled={busy} onClick={() => decide('approve')}>✅ {t('thread.approveDeploy')}</button>
            <button className="btn danger" disabled={busy} onClick={() => decide('reject')}>↩️ {t('thread.reject')}</button>
          </div>
        : <div className="muted review-text">{t('thread.adminDecides')}</div>}
    </div>
  )
}

// ---------- Thread view ----------
export function ThreadView({ tid, accent, isAdmin, onBack }: { tid: number; accent: string; isAdmin: boolean; onBack: () => void }) {
  const guest = useGuest()
  const [thread, setThread] = useState<ThreadDetail | null>(null)
  const [text, setText] = useState(''); const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null); const [files, setFiles] = useState(false)
  const bottom = useRef<HTMLDivElement>(null)
  const working = thread ? (thread.status === 'working' || thread.status === 'queued') : false
  useEffect(() => {
    let alive = true; let timer: ReturnType<typeof setTimeout>
    const tick = () => api.getThread(tid).then((d) => { if (alive) { setThread(d); setErr(null) } }).catch((e) => { if (alive) setErr(String(e.message)) })
      .finally(() => { if (alive) { const fast = thread ? (thread.status === 'working' || thread.status === 'queued' || !!thread.session?.alive) : true; timer = setTimeout(tick, fast ? 3000 : 10000) } })
    tick(); return () => { alive = false; clearTimeout(timer) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tid, thread?.status, thread?.session?.alive])
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: 'smooth' }) }, [thread?.timeline.length])
  useEffect(() => { if (thread) api.markSeen(tid).catch(() => {}) }, [tid, thread?.timeline.length])
  const send = async () => {
    if (!text.trim()) return; setBusy(true); setErr(null)
    try { await api.addComment(tid, text.trim()); setText(''); setThread(await api.getThread(tid)) }
    catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const stop = async () => {
    if (!confirm(t('thread.stopConfirm'))) return
    setBusy(true); try { await api.stopThread(tid); setThread(await api.getThread(tid)) } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const compact = async () => { setBusy(true); try { await api.compactThread(tid); setThread(await api.getThread(tid)) } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) } }
  if (!thread) return <div className="wrap"><div className="muted pad">{err ? <ErrMsg text={err} /> : t('thread.loading')}</div></div>
  const s = thread.session
  return (
    <div className="wrap fadein">
      <div className="row" style={{ marginBottom: '.8rem', flexWrap: 'wrap' }}>
        <button className="chip" onClick={onBack}>← {t('thread.back')}</button>
        <Pill status={thread.status} />
        <OriginBadge origin={thread.origin} />
        <div className="spacer" />
        <LiveLink project={thread} building={working} />
      </div>
      <h2 style={{ color: accent, margin: '.2rem 0 1rem' }}>{thread.title}</h2>
      {err && <div className="b-bad bub" style={{ maxWidth: '100%' }} role="alert"><ErrMsg text={err} /></div>}
      <div className="bubbles">
        {thread.timeline.map((e) => {
          if (e.type === 'user') return <div key={e.id} className="bub b-user">{e.text}</div>
          if (e.type === 'ack') return <div key={e.id} className="bub b-sys">🛠️ {e.text}</div>
          if (e.type === 'failed') return <div key={e.id} className="bub b-bad"><ErrMsg text={explainFailed(e.text)} /></div>
          if (e.type === 'stopped') return <div key={e.id} className="bub b-sys" style={{ color: 'var(--bad)' }}>⏹️ {e.text}</div>
          if (e.type === 'limited') return <div key={e.id} className="bub b-sys" style={{ color: 'var(--warn)' }}>⏸️ {e.text}</div>
          if (e.type === 'hung') return <div key={e.id} className="bub b-sys" style={{ color: 'var(--warn)' }}>{e.text}</div>
          if (e.type === 'review') return <div key={e.id} className="bub b-sys b-review" data-testid="review-event">{e.text}</div>
          return <div key={e.id}><div className="b-label">🤖 {t('thread.agent')}</div><div className="bub b-agent">{e.text}</div></div>
        })}
        {working && <div className="bub b-agent"><Working color={STATUS[thread.status].color} /> <span className="muted">{t('thread.agentStatus', { status: statusLabel(thread.status) })}</span></div>}
        <div ref={bottom} />
      </div>
      {thread.review?.state === 'pending' && !working &&
        <ReviewCard tid={tid} isAdmin={isAdmin} onDone={() => { api.getThread(tid).then(setThread).catch(() => {}) }} />}

      <div className="stack" style={{ position: 'sticky', bottom: '.6rem', marginTop: '1rem' }}>
        {!guest && <AgentLive tid={tid} working={working} />}
        {s?.alive && (
          <div className="card pad" style={{ background: '#12162a' }}>
            <div className="between" style={{ fontSize: '.78rem' }}>
              <span style={{ color: 'var(--good)', fontWeight: 700 }}>● {t('thread.sessionOpen')}</span>
              <span className="row">
                <span style={{ color: s.ctx_pct >= 80 ? 'var(--bad)' : s.ctx_pct >= 50 ? 'var(--warn)' : 'var(--good)' }}>
                  {s.compacting ? t('thread.summarizing') : t('thread.context', { pct: s.ctx_pct })}</span>
                {!guest && s.ctx_pct >= 50 && <button className="chip" disabled={busy || s.compacting} onClick={compact}>🧹 {t('thread.summarize')}</button>}
              </span>
            </div>
            <div className="bar" style={{ marginTop: '.5rem' }}>
              <div style={{ width: `${s.ctx_pct}%`, background: s.ctx_pct >= 80 ? 'var(--bad)' : s.ctx_pct >= 50 ? 'var(--warn)' : 'var(--good)' }} />
            </div>
          </div>
        )}
        {guest ? <div className="card pad muted" style={{ textAlign: 'center', fontSize: '.85rem' }}>👁️ {t('guest.note')}</div> : <div className="card pad stack">
          <textarea className="area" rows={2} placeholder={t('thread.followUp')} value={text} onChange={(e) => setText(e.target.value)} />
          <div className="between">
            <button className="chip" onClick={() => setFiles(true)}>📁 {t('thread.files')}</button>
            {(working || s?.alive) && !text.trim()
              ? <button className="btn danger" disabled={busy} onClick={stop}>⏹️ {t('thread.stop')}</button>
              : <button className="btn primary" disabled={busy || !text.trim()} onClick={send}>{busy ? t('thread.sending') : t('thread.send')}</button>}
          </div>
        </div>}
      </div>
      {files && !guest && <FileBrowser id={thread.project_id} name={thread.title} onClose={() => setFiles(false)} />}
    </div>
  )
}

