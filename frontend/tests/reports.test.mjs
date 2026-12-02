// Night report and notifier: message text, sorting, optimistic ticking, form rules: node --test frontend/tests/
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { registerCatalog, setLang } from '../src/i18n/core.ts'
import {
  SECTION_KEYS, dateFromSub, tabFromSub, dayLabel, cleanParams, msgKey, msgText, sectionTitle, levelOf, sortItems, attentionCount, progress,
  attentionChips, setItemChecked, patchEntry, selectedDate,
} from '../src/reportText.ts'
import { BLOCKS, toDraft, changes, secretsFor, missingFor, knownChannel, knownSecurity } from '../src/notifyForm.ts'
import { parseRoute, formatRoute, navItems } from '../src/router.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const cat = (l) => JSON.parse(fs.readFileSync(path.join(here, '..', 'src', 'i18n', `${l}.json`), 'utf8'))
const en = cat('en'), de = cat('de')
registerCatalog('en', en)
registerCatalog('de', de)
setLang('en')

const m = (code, params = {}, text = 'fallback text') => ({ code, params, text })

// every code the backend sources send (backend/firm/report_sources.py) with the parameters it fills
const CODES = [
  ['tasks.none', {}], ['tasks.summary', { done: 3, failed: 1, open: 2 }], ['tasks.failed', { id: 12, title: 'Fix it' }],
  ['releases.none', {}], ['releases.summary', { published: 1, red: 2, open: 3 }],
  ['releases.red', { repo: 'app', version: '1.2.0', state: 'red' }], ['releases.open', { repo: 'app', version: '1.2.0', state: 'gating', stuck: false }],
  ['releases.done', { repo: 'app', version: '1.2.0', state: 'published' }],
  ['updates.summary', { watched: 4, ready: 1 }], ['updates.ready', { name: 'Tool' }], ['updates.maturing', { name: 'Tool' }],
  ['updates.blocked', { name: 'Tool' }], ['updates.error', { name: 'Tool' }],
  ['quota.summary', { n: 2 }], ['quota.account', { name: 'Main', used: 80, target: 70, over: true }],
  ['health.summary', { services: 9, problems: 2 }], ['health.stale', { name: 'Svc' }], ['health.error', { name: 'Svc' }], ['health.off', { name: 'Svc' }],
  ['questions.summary', { n: 2 }], ['questions.waiting', { id: 7, what: 'a decision' }],
  ['decisions.summary', { n: 3 }],
  ['decisions.due.waiting_for_human', { id: 7, quote: 'q' }], ['decisions.due.unanswered', { id: 7, quote: 'q' }],
  ['decisions.due.awaiting_acceptance', { id: 7, quote: 'q' }], ['decisions.due.stalled', { id: 7, quote: 'q' }],
  ['notices.summary', { notes: 2, counted: 5 }], ['notices.item', { source: 'ci', title: 'Hello' }],
]

test('every backend code has an English and a German text, and no placeholder is left open', () => {
  for (const lang of ['en', 'de']) {
    setLang(lang)
    for (const [code, params] of CODES) {
      assert.ok(msgKey(m(code, params)), `${lang} ${code}: no catalog key`)
      const text = msgText(m(code, params))
      assert.ok(text && !/[{}]/.test(text), `${lang} ${code}: "${text}"`)
      assert.notEqual(text, 'fallback text', `${lang} ${code}: fell back`)
    }
  }
  setLang('en')
})

test('the section titles exist in both languages; an unknown section keeps the server title', () => {
  for (const k of SECTION_KEYS) { assert.ok(en[`reports.section.${k}`], k); assert.ok(de[`reports.section.${k}`], k) }
  assert.equal(sectionTitle('tasks', 'Server title'), 'Tasks')
  assert.equal(sectionTitle('brand_new', 'Server title'), 'Server title')
  setLang('de'); assert.equal(sectionTitle('quota', 'Quota'), 'Kontingent'); setLang('en')
})

test('an unknown code shows the server text, never the code', () => {
  assert.equal(msgText(m('brand.new', { x: 1 }, 'Something new happened')), 'Something new happened')
  assert.equal(msgKey(m('', {})), null)
  assert.equal(msgText(null), '')
  assert.equal(msgText({ code: 'brand.new', params: {}, text: undefined }), '')
})

test('parameters fill the text; an id is plain digits; a state is words, not a slug', () => {
  assert.equal(msgText(m('tasks.failed', { id: 1234, title: 'X' })), 'Task #1234 failed: X')
  assert.equal(msgText(m('tasks.summary', { done: 3, failed: 1, open: 2 })), '3 done, 1 failed, 2 open.')
  assert.equal(msgText(m('releases.open', { repo: 'app', version: '1.0', state: 'waiting_release', stuck: false })), 'app 1.0: waiting for the release')
  assert.equal(msgText(m('releases.open', { repo: 'app', version: '1.0', state: 'brand_new_state', stuck: false })), 'app 1.0: brand new state')
  assert.deepEqual(cleanParams({ a: null, b: true, c: undefined, id: 5, d: 'x' }), { id: '5', d: 'x' })
})

test('a true flag and a missing value pick their variant, a missing version leaves no stray space', () => {
  assert.equal(msgText(m('releases.open', { repo: 'app', version: '1.0', state: 'gating', stuck: true })), 'app 1.0: in the gate (stuck)')
  assert.equal(msgText(m('releases.red', { repo: 'app', version: '', state: 'red' })), 'app: release gate red')
  assert.equal(msgText(m('quota.account', { name: 'Main', used: 80, target: 70, over: true })), 'Main: 80 % used, over the target of 70 %')
  assert.equal(msgText(m('quota.account', { name: 'Main', used: 80, target: 70, over: false })), 'Main: 80 % used, target 70 %')
  assert.equal(msgText(m('quota.account', { name: 'Main', used: 80, target: null, over: false })), 'Main: 80 % used')
  assert.equal(msgText(m('notices.item', { source: '', title: 'Hello' })), 'Hello')
  assert.equal(msgText(m('notices.item', { source: 'ci', title: 'Hello' })), 'ci: Hello')
})

test('plural summary and the German text', () => {
  assert.equal(msgText(m('quota.summary', { n: 1 })), '1 account.')
  assert.equal(msgText(m('quota.summary', { n: 2 })), '2 accounts.')
  setLang('de')
  assert.equal(msgText(m('quota.summary', { n: 2 })), '2 Konten.')
  assert.equal(msgText(m('decisions.due.stalled', { id: 7, quote: 'q' })), 'Anliegen #7 ist ins Stocken geraten: q')
  setLang('en')
})

test('levels: overdue first, then attention, then info; an unknown level counts as info', () => {
  const it = (id, level) => ({ id, level, checked: false, code: '', params: {}, text: id })
  assert.equal(levelOf('overdue'), 'overdue')
  assert.equal(levelOf('weird'), 'info')
  const sorted = sortItems([it('a', 'info'), it('b', 'attention'), it('c', 'overdue'), it('d', 'weird'), it('e', 'attention'), it('f', 'overdue')])
  assert.deepEqual(sorted.map((x) => x.id), ['c', 'f', 'b', 'e', 'a', 'd'])
  assert.equal(attentionCount(sorted), 4)
})

const rep = () => ({
  date: '2026-12-02', created: '2026-12-02T05:30:00Z', window_from: '', window_to: '', delivered: false, items: 3, done: 1, open: 2,
  sections: [
    { key: 'tasks', title: 'Tasks', summary: null, more: 0, items: [{ id: 'a1', code: '', params: {}, text: 'x', level: 'attention', checked: true }, { id: 'a2', code: '', params: {}, text: 'y', level: 'info', checked: false }] },
    { key: 'health', title: 'Services', summary: null, more: 0, items: [{ id: 'b1', code: '', params: {}, text: 'z', level: 'overdue', checked: false }] },
  ],
})

test('ticking an item redoes the counts and leaves the original alone', () => {
  const r = rep()
  const r2 = setItemChecked(r, 'a2', true)
  assert.equal(r2.done, 2); assert.equal(r2.open, 1); assert.equal(r2.items, 3)
  assert.equal(r.done, 1, 'original untouched')
  const r3 = setItemChecked(r2, 'a1', false)
  assert.equal(r3.done, 1); assert.equal(r3.open, 2)
  assert.equal(setItemChecked(r, 'nope', true), r)
  // the revert after a failed request lands on the first state
  assert.deepEqual(setItemChecked(setItemChecked(r, 'b1', true), 'b1', false), r)
})

test('progress is clamped and a report without items has 0 %', () => {
  assert.deepEqual(progress({ items: 4, done: 1 }), { done: 1, total: 4, pct: 25 })
  assert.deepEqual(progress({ items: 0, done: 0 }), { done: 0, total: 0, pct: 0 })
  assert.deepEqual(progress({ items: 2, done: 5 }), { done: 2, total: 2, pct: 100 })
})

test('list chips only for sections that need a look; counts patched after ticking; the newest is the default', () => {
  const entry = { date: '2026-12-02', created: '', items: 3, done: 1, open: 2, sections: [{ key: 'tasks', title: 'Tasks', items: 2, attention: 1 }, { key: 'quota', title: 'Quota', items: 1, attention: 0 }] }
  assert.deepEqual(attentionChips(entry).map((c) => c.key), ['tasks'])
  const list = { reports: [entry, { ...entry, date: '2026-12-01' }], report_time: '05:30', report_enabled: true, tz: 'UTC', can_edit: true }
  const p = patchEntry(list, '2026-12-01', 3, 0)
  assert.equal(p.reports[1].open, 0); assert.equal(p.reports[0].open, 2)
  assert.equal(selectedDate(list, null), '2026-12-02')
  assert.equal(selectedDate(list, '2026-12-01'), '2026-12-01')
  assert.equal(selectedDate(null, null), null)
  assert.equal(selectedDate({ ...list, reports: [] }, null), null)
})

test('routes: a date and the notifier tab', () => {
  assert.deepEqual(parseRoute('#/reports/2026-12-02'), { page: 'firm', area: 'reports', sub: ['2026-12-02'] })
  assert.equal(formatRoute(parseRoute('#/reports/2026-12-02')), '#/reports/2026-12-02')
  assert.equal(dateFromSub(['2026-12-02']), '2026-12-02')
  for (const bad of [[], ['notifier'], ['2026-1-2'], ['2026-12-02', 'x'], ['../x']]) assert.equal(dateFromSub(bad), null, JSON.stringify(bad))
  assert.equal(tabFromSub(['notifier']), 'notifier')
  for (const other of [[], ['2026-12-02'], ['x']]) assert.equal(tabFromSub(other), 'reports')
  assert.match(dayLabel('2026-12-02'), /2026/)
  assert.equal(dayLabel('garbage'), 'garbage')
})

test('the navigation shows reports to an admin only', () => {
  assert.ok(navItems(true, true).some((n) => n.id === 'reports'))
  assert.ok(!navItems(true, false).some((n) => n.id === 'reports'))
  assert.ok(navItems(true, false).some((n) => n.id === 'company'))
  assert.ok(navItems(true).some((n) => n.id === 'reports'), 'default is the admin view')
  assert.deepEqual(navItems(false, true).map((n) => n.id), ['gallery'])
})

// ---------------- notifier form
const settings = (o = {}) => ({
  channel: 'none', lang: 'en', tz: 'UTC', quiet_enabled: true, quiet_start: '22:00', quiet_end: '07:00', a_breaks_quiet: false, bundle_hours: 3,
  report_enabled: true, report_time: '05:30', base_url: '', smtp_host: '', smtp_port: 587, smtp_security: 'starttls', smtp_user: '', smtp_from: '', smtp_to: '', levels: {}, ...o,
})

test('an untouched form sends nothing; a block sends only what changed', () => {
  const s = settings(), d = toDraft(s)
  for (const b of Object.keys(BLOCKS)) assert.deepEqual(changes(b, d, s), {}, b)
  assert.deepEqual(changes('quiet', { ...d, quiet_start: '23:00', a_breaks_quiet: true }, s), { quiet_start: '23:00', a_breaks_quiet: true })
  assert.deepEqual(changes('delivery', { ...d, bundle_hours: ' 1.5 ' }, s), { bundle_hours: 1.5 })
  assert.deepEqual(changes('channel', { ...d, channel: 'smtp', smtp_port: '465', smtp_host: ' mail.example.org ' }, s), { channel: 'smtp', smtp_port: 465, smtp_host: 'mail.example.org' })
  assert.deepEqual(changes('report', { ...d, report_enabled: false }, s), { report_enabled: false })
})

test('blocks do not leak into each other, and the credentials are in no block', () => {
  const s = settings(), d = toDraft(s)
  assert.deepEqual(changes('report', { ...d, quiet_start: '23:00', tz: 'X' }, s), {})
  const all = Object.values(BLOCKS).flat()
  assert.equal(new Set(all).size, all.length, 'a setting belongs to one block')
  for (const k of all) assert.ok(!/secret|password$|_url$/.test(k) || k === 'base_url', k)
  assert.ok(!('levels' in d))
})

test('a number that is not a number is sent as typed so the server can say why not', () => {
  const s = settings(), d = toDraft(s)
  assert.deepEqual(changes('delivery', { ...d, bundle_hours: 'abc' }, s), { bundle_hours: 'abc' })
  assert.deepEqual(changes('delivery', { ...d, bundle_hours: '' }, s), { bundle_hours: '' })
})

test('which credential a channel needs, and why a channel cannot send yet', () => {
  assert.deepEqual(secretsFor('webhook', ''), ['webhook_url'])
  assert.deepEqual(secretsFor('push', ''), ['push_url'])
  assert.deepEqual(secretsFor('smtp', ''), [])
  assert.deepEqual(secretsFor('smtp', ' me '), ['smtp_password'])
  assert.deepEqual(secretsFor('none', 'x'), [])
  const none = { webhook_url: false, push_url: false, smtp_password: false }
  assert.equal(missingFor(settings(), none), null)
  assert.equal(missingFor(settings({ channel: 'webhook' }), none), 'webhook')
  assert.equal(missingFor(settings({ channel: 'webhook' }), { ...none, webhook_url: true }), null)
  assert.equal(missingFor(settings({ channel: 'push' }), none), 'push')
  assert.equal(missingFor(settings({ channel: 'smtp' }), none), 'mailFields')
  const mail = { channel: 'smtp', smtp_host: 'h', smtp_from: 'a@b.c', smtp_to: 'd@e.f' }
  assert.equal(missingFor(settings(mail), none), null)
  assert.equal(missingFor(settings({ ...mail, smtp_user: 'u' }), none), 'mailPassword')
  assert.equal(missingFor(settings({ ...mail, smtp_user: 'u' }), { ...none, smtp_password: true }), null)
})

test('an unknown channel or security is shown as the first one, never as a raw id', () => {
  assert.equal(knownChannel('carrier_pigeon'), 'none')
  assert.equal(knownChannel('push'), 'push')
  assert.equal(knownSecurity('weird'), 'starttls')
  assert.equal(knownSecurity('ssl'), 'ssl')
})

test('the notifier texts exist for every channel, level, missing reason and credential', () => {
  for (const [lang, c] of [['en', en], ['de', de]]) {
    for (const x of ['none', 'webhook', 'push', 'smtp']) assert.ok(c[`notify.channel.${x}`] && c[`notify.channelHelp.${x}`], `${lang} ${x}`)
    for (const x of ['A', 'B', 'C', 'D']) assert.ok(c[`notify.level.${x}.name`] && c[`notify.level.${x}.text`], `${lang} ${x}`)
    for (const x of ['webhook', 'push', 'mailFields', 'mailPassword']) assert.ok(c[`notify.missing.${x}`], `${lang} ${x}`)
    for (const x of ['webhook_url', 'push_url', 'smtp_password']) assert.ok(c[`notify.secret.${x}`] && c[`notify.secretHint.${x}`], `${lang} ${x}`)
    for (const x of ['pending', 'report', 'sent', 'failed']) assert.ok(c[`notify.queue.${x}`], `${lang} ${x}`)
  }
})
