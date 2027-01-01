// "Your data" block (docs/data-transfer.md): node --test frontend/tests/
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { skipKey, toAdd, canRestore, sizeText } from '../src/dataTransfer.ts'

const load = (l) => JSON.parse(fs.readFileSync(new URL(`../src/i18n/${l}.json`, import.meta.url)))
const preview = (skips) => ({ projects: skips.map((skip, i) => ({ id: `p${i}`, skip })) })

test('only projects that are not skipped are added', () => {
  assert.equal(toAdd(preview([null, 'exists', null])), 2)
  assert.equal(canRestore(preview(['exists']), false), false)
  assert.equal(canRestore(preview(['exists']), true), true)
  assert.equal(canRestore(preview([null]), false), true)
})

test('every reason has a text in both languages, unknown ones fall back', () => {
  assert.equal(skipKey('something'), 'data.skip.failed')
  for (const lang of ['en', 'de']) {
    const c = load(lang)
    for (const why of ['exists', 'folder', 'no_port', 'unsafe', 'failed']) assert.ok(c[skipKey(why)], `${lang} ${why}`)
    assert.ok(c['confirm.purpose.data'], lang)
  }
})

test('the file size is short', () => {
  const f = (n) => String(n)
  assert.equal(sizeText(10, f), '1 KB')
  assert.equal(sizeText(2048, f), '2 KB')
  assert.equal(sizeText(3 * 1024 * 1024, f), '3 MB')
})
