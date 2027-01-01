import { useRef, useState } from 'react'
import * as api from '../api'
import { ErrMsg } from '../ui'
import { t, fmtNum, fmtDateTime } from '../i18n'
import { canRestore, sizeText, skipKey, toAdd, type Counts, type ExportResult, type Preview, type Restored } from '../dataTransfer'

const countLine = (c: Counts) => [
  t('data.count.projects', { n: c.projects }), t('data.count.tasks', { n: c.tasks }),
  t('data.count.messages', { n: c.messages }), t('data.count.files', { n: c.files }),
].join(' · ')

function LeftOut({ list, total }: { list: string[]; total: number }) {
  if (!total) return null
  return (
    <details className="dataleft">
      <summary>{t('data.leftOut', { n: total })}</summary>
      <ul>{list.map((f) => <li key={f}><code>{f}</code></li>)}</ul>
    </details>
  )
}

/** Settings block "Your data": save everything as a file, restore it on a fresh installation. Keys are never in it. */
export function DataTransfer({ onRestored }: { onRestored: () => void }) {
  const [busy, setBusy] = useState<'export' | 'upload' | 'restore' | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const [made, setMade] = useState<ExportResult | null>(null)
  const [pre, setPre] = useState<Preview | null>(null)
  const [withSettings, setWithSettings] = useState(true)
  const [done, setDone] = useState<{ result: Restored; preview: Preview } | null>(null)
  const pick = useRef<HTMLInputElement>(null)

  const run = async (kind: 'export' | 'upload' | 'restore', fn: () => Promise<void>) => {
    setBusy(kind); setErr(null)
    try { await fn() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(null) }
  }
  const upload = (file: File | undefined) => {
    if (!file) return
    setPre(null); setDone(null)
    void run('upload', async () => { setPre(await api.uploadData(file)) })
  }
  const restore = () => run('restore', async () => {
    if (!pre) return
    const result = await api.restoreData(pre.id, withSettings)
    setDone({ result, preview: pre }); setPre(null); onRestored()
  })
  const again = (p: Preview) => [
    ...p.reenter.providers.map((id) => t('data.reenter.provider', { name: id })),
    ...(p.reenter.github ? [t('data.reenter.github')] : []),
    ...(p.reenter.users.length ? [t('data.reenter.users', { names: p.reenter.users.join(', ') })] : []),
  ]
  return (
    <section className="card pad stack" data-section="data">
      <b>{t('data.title')}</b>
      <p className="muted orgnote">{t('data.intro')}</p>
      <p className="muted orgnote">{t('data.notIncluded')}</p>
      {err && <div className="wzerr" role="alert"><ErrMsg text={err} /></div>}

      <div className="row plactrow">
        <button type="button" className="btn primary" disabled={!!busy} data-action="data-export"
          onClick={() => run('export', async () => { setMade(await api.exportData()) })}>
          📦 {busy === 'export' ? t('data.exporting') : t('data.export')}
        </button>
        <button type="button" className="btn" disabled={!!busy} data-action="data-pick" onClick={() => pick.current?.click()}>
          📂 {busy === 'upload' ? t('data.checking') : t('data.import')}
        </button>
        <input ref={pick} type="file" accept=".zip,application/zip" hidden aria-label={t('data.import')}
          onChange={(e) => { upload(e.target.files?.[0]); e.target.value = '' }} />
      </div>

      {made && (
        <div className="stack databox" data-state="exported" role="status">
          <span>{countLine(made.counts)}</span>
          <span className="muted orgnote">{t('data.file', { size: sizeText(made.size, fmtNum), version: made.version })}</span>
          <span className="muted orgnote datahash">{t('data.checksum')} <code>{made.sha256}</code></span>
          <div className="row plactrow">
            <a className="btn primary linkbtn" href={api.dataDownloadUrl(made.id)} download data-action="data-download">⬇️ {t('data.download')}</a>
          </div>
          <LeftOut list={made.left_out} total={made.left_out_total} />
        </div>
      )}

      {pre && (
        <div className="stack databox" data-state="preview">
          <b>{t('data.preview.title', { version: pre.version, when: fmtDateTime(Date.parse(pre.created)) })}</b>
          <span>{countLine(pre.counts)}</span>
          {pre.projects.length > 0 && (
            <ul className="datalist">
              {pre.projects.map((p) => (
                <li key={p.id} data-project={p.id} data-skip={p.skip || ''}>
                  <span className="dataname"><span aria-hidden>{p.emoji}</span> {p.name}</span>
                  <span className="muted">{t('data.count.tasks', { n: p.tasks })} · {t('data.count.files', { n: p.files })}</span>
                  <span className="chip nowrap" style={{ color: p.skip ? 'var(--warn)' : 'var(--good)' }}>{p.skip ? t(skipKey(p.skip)) : t('data.new')}</span>
                </li>
              ))}
            </ul>
          )}
          <LeftOut list={pre.left_out} total={pre.left_out_total} />
          {again(pre).length > 0 && (
            <div data-state="reenter">
              <b>{t('data.reenter.title')}</b>
              <ul className="wzlist">{again(pre).map((x) => <li key={x}>🔑 {x}</li>)}</ul>
            </div>
          )}
          <label className="updauto">
            <input type="checkbox" checked={withSettings} onChange={(e) => setWithSettings(e.target.checked)} data-action="data-settings" />
            <span><b>{t('data.settings')}</b><br /><span className="muted orgnote">{t('data.settings.hint')}</span></span>
          </label>
          <span className="muted orgnote">{t('data.preview.safe')}</span>
          <div className="row plactrow">
            <button type="button" className="btn primary" disabled={!!busy || !canRestore(pre, withSettings)} onClick={restore} data-action="data-restore">
              {busy === 'restore' ? t('data.restoring') : t('data.restore', { n: toAdd(pre) })}
            </button>
            <button type="button" className="btn" disabled={!!busy} onClick={() => setPre(null)}>{t('data.cancel')}</button>
          </div>
        </div>
      )}

      {done && (
        <div className="stack databox" data-state="restored" role="status">
          <b>✓ {t('data.done')}</b>
          <span>{countLine(done.result.restored)}</span>
          {done.result.skipped.length > 0 && (
            <ul className="wzlist">{done.result.skipped.map((s) => <li key={s.id}>{s.name}: {t(skipKey(s.why))}</li>)}</ul>
          )}
          {done.result.settings_failed.length > 0 && <span style={{ color: 'var(--warn)' }}>{t('data.settingsFailed', { names: done.result.settings_failed.join(', ') })}</span>}
          {again(done.preview).length > 0 && (
            <div>
              <b>{t('data.reenter.title')}</b>
              <ul className="wzlist">{again(done.preview).map((x) => <li key={x}>🔑 {x}</li>)}</ul>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
