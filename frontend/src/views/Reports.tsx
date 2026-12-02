import { useCallback, useEffect, useState } from 'react'
import type { Report, ReportList, NotifyView, NotifySecretName } from '../types'
import * as api from '../api'
import { t, fmtDateTime, LANGS } from '../i18n'
import { ErrMsg } from '../ui'
import { go } from '../useRoute'
import {
  dateFromSub, tabFromSub, dateHash, listHash, NOTIFIER_HASH, dayLabel, msgText, sectionTitle, levelOf, sortItems, attentionCount,
  progress, attentionChips, setItemChecked, patchEntry, selectedDate,
} from '../reportText'
import {
  BLOCKS, CHANNELS, SECURITIES, LEVELS, toDraft, changes, secretsFor, missingFor, knownChannel, knownSecurity, type Block, type Draft,
} from '../notifyForm'

const errText = (e: unknown) => String((e as Error)?.message || e)
const isOff = (e: unknown) => (e as { status?: number })?.status === 404

// ---------------------------------------------------------------- the reports

function ItemRow({ it, canEdit, onTick }: { it: Report['sections'][number]['items'][number]; canEdit: boolean; onTick: (id: string, v: boolean) => void }) {
  const lv = levelOf(it.level)
  return (
    <li>
      <label className={`rp-item lvl-${lv}${it.checked ? ' done' : ''}`}>
        <input type="checkbox" checked={it.checked} disabled={!canEdit} onChange={(e) => onTick(it.id, e.target.checked)} />
        <span className="rp-item-body">
          {lv !== 'info' && <span className={`rp-lvl ${lv}`}>{t(`reports.level.${lv}`)}</span>}
          <span className="rp-item-text">{msgText(it)}</span>
        </span>
      </label>
    </li>
  )
}

function ReportDetail({ date, canEdit, onCounts }: { date: string; canEdit: boolean; onCounts: (date: string, done: number, open: number) => void }) {
  const [rep, setRep] = useState<Report | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [itemErr, setItemErr] = useState<string | null>(null)
  useEffect(() => {
    let alive = true
    setRep(null); setErr(null); setItemErr(null)
    api.getReport(date).then((d) => { if (alive) setRep(d) }).catch((e) => { if (alive) setErr(isOff(e) ? t('reports.gone') : errText(e)) })
    return () => { alive = false }
  }, [date])
  // Optimistic: tick at once, take the server's counts when it answers, put the tick back when it fails.
  const tick = (id: string, checked: boolean) => {
    setItemErr(null)
    setRep((cur) => (cur ? setItemChecked(cur, id, checked) : cur))
    api.checkReportItem(date, id, checked)
      .then((r) => { setRep((cur) => (cur ? { ...cur, done: r.done, open: r.open } : cur)); onCounts(date, r.done, r.open) })
      .catch((e) => { setRep((cur) => (cur ? setItemChecked(cur, id, !checked) : cur)); setItemErr(errText(e)) })
  }
  const p = rep ? progress(rep) : null
  return (
    <div className="rp-detail" data-testid="report-detail">
      <a className="btn linkbtn rp-back" href={listHash}>{t('reports.back')}</a>
      {err && <div className="slotbar-err" role="alert"><ErrMsg text={err} /></div>}
      {!rep && !err && <p className="muted">{t('app.loading')}</p>}
      {rep && p && (
        <>
          <div className="card pad rp-head">
            <div className="between rp-head-top">
              <h3 className="rp-date">{dayLabel(rep.date)}</h3>
              <span className="muted rp-created">{t('reports.created', { time: fmtDateTime(rep.created, { timeStyle: 'short' }) })}</span>
            </div>
            <div className="rp-prog">
              <b className="tnum">{t('reports.progress', { done: p.done, total: p.total })}</b>
              <div className="rp-bar" role="progressbar" aria-valuemin={0} aria-valuemax={p.total} aria-valuenow={p.done} aria-label={t('reports.progressLabel')}>
                <i style={{ width: `${p.pct}%` }} />
              </div>
            </div>
            {!canEdit && <p className="muted rp-note">{t('reports.readOnly')}</p>}
          </div>
          {itemErr && <div className="slotbar-err" role="alert"><ErrMsg text={itemErr} /></div>}
          {rep.sections.length === 0 && <div className="card pad"><p className="muted rp-note">{t('reports.emptyReport')}</p></div>}
          {rep.sections.map((s) => {
            const items = sortItems(s.items), n = attentionCount(items)
            return (
              <section className="card pad rp-sec" key={s.key} data-section={s.key}>
                <div className="between rp-sec-head">
                  <h3 className="rp-sec-title">{sectionTitle(s.key, s.title)}</h3>
                  {n > 0 && <span className="rp-chip attn">{t('reports.needsLook', { n })}</span>}
                </div>
                {s.summary && <p className="muted rp-sum">{msgText(s.summary)}</p>}
                {items.length > 0 && <ul className="rp-items">{items.map((it) => <ItemRow key={it.id} it={it} canEdit={canEdit} onTick={tick} />)}</ul>}
                {s.more > 0 && <p className="muted rp-more">{t('reports.more', { n: s.more })}</p>}
              </section>
            )
          })}
        </>
      )}
    </div>
  )
}

function ReportsTab({ date }: { date: string | null }) {
  const [list, setList] = useState<ReportList | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [off, setOff] = useState(false)
  const [busy, setBusy] = useState(false)
  const [rev, setRev] = useState(0)
  const load = useCallback(() => api.getReports()
    .then((d) => { setList(d); setErr(null); setOff(false); return d })
    .catch((e) => { if (isOff(e)) setOff(true); else setErr(errText(e)); return null }), [])
  useEffect(() => { load() }, [load])
  const run = () => {
    setBusy(true); setErr(null)
    api.runReport()
      .then((r) => load().then(() => { setRev((n) => n + 1); if (r.date) go({ page: 'firm', area: 'reports', sub: [r.date] }) }))
      .catch((e) => setErr(errText(e)))
      .finally(() => setBusy(false))
  }
  if (off) return <div className="card pad"><p className="muted rp-note">{t('reports.off')}</p></div>
  const shown = selectedDate(list, date)
  const canEdit = !!list?.can_edit
  const runBtn = canEdit && (
    <button type="button" className="btn primary" onClick={run} disabled={busy} data-testid="report-run">
      {busy ? t('reports.running') : t('reports.runNow')}
    </button>
  )
  return (
    <>
      <div className="between rp-toolbar">
        <p className="muted rp-note">{!list ? t('app.loading') : list.report_enabled ? t('reports.next', { time: list.report_time, tz: list.tz }) : t('reports.nightlyOff')}</p>
        {list && list.reports.length > 0 && runBtn}
      </div>
      {err && <div className="slotbar-err" role="alert"><ErrMsg text={err} /></div>}
      {list && list.reports.length === 0 && (
        <div className="card pad stack rp-empty" data-testid="reports-empty">
          <h3 className="rp-sec-title">{t('reports.empty.title')}</h3>
          <p className="muted rp-sum">{t('reports.empty.text', { time: list.report_time })}</p>
          {runBtn && <div>{runBtn}</div>}
        </div>
      )}
      {list && list.reports.length > 0 && (
        <div className={`rp-split${date ? ' has-sel' : ''}`}>
          <nav className="rp-list" aria-label={t('reports.listLabel')} data-testid="report-list">
            {list.reports.map((e) => {
              const chips = attentionChips(e)
              return (
                <a key={e.date} href={dateHash(e.date)} className={`rp-entry${e.date === shown ? ' here' : ''}`} aria-current={e.date === shown ? 'page' : undefined}>
                  <span className="rp-entry-top">
                    <b>{dayLabel(e.date)}</b>
                    <span className={`rp-count${e.open > 0 ? ' open' : ''}`}>{e.items === 0 ? t('reports.noItems') : e.open > 0 ? t('reports.openCount', { n: e.open }) : t('reports.allDone')}</span>
                  </span>
                  {chips.length > 0 && (
                    <span className="rp-chips">
                      {chips.map((c) => <span className="rp-chip attn" key={c.key}>{t('reports.chip', { title: sectionTitle(c.key, c.title), n: c.attention })}</span>)}
                    </span>
                  )}
                </a>
              )
            })}
          </nav>
          {shown && (
            <ReportDetail key={`${shown}:${rev}`} date={shown} canEdit={canEdit}
              onCounts={(d, done, open) => setList((l) => (l ? patchEntry(l, d, done, open) : l))} />
          )}
        </div>
      )}
    </>
  )
}

// ---------------------------------------------------------------- the notifier

type Set_ = (k: string, v: string | boolean) => void

function Field({ label, hint, full, children }: { label: string; hint?: string; full?: boolean; children: React.ReactNode }) {
  return (
    <label className={`rp-field${full ? ' full' : ''}`}>
      <span className="rp-lbl">{label}</span>
      {children}
      {hint && <small className="muted rp-hint">{hint}</small>}
    </label>
  )
}

function Switch({ k, draft, set, label, hint }: { k: string; draft: Draft; set: Set_; label: string; hint?: string }) {
  return (
    <label className="rp-switch full">
      <input type="checkbox" checked={!!draft[k]} onChange={(e) => set(k, e.target.checked)} />
      <span>{label}{hint && <small className="muted rp-hint">{hint}</small>}</span>
    </label>
  )
}

function Text({ k, draft, set, label, hint, full, type = 'text', placeholder, inputMode, ...rest }:
  { k: string; draft: Draft; set: Set_; label: string; hint?: string; full?: boolean; type?: string; placeholder?: string; inputMode?: 'numeric' | 'decimal' | 'url' | 'email'
    min?: number; max?: number; step?: number }) {
  return (
    <Field label={label} hint={hint} full={full}>
      <input className="input" type={type} value={String(draft[k] ?? '')} placeholder={placeholder} inputMode={inputMode} autoComplete="off" spellCheck={false}
             onChange={(e) => set(k, e.target.value)} {...rest} />
    </Field>
  )
}

/** The entry mask for a credential: the value is typed, sent and forgotten; afterwards only "saved" and "remove" are shown. */
function SecretField({ name, has, onSecrets }: { name: NotifySecretName; has: boolean; onSecrets: (s: NotifyView['secrets']) => void }) {
  const [val, setVal] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const done = (r: { secrets: NotifyView['secrets'] }) => onSecrets(r.secrets)
  const save = () => {
    const value = val
    setVal(''); setBusy(true); setErr(null)
    api.putNotifySecret(name, value).then(done).catch((e) => setErr(errText(e))).finally(() => setBusy(false))
  }
  const remove = () => { setBusy(true); setErr(null); api.deleteNotifySecret(name).then(done).catch((e) => setErr(errText(e))).finally(() => setBusy(false)) }
  return (
    <div className="rp-field full rp-secret" data-secret={name}>
      <span className="rp-lbl">{t(`notify.secret.${name}`)}</span>
      {has ? (
        <div className="rp-secret-row">
          <span className="rp-saved" role="status">{t('notify.secret.saved')}</span>
          <button type="button" className="btn ghost" onClick={remove} disabled={busy}>{t('notify.secret.remove')}</button>
        </div>
      ) : (
        <div className="rp-secret-row">
          <input className="input" type="password" autoComplete="off" autoCapitalize="off" spellCheck={false} data-lpignore="true" value={val}
                 placeholder={t('notify.secret.placeholder')} aria-label={t(`notify.secret.${name}`)}
                 onChange={(e) => setVal(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && val.trim() && !busy) save() }} />
          <button type="button" className="btn" onClick={save} disabled={busy || !val.trim()}>{t('notify.secret.save')}</button>
        </div>
      )}
      <small className="muted rp-hint">{t(`notify.secretHint.${name}`)}</small>
      {err && <div className="slotbar-err" role="alert"><ErrMsg text={err} /></div>}
    </div>
  )
}

type BlockState = { err?: string | null; saving?: boolean; ok?: boolean }

function BlockCard({ id, title, intro, dirty, st, onSave, children }:
  { id: string; title: string; intro?: string; dirty: boolean; st: BlockState; onSave: () => void; children: React.ReactNode }) {
  return (
    <section className="card pad rp-block" data-block={id}>
      <h3 className="rp-sec-title">{title}</h3>
      {intro && <p className="muted rp-sum">{intro}</p>}
      <div className="rp-form">{children}</div>
      {st.err && <div className="slotbar-err" role="alert"><ErrMsg text={st.err} /></div>}
      <div className="rp-actions">
        <button type="button" className="btn primary" onClick={onSave} disabled={!dirty || !!st.saving}>{t('notify.save')}</button>
        {st.ok && !dirty && <span className="muted" role="status">{t('notify.savedBlock')}</span>}
      </div>
    </section>
  )
}

function NotifierTab() {
  const [v, setV] = useState<NotifyView | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [off, setOff] = useState(false)
  const [st, setSt] = useState<Partial<Record<Block, BlockState>>>({})
  const [test, setTest] = useState<{ busy?: boolean; ok?: boolean; message?: string; err?: string } | null>(null)
  useEffect(() => {
    let alive = true
    api.getNotify().then((d) => { if (alive) { setV(d); setDraft(toDraft(d.settings)) } })
      .catch((e) => { if (alive) { if (isOff(e)) setOff(true); else setErr(errText(e)) } })
    return () => { alive = false }
  }, [])
  if (off) return <div className="card pad"><p className="muted rp-note">{t('reports.off')}</p></div>
  if (err) return <div className="slotbar-err" role="alert"><ErrMsg text={err} /></div>
  if (!v || !draft) return <p className="muted">{t('app.loading')}</p>
  const s = v.settings
  const set: Set_ = (k, val) => setDraft((d) => ({ ...(d as Draft), [k]: val }))
  const patch = (b: Block, x: BlockState) => setSt((o) => ({ ...o, [b]: { ...o[b], ...x } }))
  const dirty = (b: Block) => Object.keys(changes(b, draft, s)).length > 0
  const save = (b: Block) => {
    const body = changes(b, draft, s)
    if (!Object.keys(body).length) return
    patch(b, { err: null, saving: true, ok: false })
    api.putNotify(body)
      .then((nv) => {
        setV(nv)
        const fresh = toDraft(nv.settings)
        setDraft((d) => { const out = { ...(d as Draft) }; for (const k of BLOCKS[b]) out[k] = fresh[k]; return out })
        patch(b, { saving: false, ok: true })
      })
      .catch((e) => patch(b, { saving: false, err: errText(e) }))
  }
  const sendTest = () => {
    setTest({ busy: true })
    api.testNotify()
      .then((r) => { setTest({ ok: r.ok, message: r.message }); return api.getNotify().then(setV).catch(() => {}) })
      .catch((e) => setTest({ err: errText(e) }))
  }
  const ch = knownChannel(String(draft.channel))
  const missing = missingFor(s, v.secrets)
  const onSecrets = (secrets: NotifyView['secrets']) => setV((cur) => (cur ? { ...cur, secrets } : cur))
  const q = v.queue
  const stats: [string, number][] = [['pending', q.pending], ['report', q.report], ['sent', q.sent], ['failed', q.failed]]
  return (
    <div className="stack rp-notifier" data-testid="notifier">
      <section className="card pad rp-block" data-block="levels">
        <h3 className="rp-sec-title">{t('notify.levels.title')}</h3>
        <p className="muted rp-sum">{t('notify.levels.intro')}</p>
        <dl className="rp-levels">
          {LEVELS.map((l) => (
            <div className="rp-level" key={l}>
              <dt><span className="rp-chip lvl">{l}</span> {t(`notify.level.${l}.name`)}</dt>
              <dd className="muted">{t(`notify.level.${l}.text`)}</dd>
            </div>
          ))}
        </dl>
      </section>

      <BlockCard id="channel" title={t('notify.channel.title')} dirty={dirty('channel')} st={st.channel || {}} onSave={() => save('channel')}>
        <Field label={t('notify.channel.label')} full>
          <select className="input" value={ch} onChange={(e) => set('channel', e.target.value)}>
            {CHANNELS.map((c) => <option key={c} value={c}>{t(`notify.channel.${c}`)}</option>)}
          </select>
        </Field>
        <p className="muted rp-sum full">{t(`notify.channelHelp.${ch}`)}</p>
        {secretsFor(ch, String(draft.smtp_user)).filter((n) => n !== 'smtp_password').map((n) => <SecretField key={n} name={n} has={v.secrets[n]} onSecrets={onSecrets} />)}
        {ch === 'smtp' && (
          <>
            <Text k="smtp_host" draft={draft} set={set} label={t('notify.smtp.host')} />
            <Text k="smtp_port" draft={draft} set={set} label={t('notify.smtp.port')} type="number" inputMode="numeric" min={1} max={65535} step={1} />
            <Field label={t('notify.smtp.security')}>
              <select className="input" value={knownSecurity(String(draft.smtp_security))} onChange={(e) => set('smtp_security', e.target.value)}>
                {SECURITIES.map((x) => <option key={x} value={x}>{t(`notify.smtp.security.${x}`)}</option>)}
              </select>
            </Field>
            <Text k="smtp_user" draft={draft} set={set} label={t('notify.smtp.user')} hint={t('notify.smtp.userHint')} />
            <Text k="smtp_from" draft={draft} set={set} label={t('notify.smtp.from')} type="email" inputMode="email" />
            <Text k="smtp_to" draft={draft} set={set} label={t('notify.smtp.to')} hint={t('notify.smtp.toHint')} />
            {secretsFor(ch, String(draft.smtp_user)).map((n) => <SecretField key={n} name={n} has={v.secrets[n]} onSecrets={onSecrets} />)}
          </>
        )}
      </BlockCard>

      <BlockCard id="quiet" title={t('notify.quiet.title')} intro={t('notify.quiet.intro')} dirty={dirty('quiet')} st={st.quiet || {}} onSave={() => save('quiet')}>
        <Switch k="quiet_enabled" draft={draft} set={set} label={t('notify.quiet.enabled')} />
        <Text k="quiet_start" draft={draft} set={set} label={t('notify.quiet.from')} type="time" />
        <Text k="quiet_end" draft={draft} set={set} label={t('notify.quiet.to')} type="time" />
        <Text k="tz" draft={draft} set={set} label={t('notify.tz.label')} hint={t('notify.tz.hint')} placeholder={t('notify.tz.placeholder')} full />
        <Switch k="a_breaks_quiet" draft={draft} set={set} label={t('notify.quiet.aBreaks')} hint={t('notify.quiet.aBreaksHint')} />
      </BlockCard>

      <BlockCard id="delivery" title={t('notify.delivery.title')} dirty={dirty('delivery')} st={st.delivery || {}} onSave={() => save('delivery')}>
        <Field label={t('notify.lang.label')} hint={t('notify.lang.hint')}>
          <select className="input" value={String(draft.lang)} onChange={(e) => set('lang', e.target.value)}>
            {LANGS.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
          </select>
        </Field>
        <Text k="bundle_hours" draft={draft} set={set} label={t('notify.bundle.label')} hint={t('notify.bundle.hint')} type="number" inputMode="decimal" min={0.25} max={24} step={0.25} />
        <Text k="base_url" draft={draft} set={set} label={t('notify.baseUrl.label')} hint={t('notify.baseUrl.hint')} placeholder={t('notify.baseUrl.placeholder')} inputMode="url" full />
      </BlockCard>

      <BlockCard id="report" title={t('notify.report.title')} dirty={dirty('report')} st={st.report || {}} onSave={() => save('report')}>
        <Switch k="report_enabled" draft={draft} set={set} label={t('notify.report.enabled')} />
        <Text k="report_time" draft={draft} set={set} label={t('notify.report.time')} hint={t('notify.report.timeHint')} type="time" full />
      </BlockCard>

      <section className="card pad rp-block" data-block="status">
        <h3 className="rp-sec-title">{t('notify.status.title')}</h3>
        <p className="muted rp-sum">{missing ? t(`notify.missing.${missing}`) : s.channel === 'none' ? t('notify.status.noChannel') : t('notify.status.ready')}</p>
        <div className="rp-stats" data-testid="notify-queue">
          {stats.map(([k, n]) => (
            <div className="rp-stat" key={k}><span className="muted">{t(`notify.queue.${k}`)}</span><b className="tnum">{n}</b></div>
          ))}
        </div>
        <p className="muted rp-sum">{q.last_sent ? t('notify.lastSent', { when: fmtDateTime(q.last_sent) }) : t('notify.neverSent')}</p>
        {q.last_error && <p className="rp-lasterr">{t('notify.lastError', { error: q.last_error })}</p>}
        <div className="rp-actions">
          <button type="button" className="btn" onClick={sendTest} disabled={s.channel === 'none' || !!missing || !!test?.busy} data-testid="notify-test">
            {test?.busy ? t('notify.test.sending') : t('notify.test.button')}
          </button>
          {test && !test.busy && (
            <span role="status" className={test.ok ? 'rp-saved' : 'rp-lasterr'}>
              {test.err ? <ErrMsg text={test.err} /> : test.ok ? t('notify.test.ok') : t('notify.test.failed', { reason: test.message })}
            </span>
          )}
        </div>
      </section>
    </div>
  )
}

// ---------------------------------------------------------------- the page

/** Area "reports": the night reports with tick boxes, and (a tab) the notifier settings. Admin only. */
export function Reports({ isAdmin, sub }: { isAdmin: boolean; sub: string[] }) {
  if (!isAdmin) return <div className="wrap fadein"><div className="card pad"><p className="muted rp-note">{t('reports.adminOnly')}</p></div></div>
  const tab = tabFromSub(sub)
  return (
    <div className="wrap fadein rppage">
      <h2 className="firmtitle"><span aria-hidden>🌙</span> {t('nav.reports')}</h2>
      <nav className="rp-tabs" aria-label={t('reports.tabs')}>
        <a className={`btn linkbtn${tab === 'reports' ? ' primary' : ''}`} href={listHash} aria-current={tab === 'reports' ? 'page' : undefined}>{t('reports.tab.reports')}</a>
        <a className={`btn linkbtn${tab === 'notifier' ? ' primary' : ''}`} href={NOTIFIER_HASH} aria-current={tab === 'notifier' ? 'page' : undefined}>{t('reports.tab.notifier')}</a>
      </nav>
      {tab === 'reports' ? <ReportsTab date={dateFromSub(sub)} /> : <NotifierTab />}
    </div>
  )
}
