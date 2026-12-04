import { useEffect, useSyncExternalStore } from 'react'
import * as api from './api'

// One shared poll for the unread count (the side bar and the bottom bar both show it): it runs while at least one
// component asks for it and stops by itself when the chat is off or forbidden (404 / 403).
const POLL_MS = 15000
let count = 0
let timer: ReturnType<typeof setInterval> | null = null
let users = 0
const listeners = new Set<() => void>()
const emit = () => listeners.forEach((f) => f())
const set = (n: number) => { if (n !== count) { count = n; emit() } }

function tick() {
  api.getChat(0, 1).then((c) => set(c.unread)).catch((e) => {
    if ([403, 404].includes((e as { status?: number }).status ?? 0)) set(0)
  })
}

function start() { if (!timer) { tick(); timer = setInterval(tick, POLL_MS) } }
function stop() { if (timer) { clearInterval(timer); timer = null } set(0) }

/** The number of unread messages and cards of the Chief; 0 while `active` is false. */
export function useChatUnread(active: boolean): number {
  useEffect(() => {
    if (!active) return
    users += 1
    start()
    return () => { users -= 1; if (users <= 0) { users = 0; stop() } }
  }, [active])
  const n = useSyncExternalStore((f) => { listeners.add(f); return () => { listeners.delete(f) } }, () => count)
  return active ? n : 0
}

/** Ask for a fresh count right away (after the chat marked everything as read). */
export const refreshChatUnread = () => { if (timer) tick() }
