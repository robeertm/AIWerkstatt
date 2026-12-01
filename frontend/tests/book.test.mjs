// Decision register and request book helpers: node --test frontend/tests/
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { tabFromSub, tabHash, askFor, knownState, proposalSummary, debounce, STATE_COLOR } from '../src/book.ts'
import { parseRoute, visibleRoute } from '../src/router.ts'

const en = JSON.parse(fs.readFileSync(new URL('../src/i18n/en.json', import.meta.url), 'utf8'))

test('routes: the company page with decisions or requests is ours, nothing else', () => {
  assert.equal(tabFromSub(['decisions']), 'decisions')
  assert.equal(tabFromSub(['requests']), 'requests')
  for (const s of [[], ['flow'], ['decisions', 'x'], ['Decisions']]) assert.equal(tabFromSub(s), null, s.join('/'))
  assert.equal(tabHash('requests'), '#/company/requests')
  // the router hands the sub path over, and only the firm switch shows the page
  const r = parseRoute('#/company/decisions')
  assert.deepEqual([r.page, r.area, tabFromSub(r.sub)], ['firm', 'company', 'decisions'])
  assert.equal(visibleRoute(r, false).page, 'gallery')
})

test('actions that need an answer: acceptance needs a proof', () => {
  assert.deepEqual(askFor('accepted'), { id: 'accepted', field: 'proof', required: true })
  assert.deepEqual([askFor('waiting_for_human').field, askFor('waiting_for_human').required], ['waiting_for', true])
  assert.equal(askFor('dropped').required, false)
  for (const s of ['open', 'planned', 'in_progress', 'published']) assert.equal(askFor(s), null, s)
  for (const s of ['accepted', 'waiting_for_human', 'dropped']) assert.ok(`book.ask.${askFor(s).id}` in en, s)
})

test('every state has a word in the catalog and a colour', () => {
  for (const s of ['approved', 'running', 'declined', 'done', 'info']) { assert.ok(`book.state.decision.${knownState('decision', s)}` in en, s); assert.ok(STATE_COLOR[s]) }
  for (const s of ['open', 'planned', 'in_progress', 'waiting_for_human', 'published', 'accepted', 'dropped']) {
    assert.ok(`book.state.request.${knownState('request', s)}` in en, s); assert.ok(STATE_COLOR[s])
  }
  assert.equal(knownState('request', 'some_new_state'), 'open', 'an unknown state never shows a raw id')
})

test('proposal summary names catalog ids and carries raw parameters', () => {
  const a = proposalSummary({ kind: 'request', payload: { quote: 'Add export' } })
  assert.deepEqual([a.id, a.params], ['request', { text: 'Add export' }])
  const b = proposalSummary({ kind: 'decision', payload: { key: 'a#1', state: 'done', text: 'x' } })
  assert.deepEqual([b.id, b.kind, b.state, b.params], ['decision', 'decision', 'done', { key: 'a#1', text: 'x' }])
  const c = proposalSummary({ kind: 'request_status', payload: { id: 4, state: 'accepted', proof: 'seen' } })
  assert.deepEqual([c.id, c.params], ['statusProof', { id: 4, proof: 'seen' }])
  assert.equal(proposalSummary({ kind: 'request_status', payload: { id: 4, state: 'planned' } }).id, 'status')
  for (const x of [a, b, c]) assert.ok(`book.sum.${x.id}` in en)
})

test('debounce runs once with the last value', async () => {
  const seen = []
  const d = debounce((v) => seen.push(v), 20)
  d(1); d(2); d(3)
  await new Promise((r) => setTimeout(r, 60))
  assert.deepEqual(seen, [3])
})
