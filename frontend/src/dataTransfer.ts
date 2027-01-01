/** Pure logic of the "Your data" block (docs/data-transfer.md): node --test frontend/tests/ */

export type Counts = { projects: number; tasks: number; messages: number; files: number }
export type ExportResult = { id: string; counts: Counts; version: string; size: number; sha256: string; left_out: string[]; left_out_total: number }
export type PreviewProject = { id: string; name: string; emoji: string; tasks: number; messages: number; files: number; skip: string | null }
export type Preview = {
  id: string; version: string; created: string; counts: Counts; projects: PreviewProject[]
  left_out: string[]; left_out_total: number
  reenter: { providers: string[]; github: boolean; users: string[] }
  settings: { update_auto: boolean; pool_slots: number | null; company: string | null; tiers: number }
}
export type Restored = {
  restored: Counts; skipped: { id: string; name: string; why: string }[]; settings: boolean; settings_failed: string[]
}

const SKIP = ['exists', 'folder', 'no_port', 'unsafe', 'failed']

/** Translation key of the reason a project is (or was) left alone. */
export const skipKey = (why: string): string => `data.skip.${SKIP.includes(why) ? why : 'failed'}`

/** How many projects of a preview would be added. */
export const toAdd = (p: Preview): number => p.projects.filter((x) => !x.skip).length

/** Is there anything to do at all? With settings ticked a file without new projects still restores them. */
export const canRestore = (p: Preview, withSettings: boolean): boolean => toAdd(p) > 0 || withSettings

export function sizeText(bytes: number, fmt: (n: number) => string): string {
  if (bytes < 1024 * 1024) return `${fmt(Math.max(1, Math.round(bytes / 1024)))} KB`
  return `${fmt(Math.round((bytes / (1024 * 1024)) * 10) / 10)} MB`
}
