/** Small pure helpers around the `security` block of GET /api/me and the user's role. */

export type SecurityState = {
  on: boolean
  csrf?: boolean
  role?: string
  password_set?: boolean
  factors?: { totp?: boolean | { on?: boolean }; passkeys?: number | unknown[]; recovery_left?: number }
  must_enroll?: boolean
  enroll_deadline?: string | number | null
  passkey_possible?: boolean
  require_admin_2fa?: boolean
}

export const isGuestRole = (role: string | undefined | null): boolean => role === 'guest'

/** The deadline as milliseconds: ISO text, seconds or milliseconds since 1970; null when there is none. */
export function deadlineMs(v: string | number | null | undefined): number | null {
  if (v === null || v === undefined || v === '') return null
  if (typeof v === 'number') return v < 1e12 ? v * 1000 : v
  const n = Date.parse(v)
  return Number.isNaN(n) ? null : n
}

/** True when the banner "add a second factor" is due. */
export const enrollDue = (s: SecurityState | undefined | null): boolean =>
  !!s && !!s.on && (!!s.must_enroll || deadlineMs(s.enroll_deadline) !== null)

export const totpOn = (s: SecurityState | undefined | null): boolean => {
  const x = s?.factors?.totp
  return typeof x === 'object' && x !== null ? !!x.on : !!x
}

/** `1234567890abcdef` -> `1234 5678 90ab cdef`. */
export const groupSecret = (s: string): string => String(s || '').replace(/\s+/g, '').replace(/(.{4})/g, '$1 ').trim()

export const PASSWORD_MIN = 10
export const PASSWORD_MAX = 128
