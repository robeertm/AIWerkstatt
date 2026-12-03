// Updates view rules: node --test frontend/tests/ (docs/firm-updates.md)
import test from 'node:test'
import assert from 'node:assert/strict'
import {
  updatesHash, itemFromSub, stateKey, phaseKey, stateTone, phaseTone, sortItems, applyFilter, countOf, tagOf, imageName, shortDigest,
  maturity, canApplyNow, canHold, canSkip, canSwitchMode, compareRows, hasWorse, runsOf, healthKey, stepKey, watched,
} from '../src/updates.ts'
import { parseRoute, formatRoute } from '../src/router.ts'

const item = (name, state, extra = {}) => ({ id: 'id-' + name, kind: 'label', name, project: 'stack', service: name, image: 'reg.example/o/app:1.0',
  status: 'running', health: 'healthy', present: true, state, mode: 'observe', settings: {}, effective: { maturity_days: 3, window: 'always', probe: '' },
  check: {}, current_digest: null, candidate_digest: null, candidate_seen: null, mature_at: null, newer_tag: null, blocked_digest: null,
  apply_blocker: null, active_run: null, detail: '', last_seen: 1, hold: { on: false, until: null, by: null }, skipped: false, skipped_tag: false,
  apply_now: { pending: false, blocker: null }, window_open: true, last_run: null, ...extra })

test('route: #/updates and #/updates/<id> round-trip', () => {
  assert.deepEqual(parseRoute('#/updates'), { page: 'firm', area: 'updates', sub: [] })
  const r = parseRoute(updatesHash('abc123'))
  assert.deepEqual(r, { page: 'firm', area: 'updates', sub: ['abc123'] })
  assert.equal(formatRoute(r), '#/updates/abc123')
  assert.equal(itemFromSub(r.sub), 'abc123')
  assert.equal(itemFromSub([]), null)
  assert.equal(itemFromSub(['a', 'b']), null)
})

test('unknown states and phases never show a raw id', () => {
  assert.equal(stateKey('ready'), 'updates.state.ready')
  assert.equal(stateKey('from-the-future'), 'updates.state.unchecked')
  assert.equal(phaseKey('rolled_back'), 'updates.phase.rolled_back')
  assert.equal(phaseKey('x'), 'updates.phase.failed')
  assert.equal(healthKey('healthy'), 'updates.health.healthy')
  assert.equal(healthKey(null), 'updates.health.other')
  assert.equal(stepKey('applied'), 'updates.step.applied')
  assert.equal(stepKey('zzz'), 'updates.step.failed')
})

test('tones', () => {
  assert.equal(stateTone('current'), 'good')
  assert.equal(stateTone('ready'), 'warn')
  assert.equal(stateTone('blocked'), 'bad')
  assert.equal(stateTone('held'), 'muted')
  assert.equal(phaseTone('done'), 'good')
  assert.equal(phaseTone('rolled_back'), 'bad')
  assert.equal(phaseTone('verifying'), 'accent')
})

test('order: ready first, then trouble, running, maturing, the rest by name; own stack is not in the list', () => {
  const items = [item('z', 'current'), item('m', 'maturing'), item('r', 'ready'), item('b', 'blocked'), item('a', 'current'), item('v', 'verifying'), { ...item('own', 'own'), kind: 'own' }]
  assert.deepEqual(sortItems(watched(items)).map((i) => i.name), ['r', 'b', 'v', 'm', 'a', 'z'])
})

test('filters and counts', () => {
  const items = [item('a', 'ready'), item('b', 'current', { mode: 'apply' }), item('c', 'blocked'), item('d', 'current', { last_run: { phase: 'rolled_back' } })]
  assert.equal(countOf(items, 'all'), 4)
  assert.deepEqual(applyFilter(items, 'update').map((i) => i.name), ['a'])
  assert.deepEqual(applyFilter(items, 'trouble').map((i) => i.name), ['c', 'd'])
  assert.deepEqual(applyFilter(items, 'apply').map((i) => i.name), ['b'])
  assert.equal(countOf(items, 'observe'), 3)
})

test('image text', () => {
  assert.equal(tagOf('reg.example:5000/o/app:1.2'), '1.2')
  assert.equal(tagOf('reg.example:5000/o/app'), 'latest')
  assert.equal(tagOf('o/app@sha256:' + 'a'.repeat(64)), '')
  assert.equal(tagOf(null), '')
  assert.equal(imageName('reg.example:5000/o/app:1.2'), 'app')
  assert.equal(imageName('o/app@sha256:' + 'a'.repeat(64)), 'app')
  assert.equal(shortDigest('sha256:' + 'ab'.repeat(32)), 'abababababab')
  assert.equal(shortDigest(null), '')
})

test('maturity: nothing, waiting, mature', () => {
  assert.deepEqual(maturity({ candidate_digest: null, mature_at: null }, 1000), { kind: 'none', atMs: null })
  assert.deepEqual(maturity({ candidate_digest: 'd', mature_at: 2 }, 1000), { kind: 'wait', atMs: 2000 })
  assert.equal(maturity({ candidate_digest: 'd', mature_at: 1 }, 1000).kind, 'ready')
})

test('buttons follow the server: apply now needs no blocker, own stack gets none', () => {
  assert.equal(canApplyNow(item('a', 'ready')), true)
  assert.equal(canApplyNow(item('a', 'ready', { apply_now: { pending: true, blocker: null } })), false)
  assert.equal(canApplyNow(item('a', 'held', { apply_now: { pending: false, blocker: 'on hold' } })), false)
  const own = item('own', 'own', { kind: 'own' })
  assert.deepEqual([canApplyNow(own), canHold(own), canSkip(own), canSwitchMode(own)], [false, false, false, false])
  assert.equal(canSkip(item('a', 'current')), false)
  assert.equal(canSkip(item('a', 'current', { newer_tag: '1.1' })), true)
  assert.equal(canSkip(item('a', 'ready', { skipped: true })), false)
  assert.equal(canSwitchMode(item('a', 'current', { apply_blocker: 'only containers started by docker compose can be recreated' })), false)
  assert.equal(canSwitchMode(item('a', 'current', { mode: 'apply', apply_blocker: 'x' })), true, 'back to observe is always possible')
})

test('before/after rows mirror what makes the engine roll back', () => {
  const before = { health: 'healthy', restarts: 0, errors: 0, minutes: 10, probe_ok: true }
  assert.deepEqual(compareRows(null, null), [])
  const waiting = compareRows(before, null)
  assert.deepEqual(waiting.map((r) => r.id), ['health', 'probe', 'restarts', 'errors'])
  assert.equal(hasWorse(waiting), false)
  assert.equal(waiting[0].after, null)
  const good = compareRows(before, { health: 'healthy', restarts: 0, errors: 1, minutes: 10, probe_ok: true })
  assert.equal(hasWorse(good), false)
  const bad = compareRows(before, { health: 'unhealthy', restarts: 1, errors: 40, minutes: 10, probe_ok: false })
  assert.deepEqual(bad.filter((r) => r.worse).map((r) => r.id), ['health', 'probe', 'restarts', 'errors'])
  assert.equal(compareRows({ health: null, status: 'running', restarts: 0, errors: 0, minutes: 1, probe_ok: null }, null).length, 3, 'no probe row without a probe')
})

test('runs of one item', () => {
  const runs = [{ item_id: 'a', id: '1' }, { item_id: 'b', id: '2' }, { item_id: 'a', id: '3' }]
  assert.deepEqual(runsOf(runs, 'a').map((r) => r.id), ['1', '3'])
})
