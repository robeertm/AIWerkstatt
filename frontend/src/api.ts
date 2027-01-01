import type {
  Me, User, Provider, Project, ThreadSummary, ThreadDetail, FileListing,
  UsageSummary, LimitStatus, UpdateInfo, GithubStatus, ActivityItem, ScanResult, PublishStatus,
  LiveFeed, Decision, BookRequest, Proposal, DecisionList, RequestList,
  Machine, MachineList, MachineChoice, MachineCreate, MachineGrant, GrantBody, AuditLine,
} from './types'
import type { Classified, Credential, Signin } from './signin'
import { explain } from './friendly'
import { securityHeaders, nextStep } from './security/csrf'
import { requestConfirm } from './security/confirm'

// Server reachability, shared with the offline banner (App.tsx): any network failure flips it, any answer flips it back.
let offline = false
const listeners = new Set<() => void>()
const setOffline = (v: boolean) => { if (v !== offline) { offline = v; listeners.forEach((f) => f()) } }
export const subscribeOffline = (f: () => void) => { listeners.add(f); return () => { listeners.delete(f) } }
export const isOffline = () => offline

// Every call in this file goes through this fetch: a failed connection becomes a friendly error, never "Failed to fetch".
const rawFetch = window.fetch.bind(window)
const fetch = (input: RequestInfo | URL, init?: RequestInit): Promise<Response> =>
  rawFetch(input, init).then(
    (r) => { setOffline(false); return r },
    () => { setOffline(true); const e = new Error(explain({ network: true })) as Error & { network?: boolean }; e.network = true; throw e },
  )

async function j<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let raw = ''
    let needLogin = false
    let confirm: 'failed' | 'expired' | undefined
    let duplicate: { project_id: string; project_name: string } | undefined
    try { const b = await r.json(); raw = String(b.error || ''); needLogin = !!b.need_login; duplicate = b.duplicate?.project_id ? b.duplicate : undefined; confirm = b.confirm_failed ? 'failed' : b.confirm_expired ? 'expired' : undefined } catch { /* not JSON (proxy page): the status decides */ }
    const e = new Error(explain({ status: r.status, raw, needLogin, confirm })) as Error & { status?: number; duplicate?: { project_id: string; project_name: string } }
    e.status = r.status
    if (duplicate) e.duplicate = duplicate
    throw e
  }
  return r.json() as Promise<T>
}

// Every unsafe call carries the CSRF token (cookie `aiw_csrf`). A refused token is refreshed with GET /api/me and
// retried once; a "confirm required" answer opens the confirmation dialog and retries with its token (see
// docs/sign-in-security.md). The body is serialised once so the retry sends exactly the bytes that were confirmed.
const send = (url: string, method: string, body: string | undefined, confirmToken?: string) =>
  fetch(url, {
    method,
    headers: { ...(body ? { 'Content-Type': 'application/json' } : {}), ...securityHeaders(method, document.cookie, confirmToken) },
    body,
  })

async function secured(url: string, method: string, body: string | undefined): Promise<Response> {
  let token: string | undefined
  let csrfRetried = false
  for (;;) {
    const r = await send(url, method, body, token)
    if (r.status !== 403) return r
    const data = await r.clone().json().catch(() => null)
    const step = nextStep(r.status, data, { csrfRetried, confirmed: !!token })
    if (step.kind === 'csrf') { csrfRetried = true; await fetch('/api/me').catch(() => null); continue }
    if (step.kind === 'confirm') {
      const got = await requestConfirm({ purpose: step.purpose, method, path: url.split('?')[0], body })
      if (!got) throw new Error(explain({ cancelled: true }))
      token = got
      continue
    }
    return r
  }
}

const req = (url: string, method: string, body?: unknown) => secured(url, method, body ? JSON.stringify(body) : undefined)

export const getHealth = () => fetch('/api/health').then(j<{ ok: boolean; version: string; providers: string[] }>)

// auth
export const getMe = () => fetch('/api/me').then(j<Me>)
export type SecondFactorStep = { methods?: string[]; passkey?: unknown }
export type LoginAnswer = { user?: User; second_factor?: SecondFactorStep }
export const login = (name: string, secret: { pin: string } | { password: string }) =>
  req('/api/login', 'POST', { name, ...secret }).then(j<LoginAnswer>)
export const loginSecond = (body: { method: 'totp' | 'recovery'; code: string } | { method: 'passkey'; credential: unknown }) =>
  req('/api/login/second', 'POST', body).then(j<{ user: User }>)
export const logout = () => req('/api/logout', 'POST').then(j<{ ok: boolean }>)
export const changePin = (pin: string) => req('/api/me/pin', 'POST', { pin }).then(j<{ ok: boolean }>)

// setup wizard, switch page, demo company (docs/firm-setup.md): admins only, reachable while the company is off
export const getSetup = () => fetch('/api/setup').then(j<import('./types').SetupInfo>)
export const applySetup = (body: import('./types').SetupApplyBody) =>
  req('/api/setup/apply', 'POST', body).then(j<{ status: import('./types').SetupState; accounts: string[]; budgets: string[]; demo: boolean }>)
export const skipSetup = () => req('/api/setup/skip', 'POST', {}).then(j<import('./types').SetupState>)
export const getSwitches = () => fetch('/api/setup/switches').then(j<import('./types').SwitchPage>)
export const setSwitch = (key: string, on: boolean) =>
  req(`/api/setup/switches/${encodeURIComponent(key)}`, 'PUT', { on }).then(j<import('./types').SwitchPage>)
export const emergencyStop = () => req('/api/setup/emergency-stop', 'POST', {}).then(j<import('./types').SwitchPage>)
export const demoOn = (lang: string) => req('/api/setup/demo', 'POST', { lang }).then(j<{ made: boolean; status: import('./types').SetupState }>)
export const demoOff = () => req('/api/setup/demo', 'DELETE').then(j<{ removed: number; status: import('./types').SetupState }>)

// users
export const getUsers = () => fetch('/api/users').then(j<{ users: User[] }>)
export const addUser = (name: string, pin: string, role: string, emoji: string) =>
  req('/api/users', 'POST', { name, pin, role, emoji }).then(j<{ user: User }>)
export const removeUser = (name: string) => req(`/api/users/${encodeURIComponent(name)}`, 'DELETE').then(j<{ ok: boolean }>)
export const setUserRole = (name: string, role: string) =>
  req(`/api/users/${encodeURIComponent(name)}/role`, 'POST', { role }).then(j<{ user: User }>)
export const resetUserFactors = (name: string) =>
  req(`/api/users/${encodeURIComponent(name)}/factors`, 'DELETE').then(j<{ ok: boolean }>)

// sign-in security (docs/sign-in-security.md)
export type Factors = {
  totp: { on: boolean; created?: string | null }
  passkeys: { id: string; label: string; created: string | null; last_used: string | null }[]
  recovery_left: number; password_set: boolean
}
export const getFactors = () => fetch('/api/me/factors').then(j<Factors>)
export const totpBegin = () => req('/api/me/factors/totp/begin', 'POST').then(j<{ secret: string; uri: string }>)
export const totpFinish = (code: string) => req('/api/me/factors/totp/finish', 'POST', { code }).then(j<{ ok: boolean; recovery_codes?: string[] }>)
export const totpRemove = () => req('/api/me/factors/totp', 'DELETE').then(j<{ ok: boolean }>)
export const passkeyBegin = () => req('/api/me/factors/passkey/begin', 'POST').then(j<unknown>)
export const passkeyFinish = (credential: unknown, label: string) =>
  req('/api/me/factors/passkey/finish', 'POST', { credential, label }).then(j<{ ok: boolean; id: string; recovery_codes?: string[] }>)
export const passkeyRemove = (id: string) => req(`/api/me/factors/passkey/${encodeURIComponent(id)}`, 'DELETE').then(j<{ ok: boolean }>)
export const newRecoveryCodes = () => req('/api/me/factors/recovery', 'POST').then(j<{ recovery_codes: string[] }>)
export const setPassword = (password: string) => req('/api/me/password', 'POST', { password }).then(j<{ ok: boolean }>)
export const removePassword = () => req('/api/me/password', 'DELETE').then(j<{ ok: boolean }>)
export type ConfirmBegin = { id: string; purpose: string; expires_in: number; methods: string[]; passkey?: unknown }
export const confirmBegin = (method: string, path: string, body: string | undefined) =>
  req('/api/confirm/begin', 'POST', { method, path, body: body ?? '' }).then(j<ConfirmBegin>)
export const confirmFinish = (body: Record<string, unknown>) =>
  req('/api/confirm/finish', 'POST', body).then(j<{ token: string; expires_in: number }>)
export type SecuritySettings = { require_admin_2fa: boolean; since?: string | number | null; grace_hours?: number }
export const getSecuritySettings = () => fetch('/api/security/settings').then(j<SecuritySettings>)
export const setSecuritySettings = (require_admin_2fa: boolean) =>
  req('/api/security/settings', 'POST', { require_admin_2fa }).then(j<SecuritySettings>)

// providers
export const getProviders = () => fetch('/api/providers').then(j<{ providers: Provider[] }>)
// Answers whose body matters on failure too (sign-in reasons, "that is an API key"): status + parsed body, no throw.
async function body<T>(r: Response): Promise<{ ok: boolean; status: number; data: T }> {
  let data = {} as T
  try { data = await r.json() } catch { /* not JSON: the status decides */ }
  return { ok: r.ok, status: r.status, data }
}
export const connectProvider = (id: string, mode: string, value: string, acceptApiKey = false) =>
  req(`/api/providers/${id}/credentials`, 'POST', { mode, value, accept_api_key: acceptApiKey }).then(body<{ ok?: boolean; kind?: string; need_accept?: boolean; credential?: Credential }>)
export const replaceProvider = (id: string, value: string, acceptApiKey = false) =>
  req(`/api/providers/${id}/replace`, 'POST', { value, accept_api_key: acceptApiKey })
    .then(body<{ ok?: boolean; code?: string; result?: string; kind?: string; need_accept?: boolean; credential?: Credential }>)
export const checkProviderValue = (id: string, value: string) =>
  req(`/api/providers/${id}/check`, 'POST', { value }).then(j<Classified>)
export const probeProvider = (id: string) =>
  req(`/api/providers/${id}/probe`, 'POST').then(j<{ state: string; credential: Credential | null }>)
export const startSignin = (id: string) => req(`/api/providers/${id}/signin`, 'POST').then(body<Signin | { code: string }>)
export const getSignin = (id: string, sid: string) => fetch(`/api/providers/${id}/signin/${sid}`).then(body<Signin>)
export const sendSigninCode = (id: string, sid: string, code: string) =>
  req(`/api/providers/${id}/signin/${sid}/code`, 'POST', { code }).then(body<Signin | { code: string }>)
export const cancelSignin = (id: string, sid: string) => req(`/api/providers/${id}/signin/${sid}`, 'DELETE').then(body<Signin>)
export const copilotSettings = (settings: { host?: string; models?: string[] }) =>
  req('/api/providers/copilot/settings', 'PUT', settings).then(body<{ ok?: boolean; code?: string; copilot?: import('./types').CopilotInfo }>)
export const patchAccountBudget = (id: string, budgetCredits: number | null) =>
  req(`/api/firm/accounts/${encodeURIComponent(id)}`, 'PATCH', { budget_credits: budgetCredits }).then(body<{ budget_credits?: number | null; error?: string }>)
export const disconnectProvider = (id: string) => req(`/api/providers/${id}/credentials`, 'DELETE').then(j<{ ok: boolean }>)

// projects
export const getProjects = () => fetch('/api/projects').then(j<{ projects: Project[]; me: string }>)
export const getProject = (id: string) => fetch(`/api/projects/${id}`).then(j<{ project: Project; threads: ThreadSummary[]; publish: PublishStatus }>)
export const createProject = (p: { name: string; emoji: string; desc: string; idea: string; provider: string; model?: string; effort?: string }) =>
  req('/api/projects', 'POST', p).then(j<{ project: Project }>)
export const deleteProject = (id: string) => req(`/api/projects/${id}`, 'DELETE').then(j<{ ok: boolean }>)
export const setReadingProof = (id: string, reading_proof: 'default' | 'on' | 'off') =>
  req(`/api/projects/${id}/settings`, 'POST', { reading_proof }).then(j<{ ok: boolean; project: Project }>)
export const setProjectSettings = (id: string, provider: string, model: string, effort: string) =>
  req(`/api/projects/${id}/settings`, 'POST', { provider, model, effort }).then(j<{ ok: boolean; project: Project }>)

// import of existing projects
export const getImportSources = () => fetch('/api/import/sources').then(j<import('./types').ImportSources>)
export const scanImport = () => fetch('/api/import/scan').then(j<{ projects: import('./types').ImportEntry[] }>)
export const getImportWorkspaces = () => fetch('/api/import/workspaces').then(j<{ groups: import('./types').ImportGroup[] }>)
export const importRepo = (b: { url: string; token?: string; use_github?: boolean; provider: string; force?: boolean }) =>
  req('/api/import/repo', 'POST', b).then(j<import('./types').ImportDone>)
export const importFolders = (items: { root: string; path: string; force?: boolean }[], provider: string) =>
  req('/api/import/folders', 'POST', { items, provider }).then(body<{ results?: import('./types').ImportRow[]; error?: string }>)

// threads
export const createThread = (id: string, title: string, request: string, model?: string, machine?: string, folder?: string) =>
  req(`/api/projects/${id}/threads`, 'POST', { title, request, ...(model ? { model } : {}), ...(machine ? { machine, ...(folder ? { folder } : {}) } : {}) }).then(j<{ id: number }>)
export const getThread = (tid: number) => fetch(`/api/threads/${tid}`).then(j<ThreadDetail>)
export const addComment = (tid: number, text: string) => req(`/api/threads/${tid}/comment`, 'POST', { text }).then(j<{ ok: boolean }>)
export const compactThread = (tid: number) => req(`/api/threads/${tid}/compact`, 'POST').then(j<{ ok: boolean }>)
export const stopThread = (tid: number) => req(`/api/threads/${tid}/stop`, 'POST').then(j<{ ok: boolean }>)
export const reviewThread = (tid: number, decision: 'approve' | 'reject') =>
  req(`/api/threads/${tid}/review`, 'POST', { decision }).then(j<{ ok: boolean; deploying: boolean }>)

// files
export const getFiles = (id: string, path: string) =>
  fetch(`/api/projects/${id}/files?path=${encodeURIComponent(path)}`).then(j<FileListing>)
export const fileRawUrl = (id: string, path: string) =>
  `/api/projects/${id}/files/raw?path=${encodeURIComponent(path)}`

export const markSeen = (tid: number) => req(`/api/threads/${tid}/seen`, 'POST').then(j<{ ok: boolean }>)
export const getLive = (tid: number, offset: number) => fetch(`/api/threads/${tid}/live?offset=${offset}`).then(j<LiveFeed>)

// visibility
export const getActivity = (id: string) => fetch(`/api/projects/${id}/activity`).then(j<{ activity: ActivityItem[] }>)
export const getUsage = () => fetch('/api/usage').then(j<UsageSummary>)
export const getModelUsage = () => fetch('/api/model-usage').then(j<import('./types').ModelUsage>)
export const getVault = (id: string) => fetch(`/api/projects/${id}/vault`).then(j<import('./types').VaultData>)
export const getPlanLimit = () => fetch('/api/planlimit').then(j<import('./types').PlanLimit>)
export const setPoolSlots = (active: number) => req('/api/pool/slots', 'POST', { active }).then(j<{ ok: boolean; active: number | null; max: number }>)
export const setQueuePriority = (thread: number, action: import('./types').QueueAction, position?: number) =>
  req(`/api/queue/${thread}/priority`, 'POST', position == null ? { action } : { action, position })
    .then(async (r) => { const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(explain({ status: r.status, raw: String(d.error || '') })); return d as { ok: boolean; unchanged: boolean } })
export const getQuota = () => fetch('/api/quota').then(j<import('./types').QuotaView>)
export const getFirmQuota = () => fetch('/api/firm/quota').then(j<import('./types').FirmQuota>)
export const setFirmQuota = (id: string, body: { mode?: 'off' | 'observe' | 'on'; hand_cap?: number | null; reason?: string }) =>
  req(`/api/firm/quota/${encodeURIComponent(id)}`, 'PUT', body).then(j<import('./types').FirmQuota>)
export const getTiers = () => fetch('/api/firm/tiers').then(j<import('./types').Tiers>)
export const setTier = (body: { provider: string; class: string; model: string; effort: string }) =>
  req('/api/firm/tiers', 'PUT', body).then(j<import('./types').Tiers>)
export const resetTier = (body: { provider: string; class: string }) =>
  req('/api/firm/tiers', 'DELETE', body).then(j<import('./types').Tiers>)
// night report and notifier (admin; 404 = area switched off)
export const getReports = () => fetch('/api/firm/reports').then(j<import('./types').ReportList>)
export const getReport = (day: string) => fetch(`/api/firm/reports/${encodeURIComponent(day)}`).then(j<import('./types').Report>)
export const checkReportItem = (day: string, id: string, checked: boolean) =>
  req(`/api/firm/reports/${encodeURIComponent(day)}/items/${encodeURIComponent(id)}`, 'POST', { checked })
    .then(j<{ ok: boolean; checked: boolean; open: number; done: number }>)
export const runReport = () => req('/api/firm/reports/run', 'POST').then(j<{ ok: boolean; date: string | null; items: number }>)
export const getNotify = () => fetch('/api/firm/notify').then(j<import('./types').NotifyView>)
export const putNotify = (body: Record<string, unknown>) => req('/api/firm/notify', 'PUT', body).then(j<import('./types').NotifyView>)
// The value goes in the body only, never in a URL, and is not kept anywhere by this file.
// The answer is {ok, fingerprint} only; the yes/no list is read again from the settings view.
export const putNotifySecret = async (name: import('./types').NotifySecretName, value: string) => {
  const r = await req(`/api/firm/notify/secret/${name}`, 'PUT', { value }).then(j<{ ok: boolean; fingerprint: string }>)
  const v = await getNotify()
  return { ...r, secrets: v.secrets }
}
export const deleteNotifySecret = (name: import('./types').NotifySecretName) =>
  req(`/api/firm/notify/secret/${name}`, 'DELETE').then(j<{ ok: boolean; secrets: import('./types').NotifyView['secrets'] }>)
/** 502 is an answer here ("the test failed", with the reason), not a broken server. */
export const testNotify = () => req('/api/firm/notify/test', 'POST').then(async (r) => {
  const d = await r.json().catch(() => ({})) as { ok?: boolean; message?: string }
  if (r.status !== 502 && !r.ok) throw new Error(explain({ status: r.status, raw: String((d as { error?: string }).error || '') }))
  return { ok: r.ok && d.ok !== false, message: String(d.message || '') }
})
export const setQuotaMode = (mode: 'off' | 'observe' | 'on') => req('/api/quota', 'POST', { mode }).then(j<import('./types').QuotaView>)
export const getPool = () => fetch('/api/pool').then(j<import('./types').PoolSnapshot>)
export const getReviewFlow = () => fetch('/api/review/flow').then(j<import('./types').ReviewFlow>)
export const setReviewSettings = (settings: { review_slots?: number; rounds_max?: number }) =>
  req('/api/review/runner/mode', 'POST', settings).then(j<{ mode: string; review_slots: number; rounds_max: number }>)
export const getLimit = () => fetch('/api/limit').then(j<LimitStatus>)
export const getUpdate = (force?: boolean) => fetch('/api/update' + (force ? '?force=1' : '')).then(j<UpdateInfo>)
/** What a refused start looks like: busy (tasks work: offer "after current tasks"), no updater (offer the set-up
 *  click) or held (the admin keeps this version). Refusals come back as values, not as errors. */
export type UpdateRefusal =
  | { ok: false; kind: 'busy'; message: string; running: number; waiting: number }
  | { ok: false; kind: 'no_updater' | 'held' | 'no_previous'; message: string }
async function startRequest(url: string, when: 'now' | 'after_tasks'):
  Promise<{ ok: true; scheduled?: boolean; target?: string } | UpdateRefusal> {
  const r = await req(url, 'POST', { when })
  if (r.status === 409) {
    const d = await r.clone().json().catch(() => ({} as Record<string, unknown>))
    if (d.code === 'busy')
      return { ok: false, kind: 'busy', message: String(d.error || ''), running: Number(d.running || 0), waiting: Number(d.waiting || 0) }
    if (d.code === 'no_updater' || d.code === 'held' || d.code === 'no_previous')
      return { ok: false, kind: d.code, message: String(d.error || '') }
  }
  const d = await j<{ ok: boolean; scheduled?: boolean; target?: string }>(r)
  return { ok: true, scheduled: !!d.scheduled, target: d.target }
}
/** Start the update (`now`) or arm it for after the running tasks. */
export const installUpdate = (when: 'now' | 'after_tasks' = 'now') => startRequest('/api/update/install', when)
/** Go back to the previous version (same guard as an update). */
export const rollbackUpdate = (when: 'now' | 'after_tasks' = 'now') => startRequest('/api/update/rollback', when)
export const getUpdateSettings = () => fetch('/api/update/settings').then(j<import('./types').UpdateSettings>)
export const putUpdateSettings = (patch: { auto?: boolean; hold?: boolean }) =>
  req('/api/update/settings', 'PUT', patch).then(j<import('./types').UpdateSettings>)
/** Add the update sidecar to an install that lacks it (one click). */
export const setupUpdater = async (): Promise<{ ok: boolean; result?: string; message?: string }> => {
  const r = await req('/api/update/setup-updater', 'POST')
  const d = await r.json().catch(() => ({} as Record<string, unknown>))
  return r.ok ? { ok: true, result: String(d.result || '') } : { ok: false, message: String((d as { error?: string }).error || '') }
}
export const cancelUpdate = () => req('/api/update/install', 'DELETE').then(j<{ ok: boolean }>)
export const getUpdateStatus = () => fetch('/api/update/status').then(j<import('./types').UpdateGuard>)

// company view
export const getFirm = () => fetch('/api/firm').then(j<import('./types').FirmView>)
/** Kill switch of one background service; needs the admin's own PIN again (fresh confirmation). */
export const setServiceOff = (name: string, off: boolean, pin: string) =>
  req(`/api/firm/services/${encodeURIComponent(name)}/${off ? 'off' : 'on'}`, 'POST', { pin }).then(j<{ ok: boolean; changed: boolean; service: import('./types').FirmService }>)

export const getFirmFlow = () => fetch('/api/firm/flow').then(j<import('./types').FirmFlow>)
export const getFirmCapacity = () => fetch('/api/firm/capacity').then(j<import('./types').FirmCapacity>)
/** Switch a department down or up again; needs the admin's own PIN again (fresh confirmation). */
export const setDepartmentOn = (dept: string, on: boolean, pin: string) =>
  req(`/api/firm/capacity/departments/${encodeURIComponent(dept)}/${on ? 'on' : 'off'}`, 'POST', { pin }).then(j<{ ok: boolean; department: import('./types').CapacityDept }>)

// github account (for publishing)
export const getGithub = () => fetch('/api/github').then(j<GithubStatus>)
export const connectGithub = (token: string) => req('/api/github', 'POST', { token }).then(j<{ ok: boolean; login: string }>)
export const disconnectGithub = () => req('/api/github', 'DELETE').then(j<{ ok: boolean }>)

// publish / release
export const scanPublish = (id: string) => req(`/api/projects/${id}/publish/scan`, 'POST').then(j<{ scan: ScanResult; has_files: boolean }>)
export const publishProject = (id: string, repo: string, priv: boolean) =>
  req(`/api/projects/${id}/publish`, 'POST', { repo, private: priv }).then(j<{ ok: boolean; full_name: string; html_url: string; visibility: string; status: PublishStatus }>)
export const releaseProject = (id: string, version: string, notes: string) =>
  req(`/api/projects/${id}/release`, 'POST', { version, notes }).then(j<{ ok: boolean; tag: string; html_url: string; status: PublishStatus }>)
export const exportUrl = (id: string) => `/api/projects/${id}/publish/export`

// live URL from the current host + the project's port (never a hard-coded host).
export const liveUrl = (port: number | null | undefined): string | null =>
  port ? `${location.protocol}//${location.hostname}:${port}` : null

// decision register and request book (admins; docs/firm-book.md)
const qs = (o: Record<string, string | number | boolean | undefined>) => {
  const p = new URLSearchParams()
  Object.entries(o).forEach(([k, v]) => { if (v !== undefined && v !== '' && v !== false) p.set(k, String(v)) })
  const t = p.toString(); return t ? `?${t}` : ''
}
export const getDecisions = (f: { state?: string; topic?: string; q?: string }) =>
  fetch('/api/firm/decisions' + qs({ ...f, limit: 200 })).then(j<DecisionList>)
export const saveDecision = (d: { topic: string; key: string; state: string; text: string }) =>
  req('/api/firm/decisions', 'POST', d).then(j<{ decision: Decision; created: boolean }>)
export const getBookRequests = (f: { state?: string; project?: string; q?: string; open?: boolean }) =>
  fetch('/api/firm/requests' + qs({ ...f, open: f.open ? 1 : undefined, limit: 200 })).then(j<RequestList>)
export const createBookRequest = (r: { quote: string; project: string }) =>
  req('/api/firm/requests', 'POST', r).then(j<{ request: BookRequest }>)
export const setRequestState = (id: number, b: { state: string; proof?: string; waiting_for?: string }) =>
  req(`/api/firm/requests/${id}/status`, 'POST', b).then(j<{ request: BookRequest }>)
export const getProposals = () => fetch('/api/firm/proposals?state=pending').then(j<{ proposals: Proposal[] }>)
export const decideProposal = (id: number, approve: boolean) =>
  req(`/api/firm/proposals/${id}/decide`, 'POST', { approve }).then(j<{ proposal: Proposal }>)
export const getRelated = () => fetch('/api/firm/related').then(j<import('./types').RelatedView>)
export const setRelated = (apps: import('./types').RelatedItem[]) =>
  req('/api/firm/related', 'PUT', { apps }).then(j<{ ok: boolean; items: import('./types').RelatedItem[] }>)

// plans view (docs/firm-plans.md): read for admins; every write is an admin session, approval also needs the own PIN
const planUrl = (name: string, rest = '') => `/api/firm/plans/${encodeURIComponent(name)}${rest}`
export const getPlans = () => fetch('/api/firm/plans').then(j<import('./types').PlansView>)
export const getPlanSchedule = (name: string, slots?: number) =>
  fetch(planUrl(name, '/schedule') + (slots ? `?slots=${slots}` : '')).then(j<import('./types').PlanSchedule>)
export const getPlanDiff = (name: string) => fetch(planUrl(name, '/diff')).then(j<import('./types').PlanCompare>)
export const approvePlan = (name: string, sha256: string, pin: string) =>
  req(planUrl(name, '/approve'), 'POST', { sha256, confirm: pin }).then(j<{ name: string }>)
export const withdrawPlan = (name: string, reason: string) => req(planUrl(name, '/withdraw'), 'POST', { reason }).then(j<{ ok: boolean }>)
export const pausePlan = (name: string, paused: boolean) => req(planUrl(name, paused ? '/pause' : '/resume'), 'POST').then(j<{ ok: boolean }>)
export const setPlanPriority = (name: string, value: number) => req(planUrl(name, '/priority'), 'POST', { value }).then(j<{ ok: boolean }>)
export const deletePlan = (name: string) => req(planUrl(name), 'DELETE').then(j<{ ok: boolean }>)
export const planEntryOption = (target: string, reason = '') => req('/api/firm/plan-entries/option', 'POST', { target, reason }).then(j<{ ok: boolean }>)

// releases view and release trains (docs/release-view.md, docs/release-train.md); the start asks for a fresh confirmation,
// the approval brings its own single-use token (confirm, then approve)
export const getReleases = () => fetch('/api/firm/releases').then(j<import('./types').Releases>)
export const refreshRepo = (id: string) => req(`/api/firm/repos/${encodeURIComponent(id)}/refresh`, 'POST').then(j<{ ok: boolean }>)
export const startTrain = (repo: string) => req(`/api/firm/repos/${encodeURIComponent(repo)}/train`, 'POST').then(j<{ id: number }>)
export const cancelTrain = (id: number) => req(`/api/firm/trains/${id}/cancel`, 'POST', { reason: 'cancelled in the releases view' }).then(j<{ id: number }>)
export const confirmTrain = (id: number) => req(`/api/firm/trains/${id}/confirm`, 'POST').then(j<{ token: string; expires_in: number; phrase: string }>)
export const approveTrain = (id: number, token: string) => req(`/api/firm/trains/${id}/approve`, 'POST', { confirm: token }).then(j<{ id: number }>)

// ---- issue watch (docs/issue-watch.md, docs/firm-issues-view.md): reads for admins; every write is admin-only, posting asks to confirm
const iss = '/api/firm/issues'
export const getIssues = (f: { repo?: string; open?: boolean } = {}) => {
  const q = new URLSearchParams()
  if (f.repo) q.set('repo', f.repo)
  if (f.open) q.set('open', '1')
  return fetch(`${iss}${q.toString() ? '?' + q : ''}`).then(j<import('./types').IssueList>)
}
export const getIssueCase = (id: number) => fetch(`${iss}/cases/${id}`).then(j<import('./types').IssueCaseDetail>)
export const getIssueReporters = () => fetch(`${iss}/reporters`).then(j<{ reporters: import('./types').IssueReporter[] }>)
export const getIssueLedger = (forge: string, userId: number) =>
  fetch(`${iss}/ledger?forge=${encodeURIComponent(forge)}&user_id=${userId}&limit=50`).then(j<{ ledger: import('./types').IssueLedgerRow[] }>)
export const setIssueReporter = (forge: string, userId: number, body: { trusted?: boolean; alone?: boolean; note?: string }) =>
  req(`${iss}/reporters/${encodeURIComponent(forge)}/${userId}`, 'PUT', body).then(j<{ reporter: import('./types').IssueReporter }>)
export const setIssueStage = (id: number, stage: string) => req(`${iss}/cases/${id}/stage`, 'POST', { stage }).then(j<{ case: import('./types').IssueCase }>)
export const fileIssueTask = (id: number, title: string, text: string) =>
  req(`${iss}/cases/${id}/task`, 'POST', { title, text }).then(j<{ duplicate?: boolean }>)
export const analyseIssueCase = (id: number) => req(`${iss}/cases/${id}/analyse`, 'POST', {}).then(j<{ analysis: import('./types').IssueAnalysis }>)
export const fileIssueTaskFromAnalysis = (id: number) => req(`${iss}/cases/${id}/task`, 'POST', { from_analysis: true }).then(j<{ duplicate?: boolean }>)
export const saveIssueFix = (id: number, path: string, pattern: string) =>
  req(`${iss}/cases/${id}/fix`, 'PUT', { path, pattern }).then(j<{ case: import('./types').IssueCase }>)
export const checkIssueProof = (id: number, body: { version?: string; tag?: string; path?: string; pattern?: string; no_fix?: boolean; reason?: string }) =>
  req(`${iss}/cases/${id}/proof`, 'POST', body).then(j<{ proof: import('./types').IssueProof; draft?: import('./types').IssueDraft | null; case: import('./types').IssueCase }>)
export const createIssueDraft = (id: number, body: { stage: string; body: string; action: 'comment' | 'close' }) =>
  req(`${iss}/cases/${id}/drafts`, 'POST', body).then(j<{ draft: import('./types').IssueDraft }>)
export const decideIssueDraft = (id: number, approve: boolean) =>
  req(`${iss}/drafts/${id}/decide`, 'POST', { approve }).then(j<{ draft: import('./types').IssueDraft }>)
export const saveIssueRepo = (rid: string, body: { remote: string; forge_url: string; project?: string; enabled: boolean }) =>
  req(`${iss}/repos/${encodeURIComponent(rid)}`, 'PUT', body).then(j<{ repo: import('./types').IssueRepo }>)
export const deleteIssueRepo = (rid: string) => req(`${iss}/repos/${encodeURIComponent(rid)}`, 'DELETE').then(j<{ ok: boolean }>)
export const pollIssueRepo = (rid: string) => req(`${iss}/repos/${encodeURIComponent(rid)}/poll`, 'POST', {}).then(j<{ result: unknown }>)
export const putIssueToken = (forge: string, token: string) =>
  req(`${iss}/forges/${encodeURIComponent(forge)}/token`, 'PUT', { token }).then(j<{ fingerprint?: string }>)

// ---- knowledge (docs/knowledge-store.md, docs/knowledge-view.md): members read, admins write, restoring asks to confirm
const kno = '/api/firm/knowledge'
export const getKnowledge = (kind?: string, limit = 200) => {
  const q = new URLSearchParams({ limit: String(limit) })
  if (kind) q.set('kind', kind)
  return fetch(`${kno}?${q}`).then(j<import('./types').KnowledgeList>)
}
export const searchKnowledge = (q: string, kind?: string) => {
  const p = new URLSearchParams({ q, limit: '30' })
  if (kind) p.set('kind', kind)
  return fetch(`${kno}/search?${p}`).then(j<{ results: import('./types').KnowledgeDocRow[] }>)
}
export const getKnowledgeDoc = (path: string) => fetch(`${kno}/doc?path=${encodeURIComponent(path)}`).then(j<import('./types').KnowledgeDoc>)
export const getKnowledgeIndex = (kind?: string | null) => fetch(`${kno}/index${kind ? `?kind=${encodeURIComponent(kind)}` : ''}`).then(j<import('./types').KnowledgeIndex>)
export const getKnowledgeRevisions = (path: string) =>
  fetch(`${kno}/revisions?path=${encodeURIComponent(path)}`).then(j<{ path: string; revisions: import('./types').KnowledgeRevision[] }>)
export const getKnowledgeRevision = (path: string, rev: number) =>
  fetch(`${kno}/revisions?path=${encodeURIComponent(path)}&rev=${rev}`).then(j<import('./types').KnowledgeRevisionView>)
export const saveKnowledge = (body: { path: string; content: string; base_rev: number }) =>
  req(`${kno}/doc`, 'PUT', body).then(j<import('./types').KnowledgeDoc>)
export const restoreKnowledge = (path: string, rev: number, baseRev: number) =>
  req(`${kno}/restore`, 'POST', { path, rev, base_rev: baseRev }).then(j<import('./types').KnowledgeDoc>)

// chat with the Chief (docs/chief-chat.md)
export const getChat = (since = 0, limit = 100) =>
  fetch(`/api/firm/chat?since=${since}&limit=${limit}`).then(j<import('./chat').ChatView>)
export type ChatDraft = { text: string; attachments: { name: string; mime: string; data: string }[]; force?: boolean }
/** Raw answer: the view needs the 409 "this looks like a key" case, which is not an error to show. */
export const postChat = async (d: ChatDraft): Promise<{ ok: true; message: import('./chat').ChatMessage } | { ok: false; secret: true; rules: string[] }> => {
  const r = await req('/api/firm/chat/messages', 'POST', d)
  if (r.status === 409) {
    const body = await r.clone().json().catch(() => null)
    if (body?.looks_secret) return { ok: false, secret: true, rules: body.rules || [] }
  }
  const data = await j<{ message: import('./chat').ChatMessage }>(r)
  return { ok: true, message: data.message }
}
export const readChat = (upto: number) => req('/api/firm/chat/read', 'POST', { upto }).then(j<{ upto: number; unread: number }>)
export const answerQuestion = async (id: number, answer: string, force = false) => {
  const r = await req(`/api/firm/chat/questions/${id}/answer`, 'POST', { answer, force })
  if (r.status === 409) {
    const body = await r.clone().json().catch(() => null)
    if (body?.looks_secret) return { secret: true as const }
  }
  await j<unknown>(r)
  return { secret: false as const }
}
export const approveProposal = (id: number) => req(`/api/firm/chat/proposals/${id}/approve`, 'POST', {}).then(j<unknown>)
export const decideChiefProposal = (id: number, approve: boolean) => req(`/api/firm/chief/proposals/${id}/decide`, 'POST', { approve }).then(j<unknown>)
export const setChiefMode = (mode: string) => req('/api/firm/chief/mode', 'PUT', { mode }).then(j<unknown>)
/** Setup card of the Chief home: mode plus daily budget in one confirmed step (docs/chief-central.md). */
export const setupChief = (mode: string, daily_actions: number) => req('/api/firm/chief/mode', 'PUT', { mode, daily_actions, setup: true }).then(j<unknown>)
export const getChiefWork = () => fetch('/api/firm/chat/work').then(j<import('./chiefWork').WorkView>)
export const setChiefModel = (model: string, effort: string) => req('/api/firm/chat/model', 'PUT', { model, effort }).then(j<unknown>)
export const setChatMemberWrite = (member_write: boolean) => req('/api/firm/chat/settings', 'PUT', { member_write }).then(j<{ member_write: boolean }>)
// updates view (docs/firm-updates.md): read for admins; every write is an admin session and asks for a fresh confirmation
const wUrl = (id: string, rest: string) => `/api/firm/update-watch/items/${encodeURIComponent(id)}/${rest}`
type WatchItemAnswer = { ok: boolean; item: import('./types').WatchItem | null }
export const getUpdateWatch = () => fetch('/api/firm/update-watch').then(j<import('./types').UpdateWatchView>)
export const getWatchRun = (id: string) => fetch(`/api/firm/update-watch/runs/${encodeURIComponent(id)}`).then(j<import('./types').WatchProtocol>)
export const watchCheck = (item?: string) => req('/api/firm/update-watch/check', 'POST', item ? { item } : {}).then(j<{ ok: boolean; requested: number }>)
export const watchApplyNow = (id: string, digest: string | null) => req(wUrl(id, 'apply-now'), 'POST', { digest }).then(j<WatchItemAnswer>)
export const watchHold = (id: string, hold: boolean, days?: number) => req(wUrl(id, 'hold'), 'POST', { hold, days: days || null }).then(j<WatchItemAnswer>)
export const watchSkip = (id: string, skip: boolean) => req(wUrl(id, 'skip'), 'POST', { skip }).then(j<WatchItemAnswer>)
export const watchMode = (id: string, mode: string) =>
  req(`/api/firm/update-watch/items/${encodeURIComponent(id)}`, 'PATCH', { mode }).then(j<WatchItemAnswer>)

// machines (docs/remote-machines.md): admins add their own computers, grant projects, read the audit, remove access
export const listMachines = () => fetch('/api/machines').then(j<MachineList>)
export const createMachine = (body: MachineCreate) => req('/api/machines', 'POST', body).then(j<{ machine: Machine }>)
export const getMachine = (id: string) => fetch(`/api/machines/${encodeURIComponent(id)}`).then(j<{ machine: Machine }>)
export const updateMachine = (id: string, body: { name?: string; address?: string; port?: number }) =>
  req(`/api/machines/${encodeURIComponent(id)}`, 'PATCH', body).then(j<{ machine: Machine }>)
export const revokeMachine = (id: string) => req(`/api/machines/${encodeURIComponent(id)}`, 'DELETE').then(j<{ remote_removed: boolean; reason: string }>)
export const machinePairing = (id: string, body: { level?: string; folders?: string[] } = {}) =>
  req(`/api/machines/${encodeURIComponent(id)}/pairing`, 'POST', body).then(j<{ machine: Machine }>)
export const machineReply = (id: string, reply: string) =>
  req(`/api/machines/${encodeURIComponent(id)}/reply`, 'POST', { reply }).then(j<{ machine: Machine }>)
export const checkMachine = (id: string) =>
  req(`/api/machines/${encodeURIComponent(id)}/check`, 'POST').then(j<{ ok: boolean; error?: string; info?: unknown }>)
export const setMachineGrants = (id: string, grants: GrantBody[]) =>
  req(`/api/machines/${encodeURIComponent(id)}/grants`, 'PUT', { grants }).then(j<{ grants: MachineGrant[] }>)
export const machineAudit = (id: string, limit = 200) =>
  fetch(`/api/machines/${encodeURIComponent(id)}/audit?limit=${limit}`).then(j<{ lines: AuditLine[]; chain: { ok: boolean; count: number; first_bad: number | null } }>)
export const machineChoices = (project: string) =>
  fetch(`/api/machines/choices?project=${encodeURIComponent(project)}`).then(j<{ machines: MachineChoice[] }>)
export const machineRemovalUrl = (id: string) => `/api/machines/${encodeURIComponent(id)}/removal`

// your own data (docs/data-transfer.md): export to a file, upload + preview, restore
export const exportData = () => req('/api/data/export', 'POST', {}).then(j<import('./dataTransfer').ExportResult>)
export const dataDownloadUrl = (id: string) => `/api/data/export/${encodeURIComponent(id)}`
export const uploadData = async (file: Blob) => {
  await fetch('/api/me').catch(() => null)   // a fresh CSRF cookie: the file is sent once, not retried
  return fetch('/api/data/import', {
    method: 'POST', headers: { 'Content-Type': 'application/zip', ...securityHeaders('POST', document.cookie) }, body: file,
  }).then(j<import('./dataTransfer').Preview>)
}
export const restoreData = (id: string, settings: boolean) =>
  req(`/api/data/import/${encodeURIComponent(id)}`, 'POST', { settings }).then(j<import('./dataTransfer').Restored>)
