/**
 * Plain-language errors. Every failure the UI can show goes through here: a short sentence for
 * what happened and a "What now?" line. Never a status code, JSON, stack text or token fragment.
 * Kept free of React so `node --test frontend/tests/` can pin it. The wording lives in the catalogs
 * (`err.*` in i18n/en.json and de.json); this file only picks which message fits.
 *
 * Format of a message: "<what happened>\n<what now>" (ErrMsg in App.tsx renders the two lines).
 */

export type ErrInfo = { status?: number; raw?: string; needLogin?: boolean; network?: boolean; cancelled?: boolean; confirm?: 'failed' | 'expired' }

import { t } from './i18n/core.ts'

const SEP = '\n'

/** "<what happened>\nWhat now? <what to do>" from a catalog entry pair `<id>.what` / `<id>.now`. */
const msg = (id: string) => `${t(id + '.what')}${SEP}${t('err.whatNow', { text: t(id + '.now') })}` // i18n-ok: id is always a literal "err.<id>" below, the checker follows it
/** Same, but the first line is a sentence the server (or the task) wrote itself; only the second line is ours. */
const msgRaw = (what: string, nowKey: string) => `${what}${SEP}${t('err.whatNow', { text: t(nowKey) })}` // i18n-ok: nowKey is a literal at every call

// Token-like strings and raw payloads must never reach the screen.
const SECRET = /\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,}|sk-[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{12,}|xox[a-z]-[A-Za-z0-9-]{8,})\b|Bearer\s+\S+/g

export function scrub(text: string): string {
  return String(text || '').replace(SECRET, '…')
}

const looksRaw = (s: string) => /^\s*[{[<]/.test(s) || /\bTraceback\b|\bat \S+\(.*:\d+:\d+\)/.test(s) || /^\d{3}$/.test(s.trim())

/** Turn a failed request (status + server text, or a network failure) into a friendly message. */
export function explain(info: ErrInfo): string {
  const raw = scrub(info.raw || '')
  const s = info.status
  if (info.network) return msg('err.network')
  if (info.cancelled) return msg('err.cancelled')
  // the "Confirm it's you" dialog (403 with a flag): a wrong PIN or code is not a missing permission
  if (info.confirm === 'failed') return msg('err.confirmWrong')
  if (info.confirm === 'expired') return msg('err.confirmExpired')
  // GitHub / publishing (the server words these itself; match on its text)
  if (/doesn.t look like a (valid key|github token)|token didn.t work|\(401\)/i.test(raw) && /github|token/i.test(raw))
    return msg('err.githubToken')
  if (/rate limit|secondary rate|abuse|\(403\)/i.test(raw) && /github|rate/i.test(raw))
    return msg('err.githubRate')
  if (/GitHub (error|release failed)|Could not create the repository/i.test(raw) && /\((5\d\d)\)|unavailable|timed out/i.test(raw))
    return msg('err.githubDown')
  if (/connect a github account/i.test(raw))
    return msg('err.githubNone')
  if (/no files to publish/i.test(raw))
    return msg('err.nothingPublish')
  if (/secret key|stored secrets|cannot be decrypted|package 'cryptography'/i.test(raw) && (s === 503 || !s))
    return msg('err.secretKey')
  if (/leak scan found/i.test(raw))
    return msg('err.leakScan')
  if (/publish this project to github first/i.test(raw))
    return msg('err.notOnGithub')
  if (/review runner is off/i.test(raw))
    return msg('err.runnerOff')
  if (/probe mode/i.test(raw))
    return msg('err.probeMode')
  if (/too many requests/i.test(raw) || s === 429)
    return msg('err.tooMany')
  // 401 with a reason from the sign-in routes (wrong name/PIN, wrong second code) is not a lapsed session; only need_login is.
  if (s === 401) return !info.needLogin && raw && !/^please sign in\.?$/i.test(raw.trim()) ? msg('err.wrongCode') : msg('err.signedOut')
  if (s === 403) return msg('err.forbidden')
  if (s === 404) return msg('err.notFound')
  if (s === 409 && raw && !looksRaw(raw)) return msgRaw(raw.replace(/[.\s]+$/, '') + '.', 'err.serverSentence.now')
  if (s === 413) return msg('err.tooLarge')
  if (s === 502 || s === 503 || s === 504) return msg('err.serverBusy')
  if (s !== undefined && s >= 500)
    return msg('err.serverProblem')
  // A readable sentence written by the server for the user is fine; anything raw is not.
  if (raw && !looksRaw(raw) && raw.length <= 220) return msgRaw(raw.replace(/[.\s]+$/, '') + '.', 'err.checkInput.now')
  return msg('err.generic')
}

/** The text of a task that ended as "failed" — keep the useful sentence, drop payloads and secrets. */
export function explainFailed(text: string): string {
  const raw = scrub(text)
  if (/\b401\b|invalid (x-)?api[- ]key|authentication|unauthori[sz]ed|expired/i.test(raw))
    return msg('err.taskAuth')
  if (/\b429\b|rate.?limit|usage limit|quota/i.test(raw))
    return msg('err.taskLimit')
  if (/overloaded|\b529\b|\b50\d\b|timed? ?out|unavailable/i.test(raw))
    return msg('err.taskOverload')
  if (!raw.trim() || looksRaw(raw))
    return msg('err.taskPlain')
  const first = raw.trim().split('\n')[0].slice(0, 240)
  return msgRaw(first.replace(/[.\s]+$/, '') + '.', 'err.failedFirst.now')
}

/** Split a friendly message into its two lines for display. */
export function parts(m: string): { what: string; now: string } {
  const i = m.indexOf(SEP)
  return i < 0 ? { what: m, now: '' } : { what: m.slice(0, i), now: m.slice(i + 1) }
}

export const offlineText = () => explain({ network: true })
export const emptyProjectsText = (guest = false) => (guest ? msg('err.emptyProjectsGuest') : msg('err.emptyProjects'))
export const runnerStaleText = () => msg('err.runnerStale')
