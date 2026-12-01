import { useEffect, useRef, useState } from 'react'
import type { UpdateInfo, UpdateGuard } from '../types'
import * as api from '../api'
import { parseNotes } from '../releaseNotes'

import { Working } from '../ui'


export function plural(n: number, one: string, many: string) { return `${n} ${n === 1 ? one : many}` }

/** Release notes as plain blocks (no HTML from the notes ever reaches the page). */
export function ReleaseNotes({ notes, url }: { notes?: string; url: string }) {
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

export type Busy = { message: string; running: number; waiting: number }

/** The updater's result in plain words (code 10 = rolled back, 8 = compose problem, 11 = rollback incomplete). */
export function updateFailText(last: { code: string; text: string }): string {
  if (last.code === '10') return 'The new version did not start, so AIWerkstatt went back to the previous version by itself. Nothing is lost.'
  if (last.code === '11') return 'The update failed and the previous version could not be restarted by itself. What now? Run “docker compose up -d --build” in the install folder.'
  if (last.code === 'timeout') return 'The updater did not report back in time. What now? Reload the page; if the old version is still shown, see “Update” in the README.'
  return `${last.text.replace(/;? ?nothing changed\.?$/, '')}. Nothing was changed.`
}

export function UpdateDialog({ u, onClose, onStarted, onScheduled }: {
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

export function UpdateBanner() {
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

