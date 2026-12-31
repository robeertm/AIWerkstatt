// Issue watch view: routes and small rules (docs/firm-issues-view.md).
// Pure functions only (no catalog import), so `node --test frontend/tests/` can check them without a browser.
// The words come from the catalog (`issues.*`); the view passes these keys to t().
import type { IssueCase, IssueDraft, IssueReporter, IssueStage } from './types'

export type IssuesTab = 'cases' | 'reporters' | 'repos'
export const ISSUES_TABS: IssuesTab[] = ['cases', 'reporters', 'repos']
export const issuesHash = (tab: IssuesTab = 'cases'): string => (tab === 'cases' ? '#/issues' : `#/issues/${tab}`)
export const caseHash = (id: number): string => `#/issues/case/${id}`

export type IssuesPage = { page: 'tab'; tab: IssuesTab } | { page: 'case'; id: number }

/** The page named by the sub path of `#/issues/...`; anything unknown falls back to the list (never a crash). */
export function issuesPage(sub: string[]): IssuesPage {
  if (sub.length === 2 && sub[0] === 'case' && /^\d+$/.test(sub[1])) return { page: 'case', id: Number(sub[1]) }
  if (sub.length === 1 && (ISSUES_TABS as string[]).includes(sub[0])) return { page: 'tab', tab: sub[0] as IssuesTab }
  return { page: 'tab', tab: 'cases' }
}

export const STAGES: IssueStage[] = ['analysis', 'task', 'build', 'release', 'reply', 'close', 'done']
/** Catalog key of a stage; an unknown stage (newer server) shows the first one, never a raw id. */
// catalog groups (plain literals so the language checker sees which keys the helpers pick): issues.stage.<id>, issues.odd.<id>, issues.ledger.<id>, issues.class.<id>, issues.proof.step.<id>
const STAGE_KEYS = 'issues.stage', ODD_KEYS = 'issues.odd', LEDGER_KEYS = 'issues.ledger', CLASS_KEYS = 'issues.class', STEP_KEYS = 'issues.proof.step'
export const stageKey = (s: string): string => `${STAGE_KEYS}.${(STAGES as string[]).includes(s) ? s : 'analysis'}`

/** The three answers the editor can write: an interim answer, the final answer, or closing (with an optional last word). */
export type DraftKind = 'interim' | 'final' | 'close'
export const DRAFT_KINDS: DraftKind[] = ['interim', 'final', 'close']

/** Stage a draft of this kind is stored under: interim stays in the case's own stage, the final answer is the reply stage. */
export function draftStage(kind: DraftKind, caseStage: string): IssueStage {
  if (kind === 'final') return 'reply'
  if (kind === 'close') return 'close'
  return (['analysis', 'task', 'build', 'release'] as string[]).includes(caseStage) ? (caseStage as IssueStage) : 'release'
}
export const draftAction = (kind: DraftKind): 'comment' | 'close' => (kind === 'close' ? 'close' : 'comment')
/** What a stored draft is: inverse of draftStage/draftAction. */
export function kindOfDraft(d: Pick<IssueDraft, 'stage' | 'action'>): DraftKind {
  if (d.action === 'close') return 'close'
  return d.stage === 'reply' ? 'final' : 'interim'
}
/** A close may go without words, the two answers may not. */
export const canSave = (kind: DraftKind, body: string): boolean => kind === 'close' || body.trim().length > 0

export type Light = 'none' | 'green' | 'amber' | 'red' | 'done'
/**
 * The answer deadline as a traffic light. none: no deadline; done: answered or closed; red: overdue; amber: in the last
 * quarter of the window (where the watch escalates once); green: otherwise. `now` is the server's clock in seconds.
 */
export function deadlineLight(c: Pick<IssueCase, 'answer_due' | 'answered_at' | 'forge_state' | 'answer_window_h'>, now: number): Light {
  if (c.answered_at || c.forge_state !== 'open') return c.answer_due ? 'done' : 'none'
  if (!c.answer_due) return 'none'
  if (now >= c.answer_due) return 'red'
  const window = (c.answer_window_h || 24) * 3600
  return c.answer_due - now <= window * 0.25 ? 'amber' : 'green'
}
/** Seconds until the deadline (negative once overdue); null without one. */
export const secondsLeft = (c: Pick<IssueCase, 'answer_due'>, now: number): number | null => (c.answer_due ? c.answer_due - now : null)

/** Reporter chip: trusted, new (never marked) or unknown (the forge gave no numeric id). */
export function reporterState(c: Pick<IssueCase, 'reporter_id' | 'reporter_trusted' | 'own_issue'>): 'member' | 'trusted' | 'new' | 'unknown' {
  if (c.own_issue) return 'member'
  if (c.reporter_id == null) return 'unknown'
  return c.reporter_trusted ? 'trusted' : 'new'
}

/** Reporters for the list: search by name (or numeric id), open cases first, then the most recently active. */
export function reporterList<R extends Pick<IssueReporter, 'login' | 'user_id' | 'last_seen' | 'open_cases'>>(rows: R[], query = ''): R[] {
  const q = query.trim().toLowerCase()
  return rows.filter((r) => !q || (r.login || '').toLowerCase().includes(q) || String(r.user_id) === q)
    .sort((a, b) => (b.open_cases || 0) - (a.open_cases || 0) || (b.last_seen || 0) - (a.last_seen || 0))
}

/** Odd reasons the backend can name; an unknown one (newer server) is shown as the generic reason. */
export const ODD_REASONS = ['credentials', 'money', 'legal', 'security', 'injection', 'tone', 'pr_with_code'] as const
export const oddKey = (r: string): string => `${ODD_KEYS}.${(ODD_REASONS as readonly string[]).includes(r) ? r : 'other'}`

/** Ledger kinds (same list as the backend). */
export const LEDGER_KINDS = ['issue_opened', 'pr_opened', 'edited', 'closed', 'reopened', 'comment', 'comment_edited'] as const
export const ledgerKey = (k: string): string => `${LEDGER_KEYS}.${(LEDGER_KINDS as readonly string[]).includes(k) ? k : 'other'}`
export const ledgerTotal = (counts: Record<string, number> | undefined): number => Object.values(counts || {}).reduce((a, b) => a + b, 0)

/** Only an https address becomes a link (the address comes from the forge and is never trusted further). */
export const safeHttps = (u: string | null | undefined): string | null => (u && /^https:\/\/[^\s"'<>]+$/i.test(u) ? u : null)

/** Preview of a post: the washed-looking text as typed, then the footer the watch adds. */
export const previewText = (body: string, footer: string): string => body.trim() + footer
export const MAX_DRAFT = 20000

/** Remote name of a repo as typed; the id the server derives from it is the same rule (lower case, not a-z0-9_.- to a dash). */
export const repoId = (remote: string): string => remote.toLowerCase().replace(/[^a-z0-9_.-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 120)
export const validRemote = (s: string): boolean => /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(s.trim())

/** Analysis classes (same list as CLASSES in the backend); an unknown one (newer server) is shown as "other". */
export const ANALYSIS_CLASSES = ['bug', 'feature', 'question', 'docs', 'duplicate', 'invalid', 'support', 'other'] as const
export const classKey = (c: string): string => `${CLASS_KEYS}.${(ANALYSIS_CLASSES as readonly string[]).includes(c) ? c : 'other'}`
/** States of an analysis; unknown ones read as "preparing". */
const ANALYSIS_STATE_KEYS = 'issues.analysis.state'
export const ANALYSIS_STATES = ['preparing', 'queued', 'done', 'failed'] as const
export const analysisStateKey = (s: string): string => `${ANALYSIS_STATE_KEYS}.${(ANALYSIS_STATES as readonly string[]).includes(s) ? s : 'preparing'}`
export const analysisBusy = (s: string | undefined): boolean => s === 'preparing' || s === 'queued'
/** The task proposal can be filed: analysis done with a task text, case open, no open task. */
export const canFileProposal = (a: { state: string; task_text: string } | null | undefined, open: boolean, hasOpenTask: boolean): boolean =>
  !!a && a.state === 'done' && !!a.task_text && open && !hasOpenTask
/** Steps of a proof check (``key`` of each check in backend/firm/issue_flow.py); an unknown step (newer server) shows
 * the server's English line instead. */
export const PROOF_STEPS = ['release', 'published', 'tag', 'archive', 'file', 'text', 'no_fix'] as const
export const proofStepKey = (k: string | undefined): string | null =>
  k && (PROOF_STEPS as readonly string[]).includes(k) ? `${STEP_KEYS}.${k}` : null
