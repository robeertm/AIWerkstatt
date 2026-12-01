import { useState } from 'react'
import * as api from '../api'

import { ErrMsg, LangSwitch } from '../ui'
import { t, useLang } from '../i18n'

// ---------- Login ----------
export function Login({ users, onDone, version }: { users: { name: string; emoji: string }[]; onDone: () => void; version?: string }) {
  useLang()
  const [name, setName] = useState<string | null>(users.length === 1 ? users[0].name : null)
  const [pin, setPin] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const submit = async (p: string) => {
    if (!name) return
    try { await api.login(name, p); onDone() } catch (e) { setErr(String((e as Error).message)); setPin('') }
  }
  return (
    <div className="center">
      <div className="card pad stack fadein" style={{ width: 340 }}>
        <div style={{ textAlign: 'center' }}>
          <div style={{ fontSize: '2.2rem' }}>🛠️</div>
          <div className="brand" style={{ fontSize: '1.3rem' }}>AIWerkstatt{version ? <small style={{ fontWeight: 500, color: 'var(--muted)' }}> v{version}</small> : null}</div>
          <div className="muted" style={{ fontSize: '.85rem' }}>{t('login.signIn')}</div>
        </div>
        {!name ? (
          <div className="tiles">
            {users.map((u) => (
              <button key={u.name} className="tile" onClick={() => setName(u.name)}>
                <span style={{ fontSize: '1.6rem' }}>{u.emoji}</span><span>{u.name}</span>
              </button>
            ))}
          </div>
        ) : (
          <>
            <div className="between"><b>{name}</b><button className="chip" onClick={() => { setName(null); setPin('') }}>{t('login.change')}</button></div>
            <div style={{ textAlign: 'center', letterSpacing: '.4rem', fontSize: '1.4rem', minHeight: '1.6rem' }}>
              {'•'.repeat(pin.length)}
            </div>
            <div className="pinpad">
              {['1', '2', '3', '4', '5', '6', '7', '8', '9'].map((k) => (
                <button key={k} className="btn key" onClick={() => setPin((p) => (p + k).slice(0, 12))}>{k}</button>
              ))}
              <button className="btn key" onClick={() => setPin((p) => p.slice(0, -1))}>⌫</button>
              <button className="btn key" onClick={() => setPin((p) => (p + '0').slice(0, 12))}>0</button>
              <button className="btn key primary" onClick={() => submit(pin)}>→</button>
            </div>
          </>
        )}
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem', textAlign: 'center' }} role="alert"><ErrMsg text={err} /></div>}
        <div className="muted" style={{ fontSize: '.72rem', textAlign: 'center' }}>{t('login.firstRun')}</div>
        <div style={{ textAlign: 'center' }}><LangSwitch /></div>
      </div>
    </div>
  )
}
