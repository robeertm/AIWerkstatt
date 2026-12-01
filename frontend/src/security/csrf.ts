/** Cookie, CSRF and confirmation decisions of the request layer (pure, no DOM). */

export const CSRF_COOKIE = 'aiw_csrf'
export const CSRF_HEADER = 'X-CSRF-Token'
export const CONFIRM_HEADER = 'X-Confirm'

export const isUnsafe = (method: string): boolean => /^(POST|PUT|PATCH|DELETE)$/i.test(method)

/** Value of one cookie out of a `document.cookie` string, or '' when it is absent. */
export function readCookie(cookies: string, name: string): string {
  for (const part of String(cookies || '').split(';')) {
    const i = part.indexOf('=')
    if (i < 0) continue
    if (part.slice(0, i).trim() === name) {
      const v = part.slice(i + 1).trim()
      try { return decodeURIComponent(v) } catch { return v }
    }
  }
  return ''
}

/** Headers the transport adds to a request: CSRF token for unsafe methods, the confirmation token when it has one. */
export function securityHeaders(method: string, cookies: string, confirmToken?: string): Record<string, string> {
  const h: Record<string, string> = {}
  if (isUnsafe(method)) { const c = readCookie(cookies, CSRF_COOKIE); if (c) h[CSRF_HEADER] = c }
  if (confirmToken) h[CONFIRM_HEADER] = confirmToken
  return h
}

export type Step =
  | { kind: 'done' }
  | { kind: 'csrf' }
  | { kind: 'confirm'; purpose: string }

/**
 * What to do with an answer: a 403 `{csrf: true}` refreshes the cookie and retries once; a 403
 * `{confirm_required: true, purpose}` asks the user and retries with the token (once per call, so a
 * refused token cannot loop). Everything else is the answer.
 */
export function nextStep(status: number, body: unknown, done: { csrfRetried: boolean; confirmed: boolean }): Step {
  if (status !== 403 || !body || typeof body !== 'object') return { kind: 'done' }
  const b = body as { csrf?: unknown; confirm_required?: unknown; purpose?: unknown }
  if (b.csrf === true && !done.csrfRetried) return { kind: 'csrf' }
  if (b.confirm_required === true && !done.confirmed) return { kind: 'confirm', purpose: String(b.purpose || '') }
  return { kind: 'done' }
}
