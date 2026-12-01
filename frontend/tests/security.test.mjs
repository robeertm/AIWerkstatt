// Sign-in security helpers: node --test frontend/tests/
// Pins base64url, WebAuthn option decoding / credential encoding, cookie + CSRF headers, the retry decision and the confirm store.
import test from 'node:test'
import assert from 'node:assert/strict'
import { b64urlToBytes, bytesToB64url, decodeCreationOptions, decodeRequestOptions, encodeAttestation, encodeAssertion } from '../src/security/webauthn.ts'
import { readCookie, securityHeaders, isUnsafe, nextStep } from '../src/security/csrf.ts'
import { deadlineMs, enrollDue, totpOn, groupSecret, isGuestRole } from '../src/security/state.ts'
import { requestConfirm, currentConfirm, answerConfirm } from '../src/security/confirm.ts'

const bytes = (...n) => new Uint8Array(n)
const ab = (...n) => bytes(...n).buffer

test('base64url round trip without padding, with - and _', () => {
  const raw = bytes(251, 255, 254, 0, 1, 2, 250)
  const s = bytesToB64url(raw)
  assert.doesNotMatch(s, /[+/=]/)
  assert.deepEqual([...b64urlToBytes(s)], [...raw])
  assert.equal(bytesToB64url(bytes()), '')
  assert.equal(bytesToB64url(null), '')
  assert.deepEqual([...b64urlToBytes('AQID')], [1, 2, 3])
})

test('creation options: binary fields become ArrayBuffers, the rest stays', () => {
  const o = decodeCreationOptions({ publicKey: {
    challenge: bytesToB64url(bytes(1, 2, 3)), rp: { name: 'x' }, user: { id: bytesToB64url(bytes(9, 8)), name: 'a', displayName: 'a' },
    pubKeyCredParams: [{ type: 'public-key', alg: -7 }], excludeCredentials: [{ type: 'public-key', id: bytesToB64url(bytes(5)) }],
  } })
  assert.deepEqual([...new Uint8Array(o.challenge)], [1, 2, 3])
  assert.deepEqual([...new Uint8Array(o.user.id)], [9, 8])
  assert.deepEqual([...new Uint8Array(o.excludeCredentials[0].id)], [5])
  assert.equal(o.excludeCredentials[0].type, 'public-key')
  assert.equal(o.rp.name, 'x')
})

test('request options: bare or wrapped, allowCredentials decoded, absent list stays absent', () => {
  const bare = { challenge: bytesToB64url(bytes(7)), allowCredentials: [{ type: 'public-key', id: bytesToB64url(bytes(4, 4)) }], timeout: 1000 }
  for (const o of [bare, { publicKey: bare }]) {
    const d = decodeRequestOptions(o)
    assert.deepEqual([...new Uint8Array(d.challenge)], [7])
    assert.deepEqual([...new Uint8Array(d.allowCredentials[0].id)], [4, 4])
    assert.equal(d.timeout, 1000)
  }
  assert.equal('allowCredentials' in decodeRequestOptions({ challenge: 'AQ' }), false)
})

test('credentials are encoded as base64url JSON', () => {
  const att = encodeAttestation({ id: 'abc', rawId: ab(1, 2), type: 'public-key', response: { clientDataJSON: ab(3), attestationObject: ab(4, 5) } })
  assert.deepEqual(att, { id: 'abc', rawId: 'AQI', type: 'public-key', response: { clientDataJSON: 'Aw', attestationObject: 'BAU' } })
  const as = encodeAssertion({ id: 'abc', rawId: ab(1), type: 'public-key', response: { clientDataJSON: ab(2), authenticatorData: ab(3), signature: ab(4), userHandle: null } })
  assert.equal(as.response.userHandle, null)
  assert.equal(as.response.signature, 'BA')
  assert.equal(encodeAssertion({ id: 'a', rawId: ab(1), type: 'public-key', response: { clientDataJSON: ab(2), authenticatorData: ab(3), signature: ab(4), userHandle: ab(6) } }).response.userHandle, 'Bg')
})

test('cookie parsing', () => {
  assert.equal(readCookie('a=1; aiw_csrf=tok%2Fen; b=2', 'aiw_csrf'), 'tok/en')
  assert.equal(readCookie('xaiw_csrf=no; aiw_csrf=yes', 'aiw_csrf'), 'yes')
  assert.equal(readCookie('', 'aiw_csrf'), '')
  assert.equal(readCookie('a=1', 'aiw_csrf'), '')
  assert.equal(readCookie('aiw_csrf=a=b', 'aiw_csrf'), 'a=b')
})

test('headers: CSRF token only on unsafe methods, confirm token when present', () => {
  const c = 'aiw_csrf=T1'
  assert.deepEqual(securityHeaders('GET', c), {})
  assert.deepEqual(securityHeaders('post', c), { 'X-CSRF-Token': 'T1' })
  assert.deepEqual(securityHeaders('DELETE', 'other=1'), {})
  assert.deepEqual(securityHeaders('PUT', c, 'C9'), { 'X-CSRF-Token': 'T1', 'X-Confirm': 'C9' })
  assert.ok(['POST', 'PUT', 'PATCH', 'DELETE'].every(isUnsafe))
  assert.ok(!isUnsafe('GET') && !isUnsafe('HEAD'))
})

test('retry decision: csrf once, confirm once, never loops', () => {
  const none = { csrfRetried: false, confirmed: false }
  assert.deepEqual(nextStep(403, { csrf: true }, none), { kind: 'csrf' })
  assert.deepEqual(nextStep(403, { csrf: true }, { ...none, csrfRetried: true }), { kind: 'done' })
  assert.deepEqual(nextStep(403, { confirm_required: true, purpose: 'users' }, none), { kind: 'confirm', purpose: 'users' })
  assert.deepEqual(nextStep(403, { confirm_required: true, purpose: 'users' }, { ...none, confirmed: true }), { kind: 'done' })
  assert.deepEqual(nextStep(403, { error: 'no' }, none), { kind: 'done' })
  assert.deepEqual(nextStep(403, null, none), { kind: 'done' })
  assert.deepEqual(nextStep(401, { csrf: true }, none), { kind: 'done' })
  assert.deepEqual(nextStep(200, { confirm_required: true }, none), { kind: 'done' })
})

test('security state helpers', () => {
  assert.equal(deadlineMs(null), null)
  assert.equal(deadlineMs(''), null)
  assert.equal(deadlineMs(1_800_000_000), 1_800_000_000_000)
  assert.equal(deadlineMs(1_800_000_000_000), 1_800_000_000_000)
  assert.equal(deadlineMs('2026-12-01T10:00:00Z'), Date.parse('2026-12-01T10:00:00Z'))
  assert.equal(deadlineMs('nonsense'), null)
  assert.equal(enrollDue({ on: true, must_enroll: true }), true)
  assert.equal(enrollDue({ on: true, enroll_deadline: 1_800_000_000 }), true)
  assert.equal(enrollDue({ on: true }), false)
  assert.equal(enrollDue({ on: false, must_enroll: true }), false)
  assert.equal(enrollDue(undefined), false)
  assert.equal(totpOn({ on: true, factors: { totp: true } }), true)
  assert.equal(totpOn({ on: true, factors: { totp: { on: false } } }), false)
  assert.equal(groupSecret('ABCDEFGHIJKLMNOP'), 'ABCD EFGH IJKL MNOP')
  assert.equal(groupSecret('ABCDEF'), 'ABCD EF')
  assert.ok(isGuestRole('guest') && !isGuestRole('member') && !isGuestRole(undefined))
})

test('confirm store: requests queue, answers resolve in order, cancel gives null', async () => {
  const a = requestConfirm({ purpose: 'users', method: 'POST', path: '/api/x', body: '{"a":1}' })
  const b = requestConfirm({ purpose: 'release', method: 'DELETE', path: '/api/y', body: undefined })
  assert.equal(currentConfirm().purpose, 'users')
  answerConfirm('TOKEN')
  assert.equal(await a, 'TOKEN')
  assert.equal(currentConfirm().purpose, 'release')
  answerConfirm(null)
  assert.equal(await b, null)
  assert.equal(currentConfirm(), null)
  answerConfirm('x')   // nothing pending: no throw
})
