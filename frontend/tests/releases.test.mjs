// Releases view helpers: node --test frontend/tests/
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { BLOCKERS, STATES, STATIONS, TRAIN_STATES, ON_IT, STEP_STATES, blockerKey, stateKey, stationKey, trainStateKey, onItKey, stepKey, dotState, phraseMatches, rank } from '../src/releases.ts'
import { parseRoute, visibleRoute } from '../src/router.ts'

const en = JSON.parse(fs.readFileSync(new URL('../src/i18n/en.json', import.meta.url), 'utf8'))
const de = JSON.parse(fs.readFileSync(new URL('../src/i18n/de.json', import.meta.url), 'utf8'))

test('every blocker, state, station, train state, who and step status has a word in both languages', () => {
  const all = [...BLOCKERS.map(blockerKey), ...STATES.map(stateKey), ...STATIONS.map(stationKey), ...TRAIN_STATES.map(trainStateKey),
    ...ON_IT.map(onItKey), ...STEP_STATES.map(stepKey)]
  for (const k of all) for (const c of [en, de]) assert.ok(k in c, k)
  for (const c of [en, de]) assert.ok('rel.blocker.other' in c)
})

test('unknown ids never show a raw id', () => {
  assert.equal(blockerKey('from_the_future'), 'rel.blocker.other')
  assert.equal(stateKey(undefined), 'rel.state.unknown')
  assert.equal(stationKey('x'), 'rel.station.frozen')
  assert.equal(onItKey('martian'), null)
  assert.equal(onItKey(null), null)
  assert.equal(stepKey('weird'), 'rel.step.waiting')
})

test('dots: failed and stopped read as blocked, pending as todo', () => {
  assert.deepEqual(['done', 'current', 'failed', 'stopped', 'pending'].map(dotState), ['done', 'current', 'blocked', 'blocked', 'todo'])
})

test('the release is approved only by the exact words shown', () => {
  const p = 'app@0123456789ab v1.2.3'
  assert.ok(phraseMatches(' ' + p + ' ', p))
  assert.ok(!phraseMatches('app@0123456789ab v1.2.4', p))
  assert.ok(!phraseMatches('', ''))
  assert.ok(!phraseMatches('anything', ''))
})

test('stuck repos come first, then running trains, then unreleased work', () => {
  const rows = [
    { id: 'quiet', blocker: null, train: null, status: { state: 'current' } },
    { id: 'work', blocker: null, train: null, status: { state: 'unreleased' } },
    { id: 'run', blocker: null, train: { open: true }, status: { state: 'unreleased' } },
    { id: 'stuck', blocker: { code: 'red' }, train: null, status: { state: 'current' } },
  ]
  assert.deepEqual(rows.sort((a, b) => rank(a) - rank(b)).map((r) => r.id), ['stuck', 'run', 'work', 'quiet'])
})

test('route: #/releases is a firm area, hidden with the firm switch off', () => {
  const r = parseRoute('#/releases')
  assert.deepEqual([r.page, r.area], ['firm', 'releases'])
  assert.equal(visibleRoute(r, false).page, 'gallery')
})
