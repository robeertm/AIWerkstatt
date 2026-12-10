// Plain-language errors: node --test frontend/tests/
// Pins the rule: every failure gets a sentence + "What now?"; never a status code, JSON or token piece on screen.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { explain, explainFailed, scrub, parts, offlineText, emptyProjectsText, runnerStaleText } from '../src/friendly.ts'
import { registerCatalog, setLang } from '../src/i18n/core.ts'

// The wording lives in the catalogs; the tests read both and check the English text (the rule pins) and the German one.
const cat = (l) => JSON.parse(fs.readFileSync(new URL(`../src/i18n/${l}.json`, import.meta.url), 'utf8'))
registerCatalog('en', cat('en'))
registerCatalog('de', cat('de'))
setLang('en')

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

test('a wrong PIN or code is not "signed out"; only need_login is', () => {
  setLang('en')
  const wrong = explain({ status: 401, raw: 'The code does not match.' })
  assert.match(wrong, /not right/); assert.doesNotMatch(wrong, /signed out/i)
  assert.match(explain({ status: 401, raw: 'Wrong name or PIN.' }), /not right/)
  assert.match(explain({ status: 401, raw: 'Sign in again.', needLogin: true }), /signed out/i)
  assert.match(explain({ status: 401, raw: 'Please sign in.' }), /signed out/i)
  setLang('de')
  try { assert.match(explain({ status: 401, raw: 'Wrong PIN.' }), /stimmt nicht/) } finally { setLang('en') }
})

test('the same failure speaks German after the language switch, with the same two-line shape', () => {
  setLang('de')
  try {
    const m = explain({ status: 401 })
    const p = parts(m)
    assert.ok(p.what && p.now.startsWith('Und jetzt? '), m)
    assert.notEqual(m, (setLang('en'), explain({ status: 401 })))
    setLang('de')
    for (const f of [offlineText, emptyProjectsText, runnerStaleText]) assert.ok(parts(f()).now, f.name)
    assert.ok(parts(explainFailed('invalid api key (401)')).what.startsWith('Der Auftrag'))
  } finally { setLang('en') }
})

test('the confirmation dialog: a wrong PIN is not a missing permission', () => {
  const wrong = explain({ status: 403, raw: 'That did not match.', confirm: 'failed' })
  assert.match(wrong, /not the right PIN/)
  assert.match(wrong, /the one you signed in with/)
  assert.doesNotMatch(wrong, /permission/i)
  assert.match(explain({ status: 403, raw: 'The confirmation expired. Try again.', confirm: 'expired' }), /ran out/)
  assert.match(explain({ status: 403, raw: 'nope' }), /permission/i)   // a real refusal keeps its text
  setLang('de')
  assert.match(explain({ status: 403, raw: '', confirm: 'failed' }), /richtige PIN/)
  setLang('en')
})
