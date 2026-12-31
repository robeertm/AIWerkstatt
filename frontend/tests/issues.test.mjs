// Issue watch view: node --test frontend/tests/
// Pins the pure rules of src/issues.ts and the route, and that every state the backend can name has words in both languages.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  issuesPage, issuesHash, caseHash, draftStage, draftAction, kindOfDraft, canSave, deadlineLight, secondsLeft, reporterState, reporterList,
  stageKey, oddKey, ledgerKey, classKey, analysisStateKey, analysisBusy, canFileProposal, proofStepKey, PROOF_STEPS, ANALYSIS_CLASSES, ANALYSIS_STATES, ledgerTotal, safeHttps, previewText, repoId, validRemote, STAGES, ODD_REASONS, LEDGER_KINDS, DRAFT_KINDS,
} from '../src/issues.ts'
import { parseRoute, formatRoute, navItems } from '../src/router.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const read = (p) => JSON.parse(fs.readFileSync(path.join(here, '..', 'src', 'i18n', p), 'utf8'))
const catalogs = { en: read('en.json'), de: read('de.json') }
const py = (p) => fs.readFileSync(path.join(here, '..', '..', 'backend', p), 'utf8')

test('the sub path names a page; unknown paths fall back to the list', () => {
  assert.deepEqual(issuesPage([]), { page: 'tab', tab: 'cases' })
  assert.deepEqual(issuesPage(['reporters']), { page: 'tab', tab: 'reporters' })
  assert.deepEqual(issuesPage(['repos']), { page: 'tab', tab: 'repos' })
  assert.deepEqual(issuesPage(['case', '12']), { page: 'case', id: 12 })
  assert.deepEqual(issuesPage(['case', 'x']), { page: 'tab', tab: 'cases' })
  assert.deepEqual(issuesPage(['case', '1', 'more']), { page: 'tab', tab: 'cases' })
  assert.deepEqual(issuesPage(['nonsense']), { page: 'tab', tab: 'cases' })
})

test('hashes round trip through the router', () => {
  for (const h of [issuesHash('cases'), issuesHash('reporters'), issuesHash('repos'), caseHash(7)]) {
    const r = parseRoute(h)
    assert.equal(r.page, 'firm'); assert.equal(r.area, 'issues')
    assert.equal(formatRoute(r), h)
  }
})

test('the issue watch is an admin area in the navigation', () => {
  assert.ok(navItems(true, true).some((n) => n.id === 'issues'))
  assert.ok(!navItems(true, false).some((n) => n.id === 'issues'))
})

test('the stages are the backend stages, in order', () => {
  const m = py('firm/issue_watch.py').match(/^STAGES = \(([^)]*)\)/m)
  assert.deepEqual(m[1].split(',').map((s) => s.trim().replace(/"/g, '')).filter(Boolean), STAGES)
})

test('the odd reasons and ledger kinds are the backend lists', () => {
  const src = py('firm/issue_watch.py')
  const odd = [...src.matchAll(/^\s+\("([a-z]+)", re\.compile\(/gm)].map((x) => x[1])
  for (const r of odd) assert.ok(ODD_REASONS.includes(r), r)
  for (const r of ['tone', 'pr_with_code']) assert.ok(ODD_REASONS.includes(r), r)
  const led = src.match(/^LEDGER_KINDS = \(([^)]*)\)/m)[1].split(',').map((s) => s.trim().replace(/"/g, '')).filter(Boolean)
  assert.deepEqual([...led].sort(), [...LEDGER_KINDS].sort())
})

test('a draft kind maps to a stage and action and back', () => {
  assert.equal(draftStage('final', 'build'), 'reply')
  assert.equal(draftStage('close', 'build'), 'close')
  assert.equal(draftStage('interim', 'build'), 'build')
  assert.equal(draftStage('interim', 'reply'), 'release', 'an interim answer never lands in the reply stage')
  assert.equal(draftStage('interim', 'done'), 'release')
  assert.equal(draftAction('close'), 'close'); assert.equal(draftAction('final'), 'comment')
  for (const k of DRAFT_KINDS) assert.equal(kindOfDraft({ stage: draftStage(k, 'task'), action: draftAction(k) }), k)
})

test('the two answers need words, closing does not', () => {
  assert.equal(canSave('interim', '  '), false)
  assert.equal(canSave('final', ''), false)
  assert.equal(canSave('final', 'Fixed.'), true)
  assert.equal(canSave('close', ''), true)
})

test('the deadline light: answered, none, green, amber (last quarter), red', () => {
  const base = { answer_due: 1000 + 24 * 3600, answered_at: null, forge_state: 'open', answer_window_h: 24 }
  assert.equal(deadlineLight({ ...base, answer_due: null }, 1000), 'none')
  assert.equal(deadlineLight(base, 1000), 'green')
  assert.equal(deadlineLight(base, 1000 + 18 * 3600 - 1), 'green')
  assert.equal(deadlineLight(base, 1000 + 18 * 3600), 'amber')
  assert.equal(deadlineLight(base, 1000 + 24 * 3600), 'red')
  assert.equal(deadlineLight({ ...base, answered_at: 5 }, 1000 + 99 * 3600), 'done')
  assert.equal(deadlineLight({ ...base, forge_state: 'closed' }, 1000 + 99 * 3600), 'done')
  assert.equal(deadlineLight({ ...base, answer_due: null, forge_state: 'closed' }, 5), 'none')
  assert.equal(secondsLeft(base, 1000), 24 * 3600)
  assert.equal(secondsLeft({ answer_due: null }, 1000), null)
})

test('reporter list: open cases first, then most recent; search by name or id', () => {
  const rows = [
    { login: 'ada', user_id: 1, last_seen: 30, open_cases: 0 }, { login: 'Ben', user_id: 2, last_seen: 10, open_cases: 2 },
    { login: 'cleo', user_id: 3, last_seen: 40 }, { login: '', user_id: 4, last_seen: null, open_cases: 0 },
  ]
  assert.deepEqual(reporterList(rows).map((r) => r.user_id), [2, 3, 1, 4])
  assert.deepEqual(reporterList(rows, ' BEN ').map((r) => r.user_id), [2])
  assert.deepEqual(reporterList(rows, '4').map((r) => r.user_id), [4])
  assert.deepEqual(rows.map((r) => r.user_id), [1, 2, 3, 4])      // the input is not reordered
  for (const c of Object.values(catalogs)) {
    for (const k of ['openCases', 'search', 'noMatch', 'ask.title', 'ask.does', 'ask.stays', 'ask.open', 'ask.go', 'ask.cancel']) assert.ok(c[`issues.rep.${k}`], k)
  }
})

test('running alone is only switched on after the question', () => {
  const src = fs.readFileSync(path.join(here, '..', 'src', 'views', 'Issues.tsx'), 'utf8')
  assert.equal(src.match(/set\(\{ alone: true \}\)/g).length, 1)
  assert.match(src, /onClick=\{\(\) => set\(\{ alone: true \}\)\} data-confirm="alone"/)
})

test('reporter state: team, trusted, new, unknown', () => {
  assert.equal(reporterState({ own_issue: true, reporter_id: 1, reporter_trusted: false }), 'member')
  assert.equal(reporterState({ own_issue: false, reporter_id: null }), 'unknown')
  assert.equal(reporterState({ own_issue: false, reporter_id: 4, reporter_trusted: true }), 'trusted')
  assert.equal(reporterState({ own_issue: false, reporter_id: 4, reporter_trusted: false }), 'new')
})

test('unknown ids from a newer server never show a raw id', () => {
  assert.equal(stageKey('whatever'), 'issues.stage.analysis')
  assert.equal(oddKey('whatever'), 'issues.odd.other')
  assert.equal(ledgerKey('whatever'), 'issues.ledger.other')
})

test('only https addresses become links', () => {
  assert.equal(safeHttps('https://forge.example/a/b/issues/3'), 'https://forge.example/a/b/issues/3')
  for (const bad of ['javascript:alert(1)', 'http://x.example', 'https://x.example/"onmouseover=1', '', null, undefined, 'data:text/html,<b>']) assert.equal(safeHttps(bad), null, String(bad))
})

test('the preview is the text plus the footer, trimmed; counts add up; repo ids follow the server rule', () => {
  assert.equal(previewText('  Thanks!  ', '\n\n---\nfooter'), 'Thanks!\n\n---\nfooter')
  assert.equal(ledgerTotal({ comment: 2, edited: 1 }), 3); assert.equal(ledgerTotal(undefined), 0)
  assert.equal(repoId('Owner/Name'), 'owner-name')
  assert.ok(validRemote('owner/name')); assert.ok(!validRemote('owner')); assert.ok(!validRemote('a/b/c')); assert.ok(!validRemote('a b/c'))
  const m = py('firm/issue_watch.py').match(/def repo_id\(remote\):\n    return re\.sub\(r"([^"]+)"/)
  assert.equal(m[1], '[^a-z0-9_.-]+')
})

test('every word the view can show exists in both languages', () => {
  for (const lang of ['en', 'de']) {
    const c = catalogs[lang]
    const keys = [
      ...STAGES.map(stageKey), ...ODD_REASONS.map(oddKey), ...LEDGER_KINDS.map(ledgerKey), 'issues.odd.other', 'issues.ledger.other',
      ...DRAFT_KINDS.flatMap((k) => [`issues.kind.${k}`, `issues.kindHelp.${k}`]),
      ...['pending', 'approved', 'rejected', 'posted', 'failed'].map((s) => `issues.draftState.${s}`),
      ...['none', 'green', 'amber', 'red', 'done'].map((s) => `issues.light.${s}`),
      ...['member', 'trusted', 'new', 'unknown'].map((s) => `issues.reporter.${s}`),
      ...['open', 'overdue', 'human', 'drafts'].map((s) => `issues.stat.${s}`),
      ...ANALYSIS_CLASSES.map(classKey), ...ANALYSIS_STATES.map(analysisStateKey),
      ...['trusted', 'all', 'manual'].map((m) => `issues.analysis.mode.${m}`),
      'issues.analysis.note', 'issues.analysis.modeNote', 'issues.analysis.none', 'issues.analysis.run', 'issues.analysis.again', 'issues.analysis.question',
      'issues.analysis.proposal', 'issues.analysis.fix', 'issues.analysis.fileTask',
      ...['heading', 'note', 'none', 'release', 'noFix', 'openRelease', 'failed', 'ok', 'bad', 'fixFile', 'fixText', 'saveFix', 'version', 'check', 'noFixOpen', 'reason', 'noFixSave'].map((k) => `issues.proof.${k}`),
      'issues.drafts.waitsProof', 'issues.drafts.alone',
      'confirm.purpose.issue.post',
    ]
    for (const k of keys) assert.ok(c[k], `${lang}: ${k}`)
  }
  const states = py('firm/issue_watch.py').match(/^DRAFT_STATES = \(([^)]*)\)/m)[1].split(',').map((s) => s.trim().replace(/"/g, '')).filter(Boolean)
  for (const s of states) assert.ok(catalogs.en[`issues.draftState.${s}`], s)
})

test('the analysis classes are the backend CLASSES, and unknown ones never show a raw id', () => {
  const m = py('firm/issue_flow.py').match(/^CLASSES = \(([^)]*)\)/m)
  assert.deepEqual(m[1].split(',').map((x) => x.trim().replace(/"/g, '')).filter(Boolean), [...ANALYSIS_CLASSES])
  assert.equal(classKey('whatever'), 'issues.class.other')
  assert.equal(analysisStateKey('whatever'), 'issues.analysis.state.preparing')
  const modes = py('firm/issue_flow.py').match(/^MODES = \(([^)]*)\)/m)[1].split(',').map((x) => x.trim().replace(/"/g, '')).filter(Boolean)
  for (const mode of modes) assert.ok(catalogs.en[`issues.analysis.mode.${mode}`] && catalogs.de[`issues.analysis.mode.${mode}`], mode)
})

test('every proof step the backend names has words in both languages; unknown steps fall back to the server line', () => {
  const src = py('firm/issue_flow.py')
  const named = new Set([...src.matchAll(/key="([a-z_]+)"/g)].map((m) => m[1]))
  named.add('archive')   // the default of add()
  for (const k of named) assert.ok((PROOF_STEPS).includes(k), `step ${k} is not in PROOF_STEPS`)
  for (const k of PROOF_STEPS) for (const lang of ['en', 'de']) assert.ok(catalogs[lang][proofStepKey(k)], `${lang}: ${k}`)
  assert.equal(proofStepKey('whatever'), null); assert.equal(proofStepKey(undefined), null)
  assert.ok(src.includes('"key": "no_fix"'))
})

test('the analysis buttons: busy states and the task proposal rule', () => {
  assert.ok(analysisBusy('preparing') && analysisBusy('queued')); assert.ok(!analysisBusy('done') && !analysisBusy(undefined))
  const done = { state: 'done', task_text: 'Do it' }
  assert.ok(canFileProposal(done, true, false))
  assert.ok(!canFileProposal(done, false, false)); assert.ok(!canFileProposal(done, true, true))
  assert.ok(!canFileProposal({ state: 'done', task_text: '' }, true, false)); assert.ok(!canFileProposal({ state: 'failed', task_text: 'x' }, true, false)); assert.ok(!canFileProposal(null, true, false))
})
