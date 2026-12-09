// Hash router: node --test frontend/tests/
// Pins the routes, the "firm routes only with the switch" rule and the single navigation list.
import test from 'node:test'
import assert from 'node:assert/strict'
import { parseRoute, formatRoute, visibleRoute, activeNavId, navItems, NAV, FIRM_AREAS } from '../src/router.ts'

test('#/gallery is the gallery, the empty hash is home', () => {
  for (const h of ['#/gallery', 'gallery', '#/gallery/']) assert.deepEqual(parseRoute(h), { page: 'gallery' }, h)
  for (const h of ['', '#', '#/']) assert.deepEqual(parseRoute(h), { page: 'home' }, h)
  assert.equal(formatRoute({ page: 'home' }), '#/')
})

test('home is the Chief while the company and its Chief are on, else the projects (docs/chief-central.md)', () => {
  assert.deepEqual(visibleRoute(parseRoute(''), true, true), { page: 'firm', area: 'chat', sub: [] })
  assert.deepEqual(visibleRoute(parseRoute('#/'), true, false), { page: 'gallery' }, 'Chief off or a guest: projects')
  assert.deepEqual(visibleRoute(parseRoute(''), false, true), { page: 'gallery' }, 'company off: projects as before')
  assert.deepEqual(visibleRoute(parseRoute('#/gallery'), true, true), { page: 'gallery' }, 'the projects stay reachable')
  assert.equal(NAV[0].id, 'chat', 'the Chief is the first entry of the navigation')
  assert.equal(NAV[0].phone, 'bar')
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

test('#/machines is an admin page, reachable also while the company is off, with no navigation entry', () => {
  assert.deepEqual(parseRoute('#/machines'), { page: 'machines' })
  assert.equal(formatRoute({ page: 'machines' }), '#/machines')
  assert.equal(parseRoute('#/machines/x').page, 'unknown')
  assert.deepEqual(visibleRoute(parseRoute('#/machines'), false, false, false, true), { page: 'machines' })
  assert.deepEqual(visibleRoute(parseRoute('#/machines'), true, true, true, false), { page: 'gallery' }, 'not for non-admins')
  assert.equal(activeNavId({ page: 'machines' }), 'machines')
  assert.ok(!NAV.some((n) => n.id === 'machines'))
})
