// Setup wizard and switch page logic (entry E1): node --test frontend/tests/
import test from 'node:test'
import assert from 'node:assert/strict'
import { stepsFor, parseBudget, applyBody, forgeReady, webhookOk, wizardDue, settingsOffered, rowState, switchable, lockedRows, canStop, budgetable, WATCHERS, MODES } from '../src/setup.ts'
import { parseRoute, formatRoute, visibleRoute, activeNavId, navItems } from '../src/router.ts'

test('the steps follow the chosen mode', () => {
  assert.deepEqual(stepsFor(null), ['welcome', 'providers', 'mode', 'summary'])
  assert.deepEqual(stepsFor('off'), ['welcome', 'providers', 'mode', 'summary'])
  assert.deepEqual(stepsFor('simple'), ['welcome', 'providers', 'mode', 'quota', 'summary'])
  assert.deepEqual(stepsFor('full'), ['welcome', 'providers', 'mode', 'quota', 'optional', 'summary'])
})

test('three modes and the watchers of the simple mode', () => {
  assert.deepEqual(MODES, ['off', 'simple', 'full'])
  assert.deepEqual([...WATCHERS].sort(), ['issues', 'notify', 'trains', 'update_watch'])
})

test('a budget field is empty, a whole number of tokens, or bad', () => {
  assert.equal(parseBudget(''), undefined)
  assert.equal(parseBudget('  '), undefined)
  assert.equal(parseBudget('5000000'), 5000000)
  assert.equal(parseBudget('5,000,000'), 5000000)
  assert.equal(parseBudget('5 000 000'), 5000000)
  for (const bad of ['0', '-5', '1.5x', 'lots', '99999999999999']) assert.equal(parseBudget(bad), 'bad', bad)
})

test('the apply body carries only what was chosen', () => {
  assert.deepEqual(applyBody('off', true, 'de', { a: { tokens: 5 } }), { mode: 'off' })
  assert.deepEqual(applyBody('simple', false, 'en', {}), { mode: 'simple' })
  assert.deepEqual(applyBody('full', true, 'de', { a: { tokens: 100, window: 'week' }, b: {} }),
    { mode: 'full', demo: true, lang: 'de', budgets: { a: { budget_tokens: 100, window: 'week' } } })
})

test('only an API key has a budget', () => {
  assert.equal(budgetable({ id: 'a', name: null, provider: null, kind: 'api_key', budget_tokens: null, window: null }), true)
  assert.equal(budgetable({ id: 'a', name: null, provider: null, kind: 'subscription', budget_tokens: null, window: null }), false)
  assert.equal(budgetable({ id: 'a', name: null, provider: null, kind: 'local', budget_tokens: null, window: null }), false)
})

test('forge and webhook entries', () => {
  assert.equal(forgeReady('', ''), 'empty')
  assert.equal(forgeReady('owner/name', 'x'.repeat(12)), 'ready')
  assert.equal(forgeReady('owner/name', ''), 'incomplete')
  assert.equal(forgeReady('', 'x'.repeat(12)), 'incomplete')
  assert.equal(forgeReady('not a repo', 'x'.repeat(12)), 'incomplete')
  assert.equal(webhookOk('https://hooks.example.test/a/b'), true)
  for (const bad of ['http://x.test/a', 'hooks.example.test', 'https://', 'https://a b.test', '']) assert.equal(webhookOk(bad), false, bad)
})

const setup = (o = {}) => ({ format: 'setup/1', state: 'pending', mode: 'simple', chosen: null, master_on: true, master_source: 'env', env: 'AIWERKSTATT_FIRM',
  available: true, auto_open: true, demo: false, demo_since: null, emergency: null, ...o })

test('the wizard opens by itself once, and the settings are offered only when there is something to offer', () => {
  assert.equal(wizardDue(setup()), true)
  assert.equal(wizardDue(setup({ state: 'skipped', auto_open: false })), false)
  assert.equal(wizardDue(setup({ auto_open: false })), false)
  assert.equal(wizardDue(undefined), false)
  assert.equal(settingsOffered(undefined), false)
  assert.equal(settingsOffered(setup({ available: false })), false)
  assert.equal(settingsOffered(setup()), true)
})

const row = (o = {}) => ({ key: 'plans', title: 'Plans', purpose: '', label_key: 'firm.feature.plans', locked: false, own: true, effective: true, source: 'default', ...o })

test('a row shows on, off, waiting for the company, or locked', () => {
  assert.equal(rowState(row(), true), 'on')
  assert.equal(rowState(row({ own: false }), true), 'off')
  assert.equal(rowState(row(), false), 'waiting')
  assert.equal(rowState(row({ locked: true }), true), 'locked')
})

test('the page splits switchable and locked rows and offers the stop only while on', () => {
  const page = { master: { on: true, source: 'env', env: 'X' }, areas: [row(), row({ key: 'audit', locked: true, source: 'locked' })], mode: 'full', emergency: null, defaults: [] }
  assert.deepEqual(switchable(page).map((r) => r.key), ['plans'])
  assert.deepEqual(lockedRows(page).map((r) => r.key), ['audit'])
  assert.equal(canStop(page), true)
  assert.equal(canStop({ ...page, master: { ...page.master, on: false } }), false)
})

test('the settings route is parsed, formatted, and visible only when offered', () => {
  const r = parseRoute('#/settings')
  assert.deepEqual(r, { page: 'settings', sub: [] })
  assert.equal(formatRoute(r), '#/settings')
  assert.deepEqual(parseRoute('#/settings/switches'), { page: 'settings', sub: ['switches'] })
  assert.equal(visibleRoute(r, false, false, true).page, 'settings', 'also while the company is off')
  assert.equal(visibleRoute(r, true, true, false).page, 'gallery', 'not offered: the projects')
  assert.equal(activeNavId(r), 'settings')
  assert.equal(navItems(true, true).some((n) => n.id === 'settings'), false, 'opened from the header, not a navigation entry')
})
