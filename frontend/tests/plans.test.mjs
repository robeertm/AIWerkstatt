// Plans view rules: node --test frontend/tests/ (docs/firm-plans.md)
import test from 'node:test'
import assert from 'node:assert/strict'
import {
  planStateOf, applyFilter, countOf, sortPlans, progress, entryStateKey, entryTone, tierOf, entryId, entryProject, barBox, axisTicks,
  byProject, depLabel, fieldKey, valueText, diffSize, authorKey, runwayLow, planFromSub, plansHash, isDone,
} from '../src/plans.ts'
import { parseRoute, formatRoute } from '../src/router.ts'

const row = (id, state, hours, extra = {}) => ({ key: 'alpha/' + id, project: 'alpha', id, track: 'x', title: id, hours, priority: null,
  depends_on: [], optional: false, state, halt: null, waiting_on: [], ...extra })
const plan = (name, state, extra = {}) => ({ name, title: name, date: null, plan_priority: 5, sum_h: 4, dry_run_end_h: 3, state,
  approved: state === 'approved', paused: false, sha256: 'a'.repeat(64), drafted_by: null, drafted_kind: 'human', drafted_at: null,
  approved_by: null, approved_at: null, projects: [], tasks: [], waves: [], counts: {}, ...extra })

test('four states a person sees', () => {
  assert.equal(planStateOf(plan('a', 'draft')), 'draft')
  assert.equal(planStateOf(plan('a', 'approved')), 'active')
  assert.equal(planStateOf(plan('a', 'approved', { paused: true })), 'paused')
  assert.equal(planStateOf(plan('a', 'withdrawn')), 'withdrawn')
  assert.equal(planStateOf({ state: 'approved', approved: false, paused: false }), 'active')
})

test('filter, counts and order: running first, then priority, then name', () => {
  const ps = [plan('d', 'draft'), plan('w', 'withdrawn'), plan('b', 'approved', { plan_priority: 3 }), plan('a', 'approved', { plan_priority: 3 }),
    plan('p', 'approved', { paused: true }), plan('c', 'approved', { plan_priority: 1 })]
  assert.deepEqual(sortPlans(ps).map((p) => p.name), ['c', 'a', 'b', 'p', 'd', 'w'])
  assert.equal(countOf(ps, 'all'), 6)
  assert.equal(countOf(ps, 'active'), 3)
  assert.deepEqual(applyFilter(ps, 'paused').map((p) => p.name), ['p'])
  assert.equal(ps[0].name, 'd', 'sorting never changes the input')
})

test('progress counts entries without options; the reserve is the hours still ahead', () => {
  const p = { tasks: [row('A1', 'done', 2), row('A2', 'running', 1), row('A3', 'held', 1, { optional: true }), row('A4', 'published', 0.5)] }
  assert.deepEqual(progress(p), { done: 2, total: 3, hoursDone: 2.5, hoursTotal: 3.5, reserveH: 1, pct: 67 })
  assert.deepEqual(progress({ tasks: [] }), { done: 0, total: 0, hoursDone: 0, hoursTotal: 0, reserveH: 0, pct: 0 })
  assert.ok(isDone('waiting_release') && !isDone('running'))
})

test('entry states and tiers never show raw ids', () => {
  assert.equal(entryStateKey('running'), 'plans.entry.running')
  assert.equal(entryStateKey('from-the-future'), 'plans.entry.planned')
  assert.equal(entryTone('done'), 'good')
  assert.equal(entryTone('running'), 'accent')
  assert.equal(entryTone('stuck'), 'bad')
  assert.equal(entryTone('held'), 'warn')
  assert.equal(entryTone('ready'), 'muted')
  assert.equal(tierOf('claude-sonnet-5-5', 'high'), 'sonnet · high')
  assert.equal(tierOf('claude-opus-5-5', null), 'opus')
  assert.equal(tierOf('claude-opus-5-6', null), 'opus')
  assert.equal(tierOf('some-local-model', 'low'), 'some · low')
  assert.equal(tierOf(null, null), '')
  assert.equal(entryId('alpha/A2'), 'A2')
  assert.equal(entryProject('alpha/A2'), 'alpha')
  assert.equal(entryProject('A2'), '')
})

test('time line boxes stay inside the span and short entries stay visible', () => {
  assert.deepEqual(barBox({ start_h: 0, end_h: 2 }, 4), { left: 0, width: 50 })
  assert.deepEqual(barBox({ start_h: 2, end_h: 4 }, 4), { left: 50, width: 50 })
  assert.equal(barBox({ start_h: null, end_h: null }, 4), null)
  assert.equal(barBox({ start_h: 0, end_h: 1 }, 0), null)
  const tiny = barBox({ start_h: 0, end_h: 0.01 }, 100)
  assert.ok(tiny.width >= 1.2)
  const late = barBox({ start_h: 99.9, end_h: 100 }, 100)
  assert.ok(late.left + late.width <= 100)
  assert.deepEqual(axisTicks(8), [0, 2, 4, 6, 8])
  assert.deepEqual(axisTicks(0), [0])
})

test('rows are grouped by project in plan order', () => {
  const g = byProject([{ project: 'a', n: 1 }, { project: 'b', n: 2 }, { project: 'a', n: 3 }])
  assert.deepEqual(g.map((x) => [x.project, x.rows.map((r) => r.n)]), [['a', [1, 3]], ['b', [2]]])
})

test('diff helpers', () => {
  assert.equal(fieldKey('hours'), 'plans.field.hours')
  assert.equal(fieldKey('depends_on'), 'plans.field.depends_on')
  assert.equal(fieldKey('zzz'), 'plans.field.other')
  assert.equal(valueText(null, 'yes', 'no'), '–')
  assert.equal(valueText(true, 'yes', 'no'), 'yes')
  assert.equal(valueText(['A1', 'A2'], 'yes', 'no'), 'A1, A2')
  assert.equal(valueText([], 'yes', 'no'), '–')
  assert.equal(valueText(3, 'yes', 'no'), '3')
  // dependencies read like in the entry table: the id, the project only when it is another one, never the raw key
  assert.equal(valueText(['shop/W0'], 'yes', 'no', 'shop'), 'W0')
  assert.equal(valueText(['shop/W0', 'other/X1'], 'yes', 'no', 'shop'), 'W0, other/X1')
  assert.equal(valueText([], 'yes', 'no', 'shop'), '–')
  assert.equal(depLabel('shop/A2', 'shop'), 'A2')
  assert.equal(depLabel('shop/A2', 'other'), 'shop/A2')
  assert.equal(depLabel('A2'), 'A2')
  assert.equal(diffSize(null), 0)
  assert.equal(diffSize({ same: false, plan: [{}], added: ['a'], removed: [], changed: [{}, {}], hours: { old: 1, new: 2 } }), 4)
})

test('author and runway', () => {
  assert.equal(authorKey('chief'), 'plans.author.chief')
  assert.equal(authorKey('human'), 'plans.author.human')
  assert.equal(authorKey('nonsense'), 'plans.author.unknown')
  assert.equal(authorKey(null), 'plans.author.unknown')
  assert.equal(runwayLow({ runway_h: 10, warn_h: 24, tasks: 3 }), true)
  assert.equal(runwayLow({ runway_h: 30, warn_h: 24, tasks: 3 }), false)
  assert.equal(runwayLow({ runway_h: 0, warn_h: 24, tasks: 0 }), false, 'no work at all is not a warning of the reserve')
})

test('routes: #/plans and #/plans/<name>', () => {
  assert.deepEqual(parseRoute('#/plans'), { page: 'firm', area: 'plans', sub: [] })
  assert.deepEqual(parseRoute('#/plans/demo-plan'), { page: 'firm', area: 'plans', sub: ['demo-plan'] })
  assert.equal(planFromSub([]), null)
  assert.equal(planFromSub(['demo-plan']), 'demo-plan')
  assert.equal(planFromSub(['a', 'b']), null)
  assert.equal(plansHash(), '#/plans')
  assert.equal(plansHash('demo-plan'), '#/plans/demo-plan')
  assert.equal(formatRoute(parseRoute(plansHash('demo-plan'))), '#/plans/demo-plan')
})
