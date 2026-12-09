import { useEffect, useRef, useState } from 'react'
import type { UpdateInfo, UpdateGuard } from '../types'
import * as api from '../api'
import { parseNotes } from '../releaseNotes'
import { OPEN_UPDATER_EVENT } from '../updates'

import { Working } from '../ui'
import { t } from '../i18n'
import { Overlay } from '../overlay/Overlay'

/** Release notes as plain blocks (no HTML from the notes ever reaches the page). */
export function ReleaseNotes({ notes, url }: { notes?: string; url: string }) {
  const { blocks, more } = parseNotes(notes || '')
  return (
    <div className="notes" aria-label={t('update.releaseNotes')}>
      {blocks.length === 0
        ? <div className="muted">{t('update.noNotes')} <a href={url} target="_blank" rel="noreferrer">{t('update.openRelease')}</a></div>
        : <>
          {blocks.map((b, i) => b.kind === 'heading'
            ? <div key={i} className="notes-h">{b.text}</div>
            : <div key={i} className={b.kind === 'item' ? 'notes-li' : 'notes-p'}>{b.text}</div>)}
          {more > 0 && <div className="muted notes-p">{t('update.moreLines', { n: more })} <a href={url} target="_blank" rel="noreferrer">{t('update.fullNotes')}</a></div>}
        </>}
    </div>
  )
}

export type Busy = { message: string; running: number; waiting: number }

/** The updater's result in plain words (code 10 = rolled back, 8 = compose problem, 11 = rollback incomplete). */
export function updateFailText(last: { code: string; text: string }): string {
  if (last.code === '10') return t('update.failRolledBack')
  if (last.code === '11') return t('update.failNoRestart')
  if (last.code === 'timeout') return t('update.failTimeout')
  return t('update.failGeneric', { text: last.text.replace(/;? ?nothing changed\.?$/, '') })
}

export function UpdateDialog({ u, onClose, onStarted, onScheduled }: {
  u: UpdateInfo; onClose: () => void; onStarted: () => void; onScheduled: () => void
}) {
  const [busy, setBusy] = useState<Busy | null>(null)
  const [sending, setSending] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  // the install has no updater yet: one click adds it (no command to copy)
  const [noUpdater, setNoUpdater] = useState(false)
  const [setupDone, setSetupDone] = useState(false)
  const go = async (when: 'now' | 'after_tasks') => {
    setSending(true); setErr(null)
    try {
      const r = await api.installUpdate(when)
      if (!r.ok) {
        if (r.kind === 'busy') setBusy({ message: r.message, running: r.running, waiting: r.waiting })
        else if (r.kind === 'no_updater') { setNoUpdater(true); setSetupDone(false) }
        else setErr(t('update.heldRefused', { version: u.held || u.current }))
        return
      }
      if (when === 'after_tasks') onScheduled(); else onStarted()
    } catch (e) { setErr(String((e as Error).message)) }
    finally { setSending(false) }
  }
  const setup = async () => {
    setSending(true); setErr(null)
    try {
      const r = await api.setupUpdater()
      if (r.ok) { setNoUpdater(false); setSetupDone(true) } else setErr(r.message || t('update.setupFailed'))
    } catch (e) { setErr(String((e as Error).message)) }
    finally { setSending(false) }
  }
  return (
    <Overlay onClose={onClose}>
      <div className="card modal pad stack fadein" role="dialog" aria-modal="true" aria-label={t('update.dialogLabel', { version: u.latest })} onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>⤴️ {t('update.title', { version: u.latest })}</b><button className="chip" onClick={onClose}>✕ {t('update.close')}</button></div>
        <div className="muted" style={{ fontSize: '.82rem' }}>{t('update.intro', { current: u.current, latest: u.latest })}</div>
        <ReleaseNotes notes={u.notes} url={u.url} />
        <div className="muted" style={{ fontSize: '.8rem' }}>
          {t('update.safe')}
        </div>
        {busy && (
          <div className="update-busy">
            <b>{t('update.busyWorking', { n: busy.running })}</b>{' '}
            {t('update.busyInterrupt', { n: busy.running, action: t('update.afterTasks') })}
            {busy.waiting > 0 && <> {t('update.busyQueue', { n: busy.waiting })}</>}
          </div>
        )}
        {noUpdater && <div className="update-busy"><b>{t('update.noUpdaterTitle')}</b> {t('update.noUpdaterBody')}</div>}
        {setupDone && <div className="muted" style={{ fontSize: '.82rem' }} role="status">✓ {t('update.setupDone')}</div>}
        {err && <div style={{ color: 'var(--bad)', fontSize: '.82rem' }}>{err}</div>}
        <div className="update-actions">
          {noUpdater
            ? <button className="btn primary" disabled={sending} onClick={setup} data-action="setup-updater">🧩 {t('update.setupUpdater')}</button>
            : busy
            ? <button className="btn primary" disabled={sending} onClick={() => go('after_tasks')}>⏳ {t('update.afterTasks')}</button>
            : <button className="btn primary" disabled={sending} onClick={() => go('now')}>⤴️ {t('update.now')}</button>}
          <button className="btn" onClick={onClose}>{t('update.cancel')}</button>
          <a className="update-link" href={u.url} target="_blank" rel="noreferrer">{t('update.releasePage')}</a>
        </div>
      </div>
    </Overlay>
  )
}

/** `quiet`: the idle "check for updates" line is kept but hidden (the Chief's page); a found, scheduled, running or failed update still shows. */
export function UpdateBanner({ firm = false, quiet = false }: { firm?: boolean; quiet?: boolean }) {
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
    const iv = setInterval(() => {
      api.getUpdateStatus().then((g) => {
        setGuard(g)
        if (g.phase === 'install') startWatching(g.target || u?.latest || null)
        else if (!g.phase && g.last && g.last.code !== '0') setFailed(updateFailText(g.last))
      }).catch(() => {})
    }, 5000)
    return () => clearInterval(iv)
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
  // The updates view (own stack card) asks for this dialog: "Open the updater" works from every page.
  useEffect(() => {
    const open = () => { setHidden(false); if (u?.update_available) setDialog(true); else void check() }
    window.addEventListener(OPEN_UPDATER_EVENT, open)
    return () => window.removeEventListener(OPEN_UPDATER_EVENT, open)
  })
  const cancelScheduled = async () => {
    try { await api.cancelUpdate() } catch { /* already started or gone: the status poll shows it */ }
    api.getUpdateStatus().then(setGuard).catch(() => setGuard(null))
  }
  if (state === 'updating')
    return <div className="banner info"><Working color="var(--accent)" /><span>{guard?.kind === 'rollback' ? t('update.goingBack', { version: target.current || u?.latest }) : t('update.updating', { version: target.current || u?.latest })}</span></div>
  if (guard?.phase === 'drain')
    return (
      <div className="banner info" data-layout-ok="the cancel button sits at the right edge of the banner on purpose (flex spacer)">
        <span>⏳ {guard.running > 0 ? t('update.scheduled', { version: guard.target || u?.latest, n: guard.running }) : t('update.scheduledIdle', { version: guard.target || u?.latest })}</span>
        <span className="spacer" />
        <button className="chip" onClick={cancelScheduled}>{t('update.cancelScheduled')}</button>
      </div>
    )
  const failNote = failed && <span style={{ color: 'var(--bad)' }}>{t('update.failNote', { text: failed })}</span>
  if (!hidden && u?.update_available && !u.held)
    return (
      <>
        <div className="banner info" data-layout-ok="dismiss sits at the right edge of the banner on purpose (flex spacer)">
          <span className="wide-only">🎉 {t('update.available', { latest: u.latest, current: u.current })}</span>
          <button className="btn primary wide-only" style={{ padding: '.3rem .8rem' }} onClick={() => setDialog(true)}>{t('update.whatsNew')}</button>
          <button className="btn primary phone-only bannermain" onClick={() => setDialog(true)}>🎉 {t('update.availableShort', { latest: u.latest })}</button>
          {state === 'error' && <span style={{ color: 'var(--bad)' }}>{t('update.errTimeout')}</span>}
          {failNote}
          <span className="spacer" />
          <button className="chip bannerx" aria-label={t('update.dismiss')} onClick={() => setHidden(true)}><span className="wide-only">{t('update.dismiss')}</span><span className="phone-only" aria-hidden>✕</span></button>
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
  // On the Chief's page the idle line stays in the layout but invisible: the side bar then starts at the same height on every page.
  const hush = quiet && !failed && state !== 'error'
  return (
    <div className={`updcheck${firm ? ' withnav' : ''}${hush ? ' hush' : ''}`} aria-hidden={hush || undefined}>
      <button className="chip" onClick={check} disabled={state === 'checking'} title={t('update.checkTitle')}>
        {state === 'checking' ? t('update.checking') : `⟳ ${t('update.check')}`}
      </button>
      {state === 'error'
        ? <span style={{ color: 'var(--bad)' }}>{t('update.errGithub')}</span>
        : checked && u && !u.update_available
          ? <span style={{ color: 'var(--good)' }}>✓ {u.current ? t('update.latestVersion', { version: u.current }) : t('update.latest')}</span>
          : u?.current ? <span style={{ color: 'var(--muted)' }}>{u.held ? t('update.heldNote', { version: u.held }) : t('update.running', { version: u.current })}</span> : null}
      {failNote}
    </div>
  )
}

