// Quota-per-account text helpers: node --test frontend/tests/
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { registerCatalog, setLang } from '../src/i18n/core.ts'
import { pctText, stateId, stateLabelKey, kindLabelKey, hasStats, sentenceFor, observesOnly, tokenLine, isAhead, slotsText, parseHandCap } from '../src/quotaText.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const en = JSON.parse(fs.readFileSync(path.join(here, '..', 'src', 'i18n', 'en.json'), 'utf8'))
registerCatalog('en', en)
setLang('en')

const STATES = ['off', 'disabled', 'no_source', 'no_budget', 'local', 'unlimited', 'unreadable', 'on_plan', 'behind_plan',
  'ahead_of_plan', 'emergency_brake', 'window_guard', 'budget_spent']

const acct = (o = {}) => ({
  id: 'a1', name: 'Main', provider: 'p', provider_label: 'Provider', kind: 'subscription', enabled: true, mode: 'on', mode_source: 'setting',
  mode_since: null, mode_by: null, state: 'on_plan', readable: true, stale: false, window: null,
  week: { actual_pct: 40, target_pct: 42.5, gap_pct: -2.5, goal_pct: 95, forecast_goal_pct: null, estimated: false, raw_pct: null },
  tokens: null, short_window: null,
  slots: { cap: 3, target: 4, min: 1, max: 5, busy: 2, waiting: 0, reserve: 0, urgent_waiting: 0, hand_cap: null, max_concurrent: null, enforced: true },
  measurement: { measured: null, age_s: 30 }, curve: null, events: [], param: {}, ...o,
})

test('every state has a sentence, a label and a catalog entry', () => {
  for (const s of STATES) {
    const a = acct({ state: s })
    assert.equal(stateId(s), s)
    assert.ok(en[stateLabelKey(s)], 'label ' + s)
    const sen = sentenceFor(a)
    assert.equal(sen.id, s)
    assert.ok(en['quotaAcc.sentence.' + sen.id], 'sentence ' + s)
    // every placeholder of the sentence is supplied
    for (const m of en['quotaAcc.sentence.' + sen.id].matchAll(/\{(\w+)\}/g)) assert.ok(m[1] in sen.params, `${s}: {${m[1]}}`)
  }
})

test('only controlling states show figures and the curve', () => {
  assert.deepEqual(STATES.filter(hasStats), ['on_plan', 'behind_plan', 'ahead_of_plan', 'emergency_brake', 'window_guard', 'budget_spent'])
  for (const s of ['off', 'disabled', 'no_source', 'no_budget', 'local', 'unlimited', 'unreadable', 'unknown']) assert.equal(hasStats(s), false, s)
})

test('unknown state falls back to "unknown", never a raw id', () => {
  assert.equal(stateId('brand_new_state'), 'unknown')
  assert.equal(stateLabelKey('brand_new_state'), 'quotaAcc.state.unknown')
  assert.equal(sentenceFor(acct({ state: 'brand_new_state' })).id, 'unknown')
  assert.equal(kindLabelKey('weird'), 'quotaAcc.kind.subscription')
  assert.equal(kindLabelKey('api_key'), 'quotaAcc.kind.api_key')
})

test('percent text and the signed gap', () => {
  assert.equal(pctText(null), '–')
  assert.equal(pctText(undefined), '–')
  assert.equal(pctText(42.4), '42 %')
  assert.equal(pctText(3.456), '3.5 %')
  assert.equal(pctText(3.5, true), '+3.5 %')
  assert.equal(pctText(-2.5, true), '-2.5 %')
  assert.equal(pctText(0, true), '0.0 %')
  assert.equal(isAhead(acct({ week: { ...acct().week, gap_pct: 3 } })), true)
  assert.equal(isAhead(acct()), false)
  assert.equal(isAhead(acct({ week: { ...acct().week, gap_pct: null } })), false)
})

test('the gap in a sentence is unsigned, the direction is in the words', () => {
  const sen = sentenceFor(acct({ state: 'ahead_of_plan', week: { ...acct().week, gap_pct: 12 } }))
  assert.equal(sen.params.gap, '12 %')
  assert.equal(sentenceFor(acct({ state: 'behind_plan', week: { ...acct().week, gap_pct: -7 } })).params.gap, '7.0 %')
})

test('api key token line: used of budget, or used without a budget, or none', () => {
  assert.equal(tokenLine(acct()), null)
  assert.deepEqual(tokenLine(acct({ tokens: { used: 1500, budget: 10000 } })), { id: 'ofBudget', params: { used: '1,500', budget: '10,000' } })
  assert.deepEqual(tokenLine(acct({ tokens: { used: 12, budget: null } })), { id: 'noBudget', params: { used: '12' } })
})

test('slots text: cap, target only when different, max', () => {
  assert.deepEqual(slotsText(acct()), { cap: '3', target: '4', max: '5' })
  assert.deepEqual(slotsText(acct({ slots: { ...acct().slots, target: 3 } })), { cap: '3', target: null, max: '5' })
  assert.deepEqual(slotsText(acct({ slots: { ...acct().slots, cap: null, target: null, max: null } })), { cap: '–', target: null, max: null })
})

test('observe mode adds a note only for controlling states', () => {
  assert.equal(observesOnly(acct({ mode: 'observe' })), true)
  assert.equal(observesOnly(acct({ mode: 'on' })), false)
  assert.equal(observesOnly(acct({ mode: 'observe', state: 'no_source' })), false)
})

test('hand limit input: whole numbers only', () => {
  assert.equal(parseHandCap('3'), 3)
  assert.equal(parseHandCap(' 0 '), 0)
  for (const bad of ['', 'x', '-1', '1.5', '12345']) assert.equal(parseHandCap(bad), null, bad)
})
