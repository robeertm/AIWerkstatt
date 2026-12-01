import { useState } from 'react'
import * as api from '../api'

import { ErrMsg, LangSwitch } from '../ui'
import { t, useLang } from '../i18n'
import { decodeRequestOptions, encodeAssertion } from '../security/webauthn'

type Second = { methods?: string[]; passkey?: unknown }

// ---------- Login ----------
export function Login({ users, onDone, version }: { users: { name: string; emoji: string }[]; onDone: () => void; version?: string }) {
  useLang()
  const [name, setName] = useState<string | null>(users.length === 1 ? users[0].name : null)
  const [pin, setPin] = useState('')
  const [usePassword, setUsePassword] = useState(false)
  const [password, setPassword] = useState('')
  const [second, setSecond] = useState<Second | null>(null)
  const [recovery, setRecovery] = useState(false)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const fail = (e: unknown) => setErr(String((e as Error).message))
  const reset = () => { setName(null); setPin(''); setPassword(''); setSecond(null); setRecovery(false); setCode(''); setErr(null) }
  const submit = async (secret: { pin: string } | { password: string }) => {
    if (!name || busy) return
    setBusy(true); setErr(null)
    try {
      const r = await api.login(name, secret)
      if (r.second_factor) setSecond(r.second_factor); else onDone()
    } catch (e) { fail(e) } finally { setBusy(false); setPin(''); setPassword('') }
  }
  const finish = async (body: Parameters<typeof api.loginSecond>[0]) => {
    setBusy(true); setErr(null)
    try { await api.loginSecond(body); onDone() } catch (e) { fail(e); setCode('') } finally { setBusy(false) }
  }
  const withPasskey = async () => {
    setBusy(true); setErr(null)
    try {
      const cred = await navigator.credentials.get({ publicKey: decodeRequestOptions(second?.passkey) as unknown as PublicKeyCredentialRequestOptions })
      if (!cred) throw new Error(t('login.passkeyFailed'))
      await api.loginSecond({ method: 'passkey', credential: encodeAssertion(cred as never) })
      onDone()
    } catch (e) {
      const named = (e as { name?: string }).name
      setErr(named === 'NotAllowedError' || named === 'AbortError' ? t('login.passkeyFailed') : String((e as Error).message))
    } finally { setBusy(false) }
  }
  const canPasskey = !!second?.passkey && typeof window !== 'undefined' && !!window.PublicKeyCredential
  const canCode = !second?.methods || second.methods.includes('totp')
  return (
    <div className="center">
      <div className="card pad stack fadein sec" style={{ width: 340, maxWidth: '100%' }}>
        <div style={{ textAlign: 'center' }}>
          <div style={{ fontSize: '2.2rem' }}>🛠️</div>
          <div className="brand" style={{ fontSize: '1.3rem' }}>AIWerkstatt{version ? <small style={{ fontWeight: 500, color: 'var(--muted)' }}> v{version}</small> : null}</div>
          <div className="muted" style={{ fontSize: '.85rem' }}>{second ? t('login.secondTitle') : t('login.signIn')}</div>
        </div>
        {second ? (
          <>
            <div className="between"><b>{name}</b><button className="chip" onClick={reset}>{t('login.startOver')}</button></div>
            <div className="muted" style={{ fontSize: '.85rem' }}>{t('login.secondIntro')}</div>
            {canPasskey && <button className="btn primary" disabled={busy} onClick={withPasskey}>🔑 {t('login.passkey')}</button>}
            {(canCode || recovery) && (
              <form className="stack" onSubmit={(e) => { e.preventDefault(); if (code.trim()) finish({ method: recovery ? 'recovery' : 'totp', code: code.trim() }) }}>
                {recovery
                  ? <input className="input" autoComplete="off" autoCapitalize="none" spellCheck={false} aria-label={t('login.recoveryCode')} placeholder={t('login.recoveryCode')}
                      value={code} onChange={(e) => setCode(e.target.value)} />
                  : <input className="input" inputMode="numeric" autoComplete="one-time-code" maxLength={6} aria-label={t('login.code')} placeholder={t('login.code')}
                      style={{ textAlign: 'center', letterSpacing: '.35rem', fontSize: '1.3rem' }}
                      value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))} />}
                <button className="btn primary" type="submit" disabled={busy || !code.trim() || (!recovery && code.length < 6)}>{t('login.verify')}</button>
              </form>
            )}
            <button className="chip" style={{ alignSelf: 'center' }} onClick={() => { setRecovery((v) => !v); setCode(''); setErr(null) }}>
              {recovery ? t('login.useCode') : t('login.useRecovery')}
            </button>
          </>
        ) : !name ? (
          <div className="tiles">
            {users.map((u) => (
              <button key={u.name} className="tile" onClick={() => setName(u.name)}>
                <span style={{ fontSize: '1.6rem' }}>{u.emoji}</span><span>{u.name}</span>
              </button>
            ))}
          </div>
        ) : (
          <>
            <div className="between"><b>{name}</b><button className="chip" onClick={reset}>{t('login.change')}</button></div>
            {usePassword ? (
              <form className="stack" onSubmit={(e) => { e.preventDefault(); if (password) submit({ password }) }}>
                <input className="input" type="password" autoComplete="current-password" aria-label={t('login.password')} placeholder={t('login.password')}
                  value={password} onChange={(e) => setPassword(e.target.value)} />
                <button className="btn primary" type="submit" disabled={busy || !password}>{t('login.submit')}</button>
              </form>
            ) : (
              <>
                <div style={{ textAlign: 'center', letterSpacing: '.4rem', fontSize: '1.4rem', minHeight: '1.6rem' }}>
                  {'•'.repeat(pin.length)}
                </div>
                <div className="pinpad">
                  {['1', '2', '3', '4', '5', '6', '7', '8', '9'].map((k) => (
                    <button key={k} className="btn key" onClick={() => setPin((p) => (p + k).slice(0, 12))}>{k}</button>
                  ))}
                  <button className="btn key" onClick={() => setPin((p) => p.slice(0, -1))}>⌫</button>
                  <button className="btn key" onClick={() => setPin((p) => (p + '0').slice(0, 12))}>0</button>
                  <button className="btn key primary" onClick={() => submit({ pin })}>→</button>
                </div>
              </>
            )}
            <button className="chip" style={{ alignSelf: 'center' }} onClick={() => { setUsePassword((v) => !v); setPin(''); setPassword(''); setErr(null) }}>
              {usePassword ? t('login.usePin') : t('login.usePassword')}
            </button>
          </>
        )}
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem', textAlign: 'center' }} role="alert"><ErrMsg text={err} /></div>}
        {!second && <div className="muted" style={{ fontSize: '.72rem', textAlign: 'center' }}>{t('login.firstRun')}</div>}
        <div style={{ textAlign: 'center' }}><LangSwitch /></div>
      </div>
    </div>
  )
}
