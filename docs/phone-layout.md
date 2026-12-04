# Small phones and overlays

The app is used on phones down to **320 x 568** (the smallest screen still in use); the main target is **375 x 812** (a small
current phone), 390 and 430 are checked as well, and the wide layout (about 1500 px) must not get worse. Light and dark,
company switch on and off.

## One overlay stack

Every dialog, sheet and menu goes through `frontend/src/overlay/Overlay.tsx`; the logic lives in
`frontend/src/overlay/stack.ts` (no React, pinned by `frontend/tests/overlay.test.mjs`).

- **Rendered into `<body>`**, never inside a card: an ancestor with a transform (the `.fadein` animation) or a backdrop
  filter would otherwise make `position: fixed` relative to that ancestor (the full-screen log once sat 600 px above the
  screen for exactly this reason).
- **The page behind does not scroll** while an overlay is open, also on iOS: `<html>` gets `overflow: hidden`, `<body>`
  becomes `position: fixed` with `top: -<scroll position>`. The picture behind does not move, a sticky header stays where it
  is, and closing the last overlay gives the window its exact scroll position back. `<body>` gets no scroll range of its own
  (it would cut the position off).
- **Everything behind is `inert`**: no taps, no focus, hidden from screen readers. With several overlays (a confirmation over
  a dialog) only the top one is usable.
- **Focus** moves into the panel (the panel itself, so no keyboard pops up on a phone; a field with `autoFocus` or
  `data-autofocus` keeps it), Tab stays inside, and closing gives the focus back to the opener. The opener is taken while the
  overlay renders; a dialog opened from a menu sheet falls back to the menu button, and since WebKit does not focus a tapped
  button, the last element used outside is the final fallback.
- **Escape** closes the top overlay; a backdrop tap closes it; on a phone a short drag down on the head of a sheet closes it.
  An overlay without `onClose` (the forced PIN change) cannot be dismissed.
- Every panel is a named modal dialog (`role="dialog"`, `aria-modal`, named by its first heading when it has no name).

```tsx
import { Overlay } from '../overlay/Overlay'

{open && (
  <Overlay onClose={() => setOpen(false)}>
    <div className="card modal pad stack">
      <div className="between"><b>Title</b><button className="chip" onClick={() => setOpen(false)}>✕ Close</button></div>
      …
      <div className="row modalactions"><button className="btn ghost">Cancel</button><button className="btn primary">Save</button></div>
    </div>
  </Overlay>
)}
```

Options: `className` (extra classes on the backdrop, e.g. `sheetscrim` for the side sheet), `scrim={false}` (the root is the
panel, e.g. the full-screen log, with `label`), `dismissable={false}`, `swipe={false}`, `style` (z-index of the confirmation).
A test fails when a component draws its own `scrim`/`liveoverlay` element or its own portal.

## Phone look

`frontend/src/overlay/overlay.css` (loaded after `styles.css`):

- **Up to 640 px every dialog is a bottom sheet**: full width, rounded top, a grabber, its own scroll area
  (`overscroll-behavior: contain`), the head row (first `.between`) stays at the top, an action row with `modalactions`
  stays at the bottom with its buttons sharing the width. The side sheet (live feed of one task) fills the screen.
- **On-screen keyboard**: `frontend/src/overlay/viewport.ts` keeps `--vvh`, `--vvtop` and `--kb` on `<html>` from the visual
  viewport; overlays sit exactly in the visible part above the keyboard and the focused field is scrolled into view inside
  the overlay's own scroll area (never the locked page). Text fields use at least 16 px so the browser does not zoom in.
- **Safe areas** (`viewport-fit=cover`): the header, the bottom bar, sheets and the full-screen log keep clear of the notch
  and the home indicator (`env(safe-area-inset-*)`).
- **Header**: one compact line up to 720 px (the 44 px buttons set its height), the tagline goes at 360 px and below; the
  space below the header sits under the banners. The update banner is one row on a phone: the short text is the button,
  dismiss is an icon.
- Heights use `dvh` (follows the browser bars and the keyboard); a test fails on a bare `vh`.
- Smallest text 11.5 px; tap targets at least 44 px (measured by the layout check).
- `prefers-reduced-motion`: no fade-in, no sheet animation.

## Guards

- `node --test frontend/tests/overlay.test.mjs`: the stack (lock, restore, inert, focus, Escape, Tab, nested overlays, names),
  the visual-viewport maths, "every overlay goes through `<Overlay>`" and "no bare `vh`".
- `scripts/phone_rundgang.py` (fixtures, no backend; after `cd frontend && npm run build`):

  ```
  python3 scripts/phone_rundgang.py --out OUT [--breiten 375,320] [--farben hell,dunkel] [--firm on,off] [--part scenes|overlays|all] [--only TEXT]
  ```

  It photographs every view and every overlay at the real phone sizes (WebKit, touch, device pixel ratio) and measures
  them with `scripts/layout_check.py` plus its own checks: text below 11 px, header and banners above 25 % of the screen,
  the bottom bar covering content. For **every overlay** it probes "the background does not scroll while it is open"
  (programmatic scrolling of window and document, wheel where the engine supports it), the inert background, focus inside,
  the panel inside the visible screen, Escape, and after the last overlay closed the restored scroll position and focus.
  It opens overlays without the test tool's own scroll-into-view (that would move the page before the overlay opens).
  Result: `OUT/layout_findings.json`, `OUT/phone_findings.json`, lines `LAYOUT:` and `PHONE:`; exit 1 on any finding.
- `scripts/layout_check.py` measures 375 by default (not only 390) and knows the real heights of 320, 375, 390 and 430.
