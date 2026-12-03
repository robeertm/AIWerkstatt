import { useEffect, useState } from 'react'
import { t } from './i18n'
import { activeNavId, navItems, type NavItem, type Route } from './router'

const label = (n: NavItem) => t(`nav.${n.id}`)

/** Desktop: the side bar. Hidden by CSS below 900 px (the bottom bar takes over), so there is one navigation per width. */
export function SideNav({ route, firm, admin, guest = false }: { route: Route; firm: boolean; admin: boolean; guest?: boolean }) {
  const here = activeNavId(route)
  return (
    <nav className="sidenav" aria-label={t('nav.main')} data-nav="side">
      {navItems(firm, admin, guest).map((n) => (
        <a key={n.id} href={n.hash} className={`navitem${here === n.id ? ' here' : ''}`} aria-current={here === n.id ? 'page' : undefined}>
          <span className="navicon" aria-hidden>{n.icon}</span><span>{label(n)}</span>
        </a>
      ))}
    </nav>
  )
}

/** Phone: bottom bar with the first entries and "More" for the rest (a sheet with the same list). */
export function BottomNav({ route, admin, guest = false }: { route: Route; admin: boolean; guest?: boolean }) {
  const [more, setMore] = useState(false)
  const here = activeNavId(route)
  const items = navItems(true, admin, guest)
  const bar = items.filter((n) => n.phone === 'bar')
  const rest = items.filter((n) => n.phone === 'more')
  const restHere = rest.some((n) => n.id === here)
  useEffect(() => { setMore(false) }, [route])
  useEffect(() => {
    if (!more) return
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setMore(false) }
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [more])
  return (
    <>
      <nav className="bottomnav" aria-label={t('nav.main')} data-nav="bottom">
        {bar.map((n) => (
          <a key={n.id} href={n.hash} className={`navtab${here === n.id ? ' here' : ''}`} aria-current={here === n.id ? 'page' : undefined}>
            <span className="navicon" aria-hidden>{n.icon}</span><span className="navlabel">{label(n)}</span>
          </a>
        ))}
        <button type="button" className={`navtab${restHere || more ? ' here' : ''}`} aria-expanded={more} aria-haspopup="dialog" onClick={() => setMore((v) => !v)}>
          <span className="navicon" aria-hidden>⋯</span><span className="navlabel">{t('nav.more')}</span>
        </button>
      </nav>
      {more && (
        <div className="scrim moresheet" onClick={() => setMore(false)}>
          <div className="card modal pad stack fadein" role="dialog" aria-label={t('nav.more')} onClick={(e) => e.stopPropagation()}>
            <div className="between"><b>{t('nav.more')}</b><button className="chip" onClick={() => setMore(false)}>{t('nav.close')}</button></div>
            <div className="stack" style={{ gap: '.25rem' }}>
              {rest.map((n) => (
                <a key={n.id} href={n.hash} className={`navitem${here === n.id ? ' here' : ''}`} aria-current={here === n.id ? 'page' : undefined}>
                  <span className="navicon" aria-hidden>{n.icon}</span><span>{label(n)}</span>
                </a>
              ))}
            </div>
          </div>
        </div>
      )}
    </>
  )
}
