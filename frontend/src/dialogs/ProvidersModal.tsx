import { useCallback, useEffect, useState } from 'react'
import type { Provider } from '../types'
import * as api from '../api'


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
        <div className="between"><b>AI providers</b><button className="chip" onClick={onClose}>✕ close</button></div>
        <div className="muted" style={{ fontSize: '.85rem' }}>Connect at least one. Keys are stored privately on this machine, never in the repo.</div>
        {list.filter((p) => p.id !== 'demo' || p.available).map((p) => (
          <div key={p.id} className="card pad stack" style={{ background: 'var(--surface-2)' }}>
            <div className="between">
              <b>{p.label}</b>
              <span className="chip" style={{ color: p.connected ? 'var(--good)' : 'var(--muted)', borderColor: p.connected ? 'color-mix(in srgb, var(--good) 33%, transparent)' : 'var(--border)' }}>
                {p.connected ? '● connected' : '○ not connected'}
              </span>
            </div>
            {p.auth_modes.length === 0 ? (
              <div className="muted" style={{ fontSize: '.85rem' }}>{p.key_help}</div>
            ) : isAdmin ? (
              <>
                <input className="input" type="password" placeholder={p.auth_modes.includes('api_key') ? 'Paste API key' : 'Paste token'}
                  value={drafts[p.id] || ''} onChange={(e) => setDrafts((d) => ({ ...d, [p.id]: e.target.value }))} />
                <div className="row" style={{ flexWrap: 'wrap' }}>
                  {p.auth_modes.includes('api_key') &&
                    <button className="btn primary" disabled={busy === p.id} onClick={() => connect(p.id, 'api_key')}>Connect key</button>}
                  {p.auth_modes.includes('oauth') &&
                    <button className="btn" disabled={busy === p.id} onClick={() => connect(p.id, 'oauth')}>Connect token</button>}
                  {p.key_help_url && <a className="chip nowrap" href={p.key_help_url} target="_blank" rel="noreferrer">Where do I get a key? ↗</a>}
                </div>
                <div className="muted" style={{ fontSize: '.78rem' }}>{p.key_help}</div>
              </>
            ) : <div className="muted" style={{ fontSize: '.82rem' }}>Ask an admin to connect this provider.</div>}
          </div>
        ))}
      </div>
    </div>
  )
}
