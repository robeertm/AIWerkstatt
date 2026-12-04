import { useCallback, useEffect, useState } from 'react'
import type { FileEntry, FileListing } from '../types'
import * as api from '../api'
import { t } from '../i18n'
import { Overlay } from '../overlay/Overlay'


// ---------- File browser ----------
export const IMG = /\.(png|jpe?g|gif|webp|svg|ico|avif)$/i
export const TXT = /\.(txt|md|py|js|ts|tsx|jsx|json|css|scss|html?|xml|ya?ml|toml|ini|cfg|sh|env|sql|csv|vue|svelte|rs|go|rb|php|gitignore|dockerignore)$/i
export function icon(e: FileEntry) {
  if (e.dir) return '📁'; const n = e.name.toLowerCase()
  if (IMG.test(n)) return '🖼️'; if (/\.(html?|css|jsx?|tsx?)$/.test(n)) return '🌐'
  if (/\.(py|rs|go|rb|php|sh)$/.test(n)) return '📜'; return '📄'
}
export function FileBrowser({ id, name, onClose }: { id: string; name: string; onClose: () => void }) {
  const [path, setPath] = useState(''); const [ls, setLs] = useState<FileListing | null>(null)
  const [preview, setPreview] = useState<{ name: string; path: string } | null>(null); const [text, setText] = useState<string | null>(null)
  const load = useCallback((p: string) => api.getFiles(id, p).then((d) => { setLs(d); setPath(d.path || '') }).catch(() => {}), [id])
  useEffect(() => { load('') }, [load])
  const open = (e: FileEntry) => {
    const child = path ? `${path}/${e.name}` : e.name
    if (e.dir) return load(child)
    if (IMG.test(e.name)) { setPreview({ name: e.name, path: child }); setText(null); return }
    if (TXT.test(e.name)) { setPreview({ name: e.name, path: child }); setText(null); fetch(api.fileRawUrl(id, child)).then((r) => r.text()).then(setText).catch(() => setText('—')); return }
    window.open(api.fileRawUrl(id, child), '_blank', 'noopener')
  }
  const crumbs = path ? path.split('/') : []
  return (
    <Overlay onClose={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>📁 {t('files.title', { name })}</b><button className="chip" onClick={onClose}>✕ {t('files.close')}</button></div>
        <div className="row" style={{ flexWrap: 'wrap', fontSize: '.85rem' }}>
          <button className="chip" onClick={() => load('')}>🏠 {t('files.root')}</button>
          {crumbs.map((c, i) => <button key={i} className="chip" onClick={() => load(crumbs.slice(0, i + 1).join('/'))}>{c}</button>)}
        </div>
        <div className="stack" style={{ gap: '.1rem' }}>
          {!ls?.available && <div className="muted pad">{ls?.reason || t('files.loading')}</div>}
          {ls?.available && ls.entries.length === 0 && <div className="muted pad">{t('files.empty')}</div>}
          {ls?.entries.map((e) => (
            <div key={e.name} className="filerow" onClick={() => open(e)}>
              <span>{icon(e)}</span><span style={{ flex: 1, fontWeight: e.dir ? 700 : 400 }}>{e.name}</span>
              {!e.dir && <a className="chip" href={api.fileRawUrl(id, path ? `${path}/${e.name}` : e.name)} target="_blank" rel="noreferrer" onClick={(ev) => ev.stopPropagation()}>↗</a>}
            </div>
          ))}
        </div>
      </div>
      {preview && (
        <Overlay onClose={() => setPreview(null)}>
          <div className="card modal pad stack" onClick={(e) => e.stopPropagation()}>
            <div className="between"><b>{preview.name}</b>
              <span className="row"><a className="chip" href={api.fileRawUrl(id, preview.path)} target="_blank" rel="noreferrer">↗ {t('files.open')}</a>
                <button className="chip" onClick={() => setPreview(null)}>✕</button></span></div>
            {IMG.test(preview.name)
              ? <img src={api.fileRawUrl(id, preview.path)} alt={preview.name} style={{ maxWidth: '100%' }} />
              : <pre className="code">{text ?? t('files.loading')}</pre>}
          </div>
        </Overlay>
      )}
    </Overlay>
  )
}
