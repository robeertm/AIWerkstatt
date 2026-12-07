# Navigation and the firm switch

The page is a small single-page app with a **hash router** (`frontend/src/router.ts`, no dependency); the browser's back and
forward buttons work.

| Hash | Page |
|---|---|
| `#/gallery` (also an empty hash) | the projects |
| `#/project/<id>` | one project |
| `#/thread/<id>` | one task |
| `#/company/decisions`, `#/company/requests` | decision register and request book (admins, [firm-book.md](firm-book.md)) |
| `#/company`, `#/chat`, `#/knowledge`, `#/plans`, `#/issues`, `#/releases`, `#/updates`, `#/reports` | the firm areas (sub paths such as `#/company/flow` are accepted) |
| `#/reports`, `#/reports/<date>`, `#/reports/notifier` | night reports with tickable items and the notifier settings, admins only ([notifications](notify.md)) |
| `#/settings` | company settings: switch page, emergency stop, safe defaults, demo, run the setup again (admins; also while the company is off, [firm-setup.md](firm-setup.md)) |
| `#/company/quota` | quota per provider account and the tier policy ([quota per account](quota-accounts.md)) |

## The firm switch

`AIWERKSTATT_FIRM` (environment, default `off`; `on`, `1`, `true`, `yes` switch it on) is the main switch of everything new
in the company blueprint ([firm-blueprint.md](firm-blueprint.md)). `GET /api/me` carries `firm: { on, features }`
for a signed-in user (the switch state of the company core, see [firm-core.md](firm-core.md)); the page reads `firm.on`.

- **Off** (default): the app looks and behaves as before. No navigation is drawn and a firm hash shows the project gallery.
- **On**: a navigation appears and the firm routes open. `#/company` is the org chart ([firm-view.md](firm-view.md)); until
  another area has its own entry in the plan it shows a short "being built" page.

## One navigation per width

There is one list (`NAV` in `router.ts`); the side bar, the bottom bar and the More sheet are all drawn from it, so they
have the same targets in the same order and the same "where am I" rule (project and task pages belong to *Projects*).

- from 900 px: **side bar** on the left;
- below 900 px: **bottom bar** with *Projects*, *Company*, *Chat* and **More**, which opens a sheet with the rest.

Exactly one of them is visible at any width (`scripts/nav_rundgang.py` checks this, together with the language switch and the
layout, in fixture mode without a backend).

## Code layout

`frontend/src/App.tsx` is the shell (sign-in, header, banners, route to view). The parts live in `views/` (gallery, project,
task, firm placeholder), `dialogs/` (providers, usage, account and users, files, onboarding), `pool/` (agents at work,
build-to-review flow), `project/` (live feed, activity, vault, publish), `update/` (update dialog and banner, self-reload).
