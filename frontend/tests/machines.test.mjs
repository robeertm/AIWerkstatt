// Machines page logic: node --test frontend/tests/
import test from 'node:test'
import assert from 'node:assert/strict'
import {
  LEVELS, levelsUpTo, clampLevel, parseFolders, originValid, originIsLocal, cleanOrigin, draftProblem, createBody, guessSystem,
  downloadLink, oneLiner, pairingOver, secondsLeft, rowsFromGrants, addRow, freeProjects, setRowLevel, rowProblem, grantsBody,
  parseActor, stateName, resultName, stateColor, addressText, ALL_PROJECTS,
} from '../src/machines.ts'

const draft = { name: 'Office NAS', kind: 'nas', system: 'linux', level: 'folders', foldersText: '/srv/a\n/srv/b', allProjects: true, projects: [], origin: 'http://192.168.1.10:8095' }

test('levels are cut at the ceiling', () => {
  assert.deepEqual(LEVELS, ['read', 'folders', 'full'])
  assert.deepEqual(levelsUpTo('read'), ['read'])
  assert.deepEqual(levelsUpTo('folders'), ['read', 'folders'])
  assert.deepEqual(levelsUpTo('full'), LEVELS)
  assert.deepEqual(levelsUpTo(null), LEVELS)
  assert.equal(clampLevel('full', 'folders'), 'folders')
  assert.equal(clampLevel('read', 'full'), 'read')
})

test('folders: one per line, trimmed, no empties or doubles', () => {
  assert.deepEqual(parseFolders(' /a \r\n\n/b\n/a\n  '), ['/a', '/b'])
  assert.deepEqual(parseFolders(''), [])
})

test('origin: must look like an address; localhost is flagged', () => {
  assert.equal(originValid('http://192.168.1.10:8095'), true)
  assert.equal(originValid('https://aiw.example.org/'), true)
  assert.equal(originValid('http://[fd00::1]:8095'), true)
  for (const bad of ['', 'aiw.local', 'ftp://x', 'http://', 'http://a b']) assert.equal(originValid(bad), false, bad)
  assert.equal(cleanOrigin(' http://x:1/// '), 'http://x:1')
  for (const l of ['http://localhost:8095', 'http://127.0.0.1:8095', 'http://127.1.2.3', 'http://[::1]:80', 'http://0.0.0.0:80', 'http://app.localhost'])
    assert.equal(originIsLocal(l), true, l)
  for (const l of ['http://192.168.1.10:8095', 'https://localhost.example.org', 'http://10.0.0.5']) assert.equal(originIsLocal(l), false, l)
})

test('the first step names what is wrong', () => {
  assert.equal(draftProblem(draft), null)
  assert.equal(draftProblem({ ...draft, name: '  ' }), 'name')
  assert.equal(draftProblem({ ...draft, name: 'x'.repeat(61) }), 'name')
  assert.equal(draftProblem({ ...draft, foldersText: '' }), 'folders')
  assert.equal(draftProblem({ ...draft, level: 'read', foldersText: '\n' }), 'folders')
  assert.equal(draftProblem({ ...draft, level: 'full', foldersText: '' }), null, 'full access needs no folders')
  assert.equal(draftProblem({ ...draft, foldersText: Array.from({ length: 11 }, (_, i) => '/f' + i).join('\n') }), 'foldersTooMany')
  assert.equal(draftProblem({ ...draft, foldersText: '/' + 'x'.repeat(300) }), 'folderLong')
  assert.equal(draftProblem({ ...draft, origin: 'nope' }), 'origin')
  assert.equal(draftProblem({ ...draft, allProjects: false, projects: [] }), 'projects')
  assert.equal(draftProblem({ ...draft, allProjects: false, projects: ['p'] }), null)
})

test('the create body leaves projects out for "all"', () => {
  assert.deepEqual(createBody({ ...draft, name: ' Office   NAS ', origin: 'http://h:1/' }),
    { name: 'Office NAS', kind: 'nas', system: 'linux', level: 'folders', folders: ['/srv/a', '/srv/b'], origin: 'http://h:1' })
  assert.deepEqual(createBody({ ...draft, allProjects: false, projects: ['p1'] }).projects, ['p1'])
})

test('system guess from the browser platform', () => {
  assert.equal(guessSystem('Win32'), 'windows')
  assert.equal(guessSystem('MacIntel'), 'macos')
  assert.equal(guessSystem('Linux armv8l'), 'linux')
  assert.equal(guessSystem(''), 'linux')
})

test('pairing: download and one-liner per system, end states', () => {
  const p = { code_expires_in: 1800, links: { linux: 'L', macos: 'M', windows: 'W', line_unix: 'U', line_windows: 'WL' } }
  assert.equal(downloadLink(p, 'macos'), 'M')
  assert.equal(oneLiner(p, 'windows'), 'WL')
  assert.equal(oneLiner(p, 'macos'), 'U')
  assert.equal(pairingOver('pairing'), false)
  for (const s of ['ready', 'unreachable', 'revoked']) assert.equal(pairingOver(s), true)
  assert.equal(secondsLeft(1000, 400 * 1000), 600)
  assert.equal(secondsLeft(1000, 2000 * 1000), 0)
  assert.equal(secondsLeft(null, 0), 0)
})

test('grant rows: add, clamp, validate, body', () => {
  let rows = rowsFromGrants([{ project_id: '*', level: 'read', folders: ['/a'] }])
  assert.deepEqual(rows.map((r) => [r.project, r.level, r.foldersText]), [['*', 'read', '/a']])
  assert.deepEqual(freeProjects(rows, ['p1', 'p2']), ['p1', 'p2'])
  rows = addRow(rows, 'p1', ['/a', '/b'], 'folders')
  assert.equal(rows[1].level, 'read')
  assert.equal(rows[1].foldersText, '/a\n/b')
  assert.ok(rows[1].key > rows[0].key)
  assert.deepEqual(freeProjects(rows, ['p1', 'p2']), ['p2'])
  assert.equal(setRowLevel(rows[1], 'full', 'folders').level, 'folders')
  assert.equal(rowProblem({ ...rows[1], foldersText: '' }), 'folders')
  assert.equal(rowProblem({ ...rows[1], level: 'full', foldersText: '' }), null)
  assert.deepEqual(grantsBody([{ ...rows[1], level: 'full' }, rows[0]]),
    [{ project: 'p1', level: 'full', folders: [] }, { project: ALL_PROJECTS, level: 'read', folders: ['/a'] }])
})

test('audit actors and unknown words never show raw', () => {
  assert.deepEqual(parseActor('user:anna'), { kind: 'user', name: 'anna' })
  assert.deepEqual(parseActor('task:12/my-app'), { kind: 'task', thread: '12', project: 'my-app' })
  assert.deepEqual(parseActor('machine:abc'), { kind: 'machine' })
  assert.deepEqual(parseActor('x'), { kind: 'other', text: 'x' })
  assert.equal(stateName('ready'), 'ready')
  assert.equal(stateName('weird'), 'unreachable')
  assert.equal(resultName('refused'), 'refused')
  assert.equal(resultName('weird'), 'error')
  assert.equal(stateColor('revoked'), 'var(--muted)')
})

test('address text hides the default port', () => {
  assert.equal(addressText('10.0.0.5', 22), '10.0.0.5')
  assert.equal(addressText('10.0.0.5', 2222), '10.0.0.5:2222')
  assert.equal(addressText(null, 22), '')
})

test('task form: first allowed folder is the default', async () => {
  const { defaultFolder } = await import('../src/machines.ts')
  assert.equal(defaultFolder({ folders: ['/a', '/b'] }), '/a')
  assert.equal(defaultFolder({ folders: [] }), '')
  assert.equal(defaultFolder(undefined), '')
})
