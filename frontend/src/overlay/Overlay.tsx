import { useEffect, useLayoutEffect, useRef, type CSSProperties, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { nameDialog, openOverlay, panelOf, setOverlayClose } from './stack'

type Props = {
  children: ReactNode
  /** Close request (Escape, backdrop tap, swipe down). Missing or `dismissable={false}` = cannot be dismissed. */
  onClose?: () => void
  /** Extra classes on the root (`scrim` is added unless `scrim={false}`), e.g. "hdrsheet", "sheetscrim". */
  className?: string
  /** false: the root is the panel itself (full-screen log); no backdrop, no sheet look. */
  scrim?: boolean
  dismissable?: boolean
  /** Phone: drag the sheet head down to close (default on for dismissable scrims). */
  swipe?: boolean
  style?: CSSProperties
  /** Accessible name when the root is the panel (`scrim={false}`); scrim panels name themselves (see `nameDialog`). */
  label?: string
  /** Root attributes for tests and walk-throughs. */
  data?: Record<string, string>
}

const PHONE = '(max-width: 640px)'
const SWIPE_HEAD_PX = 72      // a drag must start in the head of the sheet (its grabber, title, close button row)
const SWIPE_CLOSE_PX = 90

/**
 * THE overlay: every dialog, sheet and menu of the app goes through it (a test pins that no other `scrim` exists).
 * Rendered into <body>, so no transformed or blurred ancestor can make `position: fixed` relative to a card.
 * The page behind is locked and inert while it is open (overlay/stack.ts); phone widths show it as a bottom sheet
 * with its own scroll area (styles in overlay.css).
 */
export function Overlay({ children, onClose, className = '', scrim = true, dismissable = true, swipe = true, style, label, data }: Props) {
  const root = useRef<HTMLDivElement>(null)
  // taken while rendering, before an autofocus field inside the overlay takes the focus
  const opener = useRef<Element | null>(typeof document === 'undefined' ? null : document.activeElement)
  const closeRef = useRef(onClose)
  closeRef.current = onClose
  const canClose = dismissable && !!onClose
  const close = () => closeRef.current?.()

  useLayoutEffect(() => {
    const el = root.current
    if (!el) return
    nameDialog(panelOf(el))
    return openOverlay(el, { close: canClose ? close : undefined, opener: opener.current })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => { if (root.current) setOverlayClose(root.current, canClose ? close : undefined) })

  // swipe down on the sheet head (phone only); respects reduced motion (no snap-back animation)
  useEffect(() => {
    const el = root.current
    if (!el || !scrim || !swipe || !canClose) return
    const panel = panelOf(el)
    if (panel === el) return
    const mq = window.matchMedia?.(PHONE)
    let y0 = -1, dy = 0
    const start = (e: TouchEvent) => {
      if (!mq?.matches || e.touches.length !== 1) return
      const target = e.target as HTMLElement
      if (target.closest('input,textarea,select,[contenteditable="true"]')) return
      const top = panel.getBoundingClientRect().top
      if (e.touches[0].clientY - top > SWIPE_HEAD_PX || panel.scrollTop > 0) return
      y0 = e.touches[0].clientY; dy = 0
      panel.style.transition = 'none'
    }
    const move = (e: TouchEvent) => {
      if (y0 < 0) return
      dy = Math.max(0, e.touches[0].clientY - y0)
      if (dy > 0) { e.preventDefault(); panel.style.transform = `translateY(${dy}px)` }
    }
    const end = () => {
      if (y0 < 0) return
      y0 = -1
      const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
      panel.style.transition = reduce ? 'none' : 'transform .18s ease'
      if (dy > SWIPE_CLOSE_PX) { close(); return }
      panel.style.transform = ''
    }
    el.addEventListener('touchstart', start, { passive: true })
    el.addEventListener('touchmove', move, { passive: false })
    el.addEventListener('touchend', end)
    el.addEventListener('touchcancel', end)
    return () => {
      el.removeEventListener('touchstart', start)
      el.removeEventListener('touchmove', move)
      el.removeEventListener('touchend', end)
      el.removeEventListener('touchcancel', end)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scrim, swipe, canClose])

  const attrs: Record<string, string> = {}
  for (const [k, v] of Object.entries(data || {})) attrs[`data-${k}`] = v
  return createPortal(
    <div ref={root} className={`${scrim ? 'scrim ' : ''}${className}`.trim()} data-overlay="" data-sheet={scrim ? '' : undefined}
      style={style} {...attrs} {...(scrim ? {} : { role: 'dialog', 'aria-modal': true, 'aria-label': label })}
      onClick={scrim && canClose ? (e) => { if (e.target === e.currentTarget) close() } : undefined}>
      {children}
    </div>,
    document.body,
  )
}
