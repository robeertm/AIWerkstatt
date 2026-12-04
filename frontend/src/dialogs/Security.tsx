import { useCallback, useEffect, useState } from 'react'
import * as api from '../api'
import { ErrMsg } from '../ui'
import { t, fmtDateTime } from '../i18n'
import type { SecurityState } from '../security/state'
import { groupSecret, PASSWORD_MIN, PASSWORD_MAX } from '../security/state'
import { decodeCreationOptions, encodeAttestation } from '../security/webauthn'
import { QrCode } from '../security/QrCode'
import { Overlay } from '../overlay/Overlay'

const Fail = ({ text }: { text: string | null }) =>
  text ? <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={text} /></div> : null

function CopyButton({ text, label, wide }: { text: string; label: string; wide?: boolean }) {
  const [done, setDone] = useState(false)
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); setDone(true); setTimeout(() => setDone(false), 2000) } catch { /* no clipboard on plain http: the text stays selectable */ }
  }
  return <button type="button" className={wide ? 'btn' : 'chip'} onClick={copy}>{done ? `✓ ${t('security.copied')}` : `📋 ${label}`}</button>
}

// ---------- Recovery codes (shown once) ----------
function RecoveryBox({ codes, onSaved }: { codes: string[]; onSaved: () => void }) {
  return (
    <div className="card pad stack" style={{ background: 'var(--surface-2)', borderColor: 'var(--warn)' }}>
      <b>🗝️ {t('security.recovery.shownTitle')}</b>
      <div className="muted" style={{ fontSize: '.82rem' }}>{t('security.recovery.shownText')}</div>
      <div className="seccodes">{codes.map((c) => <code key={c}>{c}</code>)}</div>
      <div className="seccodes">
        <CopyButton wide text={codes.join('\n')} label={t('security.recovery.copyAll')} />
        <button className="btn primary" onClick={onSaved}>{t('security.recovery.saved')}</button>
      </div>
    </div>
  )
}

// ---------- Authenticator app ----------
function TotpSection({ on, onChanged, onCodes }: { on: boolean; onChanged: () => void; onCodes: (c: string[]) => void }) {
  const [setup, setSetup] = useState<{ secret: string; uri: string } | null>(null)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const run = async (fn: () => Promise<void>) => { setBusy(true); setErr(null); try { await fn() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) } }
  const begin = () => run(async () => { setSetup(await api.totpBegin()); setCode('') })
  const finish = () => run(async () => {
    const r = await api.totpFinish(code.trim()); setSetup(null); setCode('')
    if (r.recovery_codes?.length) onCodes(r.recovery_codes)
    onChanged()
  })
  const remove = () => run(async () => { await api.totpRemove(); onChanged() })
  return (
    <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
      <div className="between"><b>📱 {t('security.totp.title')}</b>
        <span className="chip" style={{ color: on ? 'var(--good)' : 'var(--muted)', cursor: 'default' }}>{on ? `● ${t('security.on')}` : `○ ${t('security.off')}`}</span></div>
      {setup ? (
        <>
          <div className="muted" style={{ fontSize: '.82rem' }}>{t('security.totp.intro')}</div>
          <div className="secqr"><QrCode text={setup.uri} label={t('security.totp.qrLabel')} /></div>
          <div className="stack" style={{ gap: '.4rem' }}>
            <span className="muted" style={{ fontSize: '.78rem' }}>{t('security.totp.key')}</span>
            <code className="seckey">{groupSecret(setup.secret)}</code>
            <div className="row" style={{ flexWrap: 'wrap' }}>
              <CopyButton text={setup.secret} label={t('security.copy')} />
              <a className="chip" href={setup.uri}>{t('security.totp.openLink')}</a>
            </div>
          </div>
          <form className="stack" onSubmit={(e) => { e.preventDefault(); if (code.length === 6) finish() }}>
            <input className="input" inputMode="numeric" autoComplete="one-time-code" maxLength={6} aria-label={t('login.code')} placeholder={t('login.code')}
              value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))} />
            <div className="row">
              <button className="btn primary" type="submit" disabled={busy || code.length < 6}>{t('security.totp.turnOn')}</button>
              <button type="button" className="btn ghost" onClick={() => { setSetup(null); setErr(null) }}>{t('security.cancel')}</button>
            </div>
          </form>
        </>
      ) : on
        ? <button className="btn danger" disabled={busy} onClick={remove}>{t('security.totp.remove')}</button>
        : <button className="btn" disabled={busy} onClick={begin}>{t('security.totp.setup')}</button>}
      <Fail text={err} />
    </div>
  )
}

// ---------- Passkeys ----------
function PasskeySection({ list, possible, onChanged, onCodes }: {
  list: api.Factors['passkeys']; possible: boolean; onChanged: () => void; onCodes: (c: string[]) => void
}) {
  const [label, setLabel] = useState('')
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const supported = possible && typeof window !== 'undefined' && !!window.PublicKeyCredential
  const add = async () => {
    setBusy(true); setErr(null)
    try {
      const opts = await api.passkeyBegin()
      const cred = await navigator.credentials.create({ publicKey: decodeCreationOptions(opts) as unknown as PublicKeyCredentialCreationOptions })
      if (!cred) throw new Error(t('security.passkey.failed'))
      const r = await api.passkeyFinish(encodeAttestation(cred as never), label.trim() || t('security.passkey.defaultLabel'))
      setLabel('')
      if (r.recovery_codes?.length) onCodes(r.recovery_codes)
      onChanged()
    } catch (e) {
      const named = (e as { name?: string }).name
      setErr(named === 'NotAllowedError' || named === 'AbortError' || named === 'InvalidStateError' ? t('security.passkey.failed') : String((e as Error).message))
    } finally { setBusy(false) }
  }
  const remove = async (id: string) => {
    setBusy(true); setErr(null)
    try { await api.passkeyRemove(id); onChanged() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
      <b>🔑 {t('security.passkey.title')}</b>
      {list.length === 0 && <div className="muted" style={{ fontSize: '.85rem' }}>{t('security.passkey.none')}</div>}
      {list.map((p) => (
        <div key={p.id} className="between secrow">
          <div style={{ minWidth: 0 }}>
            <div style={{ fontWeight: 700, overflowWrap: 'anywhere' }}>{p.label}</div>
            <div className="muted" style={{ fontSize: '.74rem' }}>
              {p.created ? t('security.passkey.created', { when: fmtDateTime(p.created) }) : ''}{p.created ? ' · ' : ''}
              {p.last_used ? t('security.passkey.lastUsed', { when: fmtDateTime(p.last_used) }) : t('security.passkey.neverUsed')}
            </div>
          </div>
          <button className="chip" style={{ color: 'var(--bad)' }} disabled={busy} onClick={() => remove(p.id)}>{t('security.remove')}</button>
        </div>
      ))}
      {supported ? (
        <form className="stack" onSubmit={(e) => { e.preventDefault(); add() }}>
          <input className="input" maxLength={60} aria-label={t('security.passkey.labelPlaceholder')} placeholder={t('security.passkey.labelPlaceholder')}
            value={label} onChange={(e) => setLabel(e.target.value)} />
          <button className="btn" type="submit" disabled={busy}>➕ {t('security.passkey.add')}</button>
        </form>
      ) : <div className="muted" style={{ fontSize: '.82rem' }}>{t('security.passkey.needsHttps')}</div>}
      <Fail text={err} />
    </div>
  )
}

// ---------- Password ----------
function PasswordSection({ on, onChanged }: { on: boolean; onChanged: () => void }) {
  const [p1, setP1] = useState(''); const [p2, setP2] = useState('')
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const save = async () => {
    if (p1.length < PASSWORD_MIN) { setErr(t('security.password.tooShort', { n: PASSWORD_MIN })); return }
    if (p1 !== p2) { setErr(t('security.password.mismatch')); return }
    setBusy(true); setErr(null)
    try { await api.setPassword(p1); setP1(''); setP2(''); onChanged() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const remove = async () => {
    setBusy(true); setErr(null)
    try { await api.removePassword(); onChanged() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
      <div className="between"><b>🔒 {t('security.password.title')}</b>
        <span className="chip" style={{ color: on ? 'var(--good)' : 'var(--muted)', cursor: 'default' }}>{on ? `● ${t('security.on')}` : `○ ${t('security.off')}`}</span></div>
      <div className="muted" style={{ fontSize: '.82rem' }}>{on ? t('security.password.onHint') : t('security.password.offHint')}</div>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); save() }}>
        <input className="input" type="password" autoComplete="new-password" maxLength={PASSWORD_MAX} aria-label={t('security.password.new', { n: PASSWORD_MIN })} placeholder={t('security.password.new', { n: PASSWORD_MIN })}
          value={p1} onChange={(e) => setP1(e.target.value)} />
        <input className="input" type="password" autoComplete="new-password" maxLength={PASSWORD_MAX} aria-label={t('security.password.repeat')} placeholder={t('security.password.repeat')}
          value={p2} onChange={(e) => setP2(e.target.value)} />
        <div className="row" style={{ flexWrap: 'wrap' }}>
          <button className="btn primary" type="submit" disabled={busy || !p1}>{on ? t('security.password.change') : t('security.password.set')}</button>
          {on && <button type="button" className="btn danger" disabled={busy} onClick={remove}>{t('security.password.remove')}</button>}
        </div>
      </form>
      <Fail text={err} />
    </div>
  )
}

// ---------- The dialog ----------
export function SecurityModal({ security, onClose, onChanged }: { security: SecurityState; onClose: () => void; onChanged: () => void }) {
  const [f, setF] = useState<api.Factors | null>(null)
  const [codes, setCodes] = useState<string[] | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => api.getFactors().then((x) => { setF(x); setErr(null) }).catch((e) => setErr(String((e as Error).message))), [])
  useEffect(() => { load() }, [load])
  const changed = () => { load(); onChanged() }
  const newCodes = async () => {
    setErr(null)
    try { const r = await api.newRecoveryCodes(); setCodes(r.recovery_codes); load() } catch (e) { setErr(String((e as Error).message)) }
  }
  const hasFactor = !!f && (f.totp.on || f.passkeys.length > 0)
  return (
    <Overlay onClose={onClose}>
      <div className="card modal pad stack fadein sec" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>🔐 {t('security.title')}</b><button className="chip" onClick={onClose}>✕ {t('account.close')}</button></div>
        <div className="muted" style={{ fontSize: '.85rem' }}>{t('security.intro')}</div>
        {codes && <RecoveryBox codes={codes} onSaved={() => setCodes(null)} />}
        {!f ? (err ? <Fail text={err} /> : <div className="muted">{t('app.loading')}</div>) : (
          <>
            <TotpSection on={f.totp.on} onChanged={changed} onCodes={setCodes} />
            <PasskeySection list={f.passkeys} possible={security.passkey_possible !== false} onChanged={changed} onCodes={setCodes} />
            <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
              <div className="between"><b>🗝️ {t('security.recovery.title')}</b>
                {hasFactor && <span className="chip" style={{ cursor: 'default' }}>{t('security.recovery.left', { n: f.recovery_left })}</span>}</div>
              <div className="muted" style={{ fontSize: '.82rem' }}>{hasFactor ? t('security.recovery.hint') : t('security.recovery.none')}</div>
              {hasFactor && <button className="btn" onClick={newCodes}>{t('security.recovery.new')}</button>}
            </div>
            <PasswordSection on={f.password_set} onChanged={changed} />
            <Fail text={err} />
          </>
        )}
      </div>
    </Overlay>
  )
}
