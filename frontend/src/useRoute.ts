import { useEffect, useState } from 'react'
import { parseRoute, formatRoute, type Route } from './router'

/** The current route, following `hashchange` (browser back/forward work). */
export function useRoute(): Route {
  const [r, setR] = useState<Route>(() => parseRoute(location.hash))
  useEffect(() => {
    const on = () => setR(parseRoute(location.hash))
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return r
}

export function go(r: Route): void {
  const h = formatRoute(r)
  if (location.hash !== h) location.hash = h
}
