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

// --- service texts reach the page in the user's language -------------------------------------------------------------
import { registerCatalog, setLang } from '../src/i18n/core.ts'
import { svcText, svcLine } from '../src/firmText.ts'
registerCatalog('en', catalogs.en)
registerCatalog('de', catalogs.de)

// the names the demo / walkthrough fixtures use must be real register names, otherwise they fall back to server English
const rundgang = fs.readFileSync(path.join(here, '..', '..', 'scripts', 'company_rundgang.py'), 'utf8')

test('the walkthrough fixture only uses services the worker really announces', () => {
  const real = new Set(announcedServices())
  const used = [...rundgang.matchAll(/\{"name": "([a-z0-9-]+)", "title"/g)].map((m) => m[1])
  assert.ok(used.length >= 3)
  for (const n of used) assert.ok(real.has(n), `fixture service ${n} is not announced by the worker`)
})

test('a German page shows no English register text for a built-in service', () => {
  setLang('de')
  const row = { name: 'update-watch', title: 'Update watch', purpose: 'Checks opted-in containers for new images', state: 'ok', detail: '5 watched' }
  assert.equal(svcText(row, 'title'), 'Update-Wache')
  assert.notEqual(svcText(row, 'purpose'), row.purpose)
  assert.match(svcLine(row), /5 Container beobachtet/)
  assert.match(svcLine({ ...row, detail: '0 watched' }), /Keine Container angemeldet/)
  assert.match(svcLine({ ...row, detail: '1 watched' }), /^1 Container beobachtet/)
  setLang('en')
  assert.match(svcLine({ ...row, detail: '1 watched' }), /^1 container watched/)
})

test('a service only the server knows keeps its own text; the status line only exists for a calm update watch', () => {
  setLang('de')
  const x = { name: 'custom-job', title: 'Custom job', purpose: 'Does a thing', state: 'ok', detail: '3 watched' }
  assert.equal(svcText(x, 'title'), 'Custom job')
  assert.equal(svcLine(x), '')
  assert.equal(svcLine({ name: 'update-watch', state: 'error', detail: '5 watched' }), '')
  setLang('en')
})
