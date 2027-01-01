import { useCallback, useEffect, useState } from 'react'
import type { User } from '../types'
import * as api from '../api'

import { ErrMsg } from '../ui'
import { t } from '../i18n'
import { Overlay } from '../overlay/Overlay'

// ---------- Change PIN (also the forced first-run flow) ----------
export function ChangePin({ forced, onDone, onClose, onSecurity, onData }: { forced: boolean; onDone: () => void; onClose?: () => void; onSecurity?: () => void; onData?: () => void }) {
  const [pin, setPin] = useState(''); const [confirm, setConfirm] = useState('')
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null)
  const digits = (v: string) => v.replace(/\D/g, '').slice(0, 12)
  const save = async () => {
    if (pin.length < 4) { setErr(t('account.pinLength')); return }
    if (pin !== confirm) { setErr(t('account.pinMismatch')); return }
    setBusy(true); setErr(null)
    try { await api.changePin(pin); onDone() } catch (e) { setErr(String((e as Error).message)) } finally { setBusy(false) }
  }
  return (
    <Overlay onClose={forced ? undefined : onClose}>
      <div className="card modal pad stack fadein" onClick={(e) => e.stopPropagation()} style={{ maxWidth: 360 }}>
        <div className="between"><b>{forced ? `🔒 ${t('account.setPin')}` : `🔒 ${t('account.changePin')}`}</b>
          {!forced && <button className="chip" onClick={onClose}>✕ {t('account.close')}</button>}</div>
        {forced && <div className="muted" style={{ fontSize: '.85rem' }}>{t('account.defaultPinNote')}</div>}
        <input className="input" type="password" inputMode="numeric" placeholder={t('account.newPin')}
          value={pin} onChange={(e) => setPin(digits(e.target.value))} />
        <input className="input" type="password" inputMode="numeric" placeholder={t('account.repeatPin')}
          value={confirm} onChange={(e) => setConfirm(digits(e.target.value))} />
        {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
        <button className="btn primary" disabled={busy || !pin} onClick={save}>{busy ? t('account.saving') : t('account.savePin')}</button>
        {!forced && onSecurity && <button className="btn" onClick={onSecurity}>🔐 {t('account.security')}</button>}
        {!forced && onData && <button className="btn" onClick={onData} data-action="your-data">📦 {t('data.title')}</button>}
      </div>
    </Overlay>
  )
}

// ---------- Admin: user management ----------
const roleLabel = (r: string) => r === 'admin' ? t('account.roleAdmin') : r === 'member' ? t('account.roleMember') : r === 'guest' ? t('account.roleGuest') : r
const ROLES = ['member', 'admin', 'guest']
export function AdminUsersModal({ meName, security, onClose }: { meName: string; security: boolean; onClose: () => void }) {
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
  const [settings, setSettings] = useState<api.SecuritySettings | null>(null)
  useEffect(() => { if (security) api.getSecuritySettings().then(setSettings).catch(() => {}) }, [security])
  const roles = security ? ROLES : ROLES.filter((r) => r !== 'guest')
  const act = async (fn: () => Promise<unknown>) => {
    setErr(null)
    try { await fn(); await load() } catch (e) { setErr(String((e as Error).message)) }
  }
  const changeRole = (n: string, r: string) => act(() => api.setUserRole(n, r))
  const resetFactors = (n: string) => {
    if (!confirm(t('account.resetFactorsConfirm', { name: n }))) return
    act(() => api.resetUserFactors(n))
  }
  const toggle2fa = (on: boolean) => act(async () => setSettings(await api.setSecuritySettings(on)))
  const remove = async (n: string) => {
    if (!confirm(t('account.removeConfirm', { name: n }))) return
    try { await api.removeUser(n); await load() } catch (e) { alert(String((e as Error).message)) }
  }
  return (
    <Overlay onClose={onClose}>
      <div className="card modal pad stack fadein sec" onClick={(e) => e.stopPropagation()}>
        <div className="between"><b>👥 {t('account.users')}</b><button className="chip" onClick={onClose}>✕ {t('account.close')}</button></div>
        <div className="stack" style={{ gap: '.25rem' }}>
          {users.map((u) => (
            <div key={u.name} className="between filerow secrow" style={{ flexWrap: 'wrap' }}>
              <span className="row" style={{ flexWrap: 'wrap', minWidth: 0 }}><span>{u.emoji}</span><b>{u.name}</b>
                {(!security || u.name.toLowerCase() === meName.toLowerCase()) && <span className="chip muted">{roleLabel(u.role)}</span>}
                {!!u.must_change && <span className="chip" style={{ color: 'var(--warn)' }}>{t('account.defaultPin')}</span>}</span>
              {u.name.toLowerCase() !== meName.toLowerCase()
                ? <span className="row" style={{ flexWrap: 'wrap' }}>
                    {security && (
                      <select className="input sel-auto secsel" aria-label={t('account.roleOf', { name: u.name })} value={u.role} onChange={(e) => changeRole(u.name, e.target.value)}>
                        {roles.map((r) => <option key={r} value={r}>{roleLabel(r)}</option>)}
                      </select>
                    )}
                    {security && u.second_factor && <button className="chip" onClick={() => resetFactors(u.name)}>{t('account.resetFactors')}</button>}
                    <button className="chip" style={{ color: 'var(--bad)' }} onClick={() => remove(u.name)}>{t('account.remove')}</button>
                  </span>
                : <span className="chip muted">{t('account.you')}</span>}
            </div>
          ))}
        </div>
        {security && settings && (
          <label className="row secrow" style={{ alignItems: 'flex-start' }}>
            <input type="checkbox" className="seccheck" checked={settings.require_admin_2fa} onChange={(e) => toggle2fa(e.target.checked)} />
            <span><b style={{ fontSize: '.9rem' }}>{t('account.require2fa')}</b>
              <span className="muted" style={{ display: 'block', fontSize: '.76rem' }}>{t('account.require2faHint', { hours: settings.grace_hours ?? 48 })}</span></span>
          </label>
        )}
        <div className="card pad stack" style={{ background: 'var(--surface-2)' }}>
          <b style={{ fontSize: '.9rem' }}>{t('account.addUserTitle')}</b>
          <div className="row">
            <input className="input" style={{ width: '3.6rem', textAlign: 'center' }} value={emoji} maxLength={2} onChange={(e) => setEmoji(e.target.value)} />
            <input className="input" placeholder={t('account.name')} value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="row" style={{ flexWrap: 'wrap' }}>
            <input className="input" style={{ flex: '1 1 11rem', width: 'auto' }} type="password" inputMode="numeric" placeholder={t('account.pinPlaceholder')}
              value={pin} onChange={(e) => setPin(e.target.value.replace(/\D/g, '').slice(0, 12))} />
            <select className="input" style={{ width: 'auto', flex: '1 0 8.5rem' }} aria-label={t('account.roleOf', { name: name.trim() || t('account.name') })} value={role} onChange={(e) => setRole(e.target.value)}>
              {roles.map((r) => <option key={r} value={r}>{roleLabel(r)}</option>)}
            </select>
          </div>
          {role === 'guest' && <div className="muted" style={{ fontSize: '.76rem' }}>{t('account.guestHint')}</div>}
          {err && <div style={{ color: 'var(--bad)', fontSize: '.85rem' }} role="alert"><ErrMsg text={err} /></div>}
          <button className="btn primary" disabled={busy || !name.trim() || pin.length < 4} onClick={add}>{busy ? t('account.adding') : t('account.addUserButton')}</button>
        </div>
      </div>
    </Overlay>
  )
}

