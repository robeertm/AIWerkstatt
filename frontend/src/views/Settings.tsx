import { useCallback, useEffect, useState } from 'react'
import * as api from '../api'
import type { SetupState, SwitchPage, SwitchRow } from '../types'
import { ErrMsg, NoAccessPage } from '../ui'
import { t, getLang, fmtDateTime } from '../i18n'
import { canStop, lockedRows, rowState, switchable } from '../setup'
import { DataTransfer } from './DataTransfer'

type Props = { isAdmin: boolean; setup: SetupState | undefined; onWizard: () => void; onChanged: () => void }

const STATE_COLOR: Record<string, string> = { on: 'var(--good)', off: 'var(--muted)', waiting: 'var(--warn)', locked: 'var(--muted)' }

function Row({ row, masterOn, busy, onToggle }: { row: SwitchRow; masterOn: boolean; busy: boolean; onToggle: (on: boolean) => void }) {
  const st = rowState(row, masterOn)
  const name = t(`firm.feature.${row.key}`)
  return (
    <li className="swrow" data-switch={row.key} data-state={st}>
      <label className="swcheck">
        <input type="checkbox" checked={row.own} disabled={busy || row.locked} onChange={(e) => onToggle(e.target.checked)} aria-label={name} />
      </label>
      <div className="swtext">
        <b>{name}</b>
        <span className="muted">{t(`setup.purpose.${row.key}`)}</span>
      </div>
      <span className="swchips">
        <span className="chip nowrap" style={{ color: STATE_COLOR[st] }}><span aria-hidden>●</span> {t(`setup.state.${st}`)}</span>
        <span className="chip nowrap muted">{t(`setup.source.${row.source}`)}</span>
      </span>
    </li>
  )
}

/** Company settings (`#/settings`): the master switch, every function with plain words, the emergency stop, the safe
 *  defaults and the demo company. Reachable while the company is off, because it is where it is switched on again. */
export function Settings({ isAdmin, setup, onWizard, onChanged }: Props) {
  const [page, setPage] = useState<SwitchPage | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => api.getSwitches().then((p) => { setPage(p); setErr(null) }).catch((e) => setErr(String((e as Error).message))), [])
  const company = !!setup?.available
  useEffect(() => { if (isAdmin && company) load() }, [isAdmin, company, load])
  if (!isAdmin) return <NoAccessPage icon="🎚️" title={t('settings.title')} text={t('settings.adminOnly')} />

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr(null)
    try { await fn(); await load(); onChanged() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  // an installation that never touched the company part shows only its own data here, nothing about the company
  if (!company) return (
    <div className="wrap fadein">
      <div className="stack orgpage settingspage">
        <h2 className="firmtitle"><span aria-hidden>🎚️</span> {t('data.pageTitle')}</h2>
        <DataTransfer onRestored={onChanged} />
      </div>
    </div>
  )
  const masterOn = !!page?.master.on
  const emergency = page?.emergency ?? setup?.emergency ?? null
  return (
    <div className="wrap fadein">
      <div className="stack orgpage settingspage">
        <div className="between orgtop">
          <h2 className="firmtitle"><span aria-hidden>🎚️</span> {t('settings.title')}</h2>
          <div className="between orgtopact"><button type="button" className="btn" onClick={onWizard}>🧭 {t('settings.runSetup')}</button></div>
        </div>
        {err && <div className="card pad wzerr" role="alert"><ErrMsg text={err} /></div>}
        {emergency && !masterOn && (
          <div className="banner warn" role="status" data-emergency>
            <span aria-hidden>🛑</span>
            <span style={{ flex: 1, minWidth: 0 }}>{t('settings.emergencyBanner', { by: emergency.by, when: fmtDateTime(Date.parse(emergency.at)) })}</span>
          </div>
        )}
        {!page && !err && <div className="card pad muted">{t('app.loading')}</div>}
        {page && (
          <>
            <section className="card pad stack" data-section="master">
              <div className="between swmaster">
                <div className="stack" style={{ gap: '.2rem', minWidth: 0 }}>
                  <b>{t('settings.master.title')}</b>
                  <span className="muted">{masterOn ? t('settings.master.on', { mode: t(`setup.mode.${page.mode}`) }) : t('settings.master.off')}</span>
                  {page.master.source === 'env' && <span className="muted">{t('settings.master.env')}</span>}
                </div>
                {masterOn
                  ? <button type="button" className="btn danger" disabled={busy || !canStop(page)} onClick={() => run(() => api.emergencyStop())}>🛑 {t('settings.stop')}</button>
                  : <button type="button" className="btn primary" disabled={busy} onClick={() => run(() => api.setSwitch('master', true))}>{t('settings.start')}</button>}
              </div>
              {masterOn && <p className="muted" style={{ margin: 0 }}>{t('settings.stop.note')}</p>}
            </section>
            <section className="card pad stack" data-section="switches">
              <b>{t('settings.functions')}</b>
              <p className="muted" style={{ margin: 0 }}>{t('settings.functions.note')}</p>
              <ul className="swlist">
                {switchable(page).map((r) => <Row key={r.key} row={r} masterOn={masterOn} busy={busy} onToggle={(on) => run(() => api.setSwitch(r.key, on))} />)}
                {lockedRows(page).map((r) => <Row key={r.key} row={r} masterOn={masterOn} busy onToggle={() => {}} />)}
              </ul>
            </section>
            <section className="card pad stack" data-section="defaults">
              <b>{t('settings.defaults')}</b>
              <p className="muted" style={{ margin: 0 }}>{t('settings.defaults.note')}</p>
              <ul className="wzlist">
                {page.defaults.map((d) => (
                  <li key={d.key} data-default={d.key} data-ok={d.ok ? '1' : '0'}>
                    <span aria-hidden>{d.ok ? '✅' : '⚠️'}</span> {t(`setup.default.${d.key}`)}
                    {!d.ok && <span className="muted"> {t('settings.defaults.changed')}</span>}
                  </li>
                ))}
              </ul>
            </section>
            <DataTransfer onRestored={() => { load(); onChanged() }} />
            <section className="card pad stack" data-section="demo">
              <div className="between swmaster">
                <div className="stack" style={{ gap: '.2rem', minWidth: 0 }}>
                  <b>{t('settings.demo.title')}</b>
                  <span className="muted">{setup?.demo ? t('settings.demo.on') : t('settings.demo.off')}</span>
                </div>
                {setup?.demo
                  ? <button type="button" className="btn" disabled={busy || !masterOn} onClick={() => run(() => api.demoOff())}>{t('settings.demo.remove')}</button>
                  : <button type="button" className="btn" disabled={busy || !masterOn} onClick={() => run(() => api.demoOn(getLang()))}>{t('settings.demo.add')}</button>}
              </div>
            </section>
          </>
        )}
      </div>
    </div>
  )
}
