/**
 * Release notes for the update dialog: the CHANGELOG section of the release (the release body), turned into a few
 * plain blocks. Kept apart from React so it can be tested without a browser (`node --test frontend/tests/`).
 *
 * Only text comes out — no HTML is ever built from the notes, so nothing in them can run in the page.
 */

export type NoteBlock = { kind: 'heading' | 'item' | 'text'; text: string }

export const MAX_BLOCKS = 60

/** Markdown decoration away, the words stay: **bold**, `code`, [label](url) -> bold, code, label. */
export function plain(s: string): string {
  return s
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/__([^_]+)__/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/<[^>]+>/g, '')
    .trim()
}

/** Blocks of the notes; `more` = how many blocks were left out because of the limit. */
export function parseNotes(md: string, limit = MAX_BLOCKS): { blocks: NoteBlock[]; more: number } {
  const all: NoteBlock[] = []
  for (const raw of (md || '').replace(/\r\n?/g, '\n').split('\n')) {
    const line = raw.trimEnd()
    if (!line.trim()) continue
    const h = /^\s{0,3}#{1,6}\s+(.*)$/.exec(line)
    if (h) { const t = plain(h[1]); if (t) all.push({ kind: 'heading', text: t }); continue }
    const li = /^\s*(?:[-*+]|\d+[.)])\s+(.*)$/.exec(line)
    if (li) { const t = plain(li[1]); if (t) all.push({ kind: 'item', text: t }); continue }
    const t = plain(line)
    if (!t) continue
    const prev = all[all.length - 1]
    // a wrapped continuation line belongs to the item or paragraph above it
    if (prev && prev.kind !== 'heading' && /^\s+/.test(raw)) { prev.text += ' ' + t; continue }
    all.push({ kind: 'text', text: t })
  }
  return { blocks: all.slice(0, limit), more: Math.max(0, all.length - limit) }
}
