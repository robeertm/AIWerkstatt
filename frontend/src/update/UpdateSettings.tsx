import { useEffect, useState } from 'react'
import type { UpdateSettings as Settings } from '../types'
import * as api from '../api'
import { t, fmtDateTime } from '../i18n'
import { Working } from '../ui'
import { Overlay } from '../overlay/Overlay'

/** What the card says about the automatic night update, in one short line (never a raw reason code). */
export function autoLine(s: Settings): string {
  if (!s.auto) return ''
  if (!s.check_enabled) return t('update.auto.checkOff')
  if (s.hold) return t('update.auto.held', { version: s.hold })
  if (s.last_auto) return t('update.auto.last', { version: s.last_auto.version, when: fmtDateTime(s.last_auto.at * 1000) })
  return t('update.auto.next', { window: s.window })
}

/** Confirmation before going back: says what stays, what to expect, and that the version is held afterwards. */
function BackAsk({ s, onClose, onStarted }: { s: Settings; onClose: () => void; onStarted: (target: string) => void }) {
  const [busy, setBusy] = useState<{ message: string; running: number; waiting: number } | null>(null)
  const [sending, setSending] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const go = async (when: 'now' | 'after_tasks') => {
    setSending(true); setErr(null)
    try {
      const r = await api.rollbackUpdate(when)
      if (!r.ok) {
        if (r.kind === 'busy') setBusy({ message: r.message, running: r.running, waiting: r.waiting })
        else setErr(r.message)
        return
      }
      onStarted(r.target || s.previous || '')
    } catch (e) { setErr(String((e as Error).message)) }
    finally { setSending(false) }
  }
  return (
    <Overlay onClose={onClose}>
      <div className="card modal pad stack fadein" role="dialog" aria-modal="true" aria-label={t('update.back.title', { version: s.previous || '' })} style={{ maxWidth: 440 }}
           onClick={(e) => e.stopPropagation()}>
        <b>↩️ {t('update.back.title', { version: s.previous || '' })}</b>
        <span className="muted orgnote">{t('update.back.body', { current: s.current, previous: s.previous || '' })}</span>
        <span className="muted orgnote">{t('update.back.secrets')}</span>
        {busy && <div className="update-busy"><b>{t('update.busyWorking', { n: busy.running })}</b> {t('update.busyInterrupt', { n: busy.running, action: t('update.afterTasks') })}</div>}
        {err && <div style={{ color: 'var(--bad)', fontSize: '.82rem' }}>{err}</div>}
        <div className="update-actions">
          {busy
            ? <button className="btn primary" disabled={sending} onClick={() => go('after_tasks')}>⏳ {t('update.afterTasks')}</button>
            : <button className="btn primary" disabled={sending} onClick={() => go('now')} data-action="go-back">↩️ {t('update.back.now')}</button>}
          <button className="btn" onClick={onClose}>{t('update.cancel')}</button>
        </div>
      </div>
    </Overlay>
  )
}

/** Follow a started rollback: wait until the app answers with the old version, then reload. */
function useWatch(target: string | null) {
  useEffect(() => {
    if (!target) return
    let tries = 0
    let stop = false
    const poll = () => {
      if (stop) return
      api.getHealth().then((h) => {
        if (h.version === target) { location.reload(); return }
        if (++tries > 200) return
        setTimeout(poll, 3000)
      }).catch(() => { if (++tries <= 200) setTimeout(poll, 3000) })
    }
    const first = setTimeout(poll, 6000)
    return () => { stop = true; clearTimeout(first) }
  }, [target])
}

/** Admin controls of the updater: automatic night update (off by default), hold, back to the previous version, set up the updater. */
export function UpdateSettings() {
  const [s, setS] = useState<Settings | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [ask, setAsk] = useState(false)
  const [going, setGoing] = useState<string | null>(null)
  const [setupMsg, setSetupMsg] = useState<string | null>(null)
  useWatch(going)
  const load = () => api.getUpdateSettings().then(setS).catch(() => setErr(t('update.settings.loadFailed')))
  useEffect(() => { void load() }, [])
  const patch = async (p: { auto?: boolean; hold?: boolean }) => {
    setSaving(true); setErr(null)
    try { setS(await api.putUpdateSettings(p)) } catch (e) { setErr(String((e as Error).message)) }
    finally { setSaving(false) }
  }
  const setup = async () => {
    setSaving(true); setErr(null); setSetupMsg(null)
    try {
      const r = await api.setupUpdater()
      if (r.ok) { setSetupMsg(t('update.setupDone')); await load() } else setErr(r.message || t('update.setupFailed'))
    } catch (e) { setErr(String((e as Error).message)) }
    finally { setSaving(false) }
  }
  if (going)
    return <div className="banner info" role="status"><Working color="var(--accent)" /><span>{t('update.goingBack', { version: going })}</span></div>
  if (!s) return err ? <p className="orgnote" style={{ color: 'var(--bad)' }}>{err}</p> : null
  const line = autoLine(s)
  return (
    <div className="stack updsettings" data-section="update-settings">
      {!s.updater && (
        <div className="update-busy" data-state="no-updater">
          <b>{t('update.noUpdaterTitle')}</b> {t('update.noUpdaterBody')}
          <div className="row plactrow"><button type="button" className="btn primary" disabled={saving} onClick={setup} data-action="setup-updater">🧩 {t('update.setupUpdater')}</button></div>
        </div>
      )}
      {setupMsg && <p className="muted orgnote" role="status">✓ {setupMsg}</p>}
      <label className="updauto">
        <input type="checkbox" checked={s.auto} disabled={saving} onChange={(e) => patch({ auto: e.target.checked })} data-action="auto-switch" />
        <span><b>{t('update.auto.label')}</b><br /><span className="muted orgnote">{t('update.auto.hint', { window: s.window })}</span></span>
      </label>
      {line && <p className="muted orgnote" data-state="auto-line">{line}</p>}
      <div className="row plactrow">
        <button type="button" className="btn" disabled={saving} onClick={() => patch({ hold: !s.hold })} data-action="hold">
          {s.hold ? t('update.hold.release') : t('update.hold.keep', { version: s.current })}
        </button>
        {s.previous && <button type="button" className="btn" disabled={saving || !s.updater} onClick={() => setAsk(true)} data-action="back">↩️ {t('update.back.button', { version: s.previous })}</button>}
      </div>
      {s.hold && <p className="muted orgnote" data-state="hold-line">{t('update.hold.line', { version: s.hold })}</p>}
      {err && <p className="orgnote" style={{ color: 'var(--bad)' }}>{err}</p>}
      {ask && <BackAsk s={s} onClose={() => setAsk(false)} onStarted={(v) => { setAsk(false); setGoing(v) }} />}
    </div>
  )
}
