import { useEffect, useState } from 'react'
import { focusInField, hasDraft, loopGuard, reloadAllowed } from '../updateReload'
import { t } from '../i18n'


// ---------- Self-reload after an update ----------
// A new build is detected without any backend support: Vite hashes the bundle (`index-<hash>.js`), so a
// freshly fetched index.html that names a different bundle means a new version is live. The page then
// reloads itself — but never over an unsent draft, a focused field or a running write — and shows a
// banner only as a fallback when it could not reload for a while.
export const BUNDLE_RE = /index-([A-Za-z0-9_-]+)\.js/
export const RELOAD_POLL_MS = 60000
export const RELOAD_CHECK_MS = 3000
export const RELOAD_BANNER_MS = 45000
export const watch = { lastInput: Date.now(), writes: 0, installed: false }
export function installWatch() {
  if (watch.installed) return
  watch.installed = true
  const touch = () => { watch.lastInput = Date.now() }
  for (const ev of ['pointerdown', 'keydown', 'touchstart', 'wheel', 'scroll', 'input'])
    window.addEventListener(ev, touch, { capture: true, passive: true })
  // Every non-GET request (sending a task, an upload) counts until it has finished.
  const orig = window.fetch.bind(window)
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const m = (init?.method || (input instanceof Request ? input.method : 'GET')).toUpperCase()
    if (m === 'GET' || m === 'HEAD') return orig(input, init)
    watch.writes++
    return orig(input, init).finally(() => { watch.writes = Math.max(0, watch.writes - 1) })
  }
}
export function pageState() {
  return {
    visible: document.visibilityState === 'visible',
    idleMs: Date.now() - watch.lastInput,
    focusInField: focusInField(document as never),
    draft: hasDraft(document as never),
    pendingWrites: watch.writes,
  }
}
export function AutoReload() {
  const [next, setNext] = useState<string | null>(null)   // hash of the new bundle
  const [banner, setBanner] = useState(false)
  // 1) detect a new version: every 60 s and right when the tab becomes visible again
  useEffect(() => {
    installWatch()
    let own: string | null = null
    for (const s of Array.from(document.querySelectorAll('script[src]'))) {
      const m = (s as HTMLScriptElement).src.match(BUNDLE_RE)
      if (m) { own = m[1]; break }
    }
    if (!own) return                      // dev server etc. → nothing to compare
    let alive = true, found = false
    let timer: number
    const check = async () => {
      if (found) return
      try {
        const html = await fetch(`/?_v=${Date.now()}`, { cache: 'no-store' }).then((r) => r.text())
        const m = html.match(BUNDLE_RE)
        if (alive && m && m[1] !== own) { found = true; setNext(m[1]) }
      } catch { /* offline or restarting → try again next time */ }
    }
    const tick = () => { check().finally(() => { if (alive && !found) timer = window.setTimeout(tick, RELOAD_POLL_MS) }) }
    timer = window.setTimeout(tick, RELOAD_POLL_MS)
    const vis = () => { if (document.visibilityState === 'visible') check() }
    document.addEventListener('visibilitychange', vis)
    return () => { alive = false; clearTimeout(timer); document.removeEventListener('visibilitychange', vis) }
  }, [])
  // 2) new version found → reload as soon as it is safe; otherwise fall back to the banner
  useEffect(() => {
    if (!next) return
    if (loopGuard(sessionStorage, next)) { setBanner(true); return }   // this version was already tried once
    const go = (immediate: boolean) => {
      if (!reloadAllowed(pageState(), { immediate })) return
      try { sessionStorage.setItem('aiw_autoreload', next) } catch { /* private mode → fine */ }
      location.reload()
    }
    go(false)
    const iv = window.setInterval(() => go(false), RELOAD_CHECK_MS)
    const vis = () => go(true)            // to the background or back: at once, if there is no draft
    document.addEventListener('visibilitychange', vis)
    const bt = window.setTimeout(() => setBanner(true), RELOAD_BANNER_MS)
    return () => { clearInterval(iv); clearTimeout(bt); document.removeEventListener('visibilitychange', vis) }
  }, [next])
  if (!next || !banner) return null
  return (
    <div className="banner info">
      <span>✨ {t('reload.available')}</span>
      <button className="btn primary" style={{ padding: '.3rem .8rem' }} onClick={() => {
        if (hasDraft(document as never) && !window.confirm(t('reload.confirm'))) return
        location.reload()
      }}>🔄 {t('reload.reload')}</button>
    </div>
  )
}

