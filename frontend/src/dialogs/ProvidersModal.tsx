import { useCallback, useEffect, useRef, useState } from 'react'
import type { Provider } from '../types'
import * as api from '../api'
import { t } from '../i18n'
import { type Classified, cleanPaste, needsRenewal, pasteKey, pasteTone, replaceOutcome } from '../signin'
import { CredentialStatus, SubscriptionSignin } from './SubscriptionSignin'
import { CopilotPanel } from './CopilotSignin'
import { isTesting } from '../copilot'
import { Overlay } from '../overlay/Overlay'

const TONE: Record<string, string> = { good: 'var(--good)', warn: 'var(--warn)', bad: 'var(--bad)' }
// The one-line hint under a provider card, in the language of the page (the server's English line is the fallback).
const HELP: Record<string, string> = { claude: 'providers.help.claude', codex: 'providers.help.codex', gemini: 'providers.help.gemini' }
const helpText = (p: Provider) => (HELP[p.id] ? t(HELP[p.id]) : p.key_help)  // i18n-ok: keys spelled out above

/** Paste box with an instant answer to "what did I just paste?" (the server's format check, nothing is stored). */
function PasteBox({ p, onSaved }: { p: Provider; onSaved: () => void }) {
  const [value, setValue] = useState('')
  const [found, setFound] = useState<Classified | null>(null)
  const [acceptKey, setAcceptKey] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const seq = useRef(0)

  useEffect(() => {
    const v = cleanPaste(value)
    setAcceptKey(false); setError(null)
    if (!v) { setFound(null); return }
    const n = ++seq.current
    const timer = window.setTimeout(() => {
      api.checkProviderValue(p.id, v).then((r) => { if (n === seq.current) setFound(r) }).catch(() => {})
    }, 250)
    return () => window.clearTimeout(timer)
  }, [value, p.id])

  const msg = found ? pasteKey(found.kind, p.id) : null
  const isKey = found?.kind === 'api_key' && p.id === 'claude'
  const usable = !!found?.use && (!isKey || acceptKey)
  const save = async () => {
    setBusy(true); setError(null)
    try {
      const r = await api.connectProvider(p.id, p.id === 'claude' ? 'oauth' : 'api_key', value, acceptKey)
      if (r.ok) { setValue(''); onSaved() } else setError(pasteKey(String((r.data as { kind?: string }).kind || 'unknown'), p.id))
    } finally { setBusy(false) }
  }
  return (
    <div className="stack" style={{ gap: '.45rem' }}>
      <input className="input" type="password" autoComplete="off" spellCheck={false}
        placeholder={p.id === 'claude' ? t('providers.pasteClaude') : t('providers.pasteKey')}
        aria-label={p.id === 'claude' ? t('providers.pasteClaude') : t('providers.pasteKey')}
        value={value} onChange={(e) => setValue(e.target.value)} />
      {msg && <div className="si-hint" style={{ color: TONE[pasteTone(found!.kind)] }}>{t(msg)}</div>}  {/* i18n-ok: key from the tables in signin.ts */}
      {isKey && (
        <label className="row si-accept">
          <input type="checkbox" checked={acceptKey} onChange={(e) => setAcceptKey(e.target.checked)} />
          <span>{t('signin.paste.acceptApiKey')}</span>
        </label>
      )}
      {error && <div className="si-hint" style={{ color: 'var(--bad)' }} role="alert">{t(error)}</div>}  {/* i18n-ok: key from the tables in signin.ts */}
      <div className="row" style={{ flexWrap: 'wrap' }}>
        <button className="btn primary" disabled={busy || !usable} title={usable ? undefined : t('providers.needValue')} onClick={save}>
          {t('providers.connect')}
        </button>
        {p.key_help_url && <a className="chip nowrap" href={p.key_help_url} target="_blank" rel="noreferrer">{t('providers.whereKey')}</a>}
      </div>
    </div>
  )
}

/** Replace the stored key or code: the new one is tested first; the old one stays connected until that works. */
function ReplaceBox({ p, onDone, onCancel }: { p: Provider; onDone: () => void; onCancel: () => void }) {
  const [value, setValue] = useState('')
  const [acceptKey, setAcceptKey] = useState(false)
  const [busy, setBusy] = useState(false)
  const [out, setOut] = useState<{ key: string; detailKey: string | null; needAccept?: boolean } | null>(null)
  const submit = async () => {
    setBusy(true); setOut(null)
    try {
      const r = await api.replaceProvider(p.id, cleanPaste(value), acceptKey)
      if (r.data.need_accept) { setOut({ key: 'signin.paste.acceptApiKey', detailKey: null, needAccept: true }); return }
      const o = replaceOutcome(r.status, r.data)
      if (o.ok) { setValue(''); onDone() } else setOut(o)
    } catch { setOut({ key: 'providers.replaceKept', detailKey: 'signin.check.unreachable' }) }
    finally { setBusy(false) }
  }
  return (
    <div className="stack" style={{ gap: '.45rem' }} data-replace={p.id}>
      <div className="muted si-note">{t('providers.replaceNote')}</div>
      <input className="input" type="password" autoComplete="off" spellCheck={false}
        placeholder={t('providers.pasteClaude')} aria-label={t('providers.pasteClaude')}
        value={value} onChange={(e) => { setValue(e.target.value); setOut(null) }}
        onKeyDown={(e) => { if (e.key === 'Enter' && value.trim() && !busy) submit() }} />
      {out?.needAccept && (
        <label className="row si-accept">
          <input type="checkbox" checked={acceptKey} onChange={(e) => setAcceptKey(e.target.checked)} />
          <span>{t('signin.paste.acceptApiKey')}</span>
        </label>
      )}
      {out && !out.needAccept && (
        <div className="si-error stack" role="alert" style={{ gap: '.2rem' }}>
          <div>{t(out.key)}</div>  {/* i18n-ok: key from replaceOutcome in signin.ts */}
          {out.detailKey && <div>{t(out.detailKey)}</div>}  {/* i18n-ok: key from the tables in signin.ts */}
        </div>
      )}
      {busy && <div className="row muted si-text"><span className="spin" aria-hidden="true" />{t('providers.replaceTesting')}</div>}
      <div className="row" style={{ flexWrap: 'wrap' }}>
        <button className="btn primary" disabled={busy || !value.trim()} title={value.trim() ? undefined : t('providers.needValue')} onClick={submit}>
          {t('providers.replaceSubmit')}
        </button>
        <button className="chip" disabled={busy} onClick={onCancel}>{t('providers.replaceCancel')}</button>
      </div>
    </div>
  )
}

function ProviderCard({ p, isAdmin, reload, autoRenew }: { p: Provider; isAdmin: boolean; reload: () => void; autoRenew: boolean }) {
  const [wizard, setWizard] = useState(autoRenew)
  const [busy, setBusy] = useState(false)
  const [replacing, setReplacing] = useState(false)
  const c = p.credential
  const canSignin = p.id === 'claude' && p.signin
  const done = useCallback(() => { setWizard(false); reload() }, [reload])
  const probe = async () => { setBusy(true); try { await api.probeProvider(p.id); reload() } finally { setBusy(false) } }
  const disconnect = async () => {
    if (!window.confirm(t('providers.disconnectConfirm', { name: p.label }))) return
    setBusy(true); try { await api.disconnectProvider(p.id); reload() } finally { setBusy(false) }
  }
  return (
    <div className="card pad stack" style={{ background: 'var(--surface-2)' }} data-provider={p.id}>
      <div className="between">
        <b>{p.label}</b>
        {c?.expired ? (
          <span className="chip" style={{ color: 'var(--warn)', borderColor: 'color-mix(in srgb, var(--warn) 40%, transparent)' }}>● {t('providers.ended')}</span>
        ) : (
          <span className="chip" style={{ color: p.connected ? 'var(--good)' : 'var(--muted)', borderColor: p.connected ? 'color-mix(in srgb, var(--good) 33%, transparent)' : 'var(--border)' }}>
            {p.connected ? `● ${t('providers.connected')}` : `○ ${t('providers.notConnected')}`}
          </span>
        )}
      </div>
      {p.auth_modes.length === 0 ? (
        <div className="muted" style={{ fontSize: '.85rem' }}>{p.id === 'demo' ? t('providers.help.demo') : p.key_help}</div>
      ) : p.id === 'copilot' ? (
        <CopilotPanel p={p} isAdmin={isAdmin} reload={reload} />
      ) : !isAdmin ? (
        <>
          {c && <CredentialStatus c={c} />}
          <div className="muted" style={{ fontSize: '.82rem' }}>{t('providers.askAdmin')}</div>
        </>
      ) : wizard ? (
        <SubscriptionSignin provider={p.id} onDone={done} onCancel={() => setWizard(false)} />
      ) : c ? (
        <>
          <CredentialStatus c={c} />
          {replacing && <ReplaceBox p={p} onDone={() => { setReplacing(false); reload() }} onCancel={() => setReplacing(false)} />}
          <div className="row" style={{ flexWrap: 'wrap' }}>
            {p.id === 'claude' && !replacing && <button className="btn" disabled={busy} onClick={() => setReplacing(true)}>🔑 {t('providers.replace')}</button>}
            {c.kind === 'subscription' && p.id === 'claude' && (
              <button className={needsRenewal(c) ? 'btn primary' : 'btn'} disabled={busy} onClick={() => setWizard(true)}>↻ {t('providers.renew')}</button>
            )}
            <button className="btn" disabled={busy || c.check?.result === 'running'} onClick={probe}>{t('providers.checkNow')}</button>
            <button className="btn ghost" disabled={busy} onClick={disconnect}>{t('providers.disconnect')}</button>
          </div>
        </>
      ) : (
        <>
          {p.id === 'claude' && (
            <div className="stack" style={{ gap: '.35rem' }}>
              <button className="btn primary si-big" onClick={() => setWizard(true)}>🔑 {t('providers.signinButton')}</button>
              <div className="muted si-note">{t('providers.signinNote')}</div>
            </div>
          )}
          {p.id === 'claude' ? (
            <details className="si-more">
              <summary>{t('providers.otherWays')}</summary>
              <div style={{ marginTop: '.5rem' }}><PasteBox p={p} onSaved={reload} /></div>
            </details>
          ) : <PasteBox p={p} onSaved={reload} />}
          <div className="muted" style={{ fontSize: '.78rem' }}>{canSignin || p.id !== 'claude' ? helpText(p) : t('providers.signinManual')}</div>
        </>
      )}
    </div>
  )
}

// ---------- Providers modal ----------
export function ProvidersModal({ onClose, isAdmin, renew }: { onClose: () => void; isAdmin: boolean; renew?: string }) {
  const [list, setList] = useState<Provider[]>([])
  const load = useCallback(() => api.getProviders().then((r) => setList(r.providers)).catch(() => {}), [])
  useEffect(() => { load() }, [load])
  // while a test call runs, ask again every two seconds (it takes a few seconds in a container);
  // Copilot starts its own test right after the sign-in, so "not tested yet" counts too, for at most 2.5 minutes
  const testing = list.some((p) => p.id === 'copilot' ? p.connected && isTesting(p.credential?.check?.result) : p.credential?.check?.result === 'running')
  const since = useRef(0)
  useEffect(() => {
    if (!testing) { since.current = 0; return }
    if (!since.current) since.current = Date.now()
    const timer = window.setInterval(() => {
      if (Date.now() - since.current > 150000 && !list.some((p) => p.credential?.check?.result === 'running')) return
      load()
    }, 2000)
    return () => window.clearInterval(timer)
  }, [testing, load, list])
  return (
    <Overlay onClose={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>{t('providers.title')}</b><button className="chip" onClick={onClose}>✕ {t('providers.close')}</button></div>
        <div className="muted" style={{ fontSize: '.85rem' }}>{t('providers.intro')}</div>
        {list.filter((p) => p.id !== 'demo' || p.available).map((p) => (
          <ProviderCard key={p.id} p={p} isAdmin={isAdmin} reload={load} autoRenew={renew === p.id && isAdmin} />
        ))}
      </div>
    </Overlay>
  )
}

/** Banner for admins: the subscription sign-in ends soon or has ended; one click opens the renewal. */
export function RenewBanner({ onRenew }: { onRenew: (provider: string) => void }) {
  const [due, setDue] = useState<Provider | null>(null)
  useEffect(() => {
    let alive = true
    const look = () => api.getProviders().then((r) => { if (alive) setDue(r.providers.find((p) => needsRenewal(p.credential)) || null) }).catch(() => {})
    look()
    const timer = window.setInterval(look, 30 * 60 * 1000)
    return () => { alive = false; window.clearInterval(timer) }
  }, [])
  if (!due || !due.credential) return null
  const c = due.credential
  return (
    <div className="banner warn" role="alert" data-banner="renew">
      <span>🔑</span>
      <span style={{ flex: 1, minWidth: 0 }}>
        {c.expired ? t('signin.banner.ended', { name: due.label }) : t('signin.banner.soon', { name: due.label, n: c.days_left ?? 0 })}
      </span>
      <button className="chip" onClick={() => onRenew(due.id)}>↻ {t('providers.renew')}</button>
    </div>
  )
}
