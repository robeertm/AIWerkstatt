import { useSyncExternalStore } from 'react'
import { getLang, subscribeLang } from './core'

export * from './catalogs'

/** Re-renders the calling component when the language changes. Call it once near the root of a tree. */
export function useLang() { return useSyncExternalStore(subscribeLang, getLang) }
