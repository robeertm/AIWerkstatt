/**
 * Pure logic of the Machines page (docs/remote-machines.md). No React, so `node --test` pins it.
 */
import type { MachineGrant, MachineKind, MachineLevel, MachineState, MachineSystem, GrantBody, MachinePairing } from './types'

export const LEVELS: MachineLevel[] = ['read', 'folders', 'full']
export const KINDS: MachineKind[] = ['desktop', 'laptop', 'server', 'nas']
export const SYSTEMS: MachineSystem[] = ['linux', 'macos', 'windows']
export const ALL_PROJECTS = '*'
export const NAME_MAX = 60
export const FOLDER_MAX = 300
export const FOLDERS_MAX = 10

export const KIND_ICON: Record<MachineKind, string> = { desktop: '🖥️', laptop: '💻', server: '🗄️', nas: '📦' }

/** Chip colour per state (design tokens, so both themes work). */
export const STATE_COLOR: Record<MachineState, string> = {
  pairing: 'var(--warn)', ready: 'var(--good)', unreachable: 'var(--bad)', revoked: 'var(--muted)',
}
export const RESULT_COLOR: Record<string, string> = {
  ok: 'var(--good)', refused: 'var(--warn)', unreachable: 'var(--bad)', error: 'var(--bad)',
}
export const stateColor = (s: string): string => STATE_COLOR[s as MachineState] ?? 'var(--muted)'
export const resultColor = (s: string): string => RESULT_COLOR[s] ?? 'var(--muted)'
/** Name of a state / result for the catalog (`machines.state.<name>`); anything unknown falls back to a neutral one, never a raw word. */
export const stateName = (s: string): MachineState => (s in STATE_COLOR ? (s as MachineState) : 'unreachable')
export const resultName = (s: string): string => (s in RESULT_COLOR ? s : 'error')

export const levelRank = (l: string | null | undefined): number => LEVELS.indexOf(l as MachineLevel) + 1

/** The levels a grant may have on a machine whose setup installed `ceiling`. Unknown ceiling: all. */
export function levelsUpTo(ceiling: string | null | undefined): MachineLevel[] {
  const r = levelRank(ceiling)
  return r ? LEVELS.slice(0, r) : LEVELS
}
export const clampLevel = (l: MachineLevel, ceiling: string | null | undefined): MachineLevel =>
  levelRank(l) > (levelRank(ceiling) || 3) ? (ceiling as MachineLevel) : l

/** One folder per line, trimmed, empty lines and duplicates dropped. */
export function parseFolders(text: string): string[] {
  const out: string[] = []
  for (const raw of String(text || '').split(/\r?\n/)) {
    const f = raw.trim()
    if (f && !out.includes(f)) out.push(f)
  }
  return out
}

const ORIGIN_RE = /^https?:\/\/(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(:\d{1,5})?$/
export const cleanOrigin = (o: string): string => String(o || '').trim().replace(/\/+$/, '')
export const originValid = (o: string): boolean => ORIGIN_RE.test(cleanOrigin(o))

/** True when another computer cannot reach this address (localhost, loopback, "any"). */
export function originIsLocal(o: string): boolean {
  const m = cleanOrigin(o).match(/^https?:\/\/(\[[^\]]*\]|[^:/]+)/)
  if (!m) return false
  const host = m[1].toLowerCase()
  return host === 'localhost' || host.endsWith('.localhost') || /^127\./.test(host) || host === '[::1]' || host === '0.0.0.0'
}

export type Draft = {
  name: string; kind: MachineKind; system: MachineSystem; level: MachineLevel
  foldersText: string; allProjects: boolean; projects: string[]; origin: string
}
export type DraftProblem = 'name' | 'folders' | 'foldersTooMany' | 'folderLong' | 'origin' | 'projects'

/** What is wrong with the first step, or null. */
export function draftProblem(d: Draft): DraftProblem | null {
  const name = d.name.trim().replace(/\s+/g, ' ')
  if (!name || name.length > NAME_MAX) return 'name'
  const folders = parseFolders(d.foldersText)
  if (d.level !== 'full' && folders.length === 0) return 'folders'
  if (folders.length > FOLDERS_MAX) return 'foldersTooMany'
  if (folders.some((f) => f.length > FOLDER_MAX)) return 'folderLong'
  if (!originValid(d.origin)) return 'origin'
  if (!d.allProjects && d.projects.length === 0) return 'projects'
  return null
}

/** The create body; `projects` is left out for "all projects". */
export function createBody(d: Draft) {
  return {
    name: d.name.trim().replace(/\s+/g, ' '), kind: d.kind, system: d.system, level: d.level,
    folders: parseFolders(d.foldersText), origin: cleanOrigin(d.origin),
    ...(d.allProjects ? {} : { projects: d.projects }),
  }
}

/** Best guess of the system from the browser's own, so the usual case needs no click. */
export function guessSystem(platform: string): MachineSystem {
  const p = String(platform || '').toLowerCase()
  if (p.includes('win')) return 'windows'
  if (p.includes('mac') || p.includes('iphone') || p.includes('ipad')) return 'macos'
  return 'linux'
}

export const downloadLink = (p: MachinePairing, system: MachineSystem): string => p.links[system]
export const oneLiner = (p: MachinePairing, system: MachineSystem): string => (system === 'windows' ? p.links.line_windows : p.links.line_unix)

/** Pairing is over once the machine answered (ready) or was paired but cannot be reached; revoked ends it as well. */
export const pairingOver = (state: string): boolean => state === 'ready' || state === 'unreachable' || state === 'revoked'

/** Seconds left of a pairing code (never negative). `expires` is epoch seconds. */
export const secondsLeft = (expires: number | null | undefined, nowMs: number): number =>
  expires ? Math.max(0, Math.round(expires - nowMs / 1000)) : 0

// ---- grants editor ----
export type GrantRow = { key: number; project: string; level: MachineLevel; foldersText: string }

export const rowsFromGrants = (grants: MachineGrant[] | undefined): GrantRow[] =>
  (grants || []).map((g, i) => ({ key: i + 1, project: g.project_id, level: g.level, foldersText: (g.folders || []).join('\n') }))

/** A new row for a project not listed yet; folders start as the machine's own, level as the ceiling allows (read first). */
export function addRow(rows: GrantRow[], project: string, roots: string[], ceiling: string | null): GrantRow[] {
  const key = rows.reduce((m, r) => Math.max(m, r.key), 0) + 1
  return [...rows, { key, project, level: levelsUpTo(ceiling)[0], foldersText: roots.join('\n') }]
}
/** Projects (and "all") that have no row yet. */
export const freeProjects = (rows: GrantRow[], all: string[]): string[] => [ALL_PROJECTS, ...all].filter((p) => !rows.some((r) => r.project === p))
export const setRowLevel = (r: GrantRow, level: MachineLevel, ceiling: string | null): GrantRow => ({ ...r, level: clampLevel(level, ceiling) })

export type GrantProblem = 'folders' | 'foldersTooMany' | 'folderLong'
export function rowProblem(r: GrantRow): GrantProblem | null {
  const f = parseFolders(r.foldersText)
  if (r.level !== 'full' && f.length === 0) return 'folders'
  if (f.length > FOLDERS_MAX) return 'foldersTooMany'
  if (f.some((x) => x.length > FOLDER_MAX)) return 'folderLong'
  return null
}
/** The PUT body: a "full" grant carries no folders. */
export const grantsBody = (rows: GrantRow[]): GrantBody[] =>
  rows.map((r) => ({ project: r.project, level: r.level, folders: r.level === 'full' ? [] : parseFolders(r.foldersText) }))

// ---- audit ----
export type Actor = { kind: 'user'; name: string } | { kind: 'task'; thread: string; project: string } | { kind: 'machine' } | { kind: 'other'; text: string }
/** `user:<name>`, `task:<thread>/<project>`, `machine:<id>`. */
export function parseActor(a: string): Actor {
  const s = String(a || '')
  if (s.startsWith('user:')) return { kind: 'user', name: s.slice(5) }
  if (s.startsWith('task:')) { const [thread, ...rest] = s.slice(5).split('/'); return { kind: 'task', thread, project: rest.join('/') } }
  if (s.startsWith('machine:')) return { kind: 'machine' }
  return { kind: 'other', text: s }
}

/** Epoch seconds of an audit time (ISO text or a number). */
export function auditTime(ts: string | number): number {
  const n = typeof ts === 'number' ? ts : Date.parse(ts)
  return Number.isFinite(n) ? n : 0
}

export const addressText = (address: string | null | undefined, port: number | null | undefined): string =>
  address ? (port && port !== 22 ? `${address}:${port}` : address) : ''

/** The remove-access result: did the key line on the machine go away? */
export const removedOnMachine = (remote: string | null | undefined): boolean => remote === 'yes'

/** The folder a task form starts with for a chosen machine: the first folder the project may use ("" = the machine decides). */
export const defaultFolder = (c: { folders: string[] } | undefined): string => (c && c.folders.length ? c.folders[0] : '')
