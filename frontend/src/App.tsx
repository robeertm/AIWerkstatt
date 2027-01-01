import { useCallback, useEffect, useState } from 'react'
import type { Me, User } from './types'
import * as api from './api'
import { offlineText } from './friendly'
import { t, useLang, fmtDateTime } from './i18n'
import { ErrMsg, LangSwitch, OfflineBanner } from './ui'
import { HeaderMenu } from './HeaderMenu'
import { go, useRoute } from './useRoute'
import { visibleRoute } from './router'
import { BottomNav, SideNav } from './Nav'
import { Login } from './views/Login'
import { Gallery } from './views/Gallery'
import { ProjectView } from './views/ProjectView'
import { ThreadView } from './views/ThreadView'
import { FirmPlaceholder } from './views/FirmPlaceholder'
import { Company } from './views/Company'
import Book from './Book'
import { tabFromSub } from './book'
import { QuotaAccounts } from './views/QuotaAccounts'
import { Reports } from './views/Reports'
import { Issues } from './views/Issues'
import { Knowledge } from './views/Knowledge'
import { Chat } from './views/Chat'
import { FirmFlowView } from './views/FirmFlow'
import { ReleasesView } from './views/Releases'
import { FirmCapacityView } from './views/FirmCapacity'
import { Plans } from './views/Plans'
import { Updates } from './views/Updates'
import { Settings } from './views/Settings'
import { SetupWizard } from './dialogs/SetupWizard'
import { settingsOffered, wizardDue } from './setup'
import { Machines } from './views/Machines'
import { flowTabFromSub } from './flow'
import { ProvidersModal, RenewBanner } from './dialogs/ProvidersModal'
import { UsageModal, LimitBanner } from './dialogs/Usage'
import { AdminUsersModal, ChangePin } from './dialogs/Account'
import { SecurityModal } from './dialogs/Security'
import { ConfirmDialog } from './security/ConfirmDialog'
import { GuestContext } from './security/role'
import { deadlineMs, enrollDue } from './security/state'
import { Onboarding } from './dialogs/Onboarding'
import { UpdateBanner } from './update/Update'
import { AutoReload } from './update/AutoReload'

const THREAD_ACCENT = '#7c6cf0'

export default function App() {
  useLang()      // re-render the whole tree when the language changes
  const [me, setMe] = useState<Me | null>(null)
  const [showProviders, setShowProviders] = useState(false)
  const [renewProvider, setRenewProvider] = useState<string | undefined>(undefined)
  const [providersSeen, setProvidersSeen] = useState(0)   // re-reads the renewal banner after the dialog closes
  const [showUsage, setShowUsage] = useState(false)
  const [showUsers, setShowUsers] = useState(false)
  const [showAccount, setShowAccount] = useState(false)
  const [showSecurity, setShowSecurity] = useState(false)
  const [showHelp, setShowHelp] = useState(false)
  const [showWizard, setShowWizard] = useState(false)
  const [wizardSeen, setWizardSeen] = useState(false)    // the wizard opens by itself once per page load
  const [onboard, setOnboard] = useState(() => !localStorage.getItem('aiw_onboarded'))
  const [version, setVersion] = useState('')
  const [down, setDown] = useState(false)
  const rawRoute = useRoute()
  // A dead server is not "signed out": keep the screen, say what's wrong, retry by itself.
  const refreshMe = useCallback(() => api.getMe().then((m) => { setDown(false); setMe(m) })
    .catch((e) => { if ((e as { network?: boolean }).network || ((e as { status?: number }).status ?? 0) >= 500) setDown(true); else setMe({ logged_in: false, users: [] }) }), [])
  useEffect(() => { refreshMe() }, [refreshMe])
  useEffect(() => { if (!down) return; const iv = setInterval(refreshMe, 5000); return () => clearInterval(iv) }, [down, refreshMe])
  useEffect(() => { api.getHealth().then((h) => setVersion(h.version)).catch(() => {}) }, [])
  const firm = !!(me && me.logged_in && me.firm?.on)
  // the Chief is the home of the company (docs/chief-central.md): company on, Chief area on, not a guest
  const chiefHome = !!(me && me.logged_in && me.firm?.on && me.firm.features.some((f) => f.key === 'chief' && f.enabled) && me.user.role !== 'guest')
  const settingsOn = !!(me && me.logged_in && me.user.role === 'admin' && settingsOffered(me.setup))
  const machinesOn = !!(me && me.logged_in && me.user.role === 'admin')
  // "Your data" (#/settings/data) is for every admin, also where the company part was never touched
  const dataPage = !!(me && me.logged_in && me.user.role === 'admin') && rawRoute.page === 'settings' && rawRoute.sub[0] === 'data'
  const route = visibleRoute(rawRoute, firm, chiefHome, settingsOn || dataPage, machinesOn)
  // A new page starts at the top (the hash changes, the browser would keep the old scroll position).
  useEffect(() => { window.scrollTo(0, 0) }, [route.page, route.page === 'project' ? route.id : route.page === 'thread' ? route.tid : route.page === 'firm' ? route.area : route.page === 'settings' ? 'settings' : route.page === 'machines' ? 'machines' : ''])

  if (!me) return down
    ? <div className="center"><div className="card pad stack" style={{ maxWidth: 420, textAlign: 'center' }} role="alert"><div style={{ fontSize: '1.6rem' }}>📡</div><ErrMsg text={offlineText()} /></div></div>
    : <div className="center muted">{t('app.loading')}</div>
  if (!me.logged_in) return <Login users={me.users} onDone={refreshMe} version={version} />

  const user: User = me.user
  const isAdmin = user.role === 'admin'
  // decision register and request book: admins only, only while the company switch and its area are on
  const bookOn = isAdmin && !!me.firm?.on && !!me.firm.features.find((f) => f.key === 'book')?.enabled
  const bookTab = route.page === 'firm' && route.area === 'company' ? tabFromSub(route.sub) : null
  // flow and capacity: every signed-in person, only while the company switch and the area switch are on
  const flowTab = firm && me.firm?.features.some((f) => f.key === 'flow' && f.enabled) && route.page === 'firm' && route.area === 'company' ? flowTabFromSub(route.sub) : null
  const flowOn = firm && !!me.firm?.features.some((f) => f.key === 'flow' && f.enabled)
  const plansOn = firm && !!me.firm?.features.some((f) => f.key === 'plans' && f.enabled)
  // releases view: only while the company switch and the trains area are on
  const releasesOn = firm && route.page === 'firm' && route.area === 'releases' && !!me.firm?.features.some((f) => f.key === 'trains' && f.enabled)
  const updatesOn = firm && !!me.firm?.features.some((f) => f.key === 'update_watch' && f.enabled)
  const guest = user.role === 'guest'
  // knowledge: the switch decides inside the view (a 404 shows "off"); guests see a short note, never the store
  const knowledgeOn = firm && route.page === 'firm' && route.area === 'knowledge'
  // chat with the Chief: the Chief area switch and the role decide inside the view (404 = off, 403 = guest)
  const chatOn = firm && route.page === 'firm' && route.area === 'chat'
  // the Chief's page is a chat: an opaque header (nothing blurs through it) and no idle update line above the head
  const chiefPage = chatOn && chiefHome
  const sec = me.security?.on ? me.security : undefined
  const deadline = sec ? deadlineMs(sec.enroll_deadline) : null
  const wizardOpen = isAdmin && !user.must_change && (showWizard || (!wizardSeen && wizardDue(me.setup)))
  const closeOnboard = () => { setOnboard(false); setShowHelp(false); localStorage.setItem('aiw_onboarded', '1') }
  const toGallery = () => go({ page: 'gallery' })
  const toHome = () => go({ page: 'home' })
  const openThread = (tid: number) => go({ page: 'thread', tid })
  const view = (
    <>
      {route.page === 'machines' && <Machines isAdmin={isAdmin} />}
      {route.page === 'settings' && <Settings isAdmin={isAdmin} setup={me.setup} onWizard={() => setShowWizard(true)} onChanged={refreshMe} />}
      {route.page === 'gallery' && <Gallery isAdmin={isAdmin} perAccountQuota={firm && !!me.firm?.features.some((f) => f.key === 'quota' && f.enabled)} onOpen={(id) => go({ page: 'project', id })} onOpenThread={openThread} />}
      {route.page === 'project' && <ProjectView id={route.id} isAdmin={isAdmin} onBack={toGallery} onOpenThread={openThread} />}
      {route.page === 'thread' && <ThreadView tid={route.tid} accent={THREAD_ACCENT} isAdmin={isAdmin} onBack={toGallery} />}
      {route.page === 'firm' && route.area === 'company' && route.sub.length === 0 && <Company book={bookOn} flow={flowOn} />}
      {route.page === 'firm' && bookOn && bookTab && <Book tab={bookTab} />}
      {route.page === 'firm' && route.area === 'company' && route.sub.length === 1 && route.sub[0] === 'quota' && <QuotaAccounts isAdmin={isAdmin} />}
      {route.page === 'firm' && route.area === 'reports' && <Reports isAdmin={isAdmin} sub={route.sub} />}
      {plansOn && route.page === 'firm' && route.area === 'plans' && <Plans isAdmin={isAdmin} sub={route.sub} />}
      {releasesOn && <ReleasesView isAdmin={isAdmin} />}
      {updatesOn && route.page === 'firm' && route.area === 'updates' && <Updates isAdmin={isAdmin} sub={route.sub} />}
      {route.page === 'firm' && route.area === 'issues' && <Issues isAdmin={isAdmin} sub={route.sub} />}
      {knowledgeOn && <Knowledge role={user.role} sub={route.sub} />}
      {chatOn && <Chat me={user.name} isAdmin={isAdmin} onOpenMask={() => setShowProviders(true)} />}
      {flowTab === 'flow' && <FirmFlowView />}
      {flowTab === 'capacity' && <FirmCapacityView />}
      {route.page === 'firm' && route.area !== 'reports' && route.area !== 'issues' && route.area !== 'knowledge' && route.area !== 'chat' && !(plansOn && route.area === 'plans') && !(updatesOn && route.area === 'updates') && !releasesOn && !(route.area === 'company' && (route.sub.length === 0 || (bookOn && bookTab) || flowTab || (route.sub.length === 1 && route.sub[0] === 'quota'))) && <FirmPlaceholder area={route.area} />}
    </>
  )
  return (
    <GuestContext.Provider value={guest}>
      <div className={chiefPage ? 'hdr solid' : 'hdr'}>
        <span className="emoji" style={{ fontSize: '1.4rem', cursor: 'pointer' }} onClick={toHome}>🛠️</span>
        <div className="brand" style={{ cursor: 'pointer' }} onClick={toHome}>AIWerkstatt<small>{t('app.tagline')}</small></div>
        <div className="spacer" />
        {guest && <span className="chip guestchip" title={t('guest.chipTitle')} style={{ cursor: 'default' }}>👁️ <span className="gc-long">{t('guest.chip')}</span><span className="gc-short">{t('guest.chipShort')}</span></span>}
        <div className="hdrwide">
          {!guest && <button className="chip" onClick={() => setShowProviders(true)}>⚙️ {t('app.providers')}</button>}
          <button className="chip" onClick={() => setShowUsage(true)}>📊 {t('app.usage')}</button>
          {isAdmin && <button className="chip" onClick={() => setShowUsers(true)}>👥 {t('app.users')}</button>}
          {machinesOn && <a className="chip" href="#/machines" data-hdr="machines">🖥️ {t('machines.link')}</a>}
          {settingsOn && <a className="chip" href="#/settings" data-hdr="settings">🎚️ {t('settings.link')}</a>}
          {!guest && <button className="chip" title={t('app.help')} aria-label={t('app.help')} onClick={() => setShowHelp(true)}>❔</button>}
          <button className="chip" title={t('app.account')} onClick={() => setShowAccount(true)}>{user.emoji} {user.name}</button>
          <LangSwitch />
          {version && <span className="chip muted" title={t('app.runningVersion')}>v{version}</span>}
          <button className="chip" onClick={() => api.logout().then(refreshMe)}>{t('app.signOut')}</button>
        </div>
        <HeaderMenu user={user} version={version} isAdmin={isAdmin} guest={guest}
          onProviders={() => setShowProviders(true)} onUsage={() => setShowUsage(true)} onUsers={() => setShowUsers(true)}
          onMachines={machinesOn ? () => go({ page: 'machines' }) : undefined}
          onSettings={settingsOn ? () => go({ page: 'settings', sub: [] }) : undefined}
          onAccount={() => setShowAccount(true)} onHelp={() => setShowHelp(true)} onSignOut={() => api.logout().then(refreshMe)} />
      </div>
      {isAdmin && <UpdateBanner firm={firm} quiet={chiefPage} />}
      {isAdmin && <RenewBanner key={providersSeen} onRenew={(id) => { setRenewProvider(id); setShowProviders(true) }} />}
      {sec && enrollDue(sec) && (
        <div className="banner warn" role="alert">
          <span>🔐</span>
          <span style={{ flex: 1, minWidth: 0 }}>{deadline !== null ? t('security.enrollDeadline', { when: fmtDateTime(deadline) }) : t('security.enrollMust')}</span>
          <button className="chip" onClick={() => setShowSecurity(true)}>{t('security.enrollNow')}</button>
        </div>
      )}
      <OfflineBanner />
      <AutoReload />
      <LimitBanner />
      {firm ? (
        <div className="shell withnav" data-firm="on">
          <SideNav route={route} firm={firm} admin={isAdmin} guest={guest} />
          <main>{view}</main>
          <BottomNav route={route} admin={isAdmin} guest={guest} />
        </div>
      ) : view}
      {showProviders && !guest && <ProvidersModal renew={renewProvider} isAdmin={isAdmin}
        onClose={() => { setShowProviders(false); setRenewProvider(undefined); setProvidersSeen((n) => n + 1) }} />}
      {showUsage && <UsageModal onClose={() => setShowUsage(false)} />}
      {showUsers && isAdmin && <AdminUsersModal meName={user.name} security={!!sec} onClose={() => setShowUsers(false)} />}
      {showAccount && <ChangePin forced={false} onDone={() => { setShowAccount(false); refreshMe() }} onClose={() => setShowAccount(false)}
        onSecurity={sec ? () => { setShowAccount(false); setShowSecurity(true) } : undefined}
        onData={isAdmin ? () => { setShowAccount(false); go({ page: 'settings', sub: ['data'] }) } : undefined} />}
      {showSecurity && sec && <SecurityModal security={sec} onClose={() => setShowSecurity(false)} onChanged={refreshMe} />}
      {!guest && (onboard || showHelp) && !user.must_change && !wizardOpen && <Onboarding onClose={closeOnboard} firm={firm} />}
      {wizardOpen && <SetupWizard secondFactor={sec ? !!user.second_factor : null} onProviders={() => setShowProviders(true)}
        onSecurity={sec ? () => setShowSecurity(true) : undefined}
        onClose={() => { setShowWizard(false); setWizardSeen(true); setOnboard(false); localStorage.setItem('aiw_onboarded', '1'); refreshMe() }} />}
      {user.must_change && <ChangePin forced onDone={refreshMe} />}
      <ConfirmDialog />
    </GuestContext.Provider>
  )
}
