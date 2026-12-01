import { useCallback, useEffect, useState } from 'react'
import type { Provider } from '../types'
import * as api from '../api'
import { t } from '../i18n'


// ---------- Providers modal ----------
export function ProvidersModal({ onClose, isAdmin }: { onClose: () => void; isAdmin: boolean }) {
  const [list, setList] = useState<Provider[]>([])
  const [busy, setBusy] = useState<string | null>(null)
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const load = useCallback(() => api.getProviders().then((r) => setList(r.providers)).catch(() => {}), [])
  useEffect(() => { load() }, [load])
  const connect = async (id: string, mode: string) => {
    setBusy(id)
    try { await api.connectProvider(id, mode, drafts[id] || ''); setDrafts((d) => ({ ...d, [id]: '' })); await load() }
    catch (e) { alert(String((e as Error).message)) } finally { setBusy(null) }
  }
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>{t('providers.title')}</b><button className="chip" onClick={onClose}>✕ {t('providers.close')}</button></div>
        <div className="muted" style={{ fontSize: '.85rem' }}>{t('providers.intro')}</div>
        {list.filter((p) => p.id !== 'demo' || p.available).map((p) => (
          <div key={p.id} className="card pad stack" style={{ background: 'var(--surface-2)' }}>
            <div className="between">
              <b>{p.label}</b>
              <span className="chip" style={{ color: p.connected ? 'var(--good)' : 'var(--muted)', borderColor: p.connected ? 'color-mix(in srgb, var(--good) 33%, transparent)' : 'var(--border)' }}>
                {p.connected ? `● ${t('providers.connected')}` : `○ ${t('providers.notConnected')}`}
              </span>
            </div>
            {p.auth_modes.length === 0 ? (
              <div className="muted" style={{ fontSize: '.85rem' }}>{p.key_help}</div>
            ) : isAdmin ? (
              <>
                <input className="input" type="password" placeholder={p.auth_modes.includes('api_key') ? t('providers.pasteKey') : t('providers.pasteToken')}
                  value={drafts[p.id] || ''} onChange={(e) => setDrafts((d) => ({ ...d, [p.id]: e.target.value }))} />
                <div className="row" style={{ flexWrap: 'wrap' }}>
                  {p.auth_modes.includes('api_key') &&
                    <button className="btn primary" disabled={busy === p.id} onClick={() => connect(p.id, 'api_key')}>{t('providers.connectKey')}</button>}
                  {p.auth_modes.includes('oauth') &&
                    <button className="btn" disabled={busy === p.id} onClick={() => connect(p.id, 'oauth')}>{t('providers.connectToken')}</button>}
                  {p.key_help_url && <a className="chip nowrap" href={p.key_help_url} target="_blank" rel="noreferrer">{t('providers.whereKey')}</a>}
                </div>
                <div className="muted" style={{ fontSize: '.78rem' }}>{p.key_help}</div>
              </>
            ) : <div className="muted" style={{ fontSize: '.82rem' }}>{t('providers.askAdmin')}</div>}
          </div>
        ))}
      </div>
    </div>
  )
}
