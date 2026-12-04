/**
 * One stack for every overlay (dialog, sheet, menu, full-screen log). Kept free of React so `node --test` can pin it.
 *
 * While at least one overlay is open:
 *  - the page behind does not scroll (iOS too): <html> gets `overflow: hidden`, <body> becomes `position: fixed` with
 *    `top: -<scroll position>`, so the picture behind does not jump and sticky bars stay where they were; closing the
 *    last overlay gives the window its scroll position back;
 *  - everything behind the top overlay is `inert` (no taps, no focus, hidden from screen readers);
 *  - focus moves into the top overlay, Tab stays inside it, Escape closes it (when it may be closed), and closing
 *    gives the focus back to the element that opened it.
 *
 * Overlays are mounted as direct children of <body> (see Overlay.tsx), so "behind" means every other child of <body>.
 */

export type OverlayOptions = {
  /** Called by Escape (and swipe/backdrop in Overlay.tsx). Missing = the overlay cannot be dismissed (forced dialogs). */
  close?: () => void
  /** Element to focus first; default: an element with [data-autofocus], else the panel itself. */
  initialFocus?: HTMLElement | null
  /** The element that opened the overlay, taken before the overlay rendered (an autofocus field would hide it). */
  opener?: Element | null
}

type Entry = { el: HTMLElement; close?: () => void; opener: Element | null }

const stack: Entry[] = []
const inerted = new Set<Element>()
const BODY_PROPS = ['position', 'top', 'left', 'right', 'width', 'padding-right'] as const
let saved: { y: number; x: number; body: Record<string, [string, string]>; html: [string, string] } | null = null
let listening = false
// the last element that had the focus outside every overlay (WebKit does not focus a tapped button, so the opener is
// often not the active element; the field or button the person used last is the best place to come back to)
let lastOutside: Element | null = null
let tracking = false

/** Start remembering the last focused element outside overlays (idempotent; called by the first openOverlay). */
export function trackFocus(doc: Document): void {
  if (tracking) return
  tracking = true
  doc.addEventListener('focusin', (e) => {
    const t = e.target as Element | null
    if (t && t !== doc.body && typeof t.closest === 'function' && !t.closest('[data-overlay]')) lastOutside = t
  }, true)
  doc.addEventListener('pointerdown', (e) => {
    const t = e.target as Element | null
    const btn = t && typeof t.closest === 'function' ? t.closest('button,a[href],[role=button],input,select,textarea') : null
    if (btn && !btn.closest('[data-overlay]')) lastOutside = btn
  }, true)
}

const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]):not([type=hidden]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"]),[contenteditable="true"]'

/** Number of open overlays (for tests and for code that must not act while one is open). */
export const openCount = (): number => stack.length

/** The top overlay element, or null. */
export const topOverlay = (): HTMLElement | null => (stack.length ? stack[stack.length - 1].el : null)

/** The panel of an overlay: the first element child of a scrim, else the overlay itself. */
export function panelOf(el: HTMLElement): HTMLElement {
  const first = el.firstElementChild as HTMLElement | null
  return el.classList.contains('scrim') && first ? first : el
}

let ids = 0

/**
 * Every panel is a modal dialog for assistive technology: role, aria-modal and a name. A panel without its own name
 * is named by its first heading (the bold title in the head row), so no dialog has to remember it.
 */
export function nameDialog(panel: HTMLElement): void {
  if (!panel.getAttribute('role')) panel.setAttribute('role', 'dialog')
  if (!panel.hasAttribute('aria-modal')) panel.setAttribute('aria-modal', 'true')
  if (panel.hasAttribute('aria-label') || panel.hasAttribute('aria-labelledby')) return
  const head = panel.querySelector<HTMLElement>('h1,h2,h3,b,strong')
  if (!head) return
  if (!head.id) head.id = `ovl-title-${++ids}`
  panel.setAttribute('aria-labelledby', head.id)
}

/** Lock the page scroll. The current position stays visible: body is fixed and scrolled by the same amount. */
export function lockScroll(win: Window): void {
  if (saved) return
  const doc = win.document
  const body = doc.body
  const html = doc.documentElement
  const y = win.scrollY || html.scrollTop || 0
  const x = win.scrollX || 0
  const bar = Math.max(0, win.innerWidth - html.clientWidth)     // a desktop scroll bar disappears: keep the width
  // remember single properties (not the style attribute: viewport.ts keeps its variables on <html> meanwhile)
  const keep = (st: CSSStyleDeclaration, k: string): [string, string] => [st.getPropertyValue?.(k) ?? '', st.getPropertyPriority?.(k) ?? '']
  saved = { y, x, body: Object.fromEntries(BODY_PROPS.map((k) => [k, keep(body.style, k)])), html: keep(html.style, 'overflow') }
  html.style.overflow = 'hidden'
  const s = body.style
  // body itself does not scroll (its own scroll range would cut the position off); the viewport stays the scroll
  // port of sticky bars, so a sticky header stays where it is
  s.position = 'fixed'
  s.top = `${-y}px`; s.left = `${-x}px`; s.right = '0'
  s.width = '100%'
  if (bar > 0) s.paddingRight = `${bar}px`
  html.setAttribute('data-scroll-locked', '')
}

/** Undo `lockScroll` and give the window its scroll position back (in the same task: no visible jump). */
export function unlockScroll(win: Window): void {
  if (!saved) return
  const doc = win.document
  const { y, x, body, html } = saved
  saved = null
  const put = (st: CSSStyleDeclaration, k: string, [v, prio]: [string, string]) => {
    if (typeof st.setProperty !== 'function') { (st as unknown as Record<string, string>)[k] = v; return }
    if (v) st.setProperty(k, v, prio); else st.removeProperty(k)
  }
  for (const k of BODY_PROPS) put(doc.body.style, k, body[k])
  put(doc.documentElement.style, 'overflow', html)
  if (!doc.body.getAttribute('style')) doc.body.removeAttribute('style')
  if (!doc.documentElement.getAttribute('style')) doc.documentElement.removeAttribute('style')
  doc.documentElement.removeAttribute('data-scroll-locked')
  win.scrollTo(x, y)
  // some engines clamp the first scroll while the layout is still the locked one: check once more on the next frame
  win.requestAnimationFrame?.(() => { if (Math.abs((win.scrollY || 0) - y) > 1) win.scrollTo(x, y) })
}

/** Make everything behind the top overlay inert; only elements this module made inert are touched again. */
export function applyInert(doc: Document): void {
  for (const el of inerted) el.removeAttribute('inert')
  inerted.clear()
  const top = topOverlay()
  if (!top) return
  for (const child of Array.from(doc.body.children)) {
    if (child === top || child.contains(top) || child.hasAttribute('inert')) continue
    if (child.tagName === 'SCRIPT' || child.tagName === 'STYLE') continue
    child.setAttribute('inert', '')
    inerted.add(child)
  }
}

function focusables(el: HTMLElement): HTMLElement[] {
  return Array.from(el.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((n) => !n.closest('[inert]') && n.getClientRects().length > 0)
}

function focusInto(entry: Entry, initial?: HTMLElement | null): void {
  const doc = entry.el.ownerDocument
  if (!initial && doc.activeElement && doc.activeElement !== entry.el && entry.el.contains(doc.activeElement)) return   // autofocus field: keep it
  const panel = panelOf(entry.el)
  const target = initial || entry.el.querySelector<HTMLElement>('[data-autofocus]') || panel
  if (target === panel && !panel.hasAttribute('tabindex')) panel.setAttribute('tabindex', '-1')
  try { target.focus({ preventScroll: true }) } catch { /* old engines: focus without options */ target.focus() }
}

function onKey(e: KeyboardEvent): void {
  const top = stack[stack.length - 1]
  if (!top) return
  if (e.key === 'Escape') {
    if (!top.close) return
    e.preventDefault(); e.stopPropagation()
    top.close()
    return
  }
  if (e.key !== 'Tab') return
  const items = focusables(top.el)
  const doc = top.el.ownerDocument
  if (!items.length) { e.preventDefault(); focusInto(top); return }
  const first = items[0], last = items[items.length - 1]
  const active = doc.activeElement
  const inside = !!active && top.el.contains(active)
  if (e.shiftKey && (active === first || !inside)) { e.preventDefault(); last.focus() }
  else if (!e.shiftKey && (active === last || !inside)) { e.preventDefault(); first.focus() }
}

/**
 * Register an open overlay. Returns the function that unregisters it (call it when the overlay unmounts).
 * The first overlay locks the page, the last one to close unlocks it.
 */
export function openOverlay(el: HTMLElement, opts: OverlayOptions = {}): () => void {
  const doc = el.ownerDocument
  const win = doc.defaultView as Window
  // the opener taken while rendering; gone already (a menu item of a sheet that just closed): the element that has
  // the focus now (the closed sheet gave it back to its own opener, e.g. the menu button)
  const usable = (n: Element | null | undefined): n is Element => !!n && n !== doc.body && n.isConnected !== false && !el.contains(n)
  const opener = [opts.opener, doc.activeElement, lastOutside].find(usable) || null
  const entry: Entry = { el, close: opts.close, opener }
  trackFocus(doc)
  if (!stack.length) lockScroll(win)
  stack.push(entry)
  applyInert(doc)
  if (!listening) { doc.addEventListener('keydown', onKey, true); listening = true }
  focusInto(entry, opts.initialFocus)
  let done = false
  return () => {
    if (done) return
    done = true
    const i = stack.indexOf(entry)
    if (i >= 0) stack.splice(i, 1)
    const wasTop = i === stack.length
    applyInert(doc)
    if (!stack.length) {
      unlockScroll(win)
      if (listening) { doc.removeEventListener('keydown', onKey, true); listening = false }
    }
    if (!wasTop) return
    const back = entry.opener as HTMLElement | null
    if (back && back.isConnected && !back.closest('[inert]') && typeof back.focus === 'function') {
      try { back.focus({ preventScroll: true }) } catch { back.focus() }
    } else if (stack.length) focusInto(stack[stack.length - 1])
  }
}

/** Update the close callback of a registered overlay (the latest props win). */
export function setOverlayClose(el: HTMLElement, close?: () => void): void {
  const e = stack.find((x) => x.el === el)
  if (e) e.close = close
}
