// Hash router: node --test frontend/tests/
// Pins the routes, the "firm routes only with the switch" rule and the single navigation list.
import test from 'node:test'
import assert from 'node:assert/strict'
import { parseRoute, formatRoute, visibleRoute, activeNavId, navItems, NAV, FIRM_AREAS } from '../src/router.ts'

test('empty hash and #/gallery are the gallery', () => {
  for (const h of ['', '#', '#/', '#/gallery', 'gallery', '#/gallery/']) assert.deepEqual(parseRoute(h), { page: 'gallery' }, h)
})

test('project and thread routes', () => {
  assert.deepEqual(parseRoute('#/project/my-app'), { page: 'project', id: 'my-app' })
  assert.deepEqual(parseRoute('#/project/a%20b'), { page: 'project', id: 'a b' })
  assert.deepEqual(parseRoute('#/thread/42'), { page: 'thread', tid: 42 })
  assert.equal(parseRoute('#/thread/abc').page, 'unknown')
  assert.equal(parseRoute('#/project').page, 'unknown')
  assert.equal(parseRoute('#/project/a/b').page, 'unknown')
})

test('every firm area parses, with sub paths', () => {
  for (const a of FIRM_AREAS) assert.deepEqual(parseRoute(`#/${a}`), { page: 'firm', area: a, sub: [] })
  assert.deepEqual(parseRoute('#/company/flow'), { page: 'firm', area: 'company', sub: ['flow'] })
  assert.deepEqual(parseRoute('#/company/capacity?x=1'), { page: 'firm', area: 'company', sub: ['capacity'] })
})

test('junk never throws', () => {
  for (const h of ['#/%E0%A4%A', '#/nope', '#//', '#/__proto__', '#/thread/1/2', '#/company//x'])
    assert.doesNotThrow(() => parseRoute(h), h)
  assert.equal(parseRoute('#/%E0%A4%A').page, 'unknown')
  assert.equal(parseRoute('#/__proto__').page, 'unknown')
})

test('formatRoute is the inverse of parseRoute', () => {
  for (const h of ['#/gallery', '#/project/my-app', '#/project/a%20b', '#/thread/7', '#/company', '#/company/flow', '#/reports'])
    assert.equal(formatRoute(parseRoute(h)), h)
})

test('without the firm switch a firm route shows the gallery; unknown always does', () => {
  assert.deepEqual(visibleRoute(parseRoute('#/company'), false), { page: 'gallery' })
  assert.deepEqual(visibleRoute(parseRoute('#/company'), true), { page: 'firm', area: 'company', sub: [] })
  assert.deepEqual(visibleRoute(parseRoute('#/nonsense'), true), { page: 'gallery' })
  assert.deepEqual(visibleRoute(parseRoute('#/project/x'), false), { page: 'project', id: 'x' })
})

test('"where am I" is one rule: projects, project and task all belong to Projects', () => {
  assert.equal(activeNavId(parseRoute('#/gallery')), 'gallery')
  assert.equal(activeNavId(parseRoute('#/project/x')), 'gallery')
  assert.equal(activeNavId(parseRoute('#/thread/3')), 'gallery')
  assert.equal(activeNavId(parseRoute('#/plans/x')), 'plans')
})

test('one navigation list: every target once, every firm area present, only Projects without the switch', () => {
  const ids = NAV.map((n) => n.id)
  assert.equal(new Set(ids).size, ids.length)
  assert.deepEqual([...FIRM_AREAS].sort(), ids.filter((i) => i !== 'gallery').sort())
  for (const n of NAV) assert.deepEqual(parseRoute(n.hash), n.id === 'gallery' ? { page: 'gallery' } : { page: 'firm', area: n.id, sub: [] })
  assert.deepEqual(navItems(false).map((n) => n.id), ['gallery'])
  assert.equal(navItems(true).length, NAV.length)
  assert.ok(NAV.filter((n) => n.phone === 'bar').length <= 3, 'bottom bar: at most 3 entries plus "More"')
})
