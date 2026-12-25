import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../api'
import { t, fmtDateTime } from '../i18n'
import {
  type Credential, type Signin, checkView, expiryLine, checkedAt, isActive, reasonKey, stepOf, needsRenewal,
} from '../signin'

// ---------- Guided subscription sign-in (docs/providers.md, "Subscription sign-in") ----------
// Three steps with a small picture each: open the provider's own sign-in page, paste the code it shows, done.
// The link comes from the provider's CLI inside a short-lived container; this page never builds one.

const TONE: Record<string, string> = { good: 'var(--good)', warn: 'var(--warn)', bad: 'var(--bad)', muted: 'var(--muted)' }

/** Step pictures: a browser window with the button to press, a code being pasted, a check mark. */
function StepPicture({ step, active, done }: { step: 1 | 2 | 3; active: boolean; done: boolean }) {
  const cls = `si-pic${active ? ' si-pic-active' : ''}${done ? ' si-pic-done' : ''}`
  if (step === 1) return (
    <svg className={cls} viewBox="0 0 64 48" aria-hidden="true">
      <rect x="2" y="4" width="60" height="40" rx="6" className="si-frame" />
      <rect x="2" y="4" width="60" height="9" rx="6" className="si-bar" />
      <circle cx="9" cy="8.5" r="1.6" className="si-dot" /><circle cx="14" cy="8.5" r="1.6" className="si-dot" />
      <rect x="12" y="19" width="40" height="4" rx="2" className="si-line" />
      <rect x="18" y="30" width="28" height="8" rx="4" className="si-btn" />
    </svg>
  )
  if (step === 2) return (
    <svg className={cls} viewBox="0 0 64 48" aria-hidden="true">
      <rect x="4" y="6" width="38" height="14" rx="4" className="si-frame" />
      <rect x="8" y="11.5" width="26" height="3" rx="1.5" className="si-line" />
      <path d="M44 13 h8 v14" className="si-arrow" />
      <path d="M48 23 l4 5 l4 -5" className="si-arrow" />
      <rect x="10" y="30" width="48" height="13" rx="4" className="si-frame si-target" />
      <rect x="14" y="35" width="22" height="3" rx="1.5" className="si-line" />
    </svg>
  )
  return (
    <svg className={cls} viewBox="0 0 64 48" aria-hidden="true">
      <circle cx="32" cy="24" r="17" className="si-frame si-okring" />
      <path d="M23 24.5 l6 6 l12 -13" className="si-check" />
    </svg>
  )
}

function Step({ n, current, title, children }: { n: 1 | 2 | 3; current: 1 | 2 | 3; title: string; children?: React.ReactNode }) {
  const active = n === current, done = n < current
  return (
    <li className={`si-step${active ? ' active' : ''}${done ? ' done' : ''}`} aria-current={active ? 'step' : undefined}>
      <StepPicture step={n} active={active} done={done} />
      <div className="si-body stack" style={{ gap: '.45rem' }}>
        <div className="si-title"><span className="si-num">{done ? '✓' : n}</span>{title}</div>
        {active && children}
      </div>
    </li>
  )
}

/** The status of a stored credential: what it is, how long it lasts, what the last test said. */
export function CredentialStatus({ c }: { c: Credential }) {
  const exp = expiryLine(c)
  const chk = checkView(c.check?.result)
  const date = c.expires_at ? fmtDateTime(c.expires_at * 1000, { dateStyle: 'long' }) : ''
  return (
    <div className="stack si-status" style={{ gap: '.2rem' }}>
      <div><b>{c.kind === 'subscription' ? t('signin.status.subscription') : t('signin.status.apiKey')}</b></div>
      {exp && <div style={{ color: needsRenewal(c) ? 'var(--warn)' : undefined }}>{t(exp.key, { ...exp.params, date })}</div>}  {/* i18n-ok: key from the tables in signin.ts */}
      <div style={{ color: TONE[chk.tone] }}>{chk.icon} {t(chk.key)}</div>  {/* i18n-ok: key from the tables in signin.ts */}
      {checkedAt(c) !== null && <div className="muted si-note">{t('signin.checkedAt', { date: fmtDateTime(checkedAt(c)! * 1000) })}</div>}
    </div>
  )
}

type Props = { provider: string; onDone: () => void; onCancel: () => void; autoStart?: boolean }

export function SubscriptionSignin({ provider, onDone, onCancel, autoStart = true }: Props) {
  const [flow, setFlow] = useState<Signin | null>(null)
  const [opened, setOpened] = useState(false)
  const [code, setCode] = useState('')
  const [err, setErr] = useState<string | null>(null)        // a catalog key
  const [unavailable, setUnavailable] = useState(false)
  const [busy, setBusy] = useState(false)
  const flowRef = useRef<Signin | null>(null)
  flowRef.current = flow

  const start = useCallback(async () => {
    setErr(null); setOpened(false); setCode(''); setBusy(true)
    try {
      const r = await api.startSignin(provider)
      if (r.ok) setFlow(r.data as Signin)
      else if ((r.data as { code?: string }).code === 'unavailable') { setUnavailable(true); setFlow(null) }
      else setErr(reasonKey((r.data as { code?: string }).code))
    } catch (e) { setErr(reasonKey('unknown')); void e }
    finally { setBusy(false) }
  }, [provider])

  useEffect(() => { if (autoStart) start() }, [autoStart, start])

  // keep asking while the flow runs; stop as soon as it ends
  useEffect(() => {
    if (!flow || !isActive(flow.state)) return
    const timer = window.setInterval(async () => {
      const cur = flowRef.current
      if (!cur || !isActive(cur.state)) return
      try {
        const r = await api.getSignin(provider, cur.id)
        if (r.ok) setFlow(r.data as Signin)
      } catch { /* offline banner tells; keep trying */ }
    }, 1000)
    return () => window.clearInterval(timer)
  }, [flow?.id, flow?.state, provider])

  const doneRef = useRef(onDone)
  doneRef.current = onDone
  useEffect(() => { if (flow?.state === 'connected') doneRef.current() }, [flow?.state])

  // leaving the dialog in the middle cancels the flow, so no container waits for nothing
  useEffect(() => () => {
    const cur = flowRef.current
    if (cur && isActive(cur.state)) api.cancelSignin(provider, cur.id).catch(() => {})
  }, [provider])

  const send = async () => {
    if (!flow || !code.trim()) return
    setBusy(true); setErr(null)
    try {
      const r = await api.sendSigninCode(provider, flow.id, code)
      if (r.ok) setFlow(r.data as Signin)
      else setErr(reasonKey((r.data as { code?: string }).code))
    } finally { setBusy(false) }
  }
  const pasteFromClipboard = async () => {
    try { const v = await navigator.clipboard.readText(); if (v) setCode(v.trim()) } catch { /* not allowed: type it */ }
  }
  const cancel = async () => {
    if (flow && isActive(flow.state)) await api.cancelSignin(provider, flow.id).catch(() => {})
    onCancel()
  }

  if (unavailable) return <ManualGuide onCancel={onCancel} />

  const step = stepOf(flow, opened)
  const failed = flow?.state === 'failed'
  const canPaste = typeof navigator !== 'undefined' && !!navigator.clipboard?.readText
  return (
    <div className="stack si" style={{ gap: '.6rem' }}>
      <ol className="si-steps">
        <Step n={1} current={step} title={t('signin.step1.title')}>
          <div className="muted si-text">{t('signin.step1.text')}</div>
          {flow?.state === 'open_link' && flow.url ? (
            <a className="btn primary si-big" href={flow.url} target="_blank" rel="noreferrer noopener" onClick={() => setOpened(true)}>
              {t('signin.step1.button')} ↗
            </a>
          ) : !failed && !err ? (
            <div className="row muted si-text"><span className="spin" aria-hidden="true" />{t('signin.step1.preparing')}</div>
          ) : null}
        </Step>
        <Step n={2} current={step} title={t('signin.step2.title')}>
          <div className="muted si-text">{t('signin.step2.text')}</div>
          {flow?.state === 'checking' ? (
            <div className="row muted si-text"><span className="spin" aria-hidden="true" />{t('signin.step2.connecting')}</div>
          ) : (
            <>
              <input className="input" autoComplete="off" spellCheck={false} placeholder={t('signin.step2.placeholder')}
                aria-label={t('signin.step2.placeholder')} value={code} onChange={(e) => setCode(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') send() }} />
              <div className="row" style={{ flexWrap: 'wrap' }}>
                <button className="btn primary" disabled={busy || !code.trim()} title={code.trim() ? undefined : t('signin.step2.needCode')} onClick={send}>
                  {t('signin.step2.connect')}
                </button>
                {canPaste && <button className="btn" onClick={pasteFromClipboard}>📋 {t('signin.step2.paste')}</button>}
                <button className="chip" onClick={() => setOpened(false)}>↩ {t('signin.step2.back')}</button>
              </div>
            </>
          )}
        </Step>
        <Step n={3} current={step} title={t('signin.step3.title')} />
      </ol>
      {(failed || err) && (
        <div className="si-error stack" role="alert" style={{ gap: '.35rem' }}>
          <div>{t(err || reasonKey(flow?.reason))}</div>  {/* i18n-ok: key from the tables in signin.ts */}
          {failed && flow?.detail && <details><summary className="muted">{t('signin.details')}</summary><code className="si-detail">{flow.detail}</code></details>}
          <div className="row" style={{ flexWrap: 'wrap' }}>
            <button className="btn primary" disabled={busy} onClick={start}>↻ {t('signin.again')}</button>
          </div>
        </div>
      )}
      <div className="between" style={{ flexWrap: 'wrap', gap: '.4rem' }}>
        <span className="muted si-note">🔒 {t('signin.privacy')}</span>
        <button className="chip" onClick={cancel}>{t('signin.cancel')}</button>
      </div>
    </div>
  )
}

/** When this installation cannot start the CLI itself: the same steps on any computer with the CLI installed. */
function ManualGuide({ onCancel }: { onCancel: () => void }) {
  const [copied, setCopied] = useState(false)
  const cmd = 'claude setup-token'
  const copy = async () => {
    try { await navigator.clipboard.writeText(cmd); setCopied(true); window.setTimeout(() => setCopied(false), 1800) } catch { /* select it by hand */ }
  }
  return (
    <div className="stack si" style={{ gap: '.5rem' }}>
      <div className="muted si-text">{t('signin.manual.intro')}</div>
      <ol className="stack si-manual" style={{ gap: '.4rem' }}>
        <li>{t('signin.manual.step1')}</li>
        <li className="stack" style={{ gap: '.3rem' }}>
          <span>{t('signin.manual.step2')}</span>
          <span className="row" style={{ flexWrap: 'wrap' }}>
            <code className="si-cmd">{cmd}</code>
            <button className="btn" onClick={copy}>{copied ? `✓ ${t('signin.manual.copied')}` : `📋 ${t('signin.manual.copy')}`}</button>
          </span>
        </li>
        <li>{t('signin.manual.step3')}</li>
        <li>{t('signin.manual.step4')}</li>
      </ol>
      <div className="row"><button className="chip" onClick={onCancel}>{t('signin.cancel')}</button></div>
    </div>
  )
}
