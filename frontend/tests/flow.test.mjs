// Flow and capacity helpers: node --test frontend/tests/
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { flowTabFromSub, flowHash, reasonKey, whoKey, stationKey, applyFilter, whereLine, holdId, hoursToSeconds, STATIONS, FILTERS } from '../src/flow.ts'
import { parseRoute, visibleRoute } from '../src/router.ts'

const en = JSON.parse(fs.readFileSync(new URL('../src/i18n/en.json', import.meta.url), 'utf8'))
const de = JSON.parse(fs.readFileSync(new URL('../src/i18n/de.json', import.meta.url), 'utf8'))

test('routes: flow and capacity under the company page, nothing else', () => {
  assert.equal(flowTabFromSub(['flow']), 'flow')
  assert.equal(flowTabFromSub(['capacity']), 'capacity')
  for (const s of [[], ['quota'], ['flow', 'x'], ['Flow'], ['decisions']]) assert.equal(flowTabFromSub(s), null, s.join('/'))
  assert.equal(flowHash('capacity'), '#/company/capacity')
  const r = parseRoute('#/company/flow')
  assert.deepEqual([r.page, r.area, flowTabFromSub(r.sub)], ['firm', 'company', 'flow'])
  assert.equal(visibleRoute(r, false).page, 'gallery')
})

test('every station, who and reason has a word in both languages; unknown ones never show a raw id', () => {
  for (const s of STATIONS) for (const c of [en, de]) assert.ok(stationKey(s) in c, s)
  for (const w of ['human', 'chief', 'slot', 'watch']) for (const c of [en, de]) assert.ok(whoKey(w) in c, w)
  for (const r of ['waiting_for_human', 'nobody_picked_up', 'stalled', 'review_escalated', 'task_failed', 'plan_unapproved', 'plan_paused', 'acceptance_overdue', 'brand_new'])
    for (const c of [en, de]) assert.ok(reasonKey(r) in c, r)
  assert.equal(reasonKey('brand_new'), 'reqflow.reason.other')
  assert.equal(stationKey('nowhere'), 'reqflow.station.request')
  assert.equal(whoKey(null), null)
  assert.equal(whoKey('martian'), null)
  for (const f of FILTERS) assert.ok(`reqflow.filter.${f}` in en, f)
})

const it = (id, state, who, blocked) => ({ id, state, who, blocked: blocked ? { reason: 'stalled', since: null, hours: 1 } : null, current: 'build', waiting: null })

test('filters: all, stuck, by party (an accepted request is nobody’s)', () => {
  const items = [it(1, 'open', 'chief', true), it(2, 'in_progress', 'slot', false), it(3, 'accepted', 'slot', false)]
  assert.deepEqual(applyFilter(items, 'all').map((i) => i.id), [1, 2, 3])
  assert.deepEqual(applyFilter(items, 'blocked').map((i) => i.id), [1])
  assert.deepEqual(applyFilter(items, 'slot').map((i) => i.id), [2])
  assert.deepEqual(applyFilter(items, 'human'), [])
})

test('the running sentence', () => {
  assert.equal(whereLine(it(1, 'accepted', null, false)).id, 'accepted')
  assert.equal(whereLine(it(1, 'open', 'chief', true)).id, 'blocked')
  assert.equal(whereLine({ state: 'in_progress', current: 'build', waiting: 'queue', blocked: null }).id, 'queue')
  assert.equal(whereLine(it(1, 'in_progress', 'slot', false)).id, 'at')
  for (const id of ['accepted', 'blocked', 'queue', 'at']) assert.ok(`reqflow.where.${id}` in en && `reqflow.where.${id}` in de, id)
})

test('hold sentence of a pool whose slots are switched down', () => {
  assert.equal(holdId(5, 5, 3), 'none')
  assert.equal(holdId(0, 5, 0), 'none')
  assert.equal(holdId(0, 5, 2), 'all')
  assert.equal(holdId(2, 5, 2), 'some')
  assert.equal(holdId(null, null, 4), 'none')
  assert.equal(hoursToSeconds(26.4), 26 * 3600)
})
