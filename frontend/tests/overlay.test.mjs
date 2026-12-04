// Overlays on small screens: node --test frontend/tests/
// Pins the one overlay stack (scroll lock, inert background, focus, Escape), the visual-viewport maths and two
// properties of the source: every overlay goes through <Overlay>, and no layout uses the old `vh` unit.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { openOverlay, openCount, topOverlay, nameDialog } from '../src/overlay/stack.ts'
import { viewportVars, KB_OPEN_PX } from '../src/overlay/viewport.ts'

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..', 'src')

// ---------------------------------------------------------------- a very small DOM, just what the stack touches
class El {
  constructor(doc, tag = 'DIV', cls = '') {
    this.ownerDocument = doc; this.tagName = tag; this.attrs = new Map(); this.kids = []; this.parent = null
    this.style = {}; this.scrollTop = 0; this.id = ''
    this.classList = { contains: (c) => cls.split(' ').includes(c) }
  }
  get children() { return this.kids }
  get firstElementChild() { return this.kids[0] || null }
  get parentElement() { return this.parent }
  get isConnected() { let n = this; while (n.parent) n = n.parent; return n === this.ownerDocument.documentElement }
  append(...k) { for (const c of k) { c.parent = this; this.kids.push(c) } return this }
  remove() { if (this.parent) this.parent.kids.splice(this.parent.kids.indexOf(this), 1); this.parent = null }
  setAttribute(k, v) { this.attrs.set(k, String(v)); if (k === 'style') this.style = { _raw: v } }
  getAttribute(k) { if (k === 'style') return this.attrs.has('style') ? this.attrs.get('style') : (Object.values(this.style).some((v) => v) ? 'x' : null); return this.attrs.has(k) ? this.attrs.get(k) : null }
  hasAttribute(k) { return this.attrs.has(k) }
  removeAttribute(k) { this.attrs.delete(k); if (k === 'style') this.style = {} }
  contains(n) { while (n) { if (n === this) return true; n = n.parent } return false }
  closest(sel) {
    let n = this
    while (n) { if (sel === '[inert]' && n.hasAttribute('inert')) return n; n = n.parent }
    return null
  }
  all() { return this.kids.flatMap((k) => [k, ...k.all()]) }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null }
  querySelectorAll(sel) {
    const want = sel === '[data-autofocus]' ? (n) => n.hasAttribute('data-autofocus')
      : sel.startsWith('h1') ? (n) => ['H1', 'H2', 'H3', 'B', 'STRONG'].includes(n.tagName)
        : (n) => ['BUTTON', 'INPUT', 'A'].includes(n.tagName)
    return this.all().filter(want)
  }
  getClientRects() { return [1] }
  focus() { this.ownerDocument.activeElement = this }
}
function makeDom() {
  const listeners = {}
  const doc = {
    addEventListener: (k, f) => { (listeners[k] ||= []).push(f) },
    removeEventListener: (k, f) => { listeners[k] = (listeners[k] || []).filter((x) => x !== f) },
    key: (key, extra = {}) => { const e = { key, preventDefault() {}, stopPropagation() {}, ...extra }; for (const f of listeners.keydown || []) f(e) },
    listeners,
  }
  doc.documentElement = new El(doc, 'HTML')
  doc.documentElement.clientWidth = 375
  doc.body = new El(doc, 'BODY')
  doc.documentElement.append(doc.body)
  doc.activeElement = doc.body
  const win = { document: doc, scrollY: 0, scrollX: 0, innerWidth: 375, scrollTo(x, y) { this.scrollX = x; this.scrollY = y } }
  doc.defaultView = win
  const root = new El(doc); root.id = 'root'
  const opener = new El(doc, 'BUTTON')
  root.append(opener)
  doc.body.append(root)
  return { doc, win, root, opener }
}
function mountOverlay(doc, withButton = true) {
  const scrim = new El(doc, 'DIV', 'scrim')
  const panel = new El(doc, 'DIV', 'card modal')
  const title = new El(doc, 'B')
  panel.append(title)
  if (withButton) panel.append(new El(doc, 'BUTTON'))
  scrim.append(panel)
  doc.body.append(scrim)
  return { scrim, panel, title }
}

test('first overlay locks the page at its scroll position, the last one gives it back', () => {
  const { doc, win, opener } = makeDom()
  win.scrollY = 420
  opener.focus()
  const a = mountOverlay(doc)
  const closeA = openOverlay(a.scrim, { close: () => {} })
  assert.equal(doc.body.style.position, 'fixed', 'body is fixed: the page cannot scroll behind (iOS too)')
  assert.equal(doc.body.style.top, '-420px', 'the picture behind stays where it was')
  assert.equal(doc.body.style.overflow, undefined, 'body has no scroll range of its own (it would cut the position off)')
  assert.equal(doc.documentElement.style.overflow, 'hidden')
  assert.ok(doc.documentElement.hasAttribute('data-scroll-locked'))
  const b = mountOverlay(doc)
  const closeB = openOverlay(b.scrim, { close: () => {} })
  assert.equal(openCount(), 2)
  closeB(); b.scrim.remove()
  assert.equal(doc.body.style.position, 'fixed', 'still locked while one overlay is open')
  closeA(); a.scrim.remove()
  assert.equal(openCount(), 0)
  assert.equal(doc.body.getAttribute('style'), null, 'body style restored')
  assert.ok(!doc.documentElement.hasAttribute('data-scroll-locked'))
  assert.equal(win.scrollY, 420, 'window scroll position restored')
})

test('everything behind the top overlay is inert, nothing else stays inert after closing', () => {
  const { doc, root } = makeDom()
  const a = mountOverlay(doc)
  const closeA = openOverlay(a.scrim, {})
  assert.ok(root.hasAttribute('inert'), 'the app behind is inert')
  assert.ok(!a.scrim.hasAttribute('inert'))
  const b = mountOverlay(doc)
  const closeB = openOverlay(b.scrim, {})
  assert.ok(a.scrim.hasAttribute('inert'), 'a lower overlay is inert below the top one')
  assert.ok(!b.scrim.hasAttribute('inert'))
  closeB(); b.scrim.remove()
  assert.ok(!a.scrim.hasAttribute('inert'), 'the lower overlay is usable again')
  assert.ok(root.hasAttribute('inert'))
  closeA(); a.scrim.remove()
  assert.ok(!root.hasAttribute('inert'))
})

test('an element that was inert before stays inert (the stack only undoes its own changes)', () => {
  const { doc } = makeDom()
  const other = new El(doc); other.setAttribute('inert', ''); doc.body.append(other)
  const a = mountOverlay(doc)
  const close = openOverlay(a.scrim, {})
  close(); a.scrim.remove()
  assert.ok(other.hasAttribute('inert'))
})

test('focus moves into the panel and back to the opener', () => {
  const { doc, opener } = makeDom()
  opener.focus()
  const a = mountOverlay(doc)
  const close = openOverlay(a.scrim, {})
  assert.equal(doc.activeElement, a.panel, 'the panel itself (no keyboard pops up on a phone)')
  assert.equal(a.panel.getAttribute('tabindex'), '-1')
  close(); a.scrim.remove()
  assert.equal(doc.activeElement, opener)
})

test('an autofocus field keeps the focus, and the opener taken before rendering gets it back', () => {
  const { doc, opener } = makeDom()
  opener.focus()
  const taken = doc.activeElement                     // Overlay.tsx takes it while rendering
  const a = mountOverlay(doc)
  const field = new El(doc, 'INPUT'); a.panel.append(field)
  field.focus()                                       // React autoFocus runs before the overlay registers
  const close = openOverlay(a.scrim, { opener: taken })
  assert.equal(doc.activeElement, field, 'focus stays in the field')
  close(); a.scrim.remove()
  assert.equal(doc.activeElement, opener, 'back to the opener, not lost on <body>')
})

test('a dialog opened from a menu sheet gives the focus back to the menu button', () => {
  const { doc, opener } = makeDom()
  opener.focus()
  const menu = mountOverlay(doc)
  const closeMenu = openOverlay(menu.scrim, { close: () => {} })
  const item = menu.panel.kids[1]; item.focus()
  const taken = doc.activeElement                     // the dialog renders while the menu item has the focus
  closeMenu(); menu.scrim.remove()                    // same commit: the menu closes first ...
  const dlg = mountOverlay(doc)
  const closeDlg = openOverlay(dlg.scrim, { opener: taken })   // ... then the dialog registers
  closeDlg(); dlg.scrim.remove()
  assert.equal(doc.activeElement, opener)
})

test('[data-autofocus] wins over the panel', () => {
  const { doc } = makeDom()
  const a = mountOverlay(doc)
  const field = new El(doc, 'INPUT'); field.setAttribute('data-autofocus', '')
  a.panel.append(field)
  const close = openOverlay(a.scrim, {})
  assert.equal(doc.activeElement, field)
  close()
})

test('Escape closes only the top overlay, and only a dismissable one', () => {
  const { doc } = makeDom()
  const closed = []
  const a = mountOverlay(doc)
  const closeA = openOverlay(a.scrim, { close: () => closed.push('a') })
  const b = mountOverlay(doc)
  const closeB = openOverlay(b.scrim, { close: () => closed.push('b') })
  doc.key('Escape')
  assert.deepEqual(closed, ['b'])
  closeB(); b.scrim.remove()
  doc.key('Escape')
  assert.deepEqual(closed, ['b', 'a'])
  closeA(); a.scrim.remove()
  const forced = mountOverlay(doc)
  const closeF = openOverlay(forced.scrim, {})      // no close = cannot be dismissed (forced PIN change)
  doc.key('Escape')
  assert.equal(openCount(), 1)
  closeF(); forced.scrim.remove()
  assert.equal((doc.listeners.keydown || []).length, 0, 'no key listener left behind')
})

test('Tab stays inside the top overlay', () => {
  const { doc } = makeDom()
  const a = mountOverlay(doc)
  const second = new El(doc, 'BUTTON'); a.panel.append(second)
  const close = openOverlay(a.scrim, {})
  second.focus()
  doc.key('Tab')
  assert.equal(doc.activeElement, a.panel.kids[1], 'from the last back to the first')
  doc.key('Tab', { shiftKey: true })
  assert.equal(doc.activeElement, second, 'shift+Tab from the first to the last')
  close()
})

test('a closed overlay that was not on top does not steal focus', () => {
  const { doc } = makeDom()
  const a = mountOverlay(doc)
  const closeA = openOverlay(a.scrim, {})
  const b = mountOverlay(doc)
  const closeB = openOverlay(b.scrim, {})
  const inB = b.panel.kids[1]; inB.focus()
  closeA(); a.scrim.remove()
  assert.equal(doc.activeElement, inB)
  assert.equal(topOverlay(), b.scrim)
  closeB()
})

test('every panel is a named modal dialog', () => {
  const { doc } = makeDom()
  const a = mountOverlay(doc)
  nameDialog(a.panel)
  assert.equal(a.panel.getAttribute('role'), 'dialog')
  assert.equal(a.panel.getAttribute('aria-modal'), 'true')
  assert.ok(a.title.id, 'the title got an id')
  assert.equal(a.panel.getAttribute('aria-labelledby'), a.title.id)
  const b = mountOverlay(doc)
  b.panel.setAttribute('aria-label', 'Own name')
  nameDialog(b.panel)
  assert.equal(b.panel.getAttribute('aria-labelledby'), null, 'an own name is kept')
})

// ---------------------------------------------------------------- visual viewport
test('keyboard inset and visible part of the screen', () => {
  assert.deepEqual(viewportVars(812, null), { vvh: 812, vvtop: 0, kb: 0, open: false })
  assert.deepEqual(viewportVars(812, { height: 812, offsetTop: 0 }), { vvh: 812, vvtop: 0, kb: 0, open: false })
  const kb = viewportVars(812, { height: 476, offsetTop: 0 })
  assert.equal(kb.kb, 336); assert.equal(kb.open, true)
  const pushed = viewportVars(812, { height: 476, offsetTop: 120 })
  assert.equal(pushed.vvtop, 120); assert.equal(pushed.kb, 216, 'the page was pushed up: less of it is covered')
  assert.equal(viewportVars(812, { height: 812 - KB_OPEN_PX + 10, offsetTop: 0 }).open, false, 'a browser bar is not a keyboard')
  assert.equal(viewportVars(568, { height: 600, offsetTop: 0 }).kb, 0, 'never negative')
})

// ---------------------------------------------------------------- properties of the source
function files(dir, ext) {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n)
    return statSync(p).isDirectory() ? files(p, ext) : ext.some((e) => p.endsWith(e)) ? [p] : []
  })
}

test('every overlay goes through <Overlay> (one scroll lock, one Escape, one focus rule)', () => {
  const bad = []
  for (const f of files(SRC, ['.tsx'])) {
    if (f.endsWith(join('overlay', 'Overlay.tsx'))) continue
    const s = readFileSync(f, 'utf8')
    // an element of its own with the overlay classes (the <Overlay> call itself may name them)
    if (/<(?!Overlay\b)[A-Za-z]+\b[^>]*?className=["'{`][^"'}`]*\b(scrim|liveoverlay)\b(?!-)/.test(s)) bad.push(`${f}: own scrim/liveoverlay root`)
    if (/createPortal\(/.test(s)) bad.push(`${f}: own portal (use <Overlay>)`)
  }
  assert.deepEqual(bad, [])
})

test('no layout uses the old vh unit (dvh/svh follow the browser bars and the keyboard)', () => {
  const bad = []
  for (const f of files(SRC, ['.css', '.tsx', '.ts'])) {
    const s = readFileSync(f, 'utf8')
    for (const m of s.matchAll(/\d(?:\.\d+)?vh\b/g)) bad.push(`${f}: ${m[0]}`)      // 60dvh/100svh do not match
  }
  assert.deepEqual(bad, [])
})
