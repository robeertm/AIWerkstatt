// Guided subscription sign-in helpers (src/signin.ts): node --test frontend/tests/
// Pins which sentence belongs to which server answer, when the renewal reminder shows, the step logic and the
// paste cleaning (it must match provider_signin.clean on the server).
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { pasteKey, pasteTone, reasonKey, checkView, expiryLine, needsRenewal, stepOf, cleanPaste, isActive, replaceOutcome, checkedAt } from '../src/signin.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const en = JSON.parse(fs.readFileSync(path.join(here, '..', 'src', 'i18n', 'en.json'), 'utf8'))
const SUB = ['sk-', 'ant-', 'oat01-'].join('')
const VAR = ['CLAUDE_CODE_', 'OAUTH_', 'TOKEN'].join('')   // assembled so no line looks like a secret

const cred = (o = {}) => ({ kind: 'subscription', source: 'signin', connected_at: 1, expires_at: 2, expires_known: true,
  days_left: 200, renew_soon: false, expired: false, check: { result: 'ok', at: 1 }, ...o })

test('every server answer has an existing sentence', () => {
  for (const k of ['subscription', 'api_key', 'refresh_token', 'admin_key', 'session_cookie', 'other_provider', 'signin_code', 'too_short', 'unknown', 'whatever'])
    assert.ok(en[pasteKey(k, 'claude')], k)
  assert.equal(pasteKey('empty', 'claude'), null)
  assert.equal(pasteKey('api_key', 'codex'), 'signin.paste.apiKeyOther')
  for (const r of ['invalid_code', 'no_subscription', 'network', 'timeout', 'busy', 'code_is_api_key', 'code_format', 'unknown', null, 'odd'])
    assert.ok(en[reasonKey(r)], String(r))
  for (const r of ['ok', 'invalid', 'expired', 'no_access', 'limited', 'no_credit', 'unreachable', 'unknown', 'not_checked', 'running', 'odd', undefined])
    assert.ok(en[checkView(r).key], String(r))
})

test('an API key pasted for Claude warns, a subscription token is good, the rest is wrong', () => {
  assert.equal(pasteTone('subscription'), 'good')
  assert.equal(pasteTone('api_key'), 'warn')
  assert.equal(pasteTone('refresh_token'), 'bad')
})

test('expiry sentence and reminder', () => {
  assert.equal(expiryLine(cred()).key, 'signin.expiry.until')
  assert.equal(expiryLine(cred({ expires_known: false })).key, 'signin.expiry.untilAbout')
  assert.equal(expiryLine(cred({ expired: true })).key, 'signin.expiry.ended')
  assert.equal(expiryLine(cred({ expires_at: null, days_left: null })).key, 'signin.expiry.unknown')
  assert.equal(expiryLine(cred({ kind: 'api_key' })), null)
  assert.equal(expiryLine(cred({ expired: true, check: { result: 'expired', at: 1 } })), null)   // said once, by the test line
  assert.equal(needsRenewal(cred()), false)
  assert.equal(needsRenewal(cred({ renew_soon: true })), true)
  assert.equal(needsRenewal(cred({ expired: true })), true)
  assert.equal(needsRenewal(cred({ kind: 'api_key', renew_soon: true })), false)
  assert.equal(needsRenewal(null), false)
})

test('steps follow the flow', () => {
  const f = (state) => ({ id: 'x', provider: 'claude', state, started: 0, reason: null, detail: '' })
  assert.equal(stepOf(null, false), 1)
  assert.equal(stepOf(f('starting'), false), 1)
  assert.equal(stepOf(f('open_link'), false), 1)
  assert.equal(stepOf(f('open_link'), true), 2)
  assert.equal(stepOf(f('checking'), false), 2)
  assert.equal(stepOf(f('connected'), true), 3)
  assert.ok(isActive('checking') && !isActive('failed') && !isActive(undefined))
})

test('paste cleaning forgives copy mistakes like the server does', () => {
  const tok = SUB + 'x'.repeat(40) + 'y'.repeat(40)
  for (const p of [`export ${VAR}="${tok}"`, `  '${tok}'  \n`, tok.slice(0, 50) + '\n' + tok.slice(50),
    `$env:${VAR} = ${tok}`, `set ${VAR}=${tok}`])
    assert.equal(cleanPaste(p), tok)
})

test('replace outcome: every answer maps to existing sentences and says the old key stays', () => {
  const keys = []
  keys.push(replaceOutcome(200, { ok: true }))
  keys.push(replaceOutcome(409, { code: 'cannot_test' }))
  keys.push(replaceOutcome(400, { code: 'format' }))
  for (const r of ['invalid', 'expired', 'no_access', 'no_credit', 'unreachable', 'unknown', 'not_checked', 'weird'])
    keys.push(replaceOutcome(422, { code: 'probe_failed', result: r }))
  keys.push(replaceOutcome(500, {}))
  for (const o of keys) {
    assert.ok(en[o.key], o.key)
    if (o.detailKey) assert.ok(en[o.detailKey], o.detailKey)
  }
  assert.equal(replaceOutcome(200, { ok: true }).ok, true)
  assert.equal(replaceOutcome(422, { code: 'probe_failed', result: 'invalid' }).ok, false)
  assert.equal(replaceOutcome(422, { code: 'probe_failed', result: 'invalid' }).detailKey, 'signin.check.invalid')
})

test('last checked shows only for a finished test with a time', () => {
  assert.equal(checkedAt(cred({ check: { result: 'ok', at: 123 } })), 123)
  assert.equal(checkedAt(cred({ check: { result: 'running', at: 123 } })), null)
  assert.equal(checkedAt(cred({ check: { result: 'not_checked', at: null } })), null)
})
