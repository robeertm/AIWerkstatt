import { useEffect, useState } from 'react'
import * as api from '../api'
import type { SetupInfo, SetupMode } from '../types'
import { ErrMsg } from '../ui'
import { t, getLang } from '../i18n'
import { Overlay } from '../overlay/Overlay'
import { MODES, applyBody, budgetable, forgeReady, parseBudget, stepsFor, webhookOk, type Budget, type StepId } from '../setup'
import { repoId } from '../issues'

type Props = {
  /** Second factor of the signed-in admin: `null` when this installation has the sign-in security off. */
  secondFactor: boolean | null
  onProviders: () => void
  onSecurity?: () => void
  /** The wizard is over: `changed` = something was stored (the page reads /api/me again). */
  onClose: (changed: boolean) => void
}

const Fail = ({ text }: { text: string | null }) =>
  text ? <div className="wzerr" role="alert"><ErrMsg text={text} /></div> : null

/** First-run assistant and "run setup again": skippable at every step, nothing is switched before the last button. */
export function SetupWizard({ secondFactor, onProviders, onSecurity, onClose }: Props) {
  const [info, setInfo] = useState<SetupInfo | null>(null)
  const [mode, setMode] = useState<SetupMode | null>(null)
  const [i, setI] = useState(0)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [demo, setDemo] = useState(false)
  const [budget, setBudget] = useState<Record<string, { text: string; window: string }>>({})
  const [remote, setRemote] = useState('')
  const [token, setToken] = useState('')
  const [hook, setHook] = useState('')
  const [done, setDone] = useState<{ notes: string[] } | null>(null)

  const load = () => api.getSetup().then((d) => { setInfo(d); setMode((m) => m ?? (d.state === 'done' && d.chosen ? d.chosen : null)) }).catch((e) => setErr(String((e as Error).message)))
  useEffect(() => { load() }, [])

  const steps = stepsFor(mode)
  const step: StepId = steps[Math.min(i, steps.length - 1)]
  const go = (d: number) => { setErr(null); setI((n) => Math.max(0, Math.min(steps.length - 1, n + d))) }
  const close = async (skip: boolean) => {
    if (skip && info?.state === 'pending') { try { await api.skipSetup() } catch { /* the page still closes */ } }
    onClose(skip)
  }
  const accounts = info?.accounts ?? []
  const budgetErr = accounts.some((a) => budgetable(a) && budget[a.id] && parseBudget(budget[a.id].text) === 'bad')
  const forge = forgeReady(remote, token)

  const finish = async () => {
    if (!mode) return
    setBusy(true); setErr(null)
    try {
      const budgets: Record<string, Budget> = {}
      for (const a of accounts) {
        const b = budget[a.id]
        if (!b || !budgetable(a)) continue
        const v = parseBudget(b.text)
        if (v === 'bad') continue
        budgets[a.id] = { tokens: v, window: b.window || undefined }
      }
      await api.applySetup(applyBody(mode, demo, getLang(), budgets))
      const notes: string[] = []
      if (mode === 'full') {
        if (forge === 'ready') {
          try {
            await api.saveIssueRepo(repoId(remote.trim()), { remote: remote.trim(), forge_url: 'https://github.com', enabled: true })
            await api.putIssueToken('github.com', token.trim())
            notes.push(t('setup.done.forgeOk'))
          } catch (e) { notes.push(`${t('setup.done.forgeFail')} ${(e as Error).message}`) }
        }
        if (webhookOk(hook)) {
          try {
            await api.putNotifySecret('webhook_url', hook.trim())
            await api.putNotify({ channel: 'webhook' })
            notes.push(t('setup.done.hookOk'))
          } catch (e) { notes.push(`${t('setup.done.hookFail')} ${(e as Error).message}`) }
        }
      }
      setToken(''); setHook('')
      setDone({ notes })
    } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }

  const modeNote = (m: SetupMode) => t(`setup.mode.${m}.note`)
  return (
    <Overlay onClose={() => close(true)}>
      <div className="card modal pad stack fadein wizard" role="dialog" aria-label={t('setup.title')} onClick={(e) => e.stopPropagation()} data-wizard={done ? 'done' : step}>
        <div className="between">
          <b>🧭 {t('setup.title')}</b>
          <button type="button" className="chip" onClick={() => close(!done)}>{done ? t('setup.close') : t('setup.skip')}</button>
        </div>
        {!done && <div className="muted wzcount tnum" aria-live="polite">{t('setup.stepOf', { n: Math.min(i, steps.length - 1) + 1, total: steps.length })}</div>}
        {!info && !err && <p className="muted">{t('app.loading')}</p>}
        {done ? (
          <div className="stack" data-step="done">
            <h3 className="wzhead">✅ {t('setup.done.title')}</h3>
            <p style={{ margin: 0 }}>{t(`setup.done.${mode ?? 'off'}`)}</p>
            {done.notes.map((n) => <p key={n} className="muted" style={{ margin: 0 }}>{n}</p>)}
            <p className="muted" style={{ margin: 0 }}>{t('setup.done.later')}</p>
            <div className="wzactions">
              {mode && mode !== 'off' && <a className="btn primary linkbtn" href="#/chat" onClick={() => onClose(true)}>{t('setup.done.openChief')}</a>}
              <a className="btn linkbtn" href="#/settings" onClick={() => onClose(true)}>{t('setup.done.openSettings')}</a>
            </div>
          </div>
        ) : info && step === 'welcome' && (
          <div className="stack" data-step="welcome">
            <h3 className="wzhead">{t('setup.welcome.title')}</h3>
            <p style={{ margin: 0 }}>{t('setup.welcome.body')}</p>
            <div className="wzitem">
              <span aria-hidden>🔐</span>
              <div className="stack" style={{ gap: '.3rem' }}>
                <b>{t('setup.welcome.factor')}</b>
                <span className="muted">{secondFactor === null ? t('setup.welcome.factorOff') : secondFactor ? t('setup.welcome.factorOn') : t('setup.welcome.factorTodo')}</span>
                {onSecurity && secondFactor === false && <div><button type="button" className="btn" onClick={onSecurity}>{t('setup.welcome.factorButton')}</button></div>}
              </div>
            </div>
            <p className="muted" style={{ margin: 0 }}>{t('setup.welcome.skippable')}</p>
          </div>
        )}
        {!done && info && step === 'providers' && (
          <div className="stack" data-step="providers">
            <h3 className="wzhead">{t('setup.providers.title')}</h3>
            <p style={{ margin: 0 }}>{t('setup.providers.body')}</p>
            {accounts.length > 0
              ? <ul className="wzlist">{accounts.map((a) => <li key={a.id}><b>{a.name || a.provider}</b> <span className="muted">{t(`setup.kind.${a.kind || 'local'}`)}</span></li>)}</ul>
              : <p className="muted" style={{ margin: 0 }}>{t('setup.providers.none')}</p>}
            <div><button type="button" className="btn" onClick={onProviders}>⚙️ {t('setup.providers.open')}</button></div>
            <p className="muted" style={{ margin: 0 }}>{t('setup.providers.keep')}</p>
          </div>
        )}
        {!done && info && step === 'mode' && (
          <div className="stack" data-step="mode">
            <h3 className="wzhead">{t('setup.mode.title')}</h3>
            <div className="wzmodes" role="radiogroup" aria-label={t('setup.mode.title')}>
              {MODES.map((m) => (
                <label key={m} className={`wzmode${mode === m ? ' on' : ''}`} data-mode={m}>
                  <input type="radio" name="wzmode" checked={mode === m} onChange={() => { setMode(m); if (m === 'off') setDemo(false) }} />
                  <span className="stack" style={{ gap: '.2rem' }}>
                    <b>{t(`setup.mode.${m}`)}</b>
                    <span className="muted">{modeNote(m)}</span>
                  </span>
                </label>
              ))}
            </div>
            {info.mode !== 'off' && info.state === 'done' && <p className="muted" style={{ margin: 0 }}>{t('setup.mode.current', { mode: t(`setup.mode.${info.mode === 'custom' ? 'custom' : info.mode}`) })}</p>}
          </div>
        )}
        {!done && info && step === 'quota' && (
          <div className="stack" data-step="quota">
            <h3 className="wzhead">{t('setup.quota.title')}</h3>
            <p style={{ margin: 0 }}>{t('setup.quota.body')}</p>
            {accounts.length === 0 && <p className="muted" style={{ margin: 0 }}>{t('setup.quota.none')}</p>}
            {accounts.map((a) => (
              <div key={a.id} className="wzitem">
                <div className="stack" style={{ gap: '.35rem', flex: 1, minWidth: 0 }}>
                  <b>{a.name || a.provider}</b>
                  {budgetable(a) ? (
                    <div className="wzbudget">
                      <input className="input" inputMode="numeric" aria-label={t('setup.quota.budget', { name: a.name || a.provider || '' })} placeholder={t('setup.quota.budgetHint')}
                        value={budget[a.id]?.text ?? (a.budget_tokens ? String(a.budget_tokens) : '')}
                        onChange={(e) => setBudget((b) => ({ ...b, [a.id]: { window: b[a.id]?.window ?? a.window ?? 'month', text: e.target.value } }))} />
                      <select className="input" aria-label={t('setup.quota.window')} value={budget[a.id]?.window ?? a.window ?? 'month'}
                        onChange={(e) => setBudget((b) => ({ ...b, [a.id]: { text: b[a.id]?.text ?? (a.budget_tokens ? String(a.budget_tokens) : ''), window: e.target.value } }))}>
                        {['day', 'week', 'month'].map((w) => <option key={w} value={w}>{t(`setup.window.${w}`)}</option>)}
                      </select>
                    </div>
                  ) : <span className="muted">{t(`setup.quota.${a.kind || 'local'}`)}</span>}
                </div>
                <span className="chip nowrap">{t('setup.quota.observe')}</span>
              </div>
            ))}
            {budgetErr && <div className="wzerr" role="alert">{t('setup.quota.bad')}</div>}
          </div>
        )}
        {!done && info && step === 'optional' && (
          <div className="stack" data-step="optional">
            <h3 className="wzhead">{t('setup.optional.title')}</h3>
            <p className="muted" style={{ margin: 0 }}>{t('setup.optional.body')}</p>
            <div className="wzitem"><div className="stack" style={{ gap: '.4rem', flex: 1, minWidth: 0 }}>
              <b>{t('setup.optional.forge')}</b>
              <input className="input" autoCapitalize="none" autoCorrect="off" spellCheck={false} placeholder={t('setup.optional.repo')} aria-label={t('setup.optional.repo')} value={remote} onChange={(e) => setRemote(e.target.value)} />
              <input className="input" type="password" autoComplete="off" placeholder={t('setup.optional.token')} aria-label={t('setup.optional.token')} value={token} onChange={(e) => setToken(e.target.value)} />
              <span className="muted">{t('setup.optional.forgeNote')}</span>
              {forge === 'incomplete' && <span className="wzerr" role="alert">{t('setup.optional.forgeBad')}</span>}
            </div></div>
            <div className="wzitem"><div className="stack" style={{ gap: '.4rem', flex: 1, minWidth: 0 }}>
              <b>{t('setup.optional.notifier')}</b>
              <input className="input" type="password" autoComplete="off" autoCapitalize="none" spellCheck={false} placeholder={t('setup.optional.hook')} aria-label={t('setup.optional.hook')} value={hook} onChange={(e) => setHook(e.target.value)} />
              <span className="muted">{t('setup.optional.notifierNote')}</span>
              {hook.trim() !== '' && !webhookOk(hook) && <span className="wzerr" role="alert">{t('setup.optional.hookBad')}</span>}
            </div></div>
          </div>
        )}
        {!done && info && step === 'summary' && (
          <div className="stack" data-step="summary">
            <h3 className="wzhead">{t('setup.summary.title')}</h3>
            {!mode && <p className="muted" style={{ margin: 0 }}>{t('setup.summary.pick')}</p>}
            {mode && (
              <>
                <p style={{ margin: 0 }}><b>{t(`setup.mode.${mode}`)}</b> — {modeNote(mode)}</p>
                {mode !== 'off' && (
                  <>
                    <ul className="wzlist">
                      {info.defaults.map((d) => <li key={d.key}>{t(`setup.default.${d.key}`)}</li>)}
                    </ul>
                    <label className="wzcheck"><input type="checkbox" checked={demo} onChange={(e) => setDemo(e.target.checked)} /> <span>{t('setup.summary.demo')}</span></label>
                  </>
                )}
                <p className="muted" style={{ margin: 0 }}>{t('setup.summary.change')}</p>
              </>
            )}
          </div>
        )}
        <Fail text={err} />
        {!done && info && (
          <div className="wzactions">
            {i > 0 && <button type="button" className="btn" disabled={busy} onClick={() => go(-1)}>{t('setup.back')}</button>}
            <span className="spacer" />
            {step !== 'summary'
              ? <button type="button" className="btn primary" disabled={busy || (step === 'mode' && !mode) || (step === 'quota' && budgetErr) || (step === 'optional' && forge === 'incomplete')} onClick={() => go(1)}>{t('setup.next')}</button>
              : <button type="button" className="btn primary" disabled={busy || !mode} onClick={finish}>{busy ? t('setup.working') : t('setup.finish')}</button>}
          </div>
        )}
      </div>
    </Overlay>
  )
}
