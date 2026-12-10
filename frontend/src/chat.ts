// Chat with the Chief: pure functions (no React, no catalog import) so `node --test frontend/tests/` can pin them.
// The words come from the catalog (`chat.*`); the view passes these keys to t(). Logic mirrors backend/firm/chat.py.

export type ChatState = 'off' | 'thinking' | 'quiet' | 'asleep'
export type MessageState = 'sent' | 'seen' | 'answered'
export type ChatAttachment = { id: number; name: string; mime: string; size: number; image: boolean; url: string }
export type QuestionCard = { id: number; options: string[]; state: 'open' | 'answered'; answer: string | null; answered_by: string | null }
export type ProposalCard = {
  id: number; action: string; state: 'pending' | 'done' | 'failed' | 'rejected'; reason: string; critical: boolean; summary: string; decided_by: string | null
}
export type ChatMessage = {
  id: number; author: 'human' | 'chief' | 'system'; by: string; kind: 'text' | 'question' | 'proposal'; text: string
  reply_to: number | null; state: MessageState | null; at: string; seen_at: string | null; answered_at: string | null
  open: boolean; attachments: ChatAttachment[]; card?: QuestionCard | ProposalCard | null
  work?: import('./chiefWork').WorkRow[]     // what the Chief made of this message (docs/chief-central.md)
}
export type ChiefModel = { id: string; label: string; context_window?: number }
export type ChatView = {
  messages: ChatMessage[]; unread: number; open: number; can_write: boolean; is_admin: boolean; member_write: boolean
  state: ChatState; mode: 'off' | 'observer' | 'leading'; modes: string[]; killed: boolean
  chief: { set_up: boolean; provider: string; connected?: boolean; model: string; effort: string; models: ChiefModel[]; efforts: string[] }
  limits: { text: number; attachments: number; bytes: number; types: string[] }
  setup?: import('./chiefWork').ChiefSetup | null; budget?: { daily: number; left: number }
}

/** Same lists as backend/firm/chat.py (a test compares them). */
export const IMAGE_TYPES = ['image/gif', 'image/jpeg', 'image/png', 'image/webp'] as const
export const TEXT_TYPES: Record<string, string[]> = {
  'application/json': ['.json'], 'text/csv': ['.csv'], 'text/markdown': ['.md'], 'text/plain': ['.txt', '.log'],
}
export const ATTACH_MAX = 3
export const ATTACH_BYTES = 2 * 1024 * 1024
export const TEXT_MAX = 4000
export const CRITICAL = ['task', 'followup'] as const

const pickId = (v: string | null | undefined, ids: readonly string[], fallback: string): string => (v && ids.includes(v) ? v : fallback)
/** Normalised ids: the view builds the catalog key from them (`chat.state.<id>`), an unknown value never shows a raw id. */
export const stateId = (s: string): ChatState => pickId(s, ['off', 'thinking', 'quiet', 'asleep'], 'asleep') as ChatState
export const modeId = (m: string): 'off' | 'observer' | 'leading' => pickId(m, ['off', 'observer', 'leading'], 'observer') as 'off' | 'observer' | 'leading'
export const msgStateId = (s: string | null): MessageState => pickId(s, ['sent', 'seen', 'answered'], 'sent') as MessageState
export const proposalStateId = (s: string): ProposalCard['state'] => pickId(s, ['pending', 'done', 'failed', 'rejected'], 'pending') as ProposalCard['state']
export const actionId = (a: string): 'task' | 'followup' | 'priority' | 'stop' => pickId(a, ['task', 'followup', 'priority', 'stop'], 'task') as 'task' | 'followup' | 'priority' | 'stop'

/** An image is shown as a preview only when it has a visible size; a pixel-sized one becomes a file tile with its name. */
export const previewable = (w: number, h: number): boolean => w >= 16 && h >= 16

/** Which type an attachment has, or null when it is not on the positive list (the server checks again). */
export function attachmentType(name: string, mime: string): string | null {
  const m = (mime || '').toLowerCase()
  if ((IMAGE_TYPES as readonly string[]).includes(m)) return m
  const exts = TEXT_TYPES[m]
  if (exts && exts.some((e) => name.toLowerCase().endsWith(e))) return m
  return null
}

/** Mime type for a picked file: the browser's own, else guessed from the extension (text files often come without one). */
export function guessMime(name: string, mime: string): string {
  if (mime && attachmentType(name, mime)) return mime
  const n = name.toLowerCase()
  const hit = Object.entries(TEXT_TYPES).find(([, exts]) => exts.some((e) => n.endsWith(e)))
  return hit ? hit[0] : mime
}

export type AttachCheck = { ok: true } | { ok: false; reason: 'type' | 'size' | 'count' }
export function checkAttachment(name: string, mime: string, size: number, already: number): AttachCheck {
  if (already >= ATTACH_MAX) return { ok: false, reason: 'count' }
  if (!attachmentType(name, guessMime(name, mime))) return { ok: false, reason: 'type' }
  if (size <= 0 || size > ATTACH_BYTES) return { ok: false, reason: 'size' }
  return { ok: true }
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} kB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

/** Who may write: admins always, members while the setting is on, guests never (the server decides, this hides controls). */
export const canWrite = (role: string, memberWrite: boolean): boolean => role === 'admin' || (role === 'member' && memberWrite)

/** Messages of a person that still wait for their own reply, newest last. */
export const openMessages = (msgs: ChatMessage[]): ChatMessage[] => msgs.filter((m) => m.author === 'human' && m.open)

/** The reply (if any) a message of a person got: the Chief message that names it in `reply_to`. */
export const repliesTo = (msgs: ChatMessage[], id: number): ChatMessage[] => msgs.filter((m) => m.author === 'chief' && m.reply_to === id)

/** Highest message id (what "mark as read" sends). */
export const lastId = (msgs: ChatMessage[]): number => msgs.reduce((m, x) => Math.max(m, x.id), 0)

/** Critical proposals (they start agent work) are approved on the route that asks for a fresh confirmation. */
export const isCritical = (action: string): boolean => (CRITICAL as readonly string[]).includes(action)
export const approvePath = (p: ProposalCard): string => `/api/firm/chat/proposals/${p.id}/approve`
export const rejectPath = (p: ProposalCard): string => `/api/firm/chief/proposals/${p.id}/decide`

/** The server held a message back because it looks like a key (HTTP 409 with this flag). */
export const isSecretHold = (status: number, body: { looks_secret?: boolean } | null | undefined): boolean => status === 409 && !!body?.looks_secret

/**
 * Bottom offset for the composer on a phone: the part of the layout viewport the on-screen keyboard covers
 * (`visualViewport`), never negative. The composer stays above the keyboard.
 */
export function keyboardInset(innerHeight: number, vv: { height: number; offsetTop: number } | null | undefined): number {
  if (!vv) return 0
  return Math.max(0, Math.round(innerHeight - vv.height - vv.offsetTop))
}

/** Consecutive messages of one author within 5 minutes share a group (one head line, tighter spacing). */
export function groupStarts(msgs: ChatMessage[]): Set<number> {
  const starts = new Set<number>()
  let prev: ChatMessage | null = null
  for (const m of msgs) {
    const same = prev && prev.author === m.author && prev.by === m.by && m.kind === 'text' && prev.kind === 'text'
      && Date.parse(m.at) - Date.parse(prev.at) < 5 * 60 * 1000
    if (!same) starts.add(m.id)
    prev = m
  }
  return starts
}
