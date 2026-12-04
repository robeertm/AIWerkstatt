import { useEffect, useState } from 'react'
import type { AccountMode, AccountQuota, FirmQuota, TierProvider, TierRow, Tiers } from '../types'
import * as api from '../api'
import { t, fmtDateTime } from '../i18n'
import { ErrMsg } from '../ui'
import { Chart, age } from '../QuotaCard'
import {
  pctText, sentenceFor, stateLabelKey, kindLabelKey, stateId, hasStats, observesOnly, tokenLine, isAhead, slotsText, parseHandCap, isMonth, creditsLine,
} from '../quotaText'

const MODES: AccountMode[] = ['off', 'observe', 'on']
const errText = (e: unknown) => String((e as Error)?.message || e)

/** Colour of the state chip: calm states green, controlling states warn, trouble red. */
function stateColor(state: string): string {
  const s = stateId(state)
  if (s === 'on_plan' || s === 'behind_plan') return 'var(--good)'
  if (s === 'ahead_of_plan' || s === 'window_guard' || s === 'unreadable') return 'var(--warn)'
  if (s === 'emergency_brake' || s === 'budget_spent') return 'var(--bad)'
  return 'var(--muted)'
}

function eventValue(v: unknown): string {
  if (v == null) return t('quotaAcc.none')
  if (v === 'off' || v === 'observe' || v === 'on') return t(`quota.mode.${v}`)
  return String(v)
}

function EventLine({ e }: { e: AccountQuota['events'][number] }) {
  const before = eventValue(e.before), after = eventValue(e.after)
  const text = e.kind === 'switch'
    ? (e.observed_only ? t('quotaAcc.event.switchObserved', { before, after }) : t('quotaAcc.event.switch', { before, after }))
    : e.kind === 'hand' ? t('quotaAcc.event.hand', { before, after }) : t('quotaAcc.event.setting', { before, after })
  return <li><span className="muted">{fmtDateTime(e.at, { weekday: 'short', hour: '2-digit', minute: '2-digit' })}</span> {text}</li>
}

function AccountCard({ a, onChange }: { a: AccountQuota; onChange: (q: FirmQuota) => void }) {
  const [err, setErr] = useState<string | null>(null)
  const [hand, setHand] = useState('')
  const act = (body: { mode?: AccountMode; hand_cap?: number | null }) => {
    setErr(null)
    api.setFirmQuota(a.id, body).then(onChange).catch((e) => setErr(errText(e)))
  }
  const st = stateId(a.state)
  const sen = sentenceFor(a)
  const stats = hasStats(st)
  const s = a.slots, w = a.week
  const sl = slotsText(a)
  const tok = tokenLine(a)
  const cred = creditsLine(a)
  const setHand_ = () => {
    const n = parseHandCap(hand)
    if (n == null) { setErr(t('quotaAcc.handInvalid')); return }
    act({ hand_cap: n }); setHand('')
  }
  return (
    <div className="card pad qacc" data-testid="quota-account" data-account-kind={a.kind}>
      <div className="qacc-head">
        <div className="qacc-title">
          <b>{a.name}</b>
          <span className="muted qacc-sub">{a.provider_label} · <span className="qacc-id">{a.id}</span></span>
        </div>
        <div className="qacc-chips">
          {isMonth(a) && <span className="chip qchip">{t('quotaAcc.window.month')}</span>}
          <span className="chip qchip">{t(kindLabelKey(a.kind)) /* i18n-ok: key from quotaText */}</span>
          {st !== 'local' && <span className="chip qchip" style={{ color: stateColor(a.state) }}>{t(stateLabelKey(a.state)) /* i18n-ok: key from quotaText */}</span>}
          {a.stale && a.mode !== 'off' && st !== 'local' && <span className="chip qchip" style={{ color: 'var(--warn)' }}>{t('quota.noRecentRound')}</span>}
        </div>
      </div>
      <div className="slotbar qacc-mode">
        <span className="slotbar-label">{t('quota.controller')}</span>
        <div className="slotbar-pick" role="group" aria-label={t('quotaAcc.modeFor', { name: a.name })}>
          {MODES.map((m) => (
            <button key={m} type="button" className={`slotbtn qmode${a.mode === m ? ' on' : ''}`} aria-pressed={a.mode === m}
                    onClick={() => a.mode !== m && act({ mode: m })}>{t(`quota.mode.${m}`)}</button>
          ))}
        </div>
      </div>
      <p className={`qsentence${stats ? '' : ' muted'}`} data-testid="quota-account-sentence">
        {t(`quotaAcc.sentence.${sen.id}`, sen.params)}
        {observesOnly(a) ? ' ' + t('quotaAcc.observeNote') : ''}
      </p>
      {cred && <p className="muted qtokens" data-testid="quota-credits">{t(`quotaAcc.credits.${cred.id}`, cred.params)}</p>}
      {st === 'local' && (s.max_concurrent != null || s.busy > 0) && (
        <div className="qstats">
          {s.max_concurrent != null && <div className="qstat"><span className="muted">{t('quotaAcc.maxConcurrent')}</span><b>{s.max_concurrent}</b></div>}
          <div className="qstat"><span className="muted">{t('quotaAcc.busy')}</span><b>{s.busy}</b></div>
        </div>
      )}
      {stats && (
        <>
          <div className="qstats">
            <div className="qstat"><span className="muted">{t('quota.used')}</span><b>{pctText(w.actual_pct)}</b></div>
            <div className="qstat"><span className="muted">{t('quota.targetNow')}</span><b>{pctText(w.target_pct)}</b></div>
            <div className="qstat"><span className="muted">{t('quota.gap')}</span>
              <b style={{ color: isAhead(a) ? 'var(--warn)' : 'var(--good)' }}>{pctText(w.gap_pct, true)}</b></div>
            <div className="qstat"><span className="muted">{t('quotaAcc.slots')}</span>
              <b>{sl.cap}{sl.target != null ? ` → ${sl.target}` : ''}
                {sl.max != null ? <span className="muted"> {t('quota.of', { max: sl.max })}</span> : null}</b>
              <span className="muted">{t('quotaAcc.busyNow', { n: s.busy })}</span></div>
          </div>
          {tok && <p className="muted qtokens" data-testid="quota-tokens">{t(`quotaAcc.tokens.${tok.id}`, tok.params)}</p>}
          {a.curve && <Chart c={a.curve} />}
          <div className="qlegend">
            <span><i className="lg lg-target" />{t('quota.target')}</span>
            <span><i className="lg lg-actual" />{t('quota.used')}</span>
            {a.curve && a.curve.forecast.length > 1 && <span><i className="lg lg-forecast" />{t('quota.forecast')}</span>}
            {a.short_window && <span className="muted">{a.short_window.target_pct != null
              ? t('quota.shortWindowTarget', { pct: pctText(a.short_window.pct), target: pctText(a.short_window.target_pct) })
              : t('quota.shortWindow', { pct: pctText(a.short_window.pct) })}</span>}
            {a.measurement.age_s != null && <span className="muted">{w.estimated
              ? t('quota.measuredEstimated', { age: age(a.measurement.age_s) }) : t('quota.measured', { age: age(a.measurement.age_s) })}</span>}
          </div>
        </>
      )}
      {a.kind !== 'local' && (
        <div className="qhand">
          <span className="slotbar-label">{t('quotaAcc.handLimit')}</span>
          <input className="input qhand-input" type="number" inputMode="numeric" min={0} max={9999} step={1} value={hand}
                 placeholder={s.hand_cap != null ? String(s.hand_cap) : t('quotaAcc.handNone')}
                 aria-label={t('quotaAcc.handFor', { name: a.name })} onChange={(e) => setHand(e.target.value)}
                 onKeyDown={(e) => { if (e.key === 'Enter') setHand_() }} />
          <button type="button" className="btn" onClick={setHand_} disabled={!hand.trim()}>{t('quotaAcc.handSet')}</button>
          <button type="button" className="btn ghost" onClick={() => act({ hand_cap: null })} disabled={s.hand_cap == null}>{t('quotaAcc.handClear')}</button>
          {s.hand_cap != null && <span className="muted qhand-now">{t('quota.handLimit', { n: s.hand_cap })}</span>}
        </div>
      )}
      {err && <div className="slotbar-err" role="alert"><ErrMsg text={err} /></div>}
      {a.events.length > 0 && (
        <ul className="qevents" aria-label={t('quota.events')}>
          {a.events.slice(0, 3).map((e, i) => <EventLine key={i} e={e} />)}
        </ul>
      )}
    </div>
  )
}

function TierCard({ p, classes, onChange }: { p: TierProvider; classes: string[]; onChange: (x: Tiers) => void }) {
  const [err, setErr] = useState<string | null>(null)
  const row = (c: string): TierRow | undefined => p.rows.find((r) => r.class === c)
  const put = (c: string, model: string, effort: string) => {
    setErr(null)
    api.setTier({ provider: p.id, class: c, model, effort }).then(onChange).catch((e) => setErr(errText(e)))
  }
  const reset = (c: string) => {
    setErr(null)
    api.resetTier({ provider: p.id, class: c }).then(onChange).catch((e) => setErr(errText(e)))
  }
  return (
    <div className="card pad qtier" data-testid="tier-provider">
      <b>{p.label}</b>
      <div className="qtier-rows">
        {classes.map((c) => {
          const r = row(c)
          if (!r) return null
          const cls = t(`quotaAcc.class.${c}`)
          const models = p.models.some((m) => m.id === r.model) ? p.models : [{ id: r.model, label: r.model }, ...p.models]
          const efforts = p.efforts.includes(r.effort) ? p.efforts : [r.effort, ...p.efforts]
          return (
            <div className="qtier-row" key={c} data-class={c}>
              <div className="qtier-name">
                <span>{cls}</span>
                {r.source === 'default' && <span className="chip qchip muted">{t('quotaAcc.tier.default')}</span>}
              </div>
              <select className="input" value={r.model} aria-label={t('quotaAcc.tier.modelFor', { name: cls })}
                      onChange={(e) => put(c, e.target.value, r.effort)}>
                {models.map((m) => <option key={m.id} value={m.id}>{m.label}</option>)}
              </select>
              <select className="input" value={r.effort} aria-label={t('quotaAcc.tier.effortFor', { name: cls })}
                      onChange={(e) => put(c, r.model, e.target.value)}>
                {efforts.map((x) => <option key={x} value={x}>{x}</option>)}
              </select>
              {r.source === 'policy'
                ? <button type="button" className="btn ghost qtier-reset" onClick={() => reset(c)}>{t('quotaAcc.tier.reset')}</button>
                : <span className="qtier-reset" aria-hidden />}
            </div>
          )
        })}
      </div>
      {err && <div className="slotbar-err" role="alert"><ErrMsg text={err} /></div>}
    </div>
  )
}

/** Company area, sub page "quota": one controller per provider account and the tier policy. Admin only. */
export function QuotaAccounts({ isAdmin }: { isAdmin: boolean }) {
  const [q, setQ] = useState<FirmQuota | null>(null)
  const [tiers, setTiers] = useState<Tiers | null>(null)
  const [qErr, setQErr] = useState<string | null>(null)
  const [tErr, setTErr] = useState<string | null>(null)
  useEffect(() => {
    if (!isAdmin) return
    let alive = true
    const f = () => {
      if (document.visibilityState !== 'visible') return
      api.getFirmQuota().then((d) => { if (alive) { setQ(d); setQErr(null) } }).catch((e) => { if (alive) setQErr(errText(e)) })
    }
    f(); const iv = setInterval(f, 15000)
    document.addEventListener('visibilitychange', f)
    api.getTiers().then((d) => { if (alive) setTiers(d) }).catch((e) => { if (alive) setTErr(errText(e)) })
    return () => { alive = false; clearInterval(iv); document.removeEventListener('visibilitychange', f) }
  }, [isAdmin])
  if (!isAdmin) {
    return <div className="wrap fadein"><div className="card pad"><p className="muted" style={{ margin: 0 }}>{t('quotaAcc.adminOnly')}</p></div></div>
  }
  return (
    <div className="wrap fadein qaccpage">
      <a className="btn linkbtn qback" href="#/company">{t('quotaAcc.back')}</a>
      <h2 className="firmtitle">{t('quotaAcc.title')}</h2>
      {q?.kill && <div className="banner offline" role="alert">{t('quotaAcc.kill')}</div>}
      {qErr && <div className="slotbar-err" role="alert"><ErrMsg text={qErr} /></div>}
      {q && q.accounts.length === 0 && <p className="muted">{t('quotaAcc.none.accounts')}</p>}
      {q && q.accounts.length > 0 && (
        <div className="qacc-grid" data-testid="quota-accounts">
          {q.accounts.map((a) => <AccountCard key={a.id} a={a} onChange={setQ} />)}
        </div>
      )}
      <h2 className="firmtitle qsection">{t('quotaAcc.tiers.title')}</h2>
      <p className="muted qintro">{t('quotaAcc.tiers.intro')}</p>
      {tErr && <div className="slotbar-err" role="alert"><ErrMsg text={tErr} /></div>}
      {tiers && (
        <div className="qtier-grid" data-testid="tier-policy">
          {tiers.providers.map((p) => <TierCard key={p.id} p={p} classes={tiers.classes} onChange={setTiers} />)}
        </div>
      )}
    </div>
  )
}
