/**
 * Promise-based store for the "confirm this action" dialog. The request layer (api.ts) asks, the dialog
 * (ConfirmDialog.tsx, mounted once in App) answers: a token to retry with, or null when the user cancels.
 */

export type ConfirmRequest = { purpose: string; method: string; path: string; body: string | undefined }
type Pending = ConfirmRequest & { resolve: (token: string | null) => void }

let queue: Pending[] = []
const listeners = new Set<() => void>()
const emit = () => listeners.forEach((f) => f())

export function requestConfirm(r: ConfirmRequest): Promise<string | null> {
  return new Promise((resolve) => { queue = [...queue, { ...r, resolve }]; emit() })
}
export const currentConfirm = (): Pending | null => queue[0] ?? null
export function answerConfirm(token: string | null): void {
  const p = queue[0]
  if (!p) return
  queue = queue.slice(1)
  p.resolve(token)
  emit()
}
export const subscribeConfirm = (f: () => void): (() => void) => { listeners.add(f); return () => { listeners.delete(f) } }
