import type { Credential } from './signin'
export type Role = 'admin' | 'member' | 'guest'
export type User = { name: string; role: Role; emoji: string; must_change?: boolean | number; second_factor?: boolean }
// `label_key` names the catalog entry (`firm.feature.<key>`) with the area's title.
export type FirmFeature = { key: string; title: string; purpose: string; label_key: string; env: string; enabled: boolean }
export type FirmState = { on: boolean; env: string; features: FirmFeature[] }
// Company view (GET /api/firm, docs/firm-view.md)
export type FirmTile =
  | { state: 'idle' }
  | { state: 'busy'; thread_id: number; title: string | null; title_full?: string | null; project: string | null; model: string | null; started_at: string | null }
export type FirmDepartment = { id: 'build' | 'review'; reports_to: string; total: number | null; busy: number; idle: number | null; tiles: FirmTile[]; more: number }
export type FirmService = {
  name: string; title: string; purpose: string; state: string; last_run: string | null; next_run: string | null
  stale: boolean; off: boolean; detail: string; reports_to: string
}
export type FirmChief = { state: string; mode: string | null; model: string | null; last_run: string | null; open_questions: number }
export type FirmView = {
  format: string; content: boolean; can_control: boolean; chief: FirmChief
  departments: FirmDepartment[]; services: FirmService[]; pool: { max: number | null; active: number | null; waiting: number }
}

// Flow and capacity (GET /api/firm/flow, GET /api/firm/capacity, docs/firm-flow.md)
export type FlowStationId = 'request' | 'plan' | 'build' | 'review' | 'release' | 'live' | 'accepted'
export type FlowWho = 'human' | 'chief' | 'slot' | 'watch'
export type FirmFlowItem = {
  id: number; ref: string; quote: string; project: string; state: string; since: string | null; waiting_for: string
  current: FlowStationId; stations: { id: FlowStationId; state: 'done' | 'current' | 'blocked' | 'todo' }[]
  who: FlowWho | null; blocked: { reason: string; since: string | null; hours: number } | null; waiting: 'slot' | 'queue' | null
  links: { tasks: { id: number; title: string | null }[]; tasks_more: number; plans: string[]; releases: boolean }
}
export type FirmFlow = {
  format: string; content: boolean; book: boolean; stations: FlowStationId[]; items: FirmFlowItem[]
  counts: { total: number; blocked: number; human: number; chief: number; slot: number; watch: number }
}
export type CapacityRun = { thread_id: number | null; title: string | null; title_full?: string | null; project: string | null; model: string | null; started_at: string | null; eta_text: string | null }
export type CapacityDept = {
  id: 'build' | 'review'; total: number | null; busy: number; idle: number | null; on: boolean; switchable: boolean
  reason: string | null; runs: CapacityRun[]; more: number
}
export type CapacityAccount = {
  id: string; name: string; provider_label: string; kind: string; mode: AccountMode; state: string; stale: boolean
  actual_pct: number | null; target_pct: number | null; gap_pct: number | null
  slots: { cap: number | null; target: number | null; max: number | null; busy: number; waiting: number; reserve: number; hand_cap: number | null; max_concurrent: number | null; enforced: boolean }
}
export type FirmCapacity = {
  format: string; content: boolean; can_control: boolean; quota_on?: boolean; departments: CapacityDept[]
  pool: { max: number | null; active: number | null; waiting: number; waiting_reason: string | null; review_slots: number
          queue: (QueueRow & { project_name: string | null })[]; waiting_list: WaitingStart[] }
  accounts: CapacityAccount[] | null
}

// Setup wizard, switch page, demo company (docs/firm-setup.md). `setup` in /api/me is for admins and absent on an
// instance that never touched the company and has it off.
export type SetupMode = 'off' | 'simple' | 'full'
export type SetupState = {
  format: string; state: 'pending' | 'skipped' | 'done'; mode: SetupMode | 'custom'; chosen: SetupMode | null
  master_on: boolean; master_source: 'stored' | 'env' | 'default'; env: string; available: boolean; auto_open: boolean
  demo: boolean; demo_since: string | null; emergency: { at: string; by: string } | null
}
export type SetupDefault = { key: string; expected: unknown; value: unknown; ok: boolean }
export type SetupAccount = { id: string; name: string | null; provider: string | null; kind: string | null; budget_tokens: number | null; window: string | null }
export type SetupInfo = SetupState & {
  cards: { id: SetupMode; areas: string[] }[]; defaults: SetupDefault[]; accounts: SetupAccount[]
  journal: { at: string; by: string; what: string }[]
}
export type SwitchRow = { key: string; title: string; purpose: string; label_key: string; locked: boolean; own: boolean; effective: boolean; source: 'app' | 'env' | 'default' | 'locked' }
export type SwitchPage = {
  master: { on: boolean; source: 'stored' | 'env' | 'default'; env: string }; areas: SwitchRow[]
  mode: SetupMode | 'custom'; emergency: { at: string; by: string } | null; defaults: SetupDefault[]
}
export type SetupApplyBody = { mode: SetupMode; demo?: boolean; lang?: string; budgets?: Record<string, { budget_tokens?: number | null; window?: string }> }

export type Me =
  | { logged_in: false; users: { name: string; emoji: string }[]; first_run?: boolean }
  | { logged_in: true; user: User; firm?: FirmState; setup?: SetupState; security?: import('./security/state').SecurityState }   // firm: the company core's master switch and areas (AIWERKSTATT_FIRM)

// Decision register and request book (docs/firm-book.md)
export type Decision = {
  id: number; topic: string; key: string; state: string; text: string; source: string; author: string
  revision: number; created: string; updated: string; next: string[]
}
export type BookRequest = {
  id: number; quote: string; project: string; state: string; refs: { tasks: number[]; plans: string[] }
  waiting_for: string; acceptance_proof: string; release: string; note: string; source: string; author: string
  created: string; updated: string; state_since: string; published_at: string | null; accepted_at: string | null
  accepted_by: string | null; next: string[]; open: boolean
}
export type Proposal = {
  id: number; kind: string; payload: Record<string, unknown>; state: string; proposed_by: string; created: string
  decided_by: string | null; decided_at: string | null; result: string
}
export type DecisionList = { decisions: Decision[]; total: number; topics: string[]; states: string[] }
export type RequestList = { requests: BookRequest[]; total: number; counts: Record<string, number>; projects: string[]; states: string[] }

export type ProviderModel = { id: string; label: string; context_window: number }
export type Provider = {
  id: string; label: string; models: ProviderModel[]; default_model: string
  efforts: string[]; auth_modes: string[]; key_help_url: string; key_help: string
  connected: boolean; available: boolean
  credential?: Credential | null        // what is stored (never the value): kind, ends at, last test
  signin?: boolean                      // the guided subscription sign-in can run on this installation
  copilot?: CopilotInfo                 // GitHub Copilot only: company settings, this month's allowance, network
}

// GitHub Copilot (provider "copilot"): what GET /api/providers adds to the provider entry.
export type CopilotMonth = {
  at: number | null; stale: boolean; unit: 'ai_credits' | 'requests' | string
  basis: 'plan' | 'own_budget' | 'usage_only' | null
  used: number | null; limit: number | null; remaining: number | null; pct: number | null
  resets_at: number | null; overage_allowed: boolean | null; unlimited: boolean | null; after_reset: boolean | null
  access: string | null; capacity: string | null; models: string[] | null
}
export type CopilotInfo = {
  host: string; models: string[]; learned_models: string[]; month: CopilotMonth | null
  account: { id: string; name: string; kind: string; budget_credits: number | null } | null
  network: { proxy: boolean; ca_file: boolean; ca_ok: boolean }
}

export type Project = {
  id: string; name: string; emoji: string; descr: string; accent: string
  provider: string; model: string; effort: string
  reading_proof?: '' | 'on' | 'off'; reading_proof_setting?: boolean   // reading proof per project (company knowledge area only)
  live_port: number | null; live_url: string | null; live_ready: boolean
  mine?: boolean; threads?: number; active?: boolean; created_by?: string; unread?: number
}

// origin: "api:<token name>" when a service token created the task, else null.
export type ThreadSummary = { id: number; title: string; status: string; snippet: string; created_at: string; unread?: number; origin?: string | null }

// visibility / self-management
export type UsageSummary = {
  total: { tokens: number; cost: number; runs: number }
  today: { tokens: number; cost: number; runs: number }
  by_provider: { provider: string; tokens: number; cost: number; runs: number }[]
}
export type PlanWindow = { pct: number | null; resets_at: string | null }
// Plan windows the unmodified CLI reported during the latest run (backend/planlimit.py); `at` = when it reported them.
export type PlanLimit = { available: boolean; source?: 'cli'; at?: number; stale?: boolean; status?: string; session?: PlanWindow | null; weekly?: PlanWindow | null }
// Worker pool overview (admins): max 0 = unlimited.
export type ApiErrorState = { attempt: number; max: number; next_attempt: number; gave_up: boolean; reason: string }
export type BackgroundWait = { since: number; count: number; continuations: number; max: number; reason: string; description: string }
// Remaining-time fields (0.25.0) are all optional: an older backend simply does not send them.
export type EtaRun = {
  run?: string; title?: string; state?: string; phase?: string | null; phase_index?: number | null; phase_count?: number
  progress?: { done: number | null; total: number | null; share: number | null; estimated?: boolean } | null
  after?: string[]; eta_s?: number | null; eta_text?: string; reliability?: string; line?: string
}
export type StallGuardView = { stage: number; quiet_s: number; active: string[]; deferred: boolean; text: string }
export type PoolRun = {
  project: string; title: string; started_at: string | null; model: string; api_error?: ApiErrorState; background_wait?: BackgroundWait
  eta_s?: number | null; eta_text?: string; eta_spanne?: (number | null)[] | null; phase?: string | null; run?: EtaRun | null; eta_line?: string
  eta_overdue_since?: number | null; stall_guard?: StallGuardView | null
  role?: 'build' | 'review'; thread_id?: number      // build/review split, part 2 (older backends: absent = build)
}
export type WaitingStart = { project: string | null; thread_id?: number | string | null; start_in_s?: number | null; start_text?: string }
// Waiting orders in start order (0.48.0), one row per order; an older backend does not send it.
export type QueueRow = {
  thread_id: number; task_ids: number[]; slug: string; title: string; urgent: boolean; position: number; followups: number
  can_up: boolean; can_down: boolean; class_position: number; class_size: number
  role?: 'build' | 'review'
}
export type QueueAction = 'urgent' | 'normal' | 'front' | 'up' | 'down' | 'end' | 'position'
export type TestRunnerLoad = { fresh: boolean; stand: number | null; load: number[] | null; cores: number | null; cpu_percent: number | null; test_runs: number | null; max_runs: number | null; queue_waiting?: number }
export type PoolSnapshot = { max: number; busy: number; waiting: number; runs: PoolRun[]; test_runner?: TestRunnerLoad; waiting_list?: WaitingStart[]; eta_runs?: EtaRun[]; active?: number | null; configurable?: boolean; waiting_reason?: string | null; queue?: QueueRow[]; review_slots?: number; busy_review?: number }
// Build/review flow (review-flow/1, GET /api/review/flow): plan -> build -> review -> rework -> release -> live.
export type FlowStage = 'plan' | 'build' | 'review' | 'rework' | 'release' | 'live' | 'escalated'
export type FlowStep = { stage: FlowStage; from: number | null; to: number | null; job?: string; result?: string | null }
export type FlowItem = {
  thread_id: number; title: string; project: string | null; stage: FlowStage; since: number | null
  job: string | null; round: number | null; rounds_max: number; job_phase: string | null; commit: string | null
  branch: string | null; release: string | null; checks_green: boolean | null; findings: number
  reviewer_thread: number | null; working: boolean; waiting: boolean; steps: FlowStep[]
}
export type ReviewFlow = {
  format: string; time: number; mode: 'off' | 'probe' | 'on'
  settings: { review_slots: number; rounds_max: number; reviewer: 'agent' | 'manual'; probe_max: number }
  slots: { max: number; active: number | null; review_slots: number; build_slots: number | null; busy_build: number; busy_review: number }
  stages: FlowStage[]; counts: Record<FlowStage, number>; items: FlowItem[]; jobs: Record<string, number>
  review_lead_median_s: number | null
}
export type LimitStatus = { active: boolean; until?: number; resumes_at?: string; reset_known?: boolean }
export type UpdateResult = { code: string; text: string; at: number }
/** Update guard: drain = waits for the running tasks, install = the updater works; new tasks wait in both. */
export type UpdateGuard = {
  phase: 'drain' | 'install' | null; since?: number | null; by?: string | null; target?: string | null
  kind?: 'update' | 'rollback'
  last?: UpdateResult | null; running: number; waiting: number
}
/** Admin settings of the updater: automatic night update (off by default), hold, the version one can go back to. */
export type UpdateSettings = {
  auto: boolean; hold: string | null; current: string; window: string; check_enabled: boolean; updater: boolean
  previous: string | null; last_auto: { version: string; at: number } | null
}
export type UpdateInfo = {
  current: string; latest: string | null; update_available: boolean; url: string
  notes?: string; published_at?: string | null; check_disabled?: boolean; guard?: UpdateGuard
  held?: string | null
}
export type GithubStatus = { connected: boolean; login: string | null }
export type ActivityItem = {
  thread_id: number; title: string; status: string; session: Session
  last: { type: string; text: string; created_at: string } | null
}
export type LiveEntry = { seq?: number; act: string; text: string; full?: string; at: number }
export type AutoPlan = { tier: string; steps: string[]; note?: string }
export type LiveFeed = {
  entries: LiveEntry[]; offset: number; live: boolean; model?: string; effort?: string
  auto?: boolean; auto_reason?: string; auto_plan?: AutoPlan | null   // 🤖 Auto mode
  // 💓 vital signs (0.16.0), all times in Unix seconds
  last_activity?: number; quiet_s?: number; now?: number; started?: number
  task_since?: number; run_since?: number      // 0.18.0: when the task first began / when the current run began
  api_error?: ApiErrorState
  background_wait?: BackgroundWait
  state?: 'command' | 'subagent' | 'thinking' | 'quiet' | 'stalled_yellow' | 'stalled_red' | 'api_error' | 'waiting_background'
  command_since?: number; command?: string
}

// 🤖 Auto-mode overview: which model·intensity combo ran most.
export type ModelUsageRow = { model: string; effort: string; label: string; count: number; auto: number }
export type ModelUsage = { available: boolean; total: number; auto_total: number; rows: ModelUsageRow[]; top?: ModelUsageRow | null }

// 📚 Shared project vault (knowledge the agents accumulate across runs).
export type VaultFile = { name: string; content: string; size: number }
export type VaultData = { available: boolean; files: VaultFile[] }

// publish / release
export type ScanFinding = { file: string; line: number; severity: string; rule: string; snippet: string }
export type ScanResult = { ok: boolean; blocking: number; review: number; findings: ScanFinding[] }
export type PublishStatus = {
  project_id?: string; repo?: string; html_url?: string; visibility?: string
  version?: string; release_url?: string; published_at?: string; released_at?: string
}
export type TimelineEntry = { id: string; type: string; author: string; text: string; created_at: string }
export type Session = { alive: boolean; ctx_pct: number; pending: number; compacting: boolean } | null
// Review gate of a restricted task (created with a service token); null for ordinary tasks.
export type Review = {
  state: 'running' | 'pending' | 'approved' | 'rejected'; origin: string
  decided_by: string | null; decided_at: string | null
}
export type ThreadDetail = {
  id: number; title: string; status: string; timeline: TimelineEntry[]; session: Session
  review?: Review | null
  origin?: string | null
  project_id: string; live_port: number | null; live_url: string | null; live_ready: boolean
}

export type FileEntry = { name: string; dir: boolean; size: number; mtime: number }
export type FileListing = { available: boolean; reason?: string; path: string; entries: FileEntry[] }

// Quota controller (quota-controller/1, GET /api/quota): target curve of the plan week and the one control variable, the build slots.
export type QuotaPoint = { ts: number; pct: number | null }
export type QuotaView = {
  format: string; mode: 'off' | 'observe' | 'on'; mode_source: string; state: string; sentence: string; stale: boolean
  readable: boolean; short_window: boolean; source_in_use: string | null; plan: string | null; setting_invalid: boolean
  week: { actual_pct: number | null; target_pct: number | null; gap_pct: number | null; reset: string | null; goal: string | null
          goal_pct: number; pace_actual: number | null; pace_target: number; forecast_goal_pct: number | null
          forecast_reset_pct: number | null; estimated: boolean }
  measurement: { measured: string | null; age_s: number | null; calculated_age_s: number | null }
  window: { pct: number; target_pct: number | null; margin_pct: number } | null
  slots: { build_active: number | null; build_target: number | null; build_min: number | null; build_max: number | null
           busy: number | null; review_reserved: number | null; hand_cap: number | null; reserve: number
           urgent_waiting: number; urgent_before_plan: number }
  curve: { start_ts: number; goal_ts: number; reset_ts: number; target_pct: number; now_ts: number
           target: QuotaPoint[]; actual: QuotaPoint[]; forecast: QuotaPoint[] } | null
  events: { at: string; kind: string; before?: number | string; after?: number | string; reason?: string; by?: string; observed_only?: boolean }[]
}

// Related apps (GET /api/firm/related, docs/related-apps.md)
export type RelatedApp = { name: string; url: string; health: 'up' | 'down' | 'unknown'; has_health: boolean }
export type RelatedItem = { name: string; url: string; health_url: string }
export type RelatedView = { apps: RelatedApp[]; can_edit: boolean; items?: RelatedItem[] }
// ---------- per-account quota controllers and tier policy (firm feature "quota" / "tiers") ----------
export type AccountState =
  'off' | 'disabled' | 'no_source' | 'no_budget' | 'local' | 'unlimited' | 'unreadable' | 'on_plan' | 'behind_plan'
  | 'ahead_of_plan' | 'emergency_brake' | 'window_guard' | 'budget_spent' | 'unknown'
export type AccountKind = 'subscription' | 'api_key' | 'local'
export type AccountCredits = {
  basis: 'plan' | 'own_budget' | 'usage_only' | null; unit: 'ai_credits' | 'requests' | string
  used: number | null; limit: number | null; remaining: number | null; pct: number | null
  resets_at: number | null; overage_allowed: boolean | null; budget: number | null
}
export type AccountMode = 'off' | 'observe' | 'on'
export type AccountQuota = {
  id: string; name: string; provider: string; provider_label: string; kind: AccountKind; enabled: boolean
  mode: AccountMode; mode_source: string; mode_since: string | null; mode_by: string | null
  state: AccountState | string; readable: boolean; stale: boolean
  window: { kind: 'week' | 'day' | 'month'; start: string; reset: string; goal: string } | null
  credits?: AccountCredits | null       // plan allowance in credits or requests (GitHub Copilot, month window)
  week: { actual_pct: number | null; target_pct: number | null; gap_pct: number | null; goal_pct: number
          forecast_goal_pct: number | null; estimated: boolean; raw_pct: number | null }
  tokens: { used: number; budget: number | null } | null
  short_window: { pct: number; target_pct: number | null } | null
  slots: { cap: number | null; target: number | null; min: number | null; max: number | null; busy: number; waiting: number
           reserve: number; urgent_waiting: number; hand_cap: number | null; max_concurrent: number | null; enforced: boolean }
  measurement: { measured: string | null; age_s: number | null }
  curve: QuotaView['curve']
  events: { at: string; kind: 'switch' | 'setting' | 'hand'; before: unknown; after: unknown; observed_only: boolean; state: string | null }[]
  param: Record<string, number>
}
export type FirmQuota = { format: string; kill: boolean; modes: AccountMode[]; accounts: AccountQuota[] }

export type TierRow = { class: string; model: string; effort: string; source: 'default' | 'policy'; default_model: string; default_effort: string }
export type TierProvider = { id: string; label: string; efforts: string[]; models: { id: string; label: string }[]; rows: TierRow[] }
export type Tiers = { classes: string[]; providers: TierProvider[] }
// ---------- night report and notifier (firm features "reports" / "notify") ----------
export type ReportLevel = 'overdue' | 'attention' | 'info'
export type ReportMsg = { code: string; params: Record<string, string | number | boolean | null | undefined>; text: string }
export type ReportItem = ReportMsg & { id: string; level: ReportLevel | string; checked: boolean }
export type ReportSection = { key: string; title: string; summary: ReportMsg | null; items: ReportItem[]; more: number }
export type Report = {
  date: string; created: string; window_from: string; window_to: string; delivered: boolean
  items: number; done: number; open: number; sections: ReportSection[]
}
export type ReportListEntry = {
  date: string; created: string; items: number; done: number; open: number
  sections: { key: string; title: string; items: number; attention: number }[]
}
export type ReportList = { reports: ReportListEntry[]; report_time: string; report_enabled: boolean; tz: string; can_edit: boolean }

export type NotifyChannel = 'none' | 'webhook' | 'push' | 'smtp'
export type NotifySettings = {
  channel: NotifyChannel | string; lang: string; tz: string
  quiet_enabled: boolean; quiet_start: string; quiet_end: string; a_breaks_quiet: boolean
  bundle_hours: number; report_enabled: boolean; report_time: string; base_url: string
  smtp_host: string; smtp_port: number; smtp_security: string; smtp_user: string; smtp_from: string; smtp_to: string
  levels: Record<string, string>
}
export type NotifySecretName = 'webhook_url' | 'push_url' | 'smtp_password'
export type NotifyView = {
  settings: NotifySettings
  secrets: Record<NotifySecretName, boolean>
  channels: string[]; levels: string[]; missing: string | null
  queue: { pending: number; sent: number; failed: number; report: number; last_sent: string | null; last_error: string }
}

// ---------- plans view (GET /api/firm/plans, .../<name>/schedule, .../<name>/diff; docs/firm-plans.md) ----------
export type PlanRow = {
  key: string; project: string; id: string; track: string; title: string; hours: number; priority: number | null
  depends_on: string[]; optional: boolean; state: string; halt: string | null
  waiting_on: { key: string; state: string; thread: number | null }[]
}
export type PlanSummary = {
  name: string; title: string; date: string | null; plan_priority: number; sum_h: number; dry_run_end_h: number
  state: 'draft' | 'approved' | 'withdrawn'; approved: boolean; paused: boolean; sha256: string
  drafted_by: string | null; drafted_kind: 'chief' | 'folder' | 'cli' | 'human' | 'unknown'; drafted_at: string | null
  approved_by: string | null; approved_at: string | null
  projects: { id: string; name: string }[]; tasks: PlanRow[]
  waves: { plan: string; known: boolean; state: string | null }[]
  counts: Record<string, number>
}
export type PlansView = {
  format: string; killed: string | null; halt: string | null; plans: PlanSummary[]
  runway: { rest_h: number; slots: number; runway_h: number; tasks: number; pace_factor: number; warn_h: number; warned?: boolean }
  settings: { horizon_h: number }
}
export type PlanScheduleEntry = {
  key: string; project: string; id: string; track: string; title: string; hours: number; optional: boolean
  model: string | null; effort: string | null; priority: number | null; depends_on: string[]
  start_h: number | null; end_h: number | null
}
export type PlanSchedule = {
  name: string; state: string; sha256: string; slots: number; slots_on: number; end_h: number; sum_h: number
  pace_factor: number; entries: PlanScheduleEntry[]; unscheduled: string[]
}
export type PlanFieldChange = { field: string; old: unknown; new: unknown }
export type PlanDiff = {
  same: boolean; plan: PlanFieldChange[]; added: string[]; removed: string[]
  changed: { key: string; fields: PlanFieldChange[] }[]; hours: { old: number; new: number }
}
export type PlanCompare = {
  name: string; state: string; sha256: string; has_base: boolean; base_sha256: string | null
  base_approved_by: string | null; base_approved_at: string | null; diff: PlanDiff | null
}

// Releases view (GET /api/firm/releases, docs/release-view.md)
export type RelStationState = 'done' | 'current' | 'failed' | 'stopped' | 'pending'
export type RelStep = { nr: number | null; kind: string; title: string; status: 'waiting' | 'running' | 'green' | 'red' | 'after_publish'; detail: string; seconds: number | null; log: string | null }
export type RelTrain = {
  id: number; state: string; open: boolean; version: string | null; tag: string | null; commit: string | null; created: string
  finished: string | null; created_by: string; since: string; hours: number | null; stalled: boolean; error: string; release_url: string
  pipeline: { id: string; status: RelStationState }[]; steps: RelStep[]; verify: { what: string; ok: boolean; detail: string }[]
  bump: string | null; phrase?: string
}
export type RelEntry = { section: string; text: string }
export type RelStatus = {
  ok: boolean; error: string; state: string; stale?: boolean; fetched_at: string; age_s: number
  main?: { version: string | null; commit: string; ahead: number | null }
  latest?: { version: string | null; tag: string | null; highest_tag: string | null; lagging: boolean }
  unreleased?: { count: number; shown: RelEntry[]; more: number; bump: string | null; next_version: string | null }
}
export type RelBlocker = { code: string; detail: string; hours: number | null; on_it: string | null }
export type RelRepo = {
  id: string; name: string; remote: string; project: string | null; kind: string; branch: string; enabled: boolean
  approval: string; release_by: string; status: RelStatus | null; refreshing: boolean; train: RelTrain | null
  blocker: RelBlocker | null; actions: { start: boolean; refresh: boolean; cancel: boolean; approve: boolean }
}
export type Releases = { format: string; generated: string; paused: boolean; can_write: boolean; stations: string[]; repos: RelRepo[] }

// ---- issue watch view (docs/firm-issues-view.md)
export type IssueStage = 'analysis' | 'task' | 'build' | 'release' | 'reply' | 'close' | 'done'
export type IssueCase = {
  id: number; repo_id: string; remote: string; number: number; key: string; kind: 'issue' | 'pr'; title: string; url: string
  forge_state: 'open' | 'closed'; stage: IssueStage; next_stages: IssueStage[]; odd: string[]; human_required: boolean
  own_issue: boolean; comments: number; opened_ts: number | null; answer_due: number | null; answer_window_h: number | null
  answered_at: number | null; overdue: boolean; reporter_forge: string | null; reporter_id: number | null; reporter_login: string
  reporter_trusted?: boolean; reporter_alone?: boolean
  fix_path?: string; fix_pattern?: string; proof_id?: number | null; final_at?: number | null
}
export type IssueRepo = { id: string; remote: string; forge_url: string; forge: string; project: string; enabled: boolean; paused: boolean; has_token: boolean; poll_s: number | null; token_warning?: string | null }
export type IssueOverview = { open: number; overdue: number; human_required: number; drafts_pending: number; tasks_open: number; repos: number }
export type IssueList = {
  overview: IssueOverview; repos: IssueRepo[]; tokens: { forge: string; fingerprint: string }[]; policy: Record<string, 'draft' | 'trusted_alone'>
  stages: IssueStage[]; levels: string[]; footer: string; now: number; cases: IssueCase[]; total: number
}
export type IssueDraft = {
  id: number; case_id: number; stage: IssueStage; action: 'comment' | 'close'; body: string
  state: 'pending' | 'approved' | 'rejected' | 'posted' | 'failed'; created_by: string; created: number
  decided_by: string | null; decided: number | null; posted: number | null; error: string | null
  kind?: 'interim' | 'final' | 'close'; way?: 'human' | 'alone' | ''
}
export type IssueTask = { id: number; thread_id: number | null; state: 'open' | 'closed'; created: number; notes: number }
export type IssueReporter = { forge: string; user_id: number; login: string; trusted: boolean; alone: boolean; note: string; first_seen: number | null; last_seen: number | null; open_cases?: number; ledger?: Record<string, number> }
export type IssueLedgerRow = { id: number; forge: string; user_id: number; repo_id: string; number: number; kind: string; at: string; via: string }
export type IssueCaseDetail = {
  case: IssueCase; reporter: IssueReporter | null; tasks: IssueTask[]; drafts: IssueDraft[]; ledger: IssueLedgerRow[]
  may_act_alone: Record<string, boolean>
  analysis?: IssueAnalysis | null; proofs?: IssueProof[]; proof?: IssueProof | null
  analysis_mode?: 'trusted' | 'all' | 'manual'; footers?: { human: string; alone: string }
}
export type IssueAnalysis = {
  id: number; state: 'preparing' | 'queued' | 'done' | 'failed'; classification: string; summary: string; task_title: string; task_text: string
  reply: string; question: string; fix_path: string; fix_pattern: string; error: string | null; created: number; finished: number | null
  snapshot: boolean; commit_sha: string
}
export type IssueProofCheck = { what: string; key?: string; ok: boolean; detail: string }
export type IssueProof = {
  id: number; kind: 'release' | 'no_fix'; tag: string; release_url: string; path: string; pattern: string; ok: boolean
  checks: IssueProofCheck[]; reason: string; created: number
}

// ---- knowledge view (docs/knowledge-view.md); shapes of backend/firm/knowledge.py
export type KnowledgeDocRow = {
  path: string; kind: string; name: string; title: string; description: string; type: string; rev: number; size: number
  updated: string; updated_by: string; washed: string[]; snippet?: string
}
export type KnowledgeList = {
  docs: KnowledgeDocRow[]; total: number; counts: Record<string, number>; kinds: { kind: string; folder: string }[]
  summary: { counts: Record<string, number>; total: number; fts: boolean; adopted: string[]; index_lines: number }
}
export type KnowledgeLink = { style: string; target: string; path: string | null; title: string; found: boolean }
export type KnowledgeBacklink = { path: string; title: string; kind: string }
export type KnowledgeDoc = KnowledgeDocRow & {
  content: string; sha256: string; editable: boolean; links: KnowledgeLink[]; backlinks: KnowledgeBacklink[]; changed?: boolean
}
export type KnowledgeRevision = { rev: number; at: string; by: string; sha256: string; size: number; kept?: boolean; deleted?: boolean; washed?: string[] }
export type KnowledgeRevisionView = { path: string; rev: number; sha256: string; washed: string[]; content: string }
export type KnowledgeIndex = { path: string; kind: string | null; content: string }
// ---------- updates view (firm feature "update_watch", docs/update-watch.md and docs/firm-updates.md) ----------
export type WatchSample = {
  at?: number; present?: boolean; status?: string | null; health?: string | null; restarts?: number; minutes?: number
  errors?: number; log_read?: boolean; probe_ok?: boolean | null; image_ok?: boolean
}
export type WatchRunSummary = {
  id: string; phase: string; started: number; finished: number | null; from_digest: string | null; to_digest: string | null
  before: WatchSample | null; after: WatchSample | null; reasons: string[]; detail: string
}
export type WatchItem = {
  id: string; kind: 'own' | 'label' | 'project'; name: string; project: string | null; service: string | null
  image: string | null; status: string | null; health: string | null; present: boolean; state: string
  mode: 'observe' | 'apply'; settings: { mode: string; probe: string; window: string; maturity_days: number | null }
  effective: { maturity_days: number; window: string; probe: string }
  check: { state: string; error: string | null; last: number | null; requested: boolean }
  current_digest: string | null; candidate_digest: string | null; candidate_seen: number | null; mature_at: number | null
  newer_tag: string | null; blocked_digest: string | null; apply_blocker: string | null; active_run: string | null
  detail: string; last_seen: number | null
  hold: { on: boolean; until: number | null; by: string | null }
  skipped: boolean; skipped_tag: boolean
  apply_now: { pending: boolean; blocker: string | null }
  window_open: boolean; last_run: WatchRunSummary | null
}
export type WatchRun = WatchRunSummary & { item_id: string; key: string }
export type UpdateWatchView = {
  items: WatchItem[]; runs: WatchRun[]; projects: { project: string; added_by: string; added: number }[]
  registries: { host: string; username: string; fingerprint: string }[]; kill_switch: boolean
  own: { version: string; managed_by: string }
  defaults: { maturity_days: number; window: string; check_hours: number; settle_s: number }
}
export type WatchProtocol = WatchRunSummary & { key: string; image: string; steps: { at: number; kind: string; detail: string; reasons: string[] }[] }

// ---- machines (docs/remote-machines.md) ----
export type MachineLevel = 'read' | 'folders' | 'full'
export type MachineKind = 'desktop' | 'laptop' | 'server' | 'nas'
export type MachineSystem = 'linux' | 'macos' | 'windows'
export type MachineState = 'pairing' | 'ready' | 'unreachable' | 'revoked'
export type MachineGrant = { project_id: string; level: MachineLevel; folders: string[] }
export type AuditLine = { id: number; ts: string; machine_id: string; actor: string; op: string; target: string; result: string; detail: string; ms: number }
export type MachinePairing = {
  code_expires_in: number
  links: { linux: string; macos: string; windows: string; line_unix: string; line_windows: string }
}
export type Machine = {
  id: string; name: string; kind: MachineKind; system: MachineSystem; state: MachineState
  ceiling: MachineLevel | null; roots: string[]; address: string | null; port: number | null; user: string | null
  fingerprints: string[]; created_by: string; created_at: string; paired_at: string | null; last_seen: string | null
  last_error: string | null; revoked_at: string | null; remote_removed: string | null
  info: { hostname?: string; os?: string; addresses?: string[] } | null
  pairing_open: boolean; pair_expires: number | null; has_key: boolean
  grants?: MachineGrant[]; audit?: AuditLine[]; pairing?: MachinePairing
}
export type MachineList = { machines: Machine[]; levels: MachineLevel[]; kinds: MachineKind[]; systems: MachineSystem[] }
export type MachineChoice = { id: string; name: string; kind: MachineKind; system: MachineSystem; state: MachineState; level: MachineLevel; folders: string[] }
export type MachineCreate = { name: string; kind: MachineKind; system: MachineSystem; level: MachineLevel; folders: string[]; projects?: string[]; origin: string }
export type GrantBody = { project: string; level: MachineLevel; folders: string[] }

// Import of existing projects (docs/project-import.md)
export type ImportDuplicate = { project_id: string; project_name: string; reason: 'folder' | 'repository' | 'name'; block: boolean }
export type ImportEntry = {
  root: string; path: string; name: string; stack: string[]; git: boolean; readme: boolean; tests: boolean
  test_hint: string; descr: string; duplicate: ImportDuplicate | null; via?: 'workspace' | 'recent'; workspace?: string
}
export type ImportGroup = { label: string; via: 'workspace' | 'recent'; projects: ImportEntry[] }
export type ImportSources = { roots: { id: string; label: string }[]; folder_hint: string; github: boolean; limit_mb: number }
export type ImportDone = {
  project: Project; stack: string[]; readme: boolean; tests: boolean; test_hint: string; branch: string
  skipped_secrets: number
}
export type ImportRow = { root: string; path: string; ok: boolean; error?: string; status?: number } & Partial<ImportDone>
