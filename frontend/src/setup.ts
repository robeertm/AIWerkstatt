/**
 * Pure logic of the setup wizard and the switch page (entry E1, docs/firm-setup.md). No React, so `node --test` pins it.
 */
import type { SetupAccount, SetupMode, SetupState, SwitchPage, SwitchRow } from './types'

export const MODES: SetupMode[] = ['off', 'simple', 'full']

export type StepId = 'welcome' | 'providers' | 'mode' | 'quota' | 'optional' | 'summary'

/** The steps for a chosen mode: the budget step only when the company is on, the optional forge and notifier step only
 *  in "full" (the issue watch and the notifier are off in the other modes), the summary always last. */
export function stepsFor(mode: SetupMode | null): StepId[] {
  const steps: StepId[] = ['welcome', 'providers', 'mode']
  if (mode && mode !== 'off') steps.push('quota')
  if (mode === 'full') steps.push('optional')
  steps.push('summary')
  return steps
}

/** Watchers that stay off in "simple" (mirror of `firm.setup.WATCHERS`). */
export const WATCHERS = ['issues', 'update_watch', 'trains', 'notify'] as const

/** Only a key billed per token has a budget; plans report their own percent and local models have none. */
export const budgetable = (a: SetupAccount): boolean => a.kind === 'api_key'

export type Budget = { tokens?: number | null; window?: string }

/** The text of a budget field: empty = leave as it is, digits (spaces, commas and dots as group marks) = tokens, else `bad`. */
export function parseBudget(raw: string): number | undefined | 'bad' {
  const s = raw.trim().replace(/[\s,._']/g, '')
  if (!s) return undefined
  if (!/^\d{1,13}$/.test(s)) return 'bad'
  const n = Number(s)
  return n >= 1 && n <= 1e12 ? n : 'bad'
}

/** Body for POST /api/setup/apply. Refuses nothing itself: the answer of the server stays the judge. */
export function applyBody(mode: SetupMode, demo: boolean, lang: string, budgets: Record<string, Budget>) {
  const out: { mode: SetupMode; demo?: boolean; lang?: string; budgets?: Record<string, { budget_tokens?: number | null; window?: string }> } = { mode }
  if (mode === 'off') return out
  if (demo) { out.demo = true; out.lang = lang }
  const b: NonNullable<typeof out.budgets> = {}
  for (const [id, v] of Object.entries(budgets)) {
    const row: { budget_tokens?: number | null; window?: string } = {}
    if (v.tokens !== undefined) row.budget_tokens = v.tokens
    if (v.window) row.window = v.window
    if (Object.keys(row).length) b[id] = row
  }
  if (Object.keys(b).length) out.budgets = b
  return out
}

/** `owner/name` of a repository (same rule as `validRemote` of the issue view; no runtime import so `node --test` loads this file). */
const validRemote = (s: string): boolean => /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(s.trim())

/** Optional forge entry of the wizard: both fields or neither. */
export function forgeReady(remote: string, token: string): 'empty' | 'ready' | 'incomplete' {
  const r = remote.trim(), tk = token.trim()
  if (!r && !tk) return 'empty'
  return validRemote(r) && tk.length >= 8 ? 'ready' : 'incomplete'
}

/** Webhook address for the optional notifier entry: https only, no spaces. */
export const webhookOk = (url: string): boolean => /^https:\/\/[^\s/]+(\/\S*)?$/.test(url.trim())

/** Does the wizard open by itself? Only for the admin, once, while the company is on and nothing was chosen yet. */
export const wizardDue = (s: SetupState | undefined | null): boolean => !!s && s.auto_open && s.state === 'pending'

/** Is the entry to the settings offered at all (an untouched instance with the company off shows nothing new)? */
export const settingsOffered = (s: SetupState | undefined | null): boolean => !!s && s.available

/** The state chip of a switch row: where its value comes from and whether it works right now. */
export function rowState(row: SwitchRow, masterOn: boolean): 'locked' | 'waiting' | 'on' | 'off' {
  if (row.locked) return 'locked'
  if (!row.own) return 'off'
  return masterOn ? 'on' : 'waiting'
}

/** Rows a person may switch, in the order of the server. */
export const switchable = (p: SwitchPage): SwitchRow[] => p.areas.filter((a) => !a.locked)
export const lockedRows = (p: SwitchPage): SwitchRow[] => p.areas.filter((a) => a.locked)

/** The emergency stop is offered only while the company runs. */
export const canStop = (p: SwitchPage): boolean => p.master.on
