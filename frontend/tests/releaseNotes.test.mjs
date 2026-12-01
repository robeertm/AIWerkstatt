// Release notes in the update dialog: node --test frontend/tests/
import test from 'node:test'
import assert from 'node:assert/strict'
import { parseNotes, plain } from '../src/releaseNotes.ts'

test('headings, items and text become plain blocks', () => {
  const md = '### Added\n- **One-click** update to the `released` tag.\n  Continues here.\n\n### Fixed\n* A [bug](https://example.invalid/x).\nPlain line.'
  const { blocks, more } = parseNotes(md)
  assert.equal(more, 0)
  assert.deepEqual(blocks, [
    { kind: 'heading', text: 'Added' },
    { kind: 'item', text: 'One-click update to the released tag. Continues here.' },
    { kind: 'heading', text: 'Fixed' },
    { kind: 'item', text: 'A bug.' },
    { kind: 'text', text: 'Plain line.' },
  ])
})

test('no markup survives, nothing executable', () => {
  assert.equal(plain('<script>alert(1)</script>Hi'), 'alert(1)Hi')
  assert.equal(plain('![img](x.png) and __b__'), 'img and b')
})

test('empty or missing notes give no blocks', () => {
  assert.deepEqual(parseNotes(''), { blocks: [], more: 0 })
  assert.deepEqual(parseNotes(undefined), { blocks: [], more: 0 })
})

test('long notes are cut with a count of the rest', () => {
  const md = Array.from({ length: 70 }, (_, i) => `- item ${i}`).join('\n')
  const { blocks, more } = parseNotes(md)
  assert.equal(blocks.length, 60)
  assert.equal(more, 10)
})
