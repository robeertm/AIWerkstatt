// The Chief as the one entry point (docs/chief-central.md): node --test frontend/tests/
import test from 'node:test'
import assert from 'node:assert/strict'
import { SETUP_LATER_MS, allAccepted, defaultBudget, forYou, minutesSince, setupLaterActive, tierId, tierLine, workStateId, workTone } from '../src/chiefWork.ts'
import { previewable } from '../src/chat.ts'

test('task states are known ids; anything else is unknown, never a raw value', () => {
  for (const s of ['queued', 'working', 'review', 'waiting', 'retrying', 'question', 'done', 'failed', 'stopped']) assert.equal(workStateId(s), s)
  for (const s of ['', null, undefined, 'weird', 'Done']) assert.equal(workStateId(s), 'unknown')
})

test('tier classes match the backend list (firm/tiers.py CLASSES)', () => {
  for (const c of ['trivial', 'light', 'standard', 'hard', 'critical']) assert.equal(tierId(c), c)
  assert.equal(tierId('max'), '')
  assert.equal(tierId(null), '')
})

test('tone: accepted and done are good, running is run, waiting is wait, failed and stopped are bad', () => {
  assert.equal(workTone('working', true), 'good')
  assert.equal(workTone('done', false), 'good')
  assert.equal(workTone('review', false), 'run')
  assert.equal(workTone('queued', false), 'wait')
  assert.equal(workTone('question', false), 'wait')
  assert.equal(workTone('stopped', false), 'bad')
  assert.equal(workTone('unknown', false), 'idle')
})

test('minutes since a start, with or without a zone; never negative', () => {
  const now = Date.parse('2026-12-04T10:30:00Z')
  assert.equal(minutesSince('2026-12-04T10:00:00', now), 30)
  assert.equal(minutesSince('2026-12-04T10:00:00Z', now), 30)
  assert.equal(minutesSince('2026-12-04T11:00:00Z', now), 0)
  assert.equal(minutesSince(null, now), null)
  assert.equal(minutesSince('nonsense', now), null)
})

test('model line uses the label, never the raw id when a label exists', () => {
  assert.equal(tierLine({ model: 'x-model-id-2', model_label: 'Big model', effort: 'high' }), 'Big model · high')
  assert.equal(tierLine({ model: 'only-id', effort: '' }), 'only-id')
  assert.equal(tierLine({ model: '', effort: '' }), '')
})

test('for you counts questions and proposals; all accepted needs every task accepted', () => {
  assert.equal(forYou({ questions: 1, proposals: 2, messages: 5 }), 3)
  assert.equal(forYou(null), 0)
  const r = (accepted) => ({ thread: 1, accepted })
  assert.equal(allAccepted([r({ note: 'ok', at: '' }), r({ note: 'ok', at: '' })]), true)
  assert.equal(allAccepted([r({ note: 'ok', at: '' }), r(null)]), false)
  assert.equal(allAccepted([]), false)
})

test('setup card proposes the current budget or 20', () => {
  assert.equal(defaultBudget({ daily_actions: 50, choices: [5, 10, 20, 50, 100] }), 50)
  assert.equal(defaultBudget({ daily_actions: 7, choices: [5, 10, 20, 50, 100] }), 20)
  assert.equal(defaultBudget({ daily_actions: 7, choices: [5, 10] }), 5)
})

test('"Later" hides the setup card for a week; a broken, empty or future value never hides it', () => {
  const now = 1_800_000_000_000
  assert.equal(setupLaterActive(String(now - 1000), now), true)
  assert.equal(setupLaterActive(String(now - SETUP_LATER_MS + 1000), now), true)
  assert.equal(setupLaterActive(String(now - SETUP_LATER_MS - 1), now), false, 'after a week the card comes back')
  for (const bad of [null, undefined, '', 'x', '0', '-5', String(now + 3_600_000)]) assert.equal(setupLaterActive(bad, now), false, String(bad))
})

test('an image is previewed only with a visible size; a pixel-sized one becomes a file tile', () => {
  assert.equal(previewable(320, 200), true)
  assert.equal(previewable(16, 16), true)
  assert.equal(previewable(1, 1), false)
  assert.equal(previewable(400, 3), false)
  assert.equal(previewable(0, 0), false, 'a broken image reports 0×0')
})
