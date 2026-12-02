/**
 * Notifier form (view `#/reports`, tab "Notifier"): which fields belong to which saved block, what changed, which
 * credential belongs to which channel. Kept free of React so `node --test frontend/tests/` can pin it.
 * Credentials are never part of the draft: they go through their own entry (api.putNotifySecret) and are never read back.
 */
import type { NotifySecretName, NotifySettings, NotifyView } from './types'

export type Block = 'channel' | 'quiet' | 'delivery' | 'report'
export const BLOCKS: Record<Block, readonly (keyof NotifySettings)[]> = {
  channel: ['channel', 'smtp_host', 'smtp_port', 'smtp_security', 'smtp_user', 'smtp_from', 'smtp_to'],
  quiet: ['quiet_enabled', 'quiet_start', 'quiet_end', 'tz', 'a_breaks_quiet'],
  delivery: ['lang', 'bundle_hours', 'base_url'],
  report: ['report_enabled', 'report_time'],
}
const NUMERIC = new Set<string>(['smtp_port', 'bundle_hours'])

export type Draft = Record<string, string | boolean>

/** The form values of the saved settings: numbers as text (what an input holds), switches as booleans. */
export function toDraft(s: NotifySettings): Draft {
  const d: Draft = {}
  for (const keys of Object.values(BLOCKS)) for (const k of keys) {
    const v = s[k] as unknown
    d[k] = typeof v === 'boolean' ? v : String(v ?? '')
  }
  return d
}

/** What a block would send: only the settings that differ from the saved ones. A number that is not a number is sent as typed (the server says why not). */
export function changes(block: Block, draft: Draft, saved: NotifySettings): Record<string, string | number | boolean> {
  const out: Record<string, string | number | boolean> = {}
  for (const k of BLOCKS[block]) {
    const raw = draft[k]
    const old = saved[k] as unknown
    if (typeof raw === 'boolean') { if (raw !== old) out[k] = raw; continue }
    const text = String(raw ?? '').trim()
    if (NUMERIC.has(k)) {
      const n = Number(text)
      const v = text !== '' && Number.isFinite(n) ? n : text
      if (v !== old) out[k] = v
    } else if (text !== String(old ?? '')) out[k] = text
  }
  return out
}

/** The credential a channel needs through the entry mask (mail: the password, only when a user name is set). */
export function secretsFor(channel: string, smtpUser: string): NotifySecretName[] {
  if (channel === 'webhook') return ['webhook_url']
  if (channel === 'push') return ['push_url']
  if (channel === 'smtp' && smtpUser.trim()) return ['smtp_password']
  return []
}

export type Missing = 'webhook' | 'push' | 'mailFields' | 'mailPassword' | null
/** Why the saved channel cannot send yet (the catalog key is `notify.missing.<id>`), or null. */
export function missingFor(s: NotifySettings, secrets: NotifyView['secrets']): Missing {
  if (s.channel === 'webhook' && !secrets.webhook_url) return 'webhook'
  if (s.channel === 'push' && !secrets.push_url) return 'push'
  if (s.channel === 'smtp') {
    if (!s.smtp_host || !s.smtp_from || !s.smtp_to) return 'mailFields'
    if (s.smtp_user && !secrets.smtp_password) return 'mailPassword'
  }
  return null
}

export const CHANNELS = ['none', 'webhook', 'push', 'smtp'] as const
export const SECURITIES = ['starttls', 'ssl', 'none'] as const
export const LEVELS = ['A', 'B', 'C', 'D'] as const
/** An unknown channel or security (newer server) is shown as the first, never as a raw id. */
export const knownChannel = (c: string): (typeof CHANNELS)[number] => ((CHANNELS as readonly string[]).includes(c) ? (c as (typeof CHANNELS)[number]) : 'none')
export const knownSecurity = (c: string): (typeof SECURITIES)[number] => ((SECURITIES as readonly string[]).includes(c) ? (c as (typeof SECURITIES)[number]) : 'starttls')
