import { useCallback, useEffect, useState } from 'react'
import type { Me, User } from './types'
import * as api from './api'
import { OFFLINE } from './friendly'
import { ErrMsg, OfflineBanner } from './ui'
import { Login } from './views/Login'
import { Gallery } from './views/Gallery'
import { ProjectView } from './views/ProjectView'
import { ThreadView } from './views/ThreadView'
import { ProvidersModal } from './dialogs/ProvidersModal'
import { UsageModal, LimitBanner } from './dialogs/Usage'
import { AdminUsersModal, ChangePin } from './dialogs/Account'
import { Onboarding } from './dialogs/Onboarding'
import { UpdateBanner } from './update/Update'
import { AutoReload } from './update/AutoReload'

// ---------- App shell ----------
type View = { v: 'gallery' } | { v: 'project'; id: string } | { v: 'thread'; tid: number; accent: string }

export default function App() {
  const [me, setMe] = useState<Me | null>(null)
  const [view, setView] = useState<View>({ v: 'gallery' })
  const [showProviders, setShowProviders] = useState(false)
  const [showUsage, setShowUsage] = useState(false)
  const [showUsers, setShowUsers] = useState(false)
  const [showAccount, setShowAccount] = useState(false)
  const [showHelp, setShowHelp] = useState(false)
  const [onboard, setOnboard] = useState(() => !localStorage.getItem('aiw_onboarded'))
  const [version, setVersion] = useState('')
  const [down, setDown] = useState(false)
  // A dead server is not "signed out": keep the screen, say what's wrong, retry by itself.
  const refreshMe = useCallback(() => api.getMe().then((m) => { setDown(false); setMe(m) })
    .catch((e) => { if ((e as { network?: boolean }).network || ((e as { status?: number }).status ?? 0) >= 500) setDown(true); else setMe({ logged_in: false, users: [] }) }), [])
  useEffect(() => { refreshMe() }, [refreshMe])
  useEffect(() => { if (!down) return; const t = setInterval(refreshMe, 5000); return () => clearInterval(t) }, [down, refreshMe])
  useEffect(() => { api.getHealth().then((h) => setVersion(h.version)).catch(() => {}) }, [])

  if (!me) return down
    ? <div className="center"><div className="card pad stack" style={{ maxWidth: 420, textAlign: 'center' }} role="alert"><div style={{ fontSize: '1.6rem' }}>📡</div><ErrMsg text={OFFLINE} /></div></div>
    : <div className="center muted">Loading…</div>
  if (!me.logged_in) return <Login users={me.users} onDone={refreshMe} version={version} />

  const user: User = me.user
  const isAdmin = user.role === 'admin'
  const closeOnboard = () => { setOnboard(false); setShowHelp(false); localStorage.setItem('aiw_onboarded', '1') }
  return (
    <>
      <div className="hdr">
        <span className="emoji" style={{ fontSize: '1.4rem', cursor: 'pointer' }} onClick={() => setView({ v: 'gallery' })}>🛠️</span>
        <div className="brand" style={{ cursor: 'pointer' }} onClick={() => setView({ v: 'gallery' })}>AIWerkstatt<small>self-hosted AI app workshop</small></div>
        <div className="spacer" />
        <button className="chip" onClick={() => setShowProviders(true)}>⚙️ Providers</button>
        <button className="chip" onClick={() => setShowUsage(true)}>📊 Usage</button>
        {isAdmin && <button className="chip" onClick={() => setShowUsers(true)}>👥 Users</button>}
        <button className="chip" title="Help" onClick={() => setShowHelp(true)}>❔</button>
        <button className="chip" title="Account · change PIN" onClick={() => setShowAccount(true)}>{user.emoji} {user.name}</button>
        {version && <span className="chip muted" title="Running version">v{version}</span>}
        <button className="chip" onClick={() => api.logout().then(refreshMe)}>Sign out</button>
      </div>
      {isAdmin && <UpdateBanner />}
      <OfflineBanner />
      <AutoReload />
      <LimitBanner />
      {view.v === 'gallery' && <Gallery isAdmin={isAdmin} onOpen={(id) => setView({ v: 'project', id })}
        onOpenThread={(tid) => setView({ v: 'thread', tid, accent: '#7c6cf0' })} />}
      {view.v === 'project' && <ProjectView id={view.id} isAdmin={isAdmin} onBack={() => setView({ v: 'gallery' })}
        onOpenThread={(tid) => setView({ v: 'thread', tid, accent: '#7c6cf0' })} />}
      {view.v === 'thread' && <ThreadView tid={view.tid} accent={view.accent} isAdmin={isAdmin} onBack={() => { const cur = view; setView({ v: 'gallery' }); void cur }} />}
      {showProviders && <ProvidersModal onClose={() => setShowProviders(false)} isAdmin={isAdmin} />}
      {showUsage && <UsageModal onClose={() => setShowUsage(false)} />}
      {showUsers && isAdmin && <AdminUsersModal meName={user.name} onClose={() => setShowUsers(false)} />}
      {showAccount && <ChangePin forced={false} onDone={() => { setShowAccount(false); refreshMe() }} onClose={() => setShowAccount(false)} />}
      {(onboard || showHelp) && !user.must_change && <Onboarding onClose={closeOnboard} />}
      {user.must_change && <ChangePin forced onDone={refreshMe} />}
    </>
  )
}

