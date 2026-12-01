# Related apps (company view, entry E2)

Behind `AIWERKSTATT_FIRM`. AIWerkstatt and a sister application (for example a network map) stay two independent,
separately installable applications. The link between them is loose on purpose: **no shared sign-in, no shared code, no
dependency**. If one is not installed, the other works as before.

## Setting "Related apps"

An admin opens `#/company`, section *Related apps*, and presses *Edit*. Each entry has a name, an address and an optional
health address. Up to 8 entries; addresses must be `http` or `https` without credentials. The list is stored in the
`meta` table (key `related_apps`).

- `GET /api/firm/related`: `{apps: [{name, url, health, has_health}], can_edit, items}`. `health` is `up`, `down` or
  `unknown` (no health address). `items` (with the health address) is only sent to an admin. Readers: admin, member and a
  coordinator token (read only); a guest gets an empty list.
- `PUT /api/firm/related` (admin only): body `{apps: [{name, url, health_url?}]}`; replaces the list; audit line `related.set`.

The server probes the health address with a 2 s timeout, never follows redirects and caches the answer for 30 s.

## A sister instance sends wishes to AIWerkstatt

The sister instance uses the existing app feedback inbox (`docs/app-feedback.md`), not a new route:

1. Create a service token with the profile **app** for that instance (settings, service tokens).
2. The sister instance sends `POST /api/app-feedback/<project>/wishes` with the token as bearer header. The wish is held
   for the usual review; the same wish again returns the same id.
3. `GET /api/app-feedback/<project>/wishes` shows the state of its own wishes only. The token cannot read anything else.

Nothing in this setting hands the sister instance more rights: the token profile decides.
