import { useCallback, useEffect, useState } from 'react'
import type { User } from '../types'
import * as api from '../api'

import { ErrMsg } from '../ui'

// ---------- Change PIN (also the forced first-run flow) ----------
export function ChangePin({ forced, onDone, onClose }: { forced: boolean; onDone: () => void; onClose?: () => void }) {
  const [pin, setPin] = useState(''); const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const digits = (v: string) => v.replace(/\D/g, '').slice(0, 12)
  const save = async () => {
    if (pin.length < 4) { setErr('PIN must be 4–12 digits.'); return }
    if (pin !== confirm) { setErr("The two PINs don't match."); return }
    setBusy(true); setErr(null)
    try { await api.changePin(pin); onDone() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <div className="scrim" onClick={forced ? undefined : onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()} style={{ maxWidth: 360 }}>
        <div className="between"><b>{forced ? '🔒 Set your PIN' : '🔒 Change PIN'}</b>
          {!forced && <button className="chip" onClick={onClose}>✕ close</button>}</div>
        {forced && <div className="muted" style={{ fontSize: '.85rem' }}>You're on the default PIN. Choose your own to continue.</div>}
        <input className="input" type="password" inputMode="numeric" placeholder="New PIN (4–12 digits)"
          value={pin} onChange={(e) => setPin(digits(e.target.value))} />
        <input className="input" type="password" inputMode="numeric" placeholder="Repeat new PIN"
          value={confirm} onChange={(e) => setConfirm(digits(e.target.value))} />
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
        <button className="btn primary" disabled={busy || !pin} onClick={save}>{busy ? 'saving…' : 'Save PIN'}</button>
      </div>
    </div>
  )
}

// ---------- Admin: user management ----------
export function AdminUsersModal({ meName, onClose }: { meName: string; onClose: () => void }) {
  const [users, setUsers] = useState<User[]>([])
  const [name, setName] = useState(''); const [pin, setPin] = useState('')
  const [emoji, setEmoji] = useState('🙂'); const [role, setRole] = useState('member')
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const load = useCallback(() => api.getUsers().then((r) => setUsers(r.users)).catch(() => {}), [])
  useEffect(() => { load() }, [load])
  const add = async () => {
    setBusy(true); setErr(null)
    try { await api.addUser(name.trim(), pin, role, emoji); setName(''); setPin(''); setEmoji('🙂'); setRole('member'); await load() }
    catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  const remove = async (n: string) => {
    if (!confirm(`Remove ${n}?`)) return
    try { await api.removeUser(n); await load() } catch (e) { alert(String((e as Error).message)) }
  }
  return (
    <div className="scrim" onClick={onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>👥 Users</b><button className="chip" onClick={onClose}>✕ close</button></div>
        <div className="stack" style={{ gap: '.25rem' }}>
          {users.map((u) => (
            <div key={u.name} className="between filerow">
              <span className="row"><span>{u.emoji}</span><b>{u.name}</b>
                <span className="chip muted">{u.role}</span>
                {u.must_change && <span className="chip" style={{ color: 'var(--warn)' }}>default PIN</span>}</span>
              {u.name.toLowerCase() !== meName.toLowerCase()
                ? <button className="chip" style={{ color: 'var(--bad)' }} onClick={() => remove(u.name)}>remove</button>
                : <span className="chip muted">you</span>}
            </div>
          ))}
        </div>
        <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
          <b style={{ fontSize: '.9rem' }}>Add a user</b>
          <div className="row">
            <input className="input" style={{ width: '3.6rem', textAlign: 'center' }} value={emoji} maxLength={2} onChange={(e) => setEmoji(e.target.value)} />
            <input className="input" placeholder="Name" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="row">
            <input className="input" type="password" inputMode="numeric" placeholder="PIN (4–12 digits)"
              value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 12))} />
            <select className="input" style={{ width: 'auto' }} value={role} onChange={(e) => setRole(e.target.value)}>
              <option value="member">member</option><option value="admin">admin</option>
            </select>
          </div>
          {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
          <button className="btn primary" disabled={busy || !name.trim() || pin.length < 4} onClick={add}>{busy ? 'adding…' : 'Add user'}</button>
        </div>
      </div>
    </div>
  )
}

