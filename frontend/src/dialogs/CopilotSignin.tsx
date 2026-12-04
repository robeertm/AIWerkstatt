import { useCallback, useEffect, useRef, useState } from 'react'
import type { CopilotInfo, Provider } from '../types'
import type { Classified, Signin } from '../signin'
import { cleanPaste } from '../signin'
import * as api from '../api'
import { t } from '../i18n'
import {
  checkView, hasBadModel, isTesting, monthLine, monthNotes, monthPct, networkKey, normalizeHost, parseBudget, parseModels,
  patHint, patKey, pctTone, settingsErrKey, signinFailKey, validHost,
} from '../copilot'

// ---------- GitHub Copilot: sign in with a one-time code, status, allowance, company settings (docs/providers-copilot.md) ----------
// The person never types the code here: the page shows it, they enter it on GitHub's own page, where the company
// sign-in runs. This window asks the server about once a second and notices by itself.

const TONE: Record<string, string> = { good: 'var(--good)', warn: 'var(--warn)', bad: 'var(--bad)', muted: 'var(--muted)' }
const ACTIVE = ['starting', 'show_code', 'checking']
const isActive = (s: string | undefined) => !!s && ACTIVE.includes(s)
const errText = (e: unknown) => String((e as Error)?.message || e)

/** Copy text: the clipboard API first, a selected-text fallback for plain-http pages. */
async function copyText(text: string, node: HTMLElement | null): Promise<boolean> {
  try { await navigator.clipboard.writeText(text); return true } catch { /* fall back to selecting */ }
  try {
    if (node) {
      const r = document.createRange(); r.selectNodeContents(node)
      const sel = window.getSelection(); sel?.removeAllRanges(); sel?.addRange(r)
    }
    return document.execCommand('copy')
  } catch { return false }
}

/** The one-time code, large, with Copy and Open GitHub. */
function CodeBox({ flow }: { flow: Signin }) {
  const [copied, setCopied] = useState(false)
  const ref = useRef<HTMLElement | null>(null)
  const code = flow.user_code || ''
  const copy = async () => {
    const ok = await copyText(code, ref.current)
    setCopied(ok); if (ok) window.setTimeout(() => setCopied(false), 2000)
  }
  const open = () => { if (flow.url) window.open(flow.url, '_blank', 'noopener') }
  return (
    <div className="stack cp-codebox" style={{ gap: '.7rem' }}>
      <ol className="cp-steps">
        <li>{t('copilot.step1')}</li>
        <li>{t('copilot.step2')}</li>
        <li>{t('copilot.step3')}</li>
      </ol>
      <code className="cp-code" ref={ref} data-testid="copilot-code" aria-label={t('copilot.codeLabel')}>{code}</code>
      <div className="cp-actions">
        <button type="button" className="btn cp-btn" onClick={copy}>{copied ? `✓ ${t('copilot.copied')}` : `📋 ${t('copilot.copy')}`}</button>
        <button type="button" className="btn primary cp-btn" onClick={open} disabled={!flow.url}>{t('copilot.openGithub')} ↗</button>
      </div>
      <div className="row muted si-text" role="status"><span className="spin" aria-hidden="true" />{t('copilot.waiting')}</div>
    </div>
  )
}

/** Guided sign-in: the big button, then the code, then the waiting line. */
function SigninFlow({ onConnected }: { onConnected: () => void }) {
  const [flow, setFlow] = useState<(Signin) | null>(null)
  const [busy, setBusy] = useState(false)
  const [failKey, setFailKey] = useState<string | null>(null)
  const flowRef = useRef<typeof flow>(null)
  flowRef.current = flow
  const doneRef = useRef(onConnected)
  doneRef.current = onConnected

  const start = async () => {
    setFailKey(null); setBusy(true)
    try {
      const r = await api.startSignin('copilot')
      if (r.ok) setFlow(r.data as Signin)
      else { setFlow(null); setFailKey(signinFailKey((r.data as { code?: string }).code)) }
    } catch { setFlow(null); setFailKey(signinFailKey('unknown')) }
    finally { setBusy(false) }
  }

  useEffect(() => {
    if (!flow || !isActive(flow.state)) return
    const timer = window.setInterval(async () => {
      const cur = flowRef.current
      if (!cur || !isActive(cur.state)) return
      try {
        const r = await api.getSignin('copilot', cur.id)
        if (r.ok) setFlow(r.data as Signin)
      } catch { /* the offline banner tells; keep trying */ }
    }, 1000)
    return () => window.clearInterval(timer)
  }, [flow?.id, flow?.state])

  useEffect(() => { if (flow?.state === 'connected') doneRef.current() }, [flow?.state])
  // leaving the dialog in the middle cancels the flow, so nothing waits for nothing
  useEffect(() => () => {
    const cur = flowRef.current
    if (cur && isActive(cur.state)) api.cancelSignin('copilot', cur.id).catch(() => {})
  }, [])

  const cancel = async () => {
    const cur = flowRef.current
    if (cur && isActive(cur.state)) await api.cancelSignin('copilot', cur.id).catch(() => {})
    setFlow(null); setFailKey(null)
  }

  const state = flow?.state
  const failed = state === 'failed' || !!failKey
  if (state === 'show_code') return (
    <div className="stack" style={{ gap: '.6rem' }}>
      <CodeBox flow={flow!} />
      <div className="row"><button type="button" className="chip cp-chipbtn" onClick={cancel}>{t('copilot.cancel')}</button></div>
    </div>
  )
  if (state === 'starting' || state === 'checking' || (state === 'connected')) return (
    <div className="stack" style={{ gap: '.6rem' }}>
      <div className="row si-text" role="status"><span className="spin" aria-hidden="true" />{state === 'starting' ? t('copilot.preparing') : t('copilot.checking')}</div>
      <div className="row"><button type="button" className="chip cp-chipbtn" onClick={cancel}>{t('copilot.cancel')}</button></div>
    </div>
  )
  return (
    <div className="stack" style={{ gap: '.5rem' }}>
      {failed && (
        <div className="si-error stack" role="alert" style={{ gap: '.35rem' }}>
          <div>{t(failKey || signinFailKey(flow?.reason))}</div>  {/* i18n-ok: key from the table in copilot.ts */}
        </div>
      )}
      <button type="button" className="btn primary si-big cp-big" disabled={busy} onClick={start}>
        {failed ? `↻ ${t('copilot.again')}` : `🔑 ${t('copilot.signinButton')}`}
      </button>
      {!failed && <div className="muted si-note">{t('copilot.signinNote')}</div>}
    </div>
  )
}

/** Alternative: a fine-grained personal access token. */
function TokenBox({ onSaved }: { onSaved: () => void }) {
  const [value, setValue] = useState('')
  const [found, setFound] = useState<Classified | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const seq = useRef(0)
  useEffect(() => {
    const v = cleanPaste(value)
    setError(null)
    if (!v) { setFound(null); return }
    const n = ++seq.current
    const timer = window.setTimeout(() => {
      api.checkProviderValue('copilot', v).then((r) => { if (n === seq.current) setFound(r) }).catch(() => {})
    }, 250)
    return () => window.clearTimeout(timer)
  }, [value])
  const hint = patHint(found)
  const usable = !!found?.use
  const save = async () => {
    setBusy(true); setError(null)
    try {
      const r = await api.connectProvider('copilot', 'oauth', cleanPaste(value))
      if (r.ok) { setValue(''); onSaved() } else setError(patKey(String((r.data as { kind?: string }).kind || 'unknown')))
    } catch { setError(patKey('unknown')) } finally { setBusy(false) }
  }
  return (
    <details className="si-more">
      <summary>{t('copilot.patSummary')}</summary>
      <div className="stack" style={{ gap: '.45rem', marginTop: '.5rem' }}>
        <div className="muted si-text">{t('copilot.patExplain')}</div>
        <input className="input" type="password" autoComplete="off" spellCheck={false} placeholder={t('copilot.patPlaceholder')}
               aria-label={t('copilot.patPlaceholder')} value={value} onChange={(e) => setValue(e.target.value)} />
        {hint && <div className="si-hint" style={{ color: TONE[hint.tone] }}>{t(hint.key)}</div>}  {/* i18n-ok: key from the table in copilot.ts */}
        {error && <div className="si-hint" style={{ color: 'var(--bad)' }} role="alert">{t(error)}</div>}  {/* i18n-ok: key from the table in copilot.ts */}
        <div className="row"><button type="button" className="btn primary cp-btn" disabled={busy || !usable} onClick={save}>{t('copilot.patSave')}</button></div>
      </div>
    </details>
  )
}

/** "Left this month" box with a slim progress bar. */
function MonthBox({ info }: { info: CopilotInfo }) {
  const m = info.month
  const line = monthLine(m)
  const pct = monthPct(m)
  const notes = monthNotes(m)
  return (
    <div className="cp-month stack" style={{ gap: '.4rem' }} data-testid="copilot-month">
      <div className="cp-month-title">{t('copilot.month.title')}</div>
      {pct != null && (
        <div className="cp-bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label={t('copilot.month.barLabel')}>
          <i style={{ width: `${pct}%`, background: TONE[pctTone(pct)] }} />
        </div>
      )}
      <div className={`si-text${m ? '' : ' muted'}`}>{t(line.key, line.params)}</div>  {/* i18n-ok: key from the table in copilot.ts */}
      {notes.map((k) => <div key={k} className="muted si-note">{t(k)}</div>)}  {/* i18n-ok: key from the table in copilot.ts */}
    </div>
  )
}

/** Company settings: address, models the organization allows, optional monthly budget, network (read only). */
function CompanySettings({ info, reload }: { info: CopilotInfo; reload: () => void }) {
  const [host, setHost] = useState(info.host)
  const [models, setModels] = useState(info.models.join(', '))
  const [budget, setBudget] = useState(info.account?.budget_credits != null ? String(info.account.budget_credits) : '')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const sig = `${info.host}|${info.models.join(',')}|${info.account?.budget_credits ?? ''}`
  useEffect(() => {
    setHost(info.host); setModels(info.models.join(', '))
    setBudget(info.account?.budget_credits != null ? String(info.account.budget_credits) : '')
  }, [sig])  // eslint-disable-line react-hooks/exhaustive-deps

  const save = async () => {
    setErr(null); setSaved(false)
    if (!validHost(host)) { setErr(t('copilot.err.host')); return }
    if (hasBadModel(models)) { setErr(t('copilot.err.models')); return }
    const b = parseBudget(budget)
    if (b === undefined) { setErr(t('copilot.err.budget')); return }
    setBusy(true)
    try {
      const r = await api.copilotSettings({ host: normalizeHost(host), models: parseModels(models) })
      if (!r.ok) { setErr(t(settingsErrKey(r.data?.code))); return }  // i18n-ok: key from the table in copilot.ts
      if (info.account && b !== (info.account.budget_credits ?? null)) {
        const a = await api.patchAccountBudget(info.account.id, b)
        if (!a.ok) { setErr(t('copilot.err.save')); return }
      }
      setSaved(true); reload()
    } catch (e) { setErr(errText(e)) } finally { setBusy(false) }
  }
  return (
    <details className="si-more">
      <summary>{t('copilot.company.summary')}</summary>
      <div className="stack" style={{ gap: '.7rem', marginTop: '.5rem' }}>
        <label className="stack cp-field" style={{ gap: '.25rem' }}>
          <span className="si-text"><b>{t('copilot.company.host')}</b></span>
          <input className="input" inputMode="url" autoComplete="off" spellCheck={false} value={host} placeholder={t('copilot.company.hostPlaceholder')}
                 onChange={(e) => setHost(e.target.value)} />
          <span className="muted si-note">{t('copilot.company.hostHelp')}</span>
        </label>
        <label className="stack cp-field" style={{ gap: '.25rem' }}>
          <span className="si-text"><b>{t('copilot.company.models')}</b></span>
          <textarea className="area cp-models" rows={2} autoComplete="off" spellCheck={false} value={models}
                    placeholder={t('copilot.company.modelsPlaceholder')} onChange={(e) => setModels(e.target.value)} />
          <span className="muted si-note">{t('copilot.company.modelsHelp')}</span>
        </label>
        {info.learned_models.length > 0 && (
          <div className="stack" style={{ gap: '.3rem' }}>
            <span className="muted si-note">{t('copilot.company.seen')}</span>
            <div className="cp-chips">{info.learned_models.map((m) => <span key={m} className="chip cp-model">{m}</span>)}</div>
          </div>
        )}
        {info.account && (
          <label className="stack cp-field" style={{ gap: '.25rem' }}>
            <span className="si-text"><b>{t('copilot.company.budget')}</b></span>
            <input className="input" inputMode="decimal" autoComplete="off" value={budget} placeholder={t('copilot.company.budgetPlaceholder')}
                   onChange={(e) => setBudget(e.target.value)} />
            <span className="muted si-note">{t('copilot.company.budgetHelp')}</span>
          </label>
        )}
        <div className="stack" style={{ gap: '.2rem' }}>
          <span className="si-text"><b>{t('copilot.company.network')}</b></span>
          <span className="muted si-note">{t(networkKey(info.network))}  {/* i18n-ok: key from the table in copilot.ts */}
            {' '}{t('copilot.company.networkDocs')}</span>
        </div>
        {err && <div className="si-error" role="alert">{err}</div>}
        {saved && !err && <div className="si-hint" style={{ color: 'var(--good)' }} role="status">✓ {t('copilot.company.saved')}</div>}
        <div className="row"><button type="button" className="btn primary cp-btn" disabled={busy} onClick={save}>{t('copilot.company.save')}</button></div>
      </div>
    </details>
  )
}

/** Connected: status sentence, allowance, Test again / Disconnect. */
function Connected({ p, isAdmin, reload }: { p: Provider; isAdmin: boolean; reload: () => void }) {
  const [busy, setBusy] = useState(false)
  const c = p.credential!
  const result = c.check?.result
  const chk = checkView(result)
  const testing = isTesting(result)
  const probe = async () => { setBusy(true); try { await api.probeProvider('copilot'); reload() } finally { setBusy(false) } }
  const disconnect = async () => {
    if (!window.confirm(t('providers.disconnectConfirm', { name: p.label }))) return
    setBusy(true); try { await api.disconnectProvider('copilot'); reload() } finally { setBusy(false) }
  }
  const signAgain = result === 'invalid' || result === 'expired'
  return (
    <div className="stack" style={{ gap: '.6rem' }}>
      <div className="stack si-status" style={{ gap: '.25rem' }}>
        <div><b>{c.token_type === 'fine_grained' ? t('copilot.status.pat') : t('copilot.status.signin')}</b></div>
        <div style={{ color: TONE[chk.tone] }} role="status">
          {testing ? <span className="spin cp-spin" aria-hidden="true" /> : <span aria-hidden="true">{chk.icon} </span>}
          {t(chk.key)}  {/* i18n-ok: key from the table in copilot.ts */}
        </div>
      </div>
      {p.copilot && <MonthBox info={p.copilot} />}
      {isAdmin && (
        <div className="cp-actions">
          <button type="button" className={`btn cp-btn${result === 'sso' || result === 'policy' ? ' primary' : ''}`} disabled={busy || result === 'running'} onClick={probe}>
            {t('copilot.testAgain')}
          </button>
          <button type="button" className="btn ghost cp-btn" disabled={busy} onClick={disconnect}>{t('providers.disconnect')}</button>
        </div>
      )}
      {isAdmin && signAgain && <SigninFlow onConnected={reload} />}
    </div>
  )
}

/** Everything the Providers dialog shows inside the GitHub Copilot card. */
export function CopilotPanel({ p, isAdmin, reload }: { p: Provider; isAdmin: boolean; reload: () => void }) {
  const info = p.copilot
  const [flowKey, setFlowKey] = useState(0)
  const connected = useCallback(() => { setFlowKey((k) => k + 1); reload() }, [reload])
  if (!isAdmin) return (
    <div className="stack" style={{ gap: '.6rem' }}>
      {p.credential ? <Connected p={p} isAdmin={false} reload={reload} /> : null}
      <div className="muted" style={{ fontSize: '.82rem' }}>{t('providers.askAdmin')}</div>
    </div>
  )
  return (
    <div className="stack" style={{ gap: '.8rem' }}>
      {p.credential ? <Connected p={p} isAdmin reload={reload} /> : (
        <>
          <SigninFlow key={flowKey} onConnected={connected} />
          <TokenBox onSaved={reload} />
        </>
      )}
      {info && <CompanySettings info={info} reload={reload} />}
    </div>
  )
}
