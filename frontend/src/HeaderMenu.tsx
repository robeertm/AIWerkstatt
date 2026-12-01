import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { t } from './i18n'
import { LangSwitch } from './ui'
import type { User } from './types'

type Props = {
  user: User; version: string; isAdmin: boolean; guest?: boolean
  onProviders: () => void; onUsage: () => void; onUsers: () => void; onAccount: () => void; onHelp: () => void; onSignOut: () => void
}

/** Phone header (the sheet is rendered into <body>: the header's backdrop-filter would otherwise be the containing
 *  block of its position:fixed overlay): only the help symbol and a menu button stay in the bar; everything else sits in this sheet.
 *  Wide screens keep the full row of buttons (CSS: `.hdrwide` / `.hdrphone`). */
export function HeaderMenu({ user, version, isAdmin, guest = false, onProviders, onUsage, onUsers, onAccount, onHelp, onSignOut }: Props) {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!open) return
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [open])
  const pick = (fn: () => void) => () => { setOpen(false); fn() }
  return (
    <div className="hdrphone">
      {!guest && <button type="button" className="chip hdricon" title={t('app.help')} aria-label={t('app.help')} onClick={onHelp}>❔</button>}
      <button type="button" className="chip hdricon" data-hdr="menu" aria-label={t('app.menu')} aria-haspopup="dialog" aria-expanded={open}
        onClick={() => setOpen((v) => !v)}>☰</button>
      {open && createPortal(
        <div className="scrim hdrsheet" onClick={() => setOpen(false)}>
          <div className="card modal pad stack fadein" role="dialog" aria-label={t('app.menu')} onClick={(e) => e.stopPropagation()}>
            <div className="between"><b>{t('app.menu')}</b><button type="button" className="chip" onClick={() => setOpen(false)}>{t('nav.close')}</button></div>
            <div className="stack" style={{ gap: '.25rem' }}>
              <button type="button" className="navitem menuitem" onClick={pick(onAccount)} title={t('app.account')}>
                <span className="navicon" aria-hidden>{user.emoji}</span><span>{user.name}</span>
              </button>
              {!guest && <button type="button" className="navitem menuitem" onClick={pick(onProviders)}><span className="navicon" aria-hidden>⚙️</span><span>{t('app.providers')}</span></button>}
              <button type="button" className="navitem menuitem" onClick={pick(onUsage)}><span className="navicon" aria-hidden>📊</span><span>{t('app.usage')}</span></button>
              {isAdmin && <button type="button" className="navitem menuitem" onClick={pick(onUsers)}><span className="navicon" aria-hidden>👥</span><span>{t('app.users')}</span></button>}
              <div className="navitem menuitem menurow"><span className="navicon" aria-hidden>🌐</span><span>{t('lang.label')}</span><span className="spacer" /><LangSwitch /></div>
              <button type="button" className="navitem menuitem" onClick={pick(onSignOut)}><span className="navicon" aria-hidden>↩︎</span><span>{t('app.signOut')}</span></button>
            </div>
            {version && <p className="muted menuversion" title={t('app.runningVersion')}>{t('app.runningVersion')} v{version}</p>}
          </div>
        </div>,
        document.body,
      )}
    </div>
  )
}
