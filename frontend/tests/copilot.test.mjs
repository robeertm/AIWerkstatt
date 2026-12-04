// GitHub Copilot provider helpers (src/copilot.ts): node --test frontend/tests/
// Pins which sentence belongs to which server answer, the month line, and the company-settings parsing.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { registerCatalog, setLang } from '../src/i18n/core.ts'
import {
  checkKey, checkView, isTesting, signinFailKey, patKey, patHint, monthLine, monthNotes, monthPct, pctTone,
  normalizeHost, validHost, parseModels, hasBadModel, parseBudget, networkKey, settingsErrKey,
} from '../src/copilot.ts'
import { creditsLine, isMonth } from '../src/quotaText.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const en = JSON.parse(fs.readFileSync(path.join(here, '..', 'src', 'i18n', 'en.json'), 'utf8'))
registerCatalog('en', en)
setLang('en')

const month = (o = {}) => ({ at: 1, stale: false, unit: 'ai_credits', basis: 'plan', used: 30, limit: 100, remaining: 70, pct: 30,
  resets_at: 1798761600, overage_allowed: false, unlimited: false, after_reset: false, access: null, capacity: null, models: null, ...o })

test('every check result, failure reason and token kind has an existing sentence', () => {
  for (const r of ['ok', 'invalid', 'expired', 'no_access', 'limited', 'no_credit', 'unreachable', 'unknown', 'not_checked', 'running',
    'sso', 'policy', 'no_seat', 'odd', undefined]) assert.ok(en[checkKey(r)], String(r))
  for (const r of ['code_expired', 'denied', 'network', 'no_subscription', 'no_token', 'timeout', 'unavailable', 'no_link', 'unknown', 'odd', null])
    assert.ok(en[signinFailKey(r)], String(r))
  for (const k of ['classic_token', 'other_provider', 'signin_code', 'too_short', 'unknown', 'whatever']) assert.ok(en[patKey(k)], k)
  assert.equal(patKey('empty'), null)
  assert.equal(patHint({ kind: 'fine_grained', use: 'oauth' }).tone, 'good')
  assert.equal(patHint({ kind: 'classic_token', use: null }).key, 'copilot.pat.classic')
  assert.equal(patHint(null), null)
  assert.equal(checkView('sso').tone, 'warn')
  assert.equal(checkView('ok').tone, 'good')
  assert.ok(isTesting('running') && isTesting('not_checked') && !isTesting('ok') && !isTesting(undefined))
})

test('month line: plan, own budget, usage only, requests, nothing yet', () => {
  assert.equal(monthLine(null).key, 'copilot.month.none')
  const a = monthLine(month())
  assert.equal(a.key, 'copilot.month.left')
  assert.equal(a.params.left, '70'); assert.equal(a.params.limit, '100'); assert.ok(a.params.date)
  assert.equal(monthLine(month({ unit: 'requests' })).key, 'copilot.month.leftRequests')
  assert.equal(monthLine(month({ resets_at: null })).key, 'copilot.month.leftNoDate')
  assert.equal(monthLine(month({ basis: 'own_budget' })).key, 'copilot.month.left')
  assert.equal(monthLine(month({ basis: 'usage_only', limit: null, remaining: null, pct: null })).key, 'copilot.month.used')
  assert.equal(monthLine(month({ basis: 'usage_only', limit: null, unit: 'requests' })).key, 'copilot.month.usedRequests')
  assert.equal(monthLine(month({ basis: null, limit: null, used: null })).key, 'copilot.month.none')
  assert.equal(monthLine(month({ unlimited: true })).key, 'copilot.month.unlimited')
  assert.equal(monthLine(month({ remaining: null })).params.left, '70')
  for (const m of [month(), month({ unit: 'requests' }), month({ resets_at: null }), month({ basis: 'usage_only', limit: null }), month({ unlimited: true })])
    assert.ok(en[monthLine(m).key])
})

test('month notes and bar', () => {
  assert.deepEqual(monthNotes(month()), [])
  assert.deepEqual(monthNotes(month({ stale: true })), ['copilot.month.stale'])
  assert.deepEqual(monthNotes(month({ stale: true, after_reset: true })), ['copilot.month.afterReset'])
  assert.deepEqual(monthNotes(month({ overage_allowed: true })), ['copilot.month.overage'])
  for (const k of ['copilot.month.stale', 'copilot.month.afterReset', 'copilot.month.overage']) assert.ok(en[k])
  assert.equal(monthPct(month()), 30)
  assert.equal(monthPct(month({ pct: 250 })), 100)
  assert.equal(monthPct(month({ pct: null, used: 50 })), 50)
  assert.equal(monthPct(month({ basis: 'usage_only' })), null)
  assert.equal(monthPct(month({ limit: null })), null)
  assert.equal(monthPct(null), null)
  assert.equal(pctTone(10), 'good'); assert.equal(pctTone(85), 'warn'); assert.equal(pctTone(100), 'bad')
})

test('address, models and budget fields', () => {
  assert.ok(validHost('')); assert.ok(validHost('  '))
  assert.ok(validHost('https://acme.ghe.com')); assert.ok(validHost('acme.ghe.com/')); assert.ok(validHost('HTTPS://Acme-1.ghe.com'))
  assert.ok(!validHost('https://github.com')); assert.ok(!validHost('http://acme.ghe.com')); assert.ok(!validHost('https://acme.ghe.com/x'))
  assert.ok(!validHost('https://evil.example.com')); assert.ok(!validHost('https://a.ghe.com.evil.io'))
  assert.equal(normalizeHost(' acme.ghe.com/ '), 'https://acme.ghe.com')
  assert.deepEqual(parseModels('gpt-5, claude-sonnet-4.5  gpt-5\nx/y:z'), ['gpt-5', 'claude-sonnet-4.5', 'x/y:z'])
  assert.deepEqual(parseModels(''), [])
  assert.ok(hasBadModel('ok-model, bad<model>')); assert.ok(!hasBadModel('a, b c'))
  assert.equal(parseBudget(''), null); assert.equal(parseBudget('12'), 12); assert.equal(parseBudget('12,5'), 12.5)
  assert.equal(parseBudget('-1'), undefined); assert.equal(parseBudget('abc'), undefined)
})

test('network line and settings errors', () => {
  const n = (proxy, ca_file, ca_ok) => networkKey({ proxy, ca_file, ca_ok })
  assert.equal(n(false, false, false), 'copilot.net.none')
  assert.equal(n(true, false, false), 'copilot.net.proxy')
  assert.equal(n(false, true, true), 'copilot.net.cert')
  assert.equal(n(true, true, true), 'copilot.net.both')
  assert.equal(n(true, true, false), 'copilot.net.certBroken')
  assert.equal(networkKey(null), 'copilot.net.none')
  for (const k of ['none', 'proxy', 'cert', 'both', 'certBroken']) assert.ok(en['copilot.net.' + k])
  assert.equal(settingsErrKey('host'), 'copilot.err.host'); assert.equal(settingsErrKey('models'), 'copilot.err.models')
  assert.equal(settingsErrKey(undefined), 'copilot.err.save')
})

test('quota account: month window and credits line', () => {
  registerCatalog('en', en)
  const a = (credits, kind = 'month') => ({ window: { kind, start: '', reset: '', goal: '' }, credits })
  assert.ok(isMonth(a(null))); assert.ok(!isMonth(a(null, 'week'))); assert.ok(!isMonth({ window: null }))
  assert.equal(creditsLine(a(null)), null)
  assert.equal(creditsLine({ window: null }), null)
  const c = (o) => ({ basis: 'plan', unit: 'ai_credits', used: 5, limit: 20, remaining: 15, pct: 25, resets_at: 1798761600, overage_allowed: false, budget: null, ...o })
  const l = creditsLine(a(c({})))
  assert.equal(l.id, 'left'); assert.equal(l.params.left, '15'); assert.equal(l.params.unit, 'credits')
  assert.equal(creditsLine(a(c({ unit: 'requests' }))).params.unit, 'premium requests')
  assert.equal(creditsLine(a(c({ resets_at: null }))).id, 'leftNoDate')
  assert.equal(creditsLine(a(c({ basis: 'usage_only', limit: null }))).id, 'used')
  assert.equal(creditsLine(a(c({ basis: null, limit: null, used: null }))), null)
  for (const k of ['left', 'leftNoDate', 'used']) assert.ok(en['quotaAcc.credits.' + k])
})
