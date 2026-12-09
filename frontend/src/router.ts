/**
 * Small hash router, no dependency. Kept free of React so `node --test frontend/tests/` can pin it.
 *
 *   #/  (empty hash)     home: the Chief (its chat with the live work) while the company and its Chief are on,
 *                        else the projects (docs/chief-central.md)
 *   #/gallery            the projects
 *   #/project/<id>       one project
 *   #/thread/<id>        one task
 *   #/settings           company settings (switch page, setup wizard); admins, also while the company is off
 *   #/machines           your own computers (remote machines); admins, also while the company is off
 *   #/company  #/chat  #/knowledge  #/plans  #/issues  #/releases  #/updates  #/reports   firm areas
 *                        (optional sub paths such as #/company/flow); shown only with AIWERKSTATT_FIRM=on
 */

export const FIRM_AREAS = ['company', 'chat', 'knowledge', 'plans', 'issues', 'releases', 'updates', 'reports'] as const
export type FirmArea = typeof FIRM_AREAS[number]

export type Route =
  | { page: 'home' }
  | { page: 'gallery' }
  | { page: 'project'; id: string }
  | { page: 'thread'; tid: number }
  | { page: 'firm'; area: FirmArea; sub: string[] }
  | { page: 'settings'; sub: string[] }       // company settings: the switch page and the way back into the wizard (admins)
  | { page: 'machines' }                       // remote machines (admins)
  | { page: 'unknown'; hash: string }

export const GALLERY: Route = { page: 'gallery' }
export const HOME: Route = { page: 'home' }
export const CHIEF_HOME: Route = { page: 'firm', area: 'chat', sub: [] }

const isArea = (s: string): s is FirmArea => (FIRM_AREAS as readonly string[]).includes(s)

function decode(s: string): string | null {
  try { return decodeURIComponent(s) } catch { return null }
}

/** `location.hash` (with or without the leading "#") to a route. Anything unknown is `unknown`, never a crash. */
export function parseRoute(hash: string): Route {
  const raw = String(hash || '').replace(/^#/, '').split('?')[0]
  const parts = raw.split('/').filter(Boolean).map(decode)
  if (parts.some((p) => p === null)) return { page: 'unknown', hash: String(hash) }
  const seg = parts as string[]
  if (seg.length === 0) return HOME
  if (seg.length === 1 && seg[0] === 'gallery') return GALLERY
  if (seg[0] === 'project' && seg.length === 2 && seg[1]) return { page: 'project', id: seg[1] }
  if (seg[0] === 'thread' && seg.length === 2 && /^\d+$/.test(seg[1])) return { page: 'thread', tid: Number(seg[1]) }
  if (seg[0] === 'settings') return { page: 'settings', sub: seg.slice(1) }
  if (seg.length === 1 && seg[0] === 'machines') return { page: 'machines' }
  if (isArea(seg[0])) return { page: 'firm', area: seg[0], sub: seg.slice(1) }
  return { page: 'unknown', hash: String(hash) }
}

/** The hash for a route (with "#"). Inverse of `parseRoute` for every known route. */
export function formatRoute(r: Route): string {
  switch (r.page) {
    case 'home': return '#/'
    case 'gallery': return '#/gallery'
    case 'project': return `#/project/${encodeURIComponent(r.id)}`
    case 'thread': return `#/thread/${r.tid}`
    case 'firm': return '#/' + [r.area, ...r.sub.map(encodeURIComponent)].join('/')
    case 'settings': return '#/' + ['settings', ...r.sub.map(encodeURIComponent)].join('/')
    case 'machines': return '#/machines'
    default: return '#/gallery'
  }
}

/**
 * Without the firm switch a firm route is not available: the page shows the gallery instead. The home (empty hash) is
 * the Chief while `chiefHome` is true (company on, Chief area on, not a guest), else the gallery.
 */
export function visibleRoute(r: Route, firm: boolean, chiefHome = false, settings = false, machines = false): Route {
  if (r.page === 'machines') return machines ? r : GALLERY       // admins, also while the company is off
  if (r.page === 'settings') return settings ? r : GALLERY       // reachable while the company is off (it switches it on)
  if (r.page === 'home') return firm && chiefHome ? CHIEF_HOME : GALLERY
  if (r.page === 'firm' && !firm) return GALLERY
  if (r.page === 'unknown') return GALLERY
  return r
}

/** Which navigation entry is "here"? One rule for sidebar, bottom bar and More sheet. */
export function activeNavId(r: Route): string {
  if (r.page === 'firm') return r.area
  if (r.page === 'machines') return 'machines'      // no navigation entry: the page is opened from the header
  if (r.page === 'settings') return 'settings'      // no navigation entry: the page is opened from the header
  return 'gallery'     // gallery, project and thread all belong to "Projects"
}

export type NavItem = { id: 'gallery' | FirmArea; icon: string; hash: string; phone: 'bar' | 'more' }

/**
 * THE navigation list: sidebar, bottom bar and More sheet are all drawn from it (same targets, same order).
 * `phone: 'bar'` entries sit in the bottom bar, the rest behind "More". Labels come from the catalog `nav.<id>`.
 */
export const NAV: NavItem[] = [
  { id: 'chat', icon: '🧑‍✈️', hash: '#/chat', phone: 'bar' },      // the Chief: the one entry point, first everywhere
  { id: 'gallery', icon: '🗂️', hash: '#/gallery', phone: 'bar' },
  { id: 'company', icon: '🏢', hash: '#/company', phone: 'bar' },
  { id: 'knowledge', icon: '📚', hash: '#/knowledge', phone: 'more' },
  { id: 'plans', icon: '🗓️', hash: '#/plans', phone: 'more' },
  { id: 'issues', icon: '🐞', hash: '#/issues', phone: 'more' },
  { id: 'releases', icon: '🚀', hash: '#/releases', phone: 'more' },
  { id: 'updates', icon: '🔄', hash: '#/updates', phone: 'more' },
  { id: 'reports', icon: '🌙', hash: '#/reports', phone: 'more' },
]

/** Areas only an admin sees in the navigation (reports and notifier settings, the issue watch; the API answers 403 to anyone else). */
export const ADMIN_AREAS: readonly FirmArea[] = ['reports', 'issues']

/** Areas a guest does not see at all (knowledge and chat: the API answers 403 to guests). */
export const NO_GUEST_AREAS: readonly FirmArea[] = ['knowledge', 'chat']

/** The entries to draw: with the firm switch off only "Projects" exists (and the navigation is not drawn at all). */
export function navItems(firm: boolean, admin = true, guest = false): NavItem[] {
  return (firm ? NAV : NAV.filter((n) => n.id === 'gallery'))
    .filter((n) => admin || !(ADMIN_AREAS as readonly string[]).includes(n.id))
    .filter((n) => !guest || !(NO_GUEST_AREAS as readonly string[]).includes(n.id))
}
