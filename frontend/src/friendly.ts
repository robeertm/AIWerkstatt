/**
 * Plain-language errors. Every failure the UI can show goes through here: a short sentence for
 * what happened and a "What now?" line. Never a status code, JSON, stack text or token fragment.
 * Kept free of React so `node --test frontend/tests/` can pin it. The app is English-only,
 * so this is the single place with error wording.
 *
 * Format of a message: "<what happened>\n<what now>" (ErrMsg in App.tsx renders the two lines).
 */

export type ErrInfo = { status?: number; raw?: string; network?: boolean }

const SEP = '\n'
const msg = (what: string, now: string) => `${what}${SEP}What now? ${now}`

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
  if (info.network) return msg("Can't reach the server.", 'Check your connection and that AIWerkstatt is still running. The page keeps retrying by itself.')
  // GitHub / publishing (the server words these itself; match on its text)
  if (/doesn.t look like a (valid key|github token)|token didn.t work|\(401\)/i.test(raw) && /github|token/i.test(raw))
    return msg("GitHub didn't accept the token. It is missing, expired or has no “repo” permission.", 'Create a new token with the “repo” scope and connect GitHub again (⚙️ Providers → GitHub).')
  if (/rate limit|secondary rate|abuse|\(403\)/i.test(raw) && /github|rate/i.test(raw))
    return msg('GitHub is limiting requests right now (limit reached).', 'Wait a few minutes — up to an hour — and try again. Nothing was lost.')
  if (/GitHub (error|release failed)|Could not create the repository/i.test(raw) && /\((5\d\d)\)|unavailable|timed out/i.test(raw))
    return msg('GitHub is having trouble right now.', 'Try again in a few minutes. Your project is untouched.')
  if (/connect a github account/i.test(raw))
    return msg('No GitHub account is connected.', 'An admin connects one in ⚙️ Providers → GitHub (paste a token with “repo” scope). Then publish again.')
  if (/no files to publish/i.test(raw))
    return msg('This project has nothing to publish yet.', 'Let the agent build something first, then come back.')
  if (/leak scan found/i.test(raw))
    return msg('Publishing stopped: the secret scan found something that must not ship.', 'Open “Scan for secrets”, remove the listed lines (or ask the agent to), and publish again.')
  if (/publish this project to github first/i.test(raw))
    return msg('This project is not on GitHub yet.', 'Publish it first, then tag a release.')
  if (/review runner is off/i.test(raw))
    return msg('The review runner is switched off.', 'Switch it to “probe” or “on” in the review flow, then try again.')
  if (/probe mode/i.test(raw))
    return msg('The review runner is in probe mode and only takes a few orders.', 'Wait for the current probes to finish or switch it to “on”.')
  if (/too many requests/i.test(raw) || s === 429)
    return msg('Too many requests in a short time.', 'Wait a minute and try again.')
  if (s === 401) return msg('You are signed out.', 'Sign in again — nothing you typed is sent twice.')
  if (s === 403) return msg("You don't have permission for this.", 'Ask an admin, or sign in with an account that may do it.')
  if (s === 404) return msg("This doesn't exist (any more).", 'Go back to the overview and open it from there.')
  if (s === 409 && raw && !looksRaw(raw)) return msg(raw.replace(/[.\s]+$/, '') + '.', 'Fix that first, then try again.')
  if (s === 413) return msg('That is too large to send.', 'Use a smaller file or text.')
  if (s === 502 || s === 503 || s === 504) return msg('The server is starting or busy.', 'Wait a few seconds and try again.')
  if (s !== undefined && s >= 500)
    return msg('The server ran into a problem.', 'Wait a moment and try again. If it keeps happening, restart AIWerkstatt and check its log.')
  // A readable sentence written by the server for the user is fine; anything raw is not.
  if (raw && !looksRaw(raw) && raw.length <= 220) return msg(raw.replace(/[.\s]+$/, '') + '.', 'Check your input and try again.')
  return msg('That did not work.', 'Try again. If it keeps happening, reload the page.')
}

/** The text of a task that ended as "failed" — keep the useful sentence, drop payloads and secrets. */
export function explainFailed(text: string): string {
  const raw = scrub(text)
  if (/\b401\b|invalid (x-)?api[- ]key|authentication|unauthori[sz]ed|expired/i.test(raw))
    return msg('The task failed: the AI provider did not accept the key or token.', 'Reconnect the provider in ⚙️ Providers (key missing or expired), then send a follow-up.')
  if (/\b429\b|rate.?limit|usage limit|quota/i.test(raw))
    return msg('The task failed: the AI provider’s usage limit is reached.', 'It resumes by itself after the reset. You can also send a follow-up later.')
  if (/overloaded|\b529\b|\b50\d\b|timed? ?out|unavailable/i.test(raw))
    return msg('The task failed: the AI provider was overloaded or did not answer.', 'Send a follow-up to try again — the work so far is kept.')
  if (!raw.trim() || looksRaw(raw))
    return msg('The task failed.', 'Send a follow-up to continue, or stop it and start again with a clearer first idea.')
  const first = raw.trim().split('\n')[0].slice(0, 240)
  return msg(first.replace(/[.\s]+$/, '') + '.', 'Send a follow-up to continue, or stop it and start again.')
}

/** Split a friendly message into its two lines for display. */
export function parts(m: string): { what: string; now: string } {
  const i = m.indexOf(SEP)
  return i < 0 ? { what: m, now: '' } : { what: m.slice(0, i), now: m.slice(i + 1) }
}

export const OFFLINE = explain({ network: true })
export const EMPTY_PROJECTS = msg('No projects yet.', 'Press “New project”, give it a name and a first idea — the agent starts right away.')
export const RUNNER_STALE = msg('The second test machine has sent no fresh reading.', 'Checks may wait. If it stays stale, make sure that machine is on and reachable; nothing else to do.')
