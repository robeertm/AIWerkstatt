/**
 * The visible part of the screen on a phone, as CSS variables on <html> (kept free of React for `node --test`):
 *
 *   --vvh   height of the visual viewport (what is visible above the on-screen keyboard), px
 *   --vvtop how far the browser pushed the page up to show the focused field, px
 *   --kb    the part of the layout viewport the keyboard covers, px (0 without keyboard)
 *   <html data-kb="open|closed">
 *
 * Overlays sit exactly in the visible part (top = --vvtop, bottom = --kb), so the keyboard never hides the field you
 * type in. The focused field is scrolled into view inside its own scroll area once the keyboard has opened.
 */

export type VV = { height: number; offsetTop: number }

/** A keyboard is "open" above this many covered pixels (browser bars that come and go stay below it). */
export const KB_OPEN_PX = 80

export function viewportVars(innerHeight: number, vv: VV | null | undefined): { vvh: number; vvtop: number; kb: number; open: boolean } {
  if (!vv) return { vvh: innerHeight, vvtop: 0, kb: 0, open: false }
  const vvh = Math.max(0, Math.round(vv.height))
  const vvtop = Math.max(0, Math.round(vv.offsetTop))
  const kb = Math.max(0, Math.round(innerHeight - vv.height - vv.offsetTop))
  return { vvh, vvtop, kb, open: kb > KB_OPEN_PX }
}

const TYPING = new Set(['INPUT', 'TEXTAREA', 'SELECT'])

/** Install once (main.tsx). Returns the uninstall function. */
export function installViewport(win: Window): () => void {
  const doc = win.document
  const html = doc.documentElement
  const vv = win.visualViewport
  let last = ''
  const apply = () => {
    const v = viewportVars(win.innerHeight, vv)
    const key = `${v.vvh}/${v.vvtop}/${v.kb}`
    if (key === last) return
    const opened = v.open && html.getAttribute('data-kb') !== 'open'
    last = key
    html.style.setProperty('--vvh', `${v.vvh}px`)
    html.style.setProperty('--vvtop', `${v.vvtop}px`)
    html.style.setProperty('--kb', `${v.kb}px`)
    html.setAttribute('data-kb', v.open ? 'open' : 'closed')
    if (opened) reveal()
  }
  // the focused field inside an overlay (or the chat composer) stays visible when the keyboard opens
  const reveal = () => {
    const el = doc.activeElement as HTMLElement | null
    const box = el?.closest('[data-overlay]')
    if (!el || !box || !TYPING.has(el.tagName)) return
    win.requestAnimationFrame(() => {
      // only the overlay's own scroll area moves (scrollIntoView would also move the locked page behind)
      let sc: HTMLElement | null = el.parentElement
      while (sc && sc !== box.parentElement) {
        const oy = win.getComputedStyle(sc).overflowY
        if ((oy === 'auto' || oy === 'scroll') && sc.scrollHeight > sc.clientHeight) break
        sc = sc.parentElement
      }
      if (!sc || sc === box.parentElement) return
      const r = el.getBoundingClientRect(), s = sc.getBoundingClientRect()
      if (r.bottom > s.bottom - 12) sc.scrollTop += r.bottom - s.bottom + 12
      else if (r.top < s.top + 56) sc.scrollTop -= s.top + 56 - r.top      // 56: room for a sticky sheet head
    })
  }
  const onFocus = () => { if (html.getAttribute('data-kb') === 'open') win.setTimeout(reveal, 50) }
  apply()
  vv?.addEventListener('resize', apply)
  vv?.addEventListener('scroll', apply)
  win.addEventListener('resize', apply)
  doc.addEventListener('focusin', onFocus)
  return () => {
    vv?.removeEventListener('resize', apply)
    vv?.removeEventListener('scroll', apply)
    win.removeEventListener('resize', apply)
    doc.removeEventListener('focusin', onFocus)
  }
}
