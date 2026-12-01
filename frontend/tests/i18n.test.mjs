// Language checker: node --test frontend/tests/
// Pins the rules of the translation catalogs (src/i18n/en.json, de.json) and of the code that uses them:
//   1. both catalogs have exactly the same keys, placeholders and plural forms
//   2. every t('key') names an existing key and passes every {placeholder} of it; no key is unused
//   3. no visible English literal is left in JSX (text, title/placeholder/alt/aria-label, alert/confirm)
//   4. no hand-made locale formatting (toLocale*String): dates and numbers go through the i18n helpers
// Escape hatch for a single line with a good reason: a comment containing "i18n-ok" on that line.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import ts from 'typescript'
import { registerCatalog, setLang, t, placeholders, fmtAgo, fmtNum } from '../src/i18n/core.ts'

const here = path.dirname(fileURLToPath(import.meta.url))
const SRC = path.join(here, '..', 'src')
const en = JSON.parse(fs.readFileSync(path.join(SRC, 'i18n', 'en.json'), 'utf8'))
const de = JSON.parse(fs.readFileSync(path.join(SRC, 'i18n', 'de.json'), 'utf8'))

// Keys the backend names itself (`label_key` in /api/me): used without a t() call in the code.
const SERVER_KEYS = [/^firm\.feature\./]
const BRANDS = new Set(['AIWerkstatt', 'GitHub'])
const ATTRS = new Set(['title', 'placeholder', 'alt', 'aria-label', 'aria-description', 'aria-placeholder', 'label'])
const hasWords = (s) => /[A-Za-z]{2,}/.test(s) && !BRANDS.has(s.trim())

function walk(dir, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name)
    if (e.isDirectory()) walk(p, out); else if (/\.(ts|tsx)$/.test(e.name)) out.push(p)
  }
  return out
}
const files = walk(SRC)
const rel = (f) => path.relative(path.join(SRC, '..'), f)

function parse(file) {
  const text = fs.readFileSync(file, 'utf8')
  const sf = ts.createSourceFile(file, text, ts.ScriptTarget.ES2020, true, file.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  const lines = text.split('\n')
  const where = (n) => { const { line } = sf.getLineAndCharacterOfPosition(n.getStart(sf)); return { line: line + 1, ok: /i18n-ok/.test(lines[line]) } }
  return { sf, where }
}

// ---------- 1. the catalogs agree ----------
test('both catalogs have the same keys', () => {
  const a = Object.keys(en).sort(), b = Object.keys(de).sort()
  assert.deepEqual(a.filter((k) => !(k in de)), [], 'missing in de.json')
  assert.deepEqual(b.filter((k) => !(k in en)), [], 'missing in en.json')
})

test('values are non-empty; placeholders and plural forms agree between the languages', () => {
  const bad = []
  for (const k of Object.keys(en)) {
    const x = en[k], y = de[k]
    if (y === undefined) continue
    const forms = (e) => (typeof e === 'string' ? [e] : Object.values(e))
    if ([...forms(x), ...forms(y)].some((s) => typeof s !== 'string' || !s.trim())) bad.push(`${k}: empty value`)
    if (typeof x !== typeof y) { bad.push(`${k}: plural in one language only`); continue }
    if (typeof x === 'object') {
      if (!x.other || !y.other) bad.push(`${k}: plural needs "other"`)
      if (!x.one || !y.one) bad.push(`${k}: plural needs "one" in both languages`)
      if (Object.keys(x).sort().join() !== Object.keys(y).sort().join()) bad.push(`${k}: plural categories differ`)
    }
    if (placeholders(x).join() !== placeholders(y).join()) bad.push(`${k}: placeholders differ (${placeholders(x)} / ${placeholders(y)})`)
  }
  assert.deepEqual(bad, [])
})

test('no raw markup or stray whitespace in catalog texts', () => {
  const bad = []
  for (const [lang, c] of [['en', en], ['de', de]])
    for (const [k, v] of Object.entries(c))
      for (const s of typeof v === 'string' ? [v] : Object.values(v)) {
        if (/<\/?[a-z][^>]*>/i.test(s)) bad.push(`${lang} ${k}: HTML`)
        if (s !== s.trim() && !/^[\s]*$/.test(s)) bad.push(`${lang} ${k}: leading/trailing space`)
      }
  assert.deepEqual(bad, [])
})

// ---------- 2. the code uses the catalog correctly ----------
function collectUsage() {
  const used = new Set(), prefixes = new Set(), problems = []
  const literals = new Set()
  for (const f of files) {
    const { sf, where } = parse(f)
    const visit = (n) => {
      if (ts.isStringLiteralLike(n) && /^[a-z][A-Za-z0-9]*(\.[A-Za-z0-9]+)+$/.test(n.text)) literals.add(n.text)
      if (ts.isCallExpression(n) && ts.isIdentifier(n.expression) && n.expression.text === 't') {
        const a = n.arguments[0], w = where(n)
        if (a && ts.isStringLiteralLike(a)) {
          if (!(a.text in en)) problems.push(`${rel(f)}:${w.line} unknown key "${a.text}"`)
          else {
            used.add(a.text)
            const p2 = n.arguments[1]
            const need = placeholders(en[a.text]).filter((x) => x !== 'n' || typeof en[a.text] === 'string')
            if (need.length && !(p2 && ts.isObjectLiteralExpression(p2)) && !w.ok) problems.push(`${rel(f)}:${w.line} "${a.text}" needs params ${need}`)
            if (p2 && ts.isObjectLiteralExpression(p2) && !p2.properties.some(ts.isSpreadAssignment)) {
              const given = new Set(p2.properties.map((p) => p.name && p.name.getText(sf)))
              for (const x of placeholders(en[a.text])) if (!given.has(x)) problems.push(`${rel(f)}:${w.line} "${a.text}" lacks param {${x}}`)
              if (typeof en[a.text] === 'object' && !given.has('n')) problems.push(`${rel(f)}:${w.line} plural "${a.text}" needs param n`)
            }
          }
        } else if (a && ts.isTemplateExpression(a)) {
          const prefix = a.head.text
          prefixes.add(prefix)
          if (!Object.keys(en).some((k) => k.startsWith(prefix))) problems.push(`${rel(f)}:${w.line} no key with prefix "${prefix}"`)
        } else if (!w.ok) problems.push(`${rel(f)}:${w.line} t() with a computed key (use a literal or a template with a prefix)`)
      }
      ts.forEachChild(n, visit)
    }
    visit(sf)
  }
  return { used, prefixes, problems, literals }
}

test('every t() call names an existing key and passes its placeholders', () => {
  assert.deepEqual(collectUsage().problems, [])
})

test('every catalog key is used by the code', () => {
  const { used, prefixes, literals } = collectUsage()
  const unused = Object.keys(en).filter((k) => {
    if (used.has(k)) return false
    if (SERVER_KEYS.some((r) => r.test(k))) return false
    if ([...prefixes].some((p) => k.startsWith(p))) return false
    // keys picked by a helper from an id literal, e.g. msg('err.network') -> err.network.what / err.network.now
    if (literals.has(k)) return false
    for (const l of literals) if (k.startsWith(l + '.')) return false
    return true
  })
  assert.deepEqual(unused, [], 'unused keys (remove them or use them)')
})

// ---------- 3. no visible literal in JSX ----------
test('no visible English literal is left in the components', () => {
  const found = []
  for (const f of files.filter((x) => x.endsWith('.tsx'))) {
    const { sf, where } = parse(f)
    const report = (n, what, text) => { const w = where(n); if (!w.ok) found.push(`${rel(f)}:${w.line} ${what}: ${JSON.stringify(text.trim().slice(0, 50))}`) }
    const checkExpr = (e, what) => {
      if (!e) return
      if (ts.isParenthesizedExpression(e) || ts.isAsExpression(e)) return checkExpr(e.expression, what)
      if (ts.isStringLiteralLike(e)) { if (hasWords(e.text)) report(e, what, e.text); return }
      if (ts.isTemplateExpression(e)) {
        for (const s of [e.head, ...e.templateSpans.map((x) => x.literal)]) if (hasWords(s.text)) report(e, what, s.text)
        return
      }
      if (ts.isConditionalExpression(e)) { checkExpr(e.whenTrue, what); checkExpr(e.whenFalse, what); return }
      if (ts.isBinaryExpression(e) && [ts.SyntaxKind.AmpersandAmpersandToken, ts.SyntaxKind.BarBarToken, ts.SyntaxKind.QuestionQuestionToken].includes(e.operatorToken.kind)) {
        checkExpr(e.right, what); if (e.operatorToken.kind !== ts.SyntaxKind.AmpersandAmpersandToken) checkExpr(e.left, what)
      }
    }
    const visit = (n) => {
      if (ts.isJsxText(n) && hasWords(n.text.replace(/\s+/g, ' '))) report(n, 'JSX text', n.text.replace(/\s+/g, ' '))
      if (ts.isJsxAttribute(n) && ATTRS.has(n.name.getText(sf)) && n.initializer) {
        if (ts.isStringLiteral(n.initializer)) { if (hasWords(n.initializer.text)) report(n, `attribute ${n.name.getText(sf)}`, n.initializer.text) }
        else if (ts.isJsxExpression(n.initializer)) checkExpr(n.initializer.expression, `attribute ${n.name.getText(sf)}`)
      }
      if (ts.isJsxExpression(n) && n.parent && (ts.isJsxElement(n.parent) || ts.isJsxFragment(n.parent))) checkExpr(n.expression, 'JSX expression')
      if (ts.isCallExpression(n) && ts.isIdentifier(n.expression) && (n.expression.text === 'alert' || n.expression.text === 'confirm')) checkExpr(n.arguments[0], n.expression.text)
      ts.forEachChild(n, visit)
    }
    visit(sf)
  }
  assert.deepEqual(found, [], 'literals to move into the catalogs (or mark the line with i18n-ok and a reason)')
})

// ---------- 4. no hand-made locale formatting ----------
test('dates and numbers go through the i18n helpers, not toLocale*String', () => {
  const bad = []
  for (const f of files.filter((x) => !x.endsWith(path.join('i18n', 'core.ts')))) {
    const text = fs.readFileSync(f, 'utf8').split('\n')
    text.forEach((l, i) => { if (/\.toLocale(Date|Time)?String\(/.test(l) && !/i18n-ok/.test(l)) bad.push(`${rel(f)}:${i + 1}`) })
  }
  assert.deepEqual(bad, [])
})

// ---------- the helpers themselves ----------
test('t(): placeholders, plural, fallback and Intl helpers', () => {
  registerCatalog('en', { 'a.one': 'Hello {name}', 'a.cnt': { one: '{n} task', other: '{n} tasks' }, 'time.justNow': 'just now' })
  registerCatalog('de', { 'a.one': 'Hallo {name}', 'a.cnt': { one: '{n} Auftrag', other: '{n} Aufträge' }, 'time.justNow': 'gerade eben', 'only.de': 'nur de' })
  setLang('en')
  assert.equal(t('a.one', { name: 'Ann' }), 'Hello Ann')
  assert.equal(t('a.cnt', { n: 1 }), '1 task')
  assert.equal(t('a.cnt', { n: 3 }), '3 tasks')
  assert.equal(t('missing.key'), 'missing.key')
  assert.equal(t('only.de'), 'only.de', 'English is the fallback language, a de-only key is not shown in en')
  assert.equal(fmtAgo(10), 'just now')
  assert.match(fmtAgo(300), /5 min/)
  assert.equal(fmtNum(1234.5), '1,234.5')
  setLang('de')
  assert.equal(t('a.cnt', { n: 1 }), '1 Auftrag')
  assert.equal(t('a.cnt', { n: 2000 }), '2.000 Aufträge')
  assert.equal(t('a.one', { name: 'Ann' }), 'Hallo Ann')
  assert.equal(t('only.de'), 'nur de')
  assert.equal(fmtAgo(5), 'gerade eben')
  assert.match(fmtAgo(300), /5 Min/)
  assert.equal(fmtNum(1234.5), '1.234,5')
  setLang('en')
})

test('every company area the backend lists has a title in both catalogs', () => {
  const src = fs.readFileSync(path.join(here, '..', '..', 'backend', 'firm', 'switches.py'), 'utf8')
  const keys = [...src.matchAll(/^\s*\("([a-z_]+)",\s*"/gm)].map((m) => m[1])
  assert.ok(keys.length >= 3, 'areas not found in switches.py')
  for (const k of keys) { assert.ok(en['firm.feature.' + k], 'en ' + k); assert.ok(de['firm.feature.' + k], 'de ' + k) }
})
