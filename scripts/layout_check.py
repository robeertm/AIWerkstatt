#!/usr/bin/env python3
"""Layout check: measure what a person notices at first glance on a page.

Edges that do not line up, holes in a grid, clipped text, raw identifiers, duplicates, tap targets that are too small.
Standard library only; Playwright is an OPTIONAL dependency (`pip install playwright && playwright install chromium`).

  python3 scripts/layout_check.py --url http://localhost:8095 [--url ...] | --file page.html
        [--widths 375,1512] [--browsers chromium,webkit] [--schemes light,dark]
        [--click SELECTOR ...] [--exceptions exceptions.json] [--tap-min 44] [--max-per-kind 12]
        [--row-tolerance 1.5] [--wait 1.5] --out DIR

Result: DIR/layout_findings.json (format layout-findings/1) and one line for the review finding:
  LAYOUT: checked 375/1512 light/dark, findings n (kind count, ...)
Exit 0 = no open findings, 1 = open findings, 2 = error (also: Playwright or browser missing).

Kinds (severity):
  uneven_bottoms        cards of a row (grid/flex) do not share the same bottom edge (within tolerance)      high
  edges_misaligned      full rows of a grid have different left/right edges                                  medium
  half_row              last row holds a single card next to >= 2 per row above, or an incomplete last row    medium
                        (>= 2 cards but fewer than above, >= 3 columns, a cell missing on the right)
  hole_in_grid          gap between neighbours larger than two grid gaps (a cell is missing)                 medium
  duplicate             two siblings with the same text                                                      high
  clipped               text/chip cut off at the edge (overflow hidden/clip)                                 high
  clipped_ellipsis      "..." by text-overflow although there is room beside it, or less than 60 % visible    medium
  select_clipped        a drop-down shows its chosen option cut off (the chosen text is wider than the box)   high
  siblings_unequal      like siblings (same tag and classes, same parent) in one row differ in size by more     medium
                        than 1 px; text chips and buttons may differ in width, only their height must match
  sticks_out_of_card    text runs beyond the edge of its card                                                high
  horizontal_overflow   page wider than the screen                                                           high
  outside_viewport      element outside the screen, not inside a scroller                                    high
  tap_target_small      tap target below the minimum (phone widths only, <= 500 px)                          high
  raw_identifier        slug, entity id, undefined/NaN/[object Object], bare "unknown", path as link text    high
  scroll_no_hint        sideways scrolling table with a column cut at the edge and no hint that it goes on    medium
  foreign_language      country name / function words of the other language on a de/en page (html lang)      medium
  page_error            HTTP status >= 400 instead of the page                                               high
  (hints, never red)    empty_space_hint, ellipsis_hint — look at the photo yourself.

Not measurable (look at the screenshot yourself): "inflated", "postage stamp", readability, colour.

Exceptions need a reason. In the document: data-layout-ok="<reason, at least 10 characters>" on an element (covers its
children); raw text: data-layout-roh-ok="<reason>". File: [{"kind": "half_row|*", "pattern": "<part of element/text>",
"reason": "<at least 15 characters>", "width": 390 (optional)}]. A missing or short reason is an error (exit 2).
"""
import argparse
import json
import os
import sys
import time

FORMAT = "layout-findings/1"
GROUND_MIN_DOC = 10
GROUND_MIN_FILE = 15
# real phone screens: 320x568 (smallest still common), 375x812 (small current phone), 390x844, 430x932
HEIGHTS = {320: 568, 375: 812, 390: 844, 430: 932, 1440: 900, 1512: 982, 1280: 800}

SEVERITY = {
    "uneven_bottoms": "high", "edges_misaligned": "medium", "half_row": "medium", "hole_in_grid": "medium",
    "siblings_unequal": "medium", "duplicate": "high", "page_error": "high", "clipped": "high", "clipped_ellipsis": "medium", "select_clipped": "high",
    "sticks_out_of_card": "high", "horizontal_overflow": "high", "outside_viewport": "high",
    "tap_target_small": "high", "raw_identifier": "high", "scroll_no_hint": "medium", "foreign_language": "medium",
    "empty_space_hint": "low", "ellipsis_hint": "low",
}


class LayoutError(Exception):
    pass


LAYOUT_JS = r"""(opt) => {
  const vw = opt.width || window.innerWidth, phone = vw <= 500, TAP = opt.tap, TOL = opt.tol;
  const out = [], count = {}, known = {};
  const add = (kind, el, measured, text, hint) => {
    const t = (text !== undefined ? text : snippet(el));
    const key = [kind, desc(el), t, measured, hint ? 1 : 0].join('|');
    if (known[key]) { known[key].count += 1; return; }          // same finding repeated -> one entry with a count
    count[kind] = (count[kind] || 0) + 1;
    if (count[kind] > opt.maxPerKind) return;
    known[key] = {kind, element: desc(el), text: t, measured, hint: !!hint, count: 1};
    out.push(known[key]);
  };
  const snippet = (el) => ((el && el.innerText) || (el && el.textContent) || '').replace(/\s+/g, ' ').trim().slice(0, 60);
  const desc = (el) => {
    if (!el || !el.tagName) return '';
    let s = el.tagName.toLowerCase();
    const tid = el.getAttribute && el.getAttribute('data-testid');
    if (tid) s += '[' + tid + ']';
    else if (el.id) s += '#' + el.id;
    else if (typeof el.className === 'string' && el.className.trim()) s += '.' + el.className.trim().split(/\s+/)[0];
    return s.slice(0, 80);
  };
  const okReason = (el) => { const e = el.closest ? el.closest('[data-layout-ok]') : null;
    return !!(e && (e.getAttribute('data-layout-ok') || '').trim().length >= opt.groundMin); };
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    if (el.checkVisibility) { try { return el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}); } catch (e) {} }
    const cs = getComputedStyle(el);
    return cs.visibility !== 'hidden' && cs.display !== 'none';
  };
  const SKIP_TAG = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'HEAD', 'META', 'LINK', 'BR', 'OPTION', 'PATH', 'SVG']);
  const all = Array.from(document.querySelectorAll('body *')).filter(
    (el) => !SKIP_TAG.has(el.tagName.toUpperCase()) && !(el.closest && el.closest('svg')) && visible(el) && !okReason(el));
  const allSet = new Set(all);
  const transparent = (c) => !c || c === 'transparent' || /rgba?\([^)]*,\s*0(\.0+)?\)$/.test(c);
  const isCard = (el, minW, minH) => {
    const r = el.getBoundingClientRect();
    if (r.width < (minW || 100) || r.height < (minH || 40)) return false;
    const cs = getComputedStyle(el);
    const textFill = /text/.test(cs.webkitBackgroundClip || cs.backgroundClip || '');   // gradient text is not a card
    const border = ['Top', 'Right', 'Bottom', 'Left'].some((s) => parseFloat(cs['border' + s + 'Width']) > 0 && cs['border' + s + 'Style'] !== 'none');
    return !transparent(cs.backgroundColor) || (cs.backgroundImage !== 'none' && !textFill) || cs.boxShadow !== 'none' || border;
  };
  const rd = (x) => Math.round(x);

  // ---- 1. rows of cards in grid/flex: bottoms, edges, half row, holes
  for (const c of all) {
    const cs = getComputedStyle(c);
    if (!/(grid|flex)/.test(cs.display)) continue;
    const kids = Array.from(c.children).filter((k) => visible(k) && !okReason(k) && getComputedStyle(k).position !== 'absolute'
                                                      && getComputedStyle(k).position !== 'fixed');
    const cards = kids.filter((k) => isCard(k, 60, 24));
    if (cards.length < 2 || cards.length < kids.length * 0.6) continue;
    const boxes = cards.map((k) => ({k, r: k.getBoundingClientRect()})).sort((a, b) => a.r.top - b.r.top || a.r.left - b.r.left);
    const rows = [];
    for (const b of boxes) {
      let target = null;
      for (const rw of rows) {
        const over = Math.min(rw.to, b.r.bottom) - Math.max(rw.from, b.r.top);
        if (over >= 0.5 * Math.min(b.r.height, rw.to - rw.from)) { target = rw; break; }
      }
      if (!target) { target = {from: b.r.top, to: b.r.bottom, items: []}; rows.push(target); }
      target.items.push(b); target.from = Math.min(target.from, b.r.top); target.to = Math.max(target.to, b.r.bottom);
    }
    rows.forEach((rw) => rw.items.sort((a, b) => a.r.left - b.r.left));
    // small controls (buttons, chips <= 56 px tall) centred in a flex row: unequal height is intended
    const centred = /flex/.test(cs.display) && /^(center|baseline|first baseline|last baseline)$/.test(cs.alignItems)
                    && boxes.every((b) => b.r.height <= 56);
    for (const rw of rows) {
      if (rw.items.length < 2 || centred) continue;
      const bottoms = rw.items.map((b) => b.r.bottom);
      const d = Math.max(...bottoms) - Math.min(...bottoms);
      if (d > TOL) add('uneven_bottoms', c, rw.items.length + ' cards, bottoms ' + bottoms.map(rd).join('/') + ' (delta ' + rd(d) + ' px)',
                       rw.items.map((b) => snippet(b.k).slice(0, 20)).join(' | '));
    }
    const maxN = Math.max(...rows.map((rw) => rw.items.length));
    // wrapping flex rows of unequal items (chips, tabs) are no grid: edges/half row only for equal-width cards
    const widths = boxes.map((b) => b.r.width);
    const gridLike = /grid/.test(cs.display) || (Math.max(...widths) - Math.min(...widths) <= Math.max(3, Math.max(...widths) * 0.04));
    const full = rows.filter((rw) => rw.items.length === maxN);
    if (gridLike && maxN >= 2 && full.length >= 2) {
      const ref = full[0].items.map((b) => [b.r.left, b.r.right]);
      for (const rw of full.slice(1)) {
        const dev = rw.items.map((b, i) => Math.max(Math.abs(b.r.left - ref[i][0]), Math.abs(b.r.right - ref[i][1])));
        if (Math.max(...dev) > TOL) { add('edges_misaligned', c, 'row at y=' + rd(rw.from) + ' deviates up to ' + rd(Math.max(...dev)) + ' px from the grid above'); break; }
      }
    }
    if (gridLike && rows.length >= 2 && maxN >= 2) {
      const last = rows[rows.length - 1];
      const others = rows.slice(0, -1).flatMap((rw) => rw.items.map((b) => b.r.width));
      const meanW = others.reduce((x, y) => x + y, 0) / Math.max(1, others.length);
      // a last card that fills the row (spans several columns) is no hole
      if (last.items.length === 1 && last.items[0].r.width < meanW * 1.4) add('half_row', c, 'last row has 1 card ("' + snippet(last.items[0].k).slice(0, 24) + '"), ' + maxN + ' per row above');
      else if (last.items.length >= 2 && last.items.length < maxN && maxN >= 3) {
        // incomplete last row in a multi-column grid (3 of 4 columns): a cell is missing on the right. If the row reaches the right
        // edge of the grid (a wider last card), it is no hole.
        const rightAll = Math.max(...rows.slice(0, -1).flatMap((rw) => rw.items.map((b) => b.r.right)));
        const rightLast = Math.max(...last.items.map((b) => b.r.right));
        if (rightAll - rightLast >= Math.min(...others) * 0.5) add('half_row', c, 'last row incomplete: ' + last.items.length + ' of ' + maxN + ' columns ("' + snippet(last.items[last.items.length - 1].k).slice(0, 24) + '" is the last), a cell is missing on the right');
      }
    }
    if (/grid/.test(cs.display) && cards.length >= 2) {   // grid fills only part of the width: hint, never red
      const cr = c.getBoundingClientRect();
      const inner = cr.right - (parseFloat(cs.paddingRight) || 0);
      const maxR = Math.max(...boxes.map((b) => b.r.right)), minW = Math.min(...widths);
      if (inner - maxR >= minW * 0.9) add('empty_space_hint', c, 'cards end at x=' + rd(maxR) + ', ' + rd(inner - maxR) + ' px stay free (card about ' + rd(minW) + ' px) - look at the photo: intended?', undefined, true);
    }
    if (/grid/.test(cs.display) || (/wrap/.test(cs.flexWrap) && /^(normal|flex-start|start|left)$/.test(cs.justifyContent))) {
      const gap = parseFloat(cs.columnGap) || 0;
      for (const rw of rows) {
        for (let i = 1; i < rw.items.length; i++) {
          const hole = rw.items[i].r.left - rw.items[i - 1].r.right;
          const before = rw.items[i - 1].r, after = rw.items[i].r;
          const between = kids.some((k) => { if (cards.includes(k)) return false; const kr = k.getBoundingClientRect();
            return kr.left >= before.right - 1 && kr.right <= after.left + 1 && kr.bottom > rw.from && kr.top < rw.to; });
          if (hole > gap * 2 + 12 && !between) { add('hole_in_grid', c, 'gap ' + rd(hole) + ' px between "' + snippet(rw.items[i - 1].k).slice(0, 18) + '" and "' + snippet(rw.items[i].k).slice(0, 18) + '" (grid gap ' + rd(gap) + ' px)'); break; }
        }
      }
    }
  }

  // ---- 1b. like siblings in one row (same tag and same class set, same parent): same size within 1 px
  const seenSib = new Set();
  for (const el of all) {
    const p = el.parentElement;
    if (!p || seenSib.has(p) || p.children.length < 2 || p.children.length > 60) continue;
    seenSib.add(p);
    const groups = new Map();
    for (const k of Array.from(p.children)) {
      if (SKIP_TAG.has(k.tagName.toUpperCase()) || !visible(k) || okReason(k) || !k.className || typeof k.className !== 'string') continue;
      const ps = getComputedStyle(k).position;
      if (ps === 'absolute' || ps === 'fixed') continue;
      const key = k.tagName + '.' + k.className.trim().split(/\s+/).sort().join('.');
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(k);
    }
    for (const [key, list] of groups) {
      if (list.length < 2) continue;
      const bx = list.map((k) => ({k, r: k.getBoundingClientRect()})).filter((b) => b.r.width >= 24 && b.r.height >= 16);
      if (bx.length < 2) continue;
      const rows = [];
      for (const b of bx) {
        const mid = (b.r.top + b.r.bottom) / 2;
        const rw = rows.find((x) => Math.abs(x.mid - mid) <= 4);
        if (rw) rw.items.push(b); else rows.push({mid, items: [b]});
      }
      for (const rw of rows) {
        if (rw.items.length < 2) continue;
        // chips and buttons that carry text may differ in width; only their height must match
        const small = rw.items.every((b) => b.r.height <= 56 && ((b.k.innerText || '').trim().length > 0));
        const ws = rw.items.map((b) => b.r.width), hs = rw.items.map((b) => b.r.height);
        const dw = Math.max(...ws) - Math.min(...ws), dh = Math.max(...hs) - Math.min(...hs);
        if ((!small && dw > 1) || dh > 1) {
          add('siblings_unequal', p, rw.items.length + ' like siblings in one row, widths ' + ws.map(rd).join('/') + ', heights ' + hs.map(rd).join('/'),
              rw.items.map((b) => snippet(b.k).slice(0, 20)).join(' | '));
          break;
        }
      }
    }
  }

  // ---- 2. duplicates among siblings
  const seenParent = new Set();
  for (const el of all) {
    const p = el.parentElement;
    if (!p || seenParent.has(p) || p.children.length < 2 || p.children.length > 300) continue;
    seenParent.add(p);
    const m = new Map();
    for (const k of Array.from(p.children)) {
      if (SKIP_TAG.has(k.tagName.toUpperCase()) || !visible(k) || okReason(k)) continue;
      const t = ((k.innerText || '').replace(/\s+/g, ' ').trim()).toLowerCase();
      if (t.length < 6 || (t.match(/\p{L}/gu) || []).length < 4) continue;   // bare numbers/versions are no duplicates
      if (!/\s/.test(t) && !isCard(k, 60, 24)) continue;                       // one word without a surface is a label
      const kk = k.tagName + '|' + t;
      if (m.has(kk)) { add('duplicate', p, 'same entry twice', t.slice(0, 60)); m.set(kk, 0); } else m.set(kk, 1);
    }
  }

  // ---- 3. clipped text, text beyond the card edge
  const ownText = (el) => Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.textContent.trim().length > 0);
  for (const el of all) {
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    const cs = getComputedStyle(el);
    if (!(el.textContent || '').trim().length) continue;
    const clipX = /(hidden|clip)/.test(cs.overflowX), clipY = /(hidden|clip)/.test(cs.overflowY);
    if (clipX && el.scrollWidth > el.clientWidth + 1) {
      if (cs.textOverflow === 'ellipsis') {
        // "..." is a finding only if there is room beside it (parent reaches further right); otherwise a hint
        const pa = el.parentElement, pr = pa ? pa.getBoundingClientRect() : null;
        const room = pr ? (pr.right - (parseFloat(getComputedStyle(pa).paddingRight) || 0)) - r.right : 0;
        const share = el.clientWidth / Math.max(1, el.scrollWidth);
        if (room >= 16) add('clipped_ellipsis', el, 'content ' + el.scrollWidth + ' px wide, visible ' + el.clientWidth + ' px, ' + rd(room) + ' px free beside it');
        else if (share < 0.6) add('clipped_ellipsis', el, 'name cut to ' + Math.round(share * 100) + ' % (content ' + el.scrollWidth + ' px, visible ' + el.clientWidth + ' px) - below 60 % the name is no longer readable');
        else add('ellipsis_hint', el, 'shortened with "..." (content ' + el.scrollWidth + ' px, visible ' + el.clientWidth + ' px) - look at the photo: is the name important?', undefined, true);
      } else add('clipped', el, 'content ' + el.scrollWidth + ' px wide, visible ' + el.clientWidth + ' px');
    } else if (clipY && el.scrollHeight > el.clientHeight + 1) {
      const clamp = cs.webkitLineClamp && cs.webkitLineClamp !== 'none';
      if (clamp) add('ellipsis_hint', el, 'cut to ' + cs.webkitLineClamp + ' lines (content ' + el.scrollHeight + ' px, visible ' + el.clientHeight + ' px) - look at the photo: is the name important?', undefined, true);
      else add('clipped', el, 'content ' + el.scrollHeight + ' px high, visible ' + el.clientHeight + ' px');
    }
    if (ownText(el) && cs.position !== 'absolute' && cs.position !== 'fixed' && !/(hidden|clip)/.test(cs.overflowX)) {
      // text area instead of element area: text that runs out of a narrow element over the card edge
      let tr = r;
      try { const rg = document.createRange(); let l = 1e9, rr = -1e9;
        for (const n of Array.from(el.childNodes)) { if (n.nodeType !== 3 || !n.textContent.trim()) continue; rg.selectNodeContents(n);
          for (const q of Array.from(rg.getClientRects())) { if (q.width < 1) continue; l = Math.min(l, q.left); rr = Math.max(rr, q.right); } }
        if (rr > -1e9) tr = {left: Math.min(l, r.left), right: Math.max(rr, r.right)}; } catch (e) {}
      let a = el.parentElement;
      while (a && a !== document.body && !isCard(a)) a = a.parentElement;
      if (a && a !== document.body) {
        const ar = a.getBoundingClientRect();
        if (tr.right > ar.right + 1 || tr.left < ar.left - 1) {
          const acs = getComputedStyle(a);
          let scroller = false;
          for (let x = el; x && x !== a.parentElement; x = x.parentElement) { if (/(auto|scroll|hidden|clip)/.test(getComputedStyle(x).overflowX) && x !== el) scroller = true; }
          if (!scroller && !/(auto|scroll)/.test(acs.overflowX)) add('sticks_out_of_card', el, 'text reaches ' + rd(Math.max(tr.right - ar.right, ar.left - tr.left)) + ' px beyond the card edge (' + desc(a) + ')');
        }
      }
    }
  }

  // ---- 3b. drop-downs: the chosen option must fit into the box (a native select cuts it without any overflow style)
  for (const el of all) {
    if (el.tagName !== 'SELECT' || el.multiple || !el.selectedOptions.length) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 4 || r.height < 4) continue;
    const cs = getComputedStyle(el), txt = (el.selectedOptions[0].textContent || '').trim();
    if (!txt) continue;
    const cv = document.createElement('canvas').getContext('2d');
    cv.font = cs.fontStyle + ' ' + cs.fontWeight + ' ' + cs.fontSize + ' ' + cs.fontFamily;
    const need = cv.measureText(txt).width + (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0) + 20;
    if (need > r.width + 1) add('select_clipped', el, 'chosen option "' + txt.slice(0, 40) + '" needs about ' + rd(need) + ' px, the box is ' + rd(r.width) + ' px');
  }

  // ---- 4. page overflow, elements outside the screen
  const d = document.documentElement, b = document.body;
  const sw = Math.max(d.scrollWidth, b ? b.scrollWidth : 0);
  const inScroller = (el) => { let a = el.parentElement;
    while (a && a !== document.body && a !== d) { if (/(auto|scroll|hidden|clip)/.test(getComputedStyle(a).overflowX)) return true; a = a.parentElement; }
    return false; };
  const outside = [];
  for (const el of all) {
    const r = el.getBoundingClientRect();
    if (getComputedStyle(el).position === 'fixed') continue;
    if ((r.right > vw + 1 || r.left < -1) && !inScroller(el)) outside.push([el, r]);
  }
  if (sw > vw + 1) add('horizontal_overflow', b || d, 'scroll width ' + sw + ' px > window ' + vw + ' px' + (outside.length ? '; e.g. ' + outside.slice(0, 3).map((x) => desc(x[0]) + ' right=' + rd(x[1].right)).join(', ') : ''), '');
  else for (const [el, r] of outside.slice(0, opt.maxPerKind)) add('outside_viewport', el, 'left=' + rd(r.left) + ' right=' + rd(r.right) + ' at window ' + vw + ' px');

  // ---- 5. tap targets (phone widths only)
  if (phone) {
    const SEL = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=tab], [role=link], [role=checkbox], [role=switch], [role=menuitem], [onclick]';
    for (const el of Array.from(document.querySelectorAll(SEL)).filter((e) => allSet.has(e))) {
      const cs = getComputedStyle(el);
      if (el.tagName === 'A' && cs.display === 'inline' && el.closest('p, li, span, td, dd, label')) continue;   // link inside running text
      let target = el;
      if (el.tagName === 'INPUT' && /(checkbox|radio)/.test(el.type)) { const l = el.closest('label'); if (l) target = l; }
      const par = el.parentElement ? el.parentElement.closest(SEL) : null;
      if (par && par !== el && allSet.has(par)) { const pr = par.getBoundingClientRect(); if (pr.width >= TAP && pr.height >= TAP) continue; }
      const r = target.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      if (Math.min(r.width, r.height) < TAP - 0.5) add('tap_target_small', el, rd(r.width) + ' x ' + rd(r.height) + ' px (minimum ' + TAP + ')');
    }
  }

  // ---- 6. raw identifiers in visible text
  const HA = /^(sensor|binary_sensor|switch|light|climate|automation|script|input_boolean|input_number|input_select|input_text|input_datetime|number|select|button|cover|fan|lock|media_player|person|device_tracker|update|sun|weather|zone|scene|group|camera|event|calendar|todo|water_heater|vacuum|siren|remote|alarm_control_panel|humidifier|counter|timer|schedule|utility_meter|valve)\.[a-z0-9_]+$/;
  const raw = (t) => {
    if (/(^|[^\p{L}\d])(undefined|NaN)([^\p{L}\d]|$)|\[object Object\]/u.test(t)) return 'placeholder text ("' + t.slice(0, 30) + '")';
    if (/^(null|unknown|none|todo)$/i.test(t) && /^[a-z]/.test(t)) return 'raw value "' + t + '"';
    if (/^Unknown$/.test(t)) return 'raw value "Unknown"';
    if (t.length <= 60 && /(^|\s)(\p{L}{2,})\s+\2(\s|$)/iu.test(t) && !/^\d/.test(t)) return 'doubled word in "' + t + '"';
    if (HA.test(t)) return 'entity id';
    if (/^[a-z0-9]+(_[a-z0-9]+)+$/.test(t) && t.length >= 5) return 'slug with underscores';
    if (/^[a-z]+(-\d+)+$/.test(t)) return null;   // model/version tag (name-4-8) is readable, no slug
    if (/^[a-z][a-z0-9]*(-[a-z0-9]+){2,}$/.test(t) && t.length >= 8) return 'slug with hyphens';
    return null;
  };
  const wk = document.createTreeWalker(b || d, NodeFilter.SHOW_TEXT, null);
  let n;
  const SKIP_RAW = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'CODE', 'PRE', 'KBD', 'SAMP', 'TEXTAREA', 'INPUT', 'TEMPLATE', 'TITLE']);
  while ((n = wk.nextNode())) {
    const t = n.textContent.replace(/\s+/g, ' ').trim();
    const p = n.parentElement;
    if (!t || !p || SKIP_RAW.has(p.tagName) || p.closest('code, pre, kbd, samp, [data-layout-roh-ok]') || !visible(p) || okReason(p)) continue;
    const why = raw(t);
    if (why) add('raw_identifier', p, why, t.slice(0, 60));
  }
  for (const a of all.filter((e) => e.tagName === 'A')) {
    const t = (a.innerText || '').replace(/\s+/g, ' ').trim();
    if (/^(\/|~\/)\S*$/.test(t) || /^[\w.-]+(\/[\w.-]+){2,}$/.test(t)) add('raw_identifier', a, 'path as link text', t.slice(0, 60));
  }

  // ---- 7. Sideways scrolling table: a column cut at the edge WITHOUT a hint that it goes on. Hint = edge fade (mask-image, shadow gradient with
  // background-attachment: local, ::before/::after with a gradient or shadow) on the scroller or its parent, data-scroll-hint, or a swipe/scroll
  // word next to it. Rows of tabs/chips (no table) are left out.
  const hasScrollHint = (sc) => {
    for (const x of [sc, sc.parentElement]) {
      if (!x) continue;
      if (x.hasAttribute('data-scroll-hint')) return true;
      const cs = getComputedStyle(x);
      if ((cs.maskImage && cs.maskImage !== 'none') || (cs.webkitMaskImage && cs.webkitMaskImage !== 'none')) return true;
      if (/gradient/.test(cs.backgroundImage || '') && /local/.test(cs.backgroundAttachment || '')) return true;
      for (const ps of ['::before', '::after']) {
        const pc = getComputedStyle(x, ps);
        if (pc && pc.content && pc.content !== 'none' && pc.content !== 'normal' && (/gradient/.test(pc.backgroundImage || '') || (pc.boxShadow && pc.boxShadow !== 'none'))) return true;
      }
      if (/(wisch|swipe|scroll|seitlich)/i.test(((x.previousElementSibling && x.previousElementSibling.innerText) || '').slice(-120) + ' ' + ((x.nextElementSibling && x.nextElementSibling.innerText) || '').slice(0, 120))) return true;   // a word beside it (no arrow character: it also appears in running text)
    }
    return false;
  };
  for (const sc of all) {
    const cs = getComputedStyle(sc);
    if (!/(auto|scroll)/.test(cs.overflowX) || sc.scrollWidth <= sc.clientWidth + 2) continue;
    if (!(sc.tagName === 'TABLE' || sc.querySelector('table, [role=row]'))) continue;
    const sr = sc.getBoundingClientRect();
    const cells = Array.from(sc.querySelectorAll('th, td, [role=cell], [role=columnheader], [role=gridcell]')).slice(0, 60).filter((z) => visible(z));
    const cut = cells.find((z) => { const r = z.getBoundingClientRect(); return r.left < sr.right - 6 && r.right > sr.right + 2; });
    if (cut && !hasScrollHint(sc)) add('scroll_no_hint', sc, 'table scrolls sideways (content ' + sc.scrollWidth + ' px, visible ' + sc.clientWidth + ' px), column "' + snippet(cut).slice(0, 20) + '" cut at the edge, no fade/arrow as a hint');
  }

  // ---- 8. Text not in the page language. Deliberately narrow: only html lang de/en, only text without an own lang attribute (on itself or an
  // ancestor), only fixed lists - a country name of the other language OR at least two function words of the other language in a text of at
  // least three words. Quotes: lang="en" / data-layout-ok on the element.
  const pageLang = ((document.documentElement.getAttribute('lang') || '').toLowerCase().split('-')[0]);
  const FOREIGN = {
    de: {land: /^(germany|netherlands|switzerland|austria|czechia|czech republic|denmark|norway|belgium|poland|sweden|italy|spain|hungary|slovakia|slovenia|croatia|romania|bulgaria|greece|ireland|united kingdom|great britain|luxembourg|lithuania|latvia|estonia|serbia|bosnia and herzegovina|northern ireland)(?=$|[\s,.:;!?])/i,
         word: new Set(['the', 'and', 'with', 'from', 'this', 'that', 'are', 'your', 'you', 'has', 'have', 'which', 'when', 'will', 'been', 'their', 'they', 'for', 'not', 'is', 'of', 'to'])},
    en: {land: /^(deutschland|niederlande|schweiz|österreich|tschechien|dänemark|norwegen|belgien|polen|schweden|italien|spanien|ungarn|frankreich|großbritannien|luxemburg)(?=$|[\s,.:;!?])/i,
         word: new Set(['der', 'das', 'und', 'mit', 'nicht', 'für', 'ist', 'sind', 'wird', 'eine', 'einen', 'auch', 'oder', 'nur', 'auf', 'aus', 'bei', 'nach', 'über', 'von', 'zum', 'zur'])}
  };
  const WEAK_DE = new Set(['for', 'not', 'is', 'of', 'to', 'will']);   // appear in German text as abbreviations/names: count only next to two strong hits
  if (FOREIGN[pageLang]) {
    const reg = FOREIGN[pageLang];
    const tw4 = document.createTreeWalker(b || d, NodeFilter.SHOW_TEXT, null);
    let fn;
    while ((fn = tw4.nextNode())) {
      const t = fn.textContent.replace(/\s+/g, ' ').trim();
      const pe = fn.parentElement;
      if (!t || t.length > 160 || !pe || SKIP_RAW.has(pe.tagName) || pe.closest('code, pre, kbd, samp, svg, [data-layout-roh-ok]')) continue;
      const le = pe.closest('[lang]');
      if (le && (le.getAttribute('lang') || '').toLowerCase().split('-')[0] !== pageLang) continue;   // quote with an own lang attribute
      if (!visible(pe) || okReason(pe)) continue;
      let why = null;
      for (const part of t.split(/\s*(?:→|->|·|–|—|\/|\|)\s*/)) {
        const m = part.replace(/^[^\p{L}]+/u, '').match(reg.land);
        if (m) { why = 'country name "' + m[1] + '" not translated into the page language (' + pageLang + ')'; break; }
      }
      const words = t.toLowerCase().replace(/[^\p{L}\s'-]/gu, ' ').split(/\s+/).filter(Boolean);
      if (!why && words.length >= 3) {
        const hits = Array.from(new Set(words.filter((w) => reg.word.has(w))));
        const strong = hits.filter((w) => !(pageLang === 'de' && WEAK_DE.has(w)));
        if (strong.length >= 2 || (strong.length >= 1 && hits.length >= 3)) why = 'text in the other language ("' + hits.slice(0, 4).join(', ') + '") on a page with lang=' + pageLang;
      }
      if (why) add('foreign_language', pe, why, t.slice(0, 60));
    }
  }

  const more = Object.keys(count).filter((k) => count[k] > opt.maxPerKind).map((k) => k + ': +' + (count[k] - opt.maxPerKind) + ' more');
  return {findings: out, more};
}"""


def measure(page, width, browser="", scheme="", tap_min=44, max_per_kind=12, tolerance=1.5):
    """Measure the current page (a Playwright Page) -> list of findings."""
    raw = page.evaluate(LAYOUT_JS, {"width": int(width), "tap": tap_min, "maxPerKind": max_per_kind,
                                    "groundMin": GROUND_MIN_DOC, "tol": tolerance})
    out = []
    for b in raw.get("findings", []):
        kind = b.get("kind")
        out.append({"kind": kind, "severity": SEVERITY.get(kind, "medium"), "level": "hint" if b.get("hint") else "red",
                    "count": int(b.get("count") or 1), "browser": browser, "width": int(width), "scheme": scheme,
                    "element": b.get("element", ""), "text": b.get("text", ""), "measured": b.get("measured", "")})
    for w in raw.get("more", []):
        out.append({"kind": w.split(":")[0], "severity": "low", "level": "red", "count": 1, "browser": browser,
                    "width": int(width), "scheme": scheme, "element": "(summary)", "text": "", "measured": w})
    return out


# ---------------------------------------------------------------- exceptions and report (pure functions, no browser needed)

def check_exceptions(data):
    """Validate the exceptions list -> cleaned list; without a sound reason raise LayoutError."""
    if data in (None, ""):
        return []
    if not isinstance(data, list):
        raise LayoutError("exceptions: a JSON list is expected.")
    clean = []
    for i, a in enumerate(data):
        if not isinstance(a, dict):
            raise LayoutError("exceptions[%d]: an object is expected." % i)
        kind = str(a.get("kind") or "").strip()
        pattern = str(a.get("pattern") or "").strip()
        reason = str(a.get("reason") or "").strip()
        if kind != "*" and kind not in SEVERITY:
            raise LayoutError("exceptions[%d]: kind must be * or one of %s." % (i, ", ".join(sorted(SEVERITY))))
        if len(pattern) < 3:
            raise LayoutError("exceptions[%d]: pattern missing or too short (at least 3 characters) - no blanket exceptions." % i)
        if len(reason) < GROUND_MIN_FILE:
            raise LayoutError("exceptions[%d]: reason missing or too short (at least %d characters)." % (i, GROUND_MIN_FILE))
        e = {"kind": kind, "pattern": pattern, "reason": reason[:300]}
        if a.get("width") not in (None, ""):
            e["width"] = int(a["width"])
        clean.append(e)
    return clean


def read_exceptions(path):
    if not path:
        return []
    try:
        with open(path, encoding="utf-8") as f:
            return check_exceptions(json.load(f))
    except (OSError, ValueError) as e:
        raise LayoutError("exceptions file not readable (%s)." % type(e).__name__)


def split(findings, exceptions):
    """(open, excepted): a finding is excepted when kind matches AND the pattern occurs in element/text (and width if given)."""
    open_, excepted = [], []
    for b in findings:
        if b.get("level") == "hint":   # hints are never red and need no exception
            continue
        hay = ("%s %s %s" % (b.get("element", ""), b.get("text", ""), b.get("measured", ""))).lower()
        hit = None
        for a in exceptions:
            if a["kind"] not in ("*", b.get("kind")):
                continue
            if "width" in a and a["width"] != b.get("width"):
                continue
            if a["pattern"].lower() in hay:
                hit = a
                break
        if hit:
            excepted.append(dict(b, exception=hit["reason"]))
        else:
            open_.append(b)
    return open_, excepted


def line(widths, schemes, open_, excepted=0, hints=0):
    """The mandatory line for the review finding."""
    kinds = {}
    for b in open_:
        kinds[b["kind"]] = kinds.get(b["kind"], 0) + 1
    names = ", ".join("%s %d" % (k, v) for k, v in sorted(kinds.items())) or "-"
    s = "LAYOUT: checked %s %s, findings %d (%s)" % ("/".join(str(w) for w in widths), "/".join(schemes) or "light", len(open_), names)
    if excepted:
        s += ", justified exceptions %d" % excepted
    if hints:
        s += ", hints %d (look at the photo)" % hints
    return s


def report(findings, exceptions, widths, schemes, browsers, target):
    open_, excepted = split(findings, exceptions)
    hints = [b for b in findings if b.get("level") == "hint"]
    return {"format": FORMAT, "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "target": target, "widths": list(widths),
            "schemes": list(schemes), "browsers": list(browsers), "open": len(open_), "excepted": len(excepted),
            "line": line(widths, schemes, open_, len(excepted), len(hints)), "findings": open_, "exceptions": excepted,
            "hints": hints}


def write(data, out):
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "layout_findings.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return path


# ---------------------------------------------------------------- tool (browser)

def _click(page, selector):
    try:
        page.locator(selector).first.click(timeout=8000)
    except Exception:   # WebKit can hang on the click frame clock -> click inside the page
        page.locator(selector).first.dispatch_event("click", timeout=20000)
    page.wait_for_timeout(500)


def run_checks(targets, widths, browsers, schemes, clicks, wait, tap_min=44, max_per_kind=12, tolerance=1.5):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise LayoutError("Playwright is not installed. It is an optional dependency: "
                          "pip install playwright && playwright install chromium webkit")
    found = []
    with sync_playwright() as pw:
        for bname in browsers:
            if bname not in ("chromium", "webkit", "firefox"):
                raise LayoutError("--browsers: chromium, webkit and/or firefox")
            try:
                br = getattr(pw, bname).launch()
            except Exception as e:
                raise LayoutError("%s does not start (%s) - run: playwright install %s" % (
                    bname, str(e).splitlines()[0][:120], bname))
            try:
                for scheme in schemes:
                    for w in widths:
                        phone = w <= 500
                        ctx = br.new_context(viewport={"width": w, "height": HEIGHTS.get(w, 900)}, device_scale_factor=1,
                                             color_scheme="dark" if scheme == "dark" else "light",
                                             is_mobile=phone and bname == "chromium", has_touch=phone)
                        for url in targets:
                            page = ctx.new_page()
                            resp = page.goto(url, wait_until="load", timeout=90000)
                            for k in clicks:
                                _click(page, k)
                            page.wait_for_timeout(int(wait * 1000))
                            if resp is not None and resp.status >= 400:   # an error page is no layout, a finding of its own
                                found.append({"kind": "page_error", "severity": "high", "level": "red", "count": 1, "browser": bname,
                                              "width": w, "scheme": scheme, "element": "(page)", "text": "", "target": url,
                                              "measured": "HTTP %d instead of the page - measurement without meaning" % resp.status})
                            found += [dict(x, target=url) for x in measure(page, w, bname, scheme, tap_min, max_per_kind, tolerance)]
                            page.close()
                        ctx.close()
            finally:
                br.close()
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description="Layout check: edges, holes, clipped text, raw text, tap targets")
    ap.add_argument("--url", action="append", default=[], help="address (repeatable)")
    ap.add_argument("--file", action="append", default=[], help="local HTML file (repeatable)")
    ap.add_argument("--widths", default="375,1512", help="375 = small phone (the review measures it, not only 390); add 320 for the smallest")
    ap.add_argument("--browsers", default="chromium,webkit")
    ap.add_argument("--schemes", default="light,dark", help="light | dark | light,dark (prefers-color-scheme)")
    ap.add_argument("--click", action="append", default=[], help="Playwright selector clicked before measuring")
    ap.add_argument("--wait", type=float, default=1.5)
    ap.add_argument("--tap-min", type=int, default=44, help="minimum tap target in px at phone widths")
    ap.add_argument("--max-per-kind", type=int, default=12)
    ap.add_argument("--row-tolerance", type=float, default=1.5, help="allowed edge deviation in px")
    ap.add_argument("--exceptions", default="", help="JSON file with justified exceptions")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    targets = list(args.url) + ["file://" + os.path.abspath(f) for f in args.file]
    if not targets:
        print("ERROR: give --url or --file.", file=sys.stderr)
        return 2
    try:
        exc = read_exceptions(args.exceptions)
        widths = [int(x) for x in args.widths.split(",") if x.strip()]
        browsers = [x.strip() for x in args.browsers.split(",") if x.strip()]
        schemes = [x.strip() for x in args.schemes.split(",") if x.strip()]
        if any(s not in ("light", "dark") for s in schemes):
            raise LayoutError("--schemes: light and/or dark")
        found = run_checks(targets, widths, browsers, schemes, args.click, args.wait, args.tap_min, args.max_per_kind, args.row_tolerance)
    except (LayoutError, ValueError) as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 2
    d = report(found, exc, widths, schemes, browsers, ", ".join(targets)[:400])
    path = write(d, args.out)
    for b in d["findings"]:
        print("FINDING [%s] %s %s %d %s: %s %s - %s%s" % (b["severity"], b["kind"], b["browser"], b["width"], b["scheme"], b["element"],
                                                        ('"%s"' % b["text"]) if b["text"] else "", b["measured"],
                                                        (" (x %d)" % b["count"]) if b.get("count", 1) > 1 else ""))
    for b in d["hints"]:
        print("HINT %s %d %s: %s %s - %s" % (b["browser"], b["width"], b["scheme"], b["element"], ('"%s"' % b["text"]) if b["text"] else "", b["measured"]))
    print(d["line"])
    print("Report: %s" % path)
    return 1 if d["open"] else 0


if __name__ == "__main__":
    sys.exit(main())
