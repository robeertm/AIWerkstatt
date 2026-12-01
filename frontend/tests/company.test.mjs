// Company view: node --test frontend/tests/
// Pins that every background service the backend announces has a plain-language name and purpose in both languages,
// and that the state words the view can show exist.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const read = (p) => JSON.parse(fs.readFileSync(path.join(here, '..', 'src', 'i18n', p), 'utf8'))
const catalogs = { en: read('en.json'), de: read('de.json') }
const worker = fs.readFileSync(path.join(here, '..', '..', 'backend', 'firm', 'worker.py'), 'utf8')

function announcedServices() {
  const names = new Set()
  const base = worker.match(/^NAME = "([a-z0-9-]+)"/m)
  if (base) names.add(base[1])
  for (const m of worker.matchAll(/Job\("([a-z0-9-]+)"/g)) names.add(m[1])
  return [...names]
}

test('the worker announces at least its heartbeat and the retention job', () => {
  const names = announcedServices()
  assert.ok(names.includes('firm-worker'))
  assert.ok(names.includes('firm-events-retention'))
})

for (const lang of ['en', 'de']) {
  test(`every announced service has a name and a purpose in ${lang}`, () => {
    for (const n of announcedServices())
      for (const f of ['title', 'purpose']) assert.ok(catalogs[lang][`company.svc.${n}.${f}`], `${lang}: company.svc.${n}.${f}`)
  })
  test(`all service states have a word in ${lang}`, () => {
    for (const s of ['ok', 'running', 'error', 'off', 'stale', 'idle']) assert.ok(catalogs[lang][`company.state.${s}`], `${lang}: ${s}`)
  })
  test(`department and Chief mode words exist in ${lang}`, () => {
    for (const k of ['build', 'review', 'build.note', 'review.note']) assert.ok(catalogs[lang][`company.dept.${k}`], k)
    for (const m of ['off', 'observe', 'leading']) assert.ok(catalogs[lang][`company.chief.mode.${m}`], m)
  })
}
