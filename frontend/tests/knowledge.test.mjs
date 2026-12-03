// Knowledge view: node --test frontend/tests/
// Pins the routes, the safe markdown reader (links, raw HTML, images), the front matter form, the line diff and that
// every kind and the confirmation purpose have words in both languages.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
  KINDS, KIND_FOLDER, knowledgePage, knowledgeHash, docHash, editHash, historyHash, newHash, indexHash, validDocPath, hasSelection,
  canRead, canWrite, snippetParts, fmtBytes, linkTarget, wikiTarget, resolveRel, parseInline, parseMarkdown, parseDoc, composeDoc,
  quoteValue, lineDiff, diffStats, collapseDiff, canSaveText, fileNameOf, kindKey,
} from '../src/knowledge.ts'
import { parseRoute, formatRoute, navItems } from '../src/router.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const read = (p) => JSON.parse(fs.readFileSync(path.join(here, '..', 'src', 'i18n', p), 'utf8'))
const catalogs = { en: read('en.json'), de: read('de.json') }
const py = (p) => fs.readFileSync(path.join(here, '..', '..', 'backend', p), 'utf8')

// ---- routes

test('the kinds and folders are the backend kinds, in order', () => {
  const m = py('firm/knowledge.py').match(/^KINDS = \(([\s\S]*?)\)\n/m)[1]
  const pairs = [...m.matchAll(/\("([a-z]+)",\s*"([a-z]+)"\)/g)].map((x) => [x[1], x[2]])
  assert.deepEqual(pairs.map((p) => p[0]), KINDS)
  for (const [k, f] of pairs) assert.equal(KIND_FOLDER[k], f)
})

test('the sub path names a page; anything unknown falls back to the list', () => {
  assert.deepEqual(knowledgePage([]), { page: 'list' })
  assert.deepEqual(knowledgePage(['doc', 'memory', 'a.md']), { page: 'doc', path: 'memory/a.md' })
  assert.deepEqual(knowledgePage(['edit', 'projects', 'x', 'y.md']), { page: 'edit', path: 'projects/x/y.md' })
  assert.deepEqual(knowledgePage(['history', 'lessons', 'a.md']), { page: 'history', path: 'lessons/a.md' })
  assert.deepEqual(knowledgePage(['new']), { page: 'new', kind: 'note' })
  assert.deepEqual(knowledgePage(['new', 'lesson']), { page: 'new', kind: 'lesson' })
  assert.deepEqual(knowledgePage(['new', 'nonsense']), { page: 'new', kind: 'note' })
  assert.deepEqual(knowledgePage(['index']), { page: 'index', kind: null })
  assert.deepEqual(knowledgePage(['index', 'project']), { page: 'index', kind: 'project' })
  for (const bad of [['doc'], ['doc', '..', 'etc', 'passwd.md'], ['doc', 'memory', '.history', 'a.md'], ['doc', 'memory', 'INDEX.md'], ['doc', 'other', 'a.md'], ['doc', 'memory', 'a.txt'], ['nonsense'], ['index', 'a', 'b']])
    assert.deepEqual(knowledgePage(bad), { page: 'list' }, JSON.stringify(bad))
})

test('hashes round trip through the router, also with umlauts and spaces', () => {
  for (const p of ['memory/a.md', 'projects/Über gabe/x y.md', 'handover/2026-12-01.md']) {
    for (const h of [docHash(p), editHash(p), historyHash(p)]) {
      const r = parseRoute(h)
      assert.equal(r.page, 'firm'); assert.equal(r.area, 'knowledge')
      assert.equal(formatRoute(r), h)
      assert.equal(knowledgePage(r.sub).path, p)
    }
  }
  for (const h of [knowledgeHash(), newHash('lesson'), indexHash(null), indexHash('memory')]) assert.equal(formatRoute(parseRoute(h)), h)
})

test('the phone shows the list alone only on the plain list page', () => {
  assert.equal(hasSelection({ page: 'list' }), false)
  for (const p of [{ page: 'doc', path: 'memory/a.md' }, { page: 'index', kind: null }, { page: 'new', kind: 'note' }]) assert.equal(hasSelection(p), true)
})

test('document paths follow the store rules', () => {
  for (const ok of ['memory/a.md', 'projects/a/b.md', 'notes/reports/2026-12-01.md', 'handover/Übergabe.md']) assert.ok(validDocPath(ok), ok)
  for (const no of ['', 'memory', 'memory/INDEX.md', '/memory/a.md', 'memory/../a.md', 'memory/.a.md', 'memory\\a.md', 'memory/a:b.md', 'x/a.md', 'memory/a', 'memory/.md', 'memory//a.md']) assert.ok(!validDocPath(no), no)
})

// ---- rights

test('guests see nothing, members read, admins write; guests have no navigation entry', () => {
  assert.ok(!canRead('guest') && canRead('member') && canRead('admin'))
  assert.ok(!canWrite('guest') && !canWrite('member') && canWrite('admin'))
  assert.ok(navItems(true, false, false).some((n) => n.id === 'knowledge'), 'members see it')
  assert.ok(navItems(true, true).some((n) => n.id === 'knowledge'), 'admins see it')
  assert.ok(!navItems(true, false, true).some((n) => n.id === 'knowledge'), 'guests do not')
  assert.ok(navItems(true, false, true).some((n) => n.id === 'company'))
})

// ---- links

test('only http, https, mailto and documents of the store are links', () => {
  assert.deepEqual(linkTarget('https://example.org/a?b=1#c'), { kind: 'external', url: 'https://example.org/a?b=1#c' })
  assert.equal(linkTarget('http://example.org').kind, 'external')
  assert.equal(linkTarget('mailto:a@example.org').kind, 'external')
  assert.deepEqual(linkTarget('other.md', 'memory/a.md'), { kind: 'doc', path: 'memory/other.md', hash: docHash('memory/other.md') })
  assert.deepEqual(linkTarget('../lessons/x.md#part', 'memory/a.md'), { kind: 'doc', path: 'lessons/x.md', hash: docHash('lessons/x.md') })
  assert.deepEqual(linkTarget('memory/INDEX.md', 'INDEX.md'), { kind: 'index', hash: indexHash('memory') })
  assert.deepEqual(linkTarget('../INDEX.md', 'memory/INDEX.md'), { kind: 'index', hash: indexHash(null) })
  assert.deepEqual(linkTarget('Über%20gabe.md', 'handover/x.md'), { kind: 'doc', path: 'handover/Über gabe.md', hash: docHash('handover/Über gabe.md') })
})

test('javascript: and every other scheme is neutralised, also when disguised', () => {
  const bad = [
    'javascript:alert(1)', 'JaVaScRiPt:alert(1)', ' javascript:alert(1)', 'java\tscript:alert(1)', 'java\nscript:alert(1)', '\u0001javascript:alert(1)',
    '​javascript:alert(1)', 'data:text/html,<script>alert(1)</script>', 'vbscript:msgbox(1)', 'file:///etc/passwd', 'ftp://example.org/a',
    'blob:https://example.org/x', '//example.org/x', '\\\\host\\share', '#top', '', '   ', 'x.txt', 'x.html', '../../etc/passwd.md', 'mailto:a b@example.org',
    'custom-app://open', 'https://', 'notes/../../a.md',
  ]
  for (const h of bad) assert.equal(linkTarget(h, 'memory/a.md').kind, 'none', JSON.stringify(h))
})

test('a wiki link resolves only through the links the server sent', () => {
  const links = [{ target: 'release-rules', path: 'lessons/release-rules.md', found: true }, { target: 'later', path: null, found: false }]
  assert.deepEqual(wikiTarget('release-rules', links), { kind: 'doc', path: 'lessons/release-rules.md', hash: docHash('lessons/release-rules.md') })
  assert.equal(wikiTarget('later', links).kind, 'none')
  assert.equal(wikiTarget('unknown', links).kind, 'none')
  assert.equal(wikiTarget('x', [{ target: 'x', path: '../etc/a.md', found: true }]).kind, 'none', 'a server path is checked too')
})

test('relative links resolve against the document and never leave the store', () => {
  assert.equal(resolveRel('memory/a.md', 'b.md'), 'memory/b.md')
  assert.equal(resolveRel('projects/x/a.md', '../b.md'), 'projects/b.md')
  assert.equal(resolveRel('memory/a.md', '../../b.md'), null)
  assert.equal(resolveRel('INDEX.md', 'memory/b.md'), 'memory/b.md')
})

// ---- markdown

const flat = (nodes) => nodes.flatMap((n) => [n, ...('children' in n ? flat(n.children) : [])])

test('raw HTML stays text: the reader has no node type for markup', () => {
  const html = '<script>alert(1)</script> <img src=x onerror=alert(1)> <b>bold</b>'
  const inl = parseInline(html)
  assert.deepEqual(inl.map((n) => n.t), ['text'])
  assert.equal(inl[0].text, html)
  const blocks = parseMarkdown(`# <u>Title</u>\n\n${html}\n\n- <i>item</i>\n\n> <s>quote</s>\n\n| <a> | b |\n| - | - |\n| <c> | d |\n`)
  const types = new Set()
  const walk = (x) => { if (Array.isArray(x)) x.forEach(walk); else if (x && typeof x === 'object') { if (x.t) types.add(x.t); Object.values(x).forEach(walk) } }
  walk(blocks)
  for (const t of types) assert.ok(['heading', 'para', 'list', 'quote', 'code', 'table', 'hr', 'text', 'code', 'strong', 'em', 'link', 'wiki', 'br'].includes(t), t)
  assert.ok(!JSON.stringify(blocks).includes('"html"'))
})

test('the view files never use innerHTML', () => {
  for (const f of ['views/Knowledge.tsx', 'views/KnowledgeMarkdown.tsx', 'knowledge.ts']) {
    const src = fs.readFileSync(path.join(here, '..', 'src', f), 'utf8')
    assert.ok(!/dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(/.test(src), f)
  }
})

test('inline markdown: code, strong, em, links, wiki links, images, escapes', () => {
  const kinds = (s) => parseInline(s).map((n) => n.t)
  assert.deepEqual(kinds('a `b` c'), ['text', 'code', 'text'])
  assert.deepEqual(kinds('**b** and *i* and _j_'), ['strong', 'text', 'em', 'text', 'em'])
  assert.deepEqual(kinds('[l](https://example.org)'), ['link'])
  assert.deepEqual(kinds('[[name|Label]] x'), ['wiki', 'text'])
  assert.deepEqual(parseInline('[[name#part]]')[0], { t: 'wiki', target: 'name', label: 'name#part' })
  assert.deepEqual(parseInline('![alt text](https://example.org/p.png)'), [{ t: 'text', text: 'alt text' }], 'an image shows its alt text, nothing is loaded')
  assert.deepEqual(parseInline('\\*not em\\*'), [{ t: 'text', text: '*not em*' }])
  assert.deepEqual(parseInline('snake_case_name and 2*3*4'), [{ t: 'text', text: 'snake_case_name and 2' }, { t: 'em', children: [{ t: 'text', text: '3' }] }, { t: 'text', text: '4' }])
  const link = parseInline('[**bold** label](javascript:alert(1))')[0]
  assert.equal(link.t, 'link'); assert.equal(linkTarget(link.href).kind, 'none')
  assert.deepEqual(flat(parseInline('a **b *c* d** e')).map((n) => n.t), ['text', 'strong', 'text', 'em', 'text', 'text', 'text'])
  assert.deepEqual(parseInline('[a](<memory/with space.md>)')[0].href, 'memory/with space.md')
})

test('block markdown: headings, lists, code fences, quotes, tables, rules, comments', () => {
  const md = '<!-- Written automatically. -->\n# T\n\npara one\nstill one\n\n- a\n- b\n\n1. x\n2. y\n\n```js\n# not a heading\n```\n\n> q\n\n---\n\n| h1 | h2 |\n| -- | -- |\n| c1 | c2 |\n'
  const b = parseMarkdown(md)
  assert.deepEqual(b.map((x) => x.t), ['heading', 'para', 'list', 'list', 'code', 'quote', 'hr', 'table'])
  assert.equal(b[1].children.map((n) => n.text).join(''), 'para one still one')
  assert.equal(b[2].ordered, false); assert.equal(b[3].ordered, true)
  assert.equal(b[4].text, '# not a heading'); assert.equal(b[4].lang, 'js')
  assert.equal(b[7].rows.length, 1)
  assert.deepEqual(parseMarkdown(''), [])
  assert.equal(parseMarkdown('```\nunclosed').length, 1)
})

test('a big hostile document is read without hanging', () => {
  const t0 = Date.now()
  parseMarkdown('[' .repeat(20000) + '*'.repeat(20000) + '`'.repeat(5000) + '\n' + '- '.repeat(5000))
  parseMarkdown(('**a ' + '_'.repeat(50) + ' ').repeat(2000))
  assert.ok(Date.now() - t0 < 5000, 'took ' + (Date.now() - t0) + ' ms')
})

// ---- front matter

const DOC = '---\nname: dark-mode\ndescription: Users want both themes\nmetadata:\n  type: feedback\n  extra: kept\nlinks: [a, b]\n---\n\n# Title\n\nBody text.\n'

test('front matter is read like the store reads it', () => {
  const d = parseDoc(DOC)
  assert.deepEqual([d.name, d.description, d.type, d.hasFront], ['dark-mode', 'Users want both themes', 'feedback', true])
  assert.equal(d.body, '\n# Title\n\nBody text.\n')
  const t = parseDoc('---\nname: "a: b"\ndescription: \'it\'\'s\'\ntype: user\n---\nx')
  assert.deepEqual([t.name, t.description, t.type], ['a: b', "it's", 'user'])
  assert.deepEqual(parseDoc('# plain\n').hasFront, false)
  assert.equal(parseDoc('---\nname: x\nno end').hasFront, false)
})

test('an untouched document is saved byte for byte', () => {
  for (const text of [DOC, '# plain\n', '---\nname: x\n---\n', '---\r\nname: x\r\n---\r\nbody', 'no newline at the end']) {
    const d = parseDoc(text)
    assert.equal(composeDoc(d, { name: d.name, description: d.description, type: d.type }, d.body), text)
  }
})

test('changing a field changes only its line; unknown lines stay', () => {
  const d = parseDoc(DOC)
  const out = composeDoc(d, { name: 'dark-mode', description: 'Both: themes', type: 'user' }, d.body)
  assert.equal(out, DOC.replace('description: Users want both themes', 'description: "Both: themes"').replace('type: feedback', 'type: user'))
  const re = parseDoc(out)
  assert.deepEqual([re.name, re.description, re.type], ['dark-mode', 'Both: themes', 'user'])
  assert.ok(out.includes('links: [a, b]') && out.includes('extra: kept'))
})

test('fields are added, removed and created from nothing', () => {
  const bare = parseDoc('---\ndescription: d\n---\nb')
  assert.equal(composeDoc(bare, { name: 'n', description: 'd', type: 't' }, 'b'), '---\nname: n\ndescription: d\nmetadata:\n  type: t\n---\nb')
  const full = parseDoc(DOC)
  const gone = composeDoc(full, { name: 'dark-mode', description: '', type: '' }, full.body)
  const g = parseDoc(gone)
  assert.deepEqual([g.description, g.type], ['', ''])
  const plain = parseDoc('just text\n')
  assert.equal(composeDoc(plain, { name: '', description: '', type: '' }, 'new text'), 'new text')
  assert.equal(composeDoc(plain, { name: 'a', description: '', type: '' }, 'x'), '---\nname: a\n---\nx')
  const made = composeDoc(parseDoc(''), { name: 'Über: gabe', description: 'x # y', type: 'note' }, 'body')
  const m = parseDoc(made)
  assert.deepEqual([m.name, m.description, m.type, m.body], ['Über: gabe', 'x # y', 'note', 'body'])
})

test('quoting survives a round trip', () => {
  for (const v of ['plain', 'a: b', 'x # y', '"quoted"', "it's", 'back\\slash', '- dash', '[list]', '', ' spaced ', 'ends:', '#hash', 'multi\nline']) {
    const d = parseDoc(`---\nname: ${quoteValue(v)}\n---\n`)
    assert.equal(d.name, v.replace(/\s*\n\s*/g, ' ').trim(), JSON.stringify(v))
  }
})

// ---- diff

test('the line diff names added and removed lines', () => {
  const d = lineDiff('a\nb\nc\nd', 'a\nB\nc\nd\ne')
  assert.deepEqual(d.map((l) => l.op + ':' + l.text), ['eq:a', 'del:b', 'add:B', 'eq:c', 'eq:d', 'add:e'])
  assert.deepEqual(diffStats(d), { added: 2, removed: 1 })
  assert.deepEqual(diffStats(lineDiff('same\ntext', 'same\ntext')), { added: 0, removed: 0 })
  assert.deepEqual(diffStats(lineDiff('', 'x\ny')), { added: 2, removed: 1 }, 'an empty text is one empty line')
  const swapped = lineDiff('1\n2\n3', '3\n2\n1')
  assert.equal(swapped.filter((l) => l.op === 'eq').length, 1)
})

test('the diff of two large texts stays bounded', () => {
  const a = Array.from({ length: 3000 }, (_, i) => 'line ' + i).join('\n')
  const b = Array.from({ length: 3000 }, (_, i) => (i % 2 ? 'other ' : 'line ') + i).join('\n')
  const t0 = Date.now()
  const d = lineDiff(a, b)
  assert.ok(Date.now() - t0 < 5000)
  assert.ok(d.length >= 3000)
  assert.ok(lineDiff('x', 'y').length === 2)
})

test('long unchanged runs collapse to one marker', () => {
  const a = Array.from({ length: 30 }, (_, i) => 'l' + i)
  const b = [...a]; b[15] = 'changed'
  const rows = collapseDiff(lineDiff(a.join('\n'), b.join('\n')))
  assert.ok(rows.some((r) => r.op === 'skip'))
  assert.ok(rows.length < 20)
  assert.equal(rows.filter((r) => r.op === 'skip').reduce((n, r) => n + r.count, 0) + rows.filter((r) => r.op === 'eq').length, 29)
  assert.deepEqual(collapseDiff(lineDiff('a\nb', 'a\nb')).map((r) => r.op), ['eq', 'eq'])
})

// ---- small helpers

test('search snippets, sizes, names and save limits', () => {
  assert.deepEqual(snippetParts('…the **dark** mode and **light**'), [{ text: '…the ', hit: false }, { text: 'dark', hit: true }, { text: ' mode and ', hit: false }, { text: 'light', hit: true }])
  assert.deepEqual(snippetParts('<b>x</b>'), [{ text: '<b>x</b>', hit: false }], 'markup in a snippet stays text')
  assert.deepEqual([fmtBytes(12), fmtBytes(2048), fmtBytes(3 * 1048576)], ['12 B', '2.0 KB', '3.0 MB'])
  assert.equal(fileNameOf('Übergabe Heute'), 'Übergabe-Heute.md')
  assert.equal(fileNameOf('a/b\\c:d.md'), 'abcd.md')
  assert.equal(fileNameOf('  ..  '), '')
  assert.ok(canSaveText('x') && !canSaveText('  \n ') && !canSaveText('é'.repeat(600000)))
})

// ---- words

test('every kind, the confirmation purpose and the view words exist in both languages', () => {
  for (const lang of ['en', 'de']) {
    for (const k of KINDS) assert.ok(catalogs[lang][kindKey(k)], `${lang} ${k}`)
    assert.ok(catalogs[lang]['confirm.purpose.knowledge.restore'], lang)
    assert.ok(catalogs[lang]['nav.knowledge'], lang)
  }
  assert.equal(kindKey('unknown'), 'knowledge.kind.note')
})

test('restoring asks for a fresh confirmation; reading and saving do not need a second one', () => {
  const src = py('firm/access.py')
  assert.match(src, /"knowledge\.restore"\)/)
  assert.match(src, /confirm=\{"firm_knowledge_restore": "knowledge\.restore"\}/)
})

test('a first heading equal to the title is not drawn twice', async () => {
  const { dropTitleHeading } = await import('../src/knowledge.ts')
  const b = parseMarkdown('# Dark mode\n\ntext\n\n## Dark mode\n')
  assert.equal(dropTitleHeading(b, 'Dark mode').length, 2)
  assert.equal(dropTitleHeading(b, 'Other').length, 3)
  assert.equal(dropTitleHeading(parseMarkdown('## Dark mode\n'), 'Dark mode').length, 1, 'only a level 1 heading')
  assert.equal(dropTitleHeading(parseMarkdown('# **Dark** mode\n'), 'Dark mode').length, 0)
})
