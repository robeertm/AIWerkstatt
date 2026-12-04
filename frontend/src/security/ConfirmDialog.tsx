import { useEffect, useState, useSyncExternalStore } from 'react'
import * as api from '../api'
import { ErrMsg } from '../ui'
import { t, has } from '../i18n'
import { answerConfirm, currentConfirm, subscribeConfirm } from './confirm'
import { decodeRequestOptions, encodeAssertion } from './webauthn'
import { Overlay } from '../overlay/Overlay'

type Method = 'passkey' | 'totp' | 'recovery' | 'secret'
const KNOWN: Method[] = ['passkey', 'totp', 'recovery', 'secret']

/** One dialog for the whole app: shown while the request layer waits for a fresh confirmation. */
export function ConfirmDialog() {
  const cur = useSyncExternalStore(subscribeConfirm, currentConfirm)
  const [begin, setBegin] = useState<api.ConfirmBegin | null>(null)
  const [method, setMethod] = useState<Method | null>(null)
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  // Every new request starts a new confirmation on the server for exactly that method, path and body.
  useEffect(() => {
    setBegin(null); setMethod(null); setValue(''); setErr(null)
    if (!cur) return
    let alive = true
    api.confirmBegin(cur.method, cur.path, cur.body).then((b) => {
      if (!alive) return
      const methods = (b.methods || []).filter((m): m is Method => KNOWN.includes(m as Method))
      setBegin(b)
      setMethod(methods.includes('passkey') && b.passkey && window.PublicKeyCredential ? 'passkey' : methods.find((m) => m !== 'passkey') || null)
    }).catch((e) => { if (alive) setErr(String((e as Error).message)) })
    return () => { alive = false }
  }, [cur])

  if (!cur) return null
  const methods = (begin?.methods || []).filter((m): m is Method => KNOWN.includes(m as Method))
    .filter((m) => m !== 'passkey' || (!!begin?.passkey && !!window.PublicKeyCredential))
  const purposeKey = `confirm.purpose.${cur.purpose}`
  const finish = async (body: Record<string, unknown>) => {
    if (!begin) return
    setBusy(true); setErr(null)
    try { const r = await api.confirmFinish({ id: begin.id, ...body }); answerConfirm(r.token) }
    catch (e) { setErr(String((e as Error).message)); setValue('') } finally { setBusy(false) }
  }
  const withPasskey = async () => {
    setBusy(true); setErr(null)
    try {
      const cred = await navigator.credentials.get({ publicKey: decodeRequestOptions(begin?.passkey) as unknown as PublicKeyCredentialRequestOptions })
      if (!cred) throw new Error(t('login.passkeyFailed'))
      setBusy(false)
      await finish({ method: 'passkey', credential: encodeAssertion(cred as never) })
    } catch (e) {
      const named = (e as { name?: string }).name
      setErr(named === 'NotAllowedError' || named === 'AbortError' ? t('login.passkeyFailed') : String((e as Error).message))
      setBusy(false)
    }
  }
  const submit = () => {
    const v = value.trim()
    if (!v || !method || method === 'passkey') return
    finish(method === 'secret' ? { method, secret: value } : { method, code: v })
  }
  const label: Record<Method, string> = {
    passkey: t('confirm.method.passkey'), totp: t('confirm.method.totp'), recovery: t('confirm.method.recovery'), secret: t('confirm.method.secret'),
  }
  return (
    <Overlay style={{ zIndex: 80 }} onClose={() => answerConfirm(null)}>
      <div className="card modal pad stack fadein sec" role="dialog" aria-modal="true" aria-label={t('confirm.title')} style={{ maxWidth: 400 }}>
        <b>🔐 {t('confirm.title')}</b>
        <div className="muted" style={{ fontSize: '.85rem' }}>{has(purposeKey) ? t(`confirm.purpose.${cur.purpose}`) : t('confirm.purpose.other')}</div>
        {!begin && !err && <div className="muted">{t('confirm.loading')}</div>}
        {begin && methods.length > 1 && (
          <div className="row" style={{ flexWrap: 'wrap', gap: '.4rem' }}>
            {methods.map((m) => (
              <button key={m} className="chip" aria-pressed={m === method}
                style={m === method ? { color: 'var(--ink-accent)', borderColor: 'var(--accent)' } : undefined}
                onClick={() => { setMethod(m); setValue(''); setErr(null) }}>{label[m]}</button>
            ))}
          </div>
        )}
        {begin && method === 'passkey' && <button className="btn primary" disabled={busy} onClick={withPasskey}>🔑 {t('confirm.usePasskey')}</button>}
        {begin && method && method !== 'passkey' && (
          <form className="stack" onSubmit={(e) => { e.preventDefault(); submit() }}>
            {method === 'secret'
              ? <input className="input" type="password" autoFocus autoComplete="current-password" aria-label={label.secret} placeholder={label.secret}
                  value={value} onChange={(e) => setValue(e.target.value)} />
              : method === 'totp'
                ? <input className="input" autoFocus inputMode="numeric" autoComplete="one-time-code" maxLength={6} aria-label={label.totp} placeholder={t('login.code')}
                    style={{ textAlign: 'center', letterSpacing: '.35rem', fontSize: '1.3rem' }}
                    value={value} onChange={(e) => setValue(e.target.value.replace(/\D/g, '').slice(0, 6))} />
                : <input className="input" autoFocus autoComplete="off" autoCapitalize="none" spellCheck={false} aria-label={label.recovery} placeholder={t('login.recoveryCode')}
                    value={value} onChange={(e) => setValue(e.target.value)} />}
            <button className="btn primary" type="submit" disabled={busy || !value.trim()}>{t('confirm.confirm')}</button>
          </form>
        )}
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
        <button className="btn ghost" onClick={() => answerConfirm(null)}>{t('confirm.cancel')}</button>
      </div>
    </Overlay>
  )
}
