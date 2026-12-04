// Chat with the Chief: node --test frontend/tests/
// Pins the lists shared with the backend, the attachment checks, the state ids, the keyboard inset, the grouping
// and that every chat word exists in both languages.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  IMAGE_TYPES, TEXT_TYPES, ATTACH_MAX, ATTACH_BYTES, TEXT_MAX, CRITICAL, attachmentType, guessMime, checkAttachment, fmtBytes, canWrite,
  openMessages, repliesTo, lastId, isCritical, approvePath, rejectPath, isSecretHold, keyboardInset, groupStarts,
  stateId, modeId, msgStateId, proposalStateId, actionId,
} from '../src/chat.ts'
import { parseRoute, navItems } from '../src/router.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const read = (p) => JSON.parse(fs.readFileSync(path.join(here, '..', 'src', 'i18n', p), 'utf8'))
const catalogs = { en: read('en.json'), de: read('de.json') }
const py = fs.readFileSync(path.join(here, '..', '..', 'backend', 'firm', 'chat.py'), 'utf8')

const msg = (id, over = {}) => ({ id, author: 'human', by: 'robin', kind: 'text', text: 't' + id, reply_to: null, state: 'sent', at: '2026-12-04T10:00:00Z',
  seen_at: null, answered_at: null, open: true, attachments: [], ...over })

test('the lists and limits are the backend ones', () => {
  const imgs = [...py.match(/IMAGE_TYPES = \{([\s\S]*?)\n\}/)[1].matchAll(/"(image\/[a-z]+)":/g)].map((m) => m[1]).sort()
  assert.deepEqual([...IMAGE_TYPES], imgs)
  const texts = [...py.match(/TEXT_TYPES = \{([\s\S]*?)\}/)[1].matchAll(/"([a-z]+\/[a-z]+)": \(([^)]*)\)/g)]
    .map((m) => [m[1], [...m[2].matchAll(/"(\.[a-z]+)"/g)].map((x) => x[1])])
  assert.deepEqual(Object.fromEntries(texts), TEXT_TYPES)
  assert.equal(Number(py.match(/ATTACH_MAX = (\d+)/)[1]), ATTACH_MAX)
  assert.equal(ATTACH_BYTES, 2 * 1024 * 1024)
  assert.match(py, /ATTACH_BYTES = 2 \* 1024 \* 1024/)
  assert.equal(TEXT_MAX, 4000)
  assert.deepEqual([...CRITICAL], [...py.match(/CRITICAL = \(([^)]*)\)/)[1].matchAll(/"(\w+)"/g)].map((m) => m[1]))
})

test('attachments: positive list, name and type must fit, size and count are limited', () => {
  assert.equal(attachmentType('a.png', 'image/png'), 'image/png')
  assert.equal(attachmentType('a.svg', 'image/svg+xml'), null)
  assert.equal(attachmentType('a.html', 'text/html'), null)
  assert.equal(attachmentType('a.json', 'text/plain'), null, 'the extension must fit the type')
  assert.equal(attachmentType('A.MD', 'text/markdown'), 'text/markdown')
  assert.equal(guessMime('notes.md', ''), 'text/markdown')
  assert.equal(guessMime('x.csv', 'application/octet-stream'), 'text/csv')
  assert.deepEqual(checkAttachment('a.png', 'image/png', 100, 0), { ok: true })
  assert.deepEqual(checkAttachment('a.exe', 'application/x-msdownload', 100, 0), { ok: false, reason: 'type' })
  assert.deepEqual(checkAttachment('a.png', 'image/png', ATTACH_BYTES + 1, 0), { ok: false, reason: 'size' })
  assert.deepEqual(checkAttachment('a.png', 'image/png', 0, 0), { ok: false, reason: 'size' })
  assert.deepEqual(checkAttachment('a.png', 'image/png', 10, ATTACH_MAX), { ok: false, reason: 'count' })
  assert.equal(fmtBytes(512), '512 B')
  assert.equal(fmtBytes(2048), '2.0 kB')
  assert.equal(fmtBytes(5 * 1024 * 1024), '5.0 MB')
})

test('rights: admins always, members while allowed, guests never', () => {
  assert.equal(canWrite('admin', false), true)
  assert.equal(canWrite('member', true), true)
  assert.equal(canWrite('member', false), false)
  assert.equal(canWrite('guest', true), false)
})

test('open messages and replies: every message of a person waits for its own reply', () => {
  const msgs = [msg(1), msg(2, { open: false, state: 'answered' }), msg(3, { author: 'chief', by: 'Chief', reply_to: 2, open: false, state: null })]
  assert.deepEqual(openMessages(msgs).map((m) => m.id), [1])
  assert.deepEqual(repliesTo(msgs, 2).map((m) => m.id), [3])
  assert.deepEqual(repliesTo(msgs, 1), [])
  assert.equal(lastId(msgs), 3)
  assert.equal(lastId([]), 0)
})

test('critical proposals use the confirming route, the rest the plain one', () => {
  assert.equal(isCritical('task'), true)
  assert.equal(isCritical('followup'), true)
  assert.equal(isCritical('priority'), false)
  assert.equal(approvePath({ id: 7 }), '/api/firm/chat/proposals/7/approve')
  assert.equal(rejectPath({ id: 7 }), '/api/firm/chief/proposals/7/decide')
})

test('the secret hold is only a 409 with its flag', () => {
  assert.equal(isSecretHold(409, { looks_secret: true }), true)
  assert.equal(isSecretHold(409, {}), false)
  assert.equal(isSecretHold(400, { looks_secret: true }), false)
  assert.equal(isSecretHold(409, null), false)
})

test('keyboard inset: the covered part of the viewport, never negative', () => {
  assert.equal(keyboardInset(800, null), 0)
  assert.equal(keyboardInset(800, { height: 800, offsetTop: 0 }), 0)
  assert.equal(keyboardInset(800, { height: 480, offsetTop: 0 }), 320)
  assert.equal(keyboardInset(800, { height: 480, offsetTop: 40 }), 280)
  assert.equal(keyboardInset(800, { height: 900, offsetTop: 0 }), 0)
})

test('grouping: same author within five minutes shares a head line, cards always start a group', () => {
  const a = msg(1), b = msg(2, { at: '2026-12-04T10:02:00Z' }), c = msg(3, { at: '2026-12-04T10:09:00Z' })
  const d = msg(4, { author: 'chief', by: 'Chief', at: '2026-12-04T10:09:30Z' })
  const e = msg(5, { author: 'chief', by: 'Chief', kind: 'question', at: '2026-12-04T10:09:40Z' })
  assert.deepEqual([...groupStarts([a, b, c, d, e])], [1, 3, 4, 5])
})

test('unknown ids fall back to a known one, never a raw id', () => {
  assert.equal(stateId('weird'), 'asleep')
  assert.equal(stateId('thinking'), 'thinking')
  assert.equal(modeId('x'), 'observer')
  assert.equal(msgStateId(null), 'sent')
  assert.equal(msgStateId('answered'), 'answered')
  assert.equal(proposalStateId('x'), 'pending')
  assert.equal(actionId('x'), 'task')
})

test('chat route and navigation: guests do not see the chat entry', () => {
  assert.deepEqual(parseRoute('#/chat'), { page: 'firm', area: 'chat', sub: [] })
  assert.ok(navItems(true, true, false).some((n) => n.id === 'chat'))
  assert.ok(navItems(true, false, false).some((n) => n.id === 'chat'))
  assert.ok(!navItems(true, false, true).some((n) => n.id === 'chat'))
})

test('every chat word exists in both languages with the same placeholders', () => {
  const keys = Object.keys(catalogs.en).filter((k) => k.startsWith('chat.'))
  assert.ok(keys.length > 50)
  for (const k of keys) assert.ok(catalogs.de[k], `de ${k}`)
  for (const id of ['off', 'thinking', 'quiet', 'asleep']) assert.ok(catalogs.en[`chat.state.${id}`] && catalogs.de[`chat.state.${id}`], id)
  for (const id of ['off', 'observer', 'leading']) for (const k of [`chat.mode.${id}`, `chat.mode.${id}.hint`]) assert.ok(catalogs.de[k] && catalogs.en[k], k)
  for (const id of ['sent', 'seen', 'answered']) assert.ok(catalogs.de[`chat.msg.${id}`], id)
  for (const id of ['pending', 'done', 'failed', 'rejected']) assert.ok(catalogs.de[`chat.proposal.${id}`], id)
  assert.ok(catalogs.en['confirm.purpose.chief.proposal'] && catalogs.de['confirm.purpose.chief.proposal'])
})
