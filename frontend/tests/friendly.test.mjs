// Plain-language errors: node --test frontend/tests/
// Pins the rule: every failure gets a sentence + "What now?"; never a status code, JSON or token piece on screen.
import test from 'node:test'
import assert from 'node:assert/strict'
import { explain, explainFailed, scrub, parts } from '../src/friendly.ts'

const cases = {
  'no connection': { network: true },
  'token rejected': { status: 400, raw: "That GitHub token didn't work. Create one with 'repo' scope." },
  'github 401': { status: 400, raw: 'GitHub error (401) looking up the repository.' },
  'rate limit': { status: 400, raw: 'GitHub release failed: API rate limit exceeded for user' },
  'github down': { status: 400, raw: 'GitHub error (503) looking up the repository.' },
  'no github': { status: 409, raw: 'Connect a GitHub account first (⚙️ Providers → GitHub).' },
  'no files': { status: 400, raw: 'This project has no files to publish yet.' },
  'runner off': { status: 409, raw: 'the review runner is off (switch it to probe or on)' },
  'signed out': { status: 401, raw: '' },
  'forbidden': { status: 403, raw: 'nope' },
  'gone': { status: 404, raw: '' },
  'server': { status: 500, raw: '<html>boom</html>' },
  'proxy': { status: 502, raw: '' },
  'json blob': { status: 400, raw: '{"detail":"x","token":"ghp_abcdefghijklmnop"}' },
}
for (const [name, info] of Object.entries(cases)) {
  test(`explain: ${name}`, () => {
    const m = explain(info)
    const { what, now } = parts(m)
    assert.ok(what.length > 5 && now.startsWith('What now?'), m)
    assert.doesNotMatch(m, /\b(40[0-9]|50[0-9]|HTTP|JSON|Failed to fetch|ghp_|undefined|<html)/i, m)
  })
}
test('GitHub limit is named as such', () => assert.match(explain(cases['rate limit']), /limiting requests/))
test('expired token tells to reconnect', () => assert.match(explain(cases['github 401']), /Create a new token/))
test('offline mentions retrying by itself', () => assert.match(explain({ network: true }), /retrying by itself/))
test('a readable server sentence survives', () => assert.match(explain({ status: 400, raw: 'A name is required' }), /A name is required\./))

test('scrub removes token pieces', () => {
  assert.doesNotMatch(scrub('x ghp_abcdefghijklmnop y github_pat_ABCDEFGH12345 Bearer abc.def ' + 'sk-' + 'ant-abcdefghij'), /ghp_|github_pat|abc\.def|sk-ant/)
})
test('failed tasks: provider key / limit / overload / raw payload', () => {
  assert.match(explainFailed('API Error: 401 invalid x-api-key'), /did not accept the key/)
  assert.match(explainFailed('429 rate_limit_error'), /usage limit/)
  assert.match(explainFailed('529 overloaded_error'), /overloaded/)
  const raw = explainFailed('{"type":"error","error":{"message":"x"},"key":"sk-abcdefghijkl"}')
  assert.doesNotMatch(raw, /\{|sk-|type/)
  assert.match(raw, /What now\?/)
})
test('failed task keeps a plain sentence but adds What now', () => {
  const m = explainFailed('The build step could not find package.json')
  assert.match(m, /package\.json/); assert.match(m, /What now\?/)
})
