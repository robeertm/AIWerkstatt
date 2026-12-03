# Update watch: keep your own containers current, carefully

> Company feature (blueprint [firm-blueprint.md](firm-blueprint.md), section 4.8 and decision AD-10, entry U1).
> **Off by default:** it runs only while the master switch `AIWERKSTATT_FIRM=on` is set; the area switch
> `AIWERKSTATT_FIRM_UPDATE_WATCH` (default `on`) turns just this part off. Even switched on it **only observes** until an
> admin sets a container to `apply`. The page for it is described in [firm-updates.md](firm-updates.md) (entry U3).

## What it looks at — and what never

The watch sees only three kinds of containers:

| Kind | How a container gets in | What the watch does |
| --- | --- | --- |
| `own` | belongs to the AIWerkstatt compose project itself | shows it; nothing else. The AIWerkstatt version belongs to the one-click updater ([updater.md](updater.md)) |
| `label` | carries the label `aiwerkstatt.watch=1` | checks the registry, reports, applies in mode `apply` |
| `project` | its compose project was registered in the app (`POST /api/firm/update-watch/projects`) | the same, for every service of that project |

Every other container is invisible: no row, no registry request, never touched. A watched container that loses its label
(or whose project is removed) becomes `missing` and is never touched again until it opts in again. One-off containers
(`docker compose run`) are skipped.

Optional labels on a watched container: `aiwerkstatt.watch.probe=http://app:8080/health` (HTTP probe, see below) and
`aiwerkstatt.watch.window=sat,sun 02:00-05:00` (maintenance window). The **mode is never taken from a label**: `apply`
is an admin decision in the app.

## Registry check

Every `AIWERKSTATT_UPDATE_WATCH_CHECK_H` hours (default 6), or right away after `POST /api/firm/update-watch/check`, the
worker asks the registry of each watched image:

- **the digest the tag points at now** (`HEAD /v2/<repo>/manifests/<tag>`; when a registry omits the digest header, the
  manifest is fetched and hashed). It is compared with the digests the local image was pulled by. A different digest is
  an update **candidate**.
- for a version tag (`1.27`, `v2.3.4`, `1.25.3-alpine`): **the newest tag of the same shape** (same prefix, number of
  parts and suffix, so `-alpine` never turns into `-bookworm` and `rc` tags stay apart). A newer tag is **reported only**:
  moving to it means changing your compose file, which the watch never does.

The registries are reached directly over HTTPS with the standard token flow, never through the Docker socket proxy.
Anonymous access works for public images. For a private registry an admin can store a read credential (user name + read
token) with `PUT /api/firm/update-watch/registries/<host>/secret`; it is write-only (the API shows the host, user name and
an eight-character fingerprint, never the token), kept in the app's secret store, never logged, and only ever sent over
HTTPS. A lab registry over plain HTTP can be allowed with `AIWERKSTATT_UPDATE_WATCH_INSECURE=host:port`; it never receives
a credential. Redirects from HTTPS down to HTTP are refused, and the authorization header is dropped when a redirect
changes the host.

Item states: `current`, `maturing`, `ready`, `blocked` (rolled back), `applying`, `verifying`, `rolling_back`, `pinned`
(image pinned by digest), `local` (built locally, nothing to compare), `unchecked`, `error`, `missing`, `own`.

## Maturity, window, mode

- **Maturity time** (default 3 days, `AIWERKSTATT_UPDATE_WATCH_MATURITY_DAYS`, per item 0–60 days): a candidate becomes
  `ready` only this long after it was **first seen**. If the tag moves again, the clock starts again for the new digest.
- **Maintenance window** (default `02:00-06:00`, `AIWERKSTATT_UPDATE_WATCH_WINDOW`, per item or label): `HH:MM-HH:MM`,
  optionally with weekdays (`sat,sun 02:00-05:00`, `mon-fri 01:00-03:00`), or `always`. A range may pass midnight; the
  part after midnight belongs to the start day. Local time of the `firm` container: set `TZ` in `.env` (a zone name, or
  a POSIX string such as `CET-1CEST,M3.5.0,M10.5.0/3`, which works without zone data).
- **Mode** per item: `observe` (default) reports and raises events, it never hands anything to the executor; `apply`
  updates a `ready` candidate inside the window. `apply` is refused for the own stack, for containers not started by
  docker compose, for scaled services (more than one replica) and for images pinned by digest.

At most one apply runs at a time, and none while the one-click updater drains or installs.

## Apply, before/after, rollback

1. **Before:** the worker records the container's health (health check status, or "running" without one), the HTTP
   probe (when set; any answer below 400 within five seconds counts), restarts in the last minutes and the number of
   log lines with error words (error, fatal, panic, exception, traceback, critical) in the last 10 minutes.
2. **Apply** through the fixed executor `scripts/watch-apply.sh` in the `updater` sidecar, started with `docker exec`
   exactly like the one-click updater: pull exactly the matured digest (`<repo>@sha256:…`, never whatever the tag points
   at by then), tag it as `<repo>:<tag>`, recreate that one service in its own compose project with
   `up -d --no-deps --force-recreate --pull never`. If the recreate fails, the old image gets the tag back and the
   service is recreated again at once.
3. **After:** the worker waits the settle time (`AIWERKSTATT_UPDATE_WATCH_SETTLE_S`, default 600 s) and samples again.
   Red is what got **worse** than before: unhealthy (or still starting) after being healthy, a failing probe that passed
   before, restarts of the new container, a clearly higher error rate (at least 5 error lines and more than twice the rate
   before, and at least 0.5 per minute more), or a container that does not run the new digest. A container that stops,
   vanishes for two minutes or restarts three times ends the wait at once.
4. **Red rolls back:** the old image (kept by its id) gets the tag back and the service is recreated the same way. The
   digest is then `blocked` and never applied again; the next new digest of that tag starts a fresh maturity time.

Every step raises an event (`update_watch.candidate`, `.newer_tag`, `.applying`, `.applied`, `.rolling_back`,
`.rolled_back`, `.rollback_failed`, `.failed`) and apply, result and settings changes write audit lines. A failed apply
that changed nothing (for example `not_mounted`) is tried again after six hours (ten minutes when the updater was busy).
An executor that reports nothing within 30 minutes is treated as lost: the watch rolls back.

### Letting the updater recreate another project

Compose resolves relative paths of a project (bind mounts, env files) against its folder, and the Docker daemon
interprets them on the host. The updater therefore needs that folder **read-only at its host path**. Add it to
`docker-compose.override.yml` next to `docker-compose.yml` (never overwritten by updates):

```yaml
services:
  updater:
    volumes:
      - /srv/stacks/media:/srv/stacks/media:ro
```

then `docker compose up -d`. The executor reads the compose files compose itself recorded on the container (label
`com.docker.compose.project.config_files`); if one of them is not visible it stops with `not_mounted` and nothing is
changed. Without such a mount the watch keeps observing.

## Kill switch and switches

- `<data>/firm/OFF-update-watch` (create it on the data volume, or `python -m firm.register off update-watch` in the
  `firm` container) stops the whole watch at once, including a running verification and its rollback; removing it
  continues where it stopped.
- `AIWERKSTATT_FIRM_UPDATE_WATCH=off` or `AIWERKSTATT_FIRM=off`: the job does nothing, opens no Docker connection, and the
  routes answer 404.

## Rights and the Docker proxy

The proxy surface is **not widened**. Everything the watch needs is already allowed for the web app and the updater:
list, inspect and logs of containers (`CONTAINERS`), image inspect, pull and tag (`IMAGES`, `POST`), `exec` into the
updater (`EXEC`). The distribution endpoint stays denied; registries are asked directly. The `firm` worker now gets the
proxy address (`DOCKER_HOST=tcp://dockerproxy:2375`); it already shared the internal network with the proxy, and it is
used only by this job and only while the area is on. The worker never mounts the socket. Writes happen only in the fixed
executor, which checks every argument against a strict pattern (absolute paths without `..`, compose project and service
names, repository, tag, `sha256:` digests and image ids) before it runs anything.

## API

All routes answer 404 while the master switch or the area switch is off.

| Route | Who | Purpose |
| --- | --- | --- |
| `GET /api/firm/update-watch` | admin, coordinator token (read) | `{items, runs, projects, registries, kill_switch, own: {version, managed_by}, defaults}` |
| `PATCH /api/firm/update-watch/items/<id>` | admin | `{mode, probe, window, maturity_days}` (empty value = back to label/default) |
| `POST /api/firm/update-watch/check` | admin | `{item}` or all: check in the next round |
| `POST /api/firm/update-watch/projects` | admin | `{project}` register a compose project |
| `DELETE /api/firm/update-watch/projects/<name>` | admin | remove it again |
| `PUT /api/firm/update-watch/registries/<host>/secret` | admin | `{username, token}` read credential, write-only |
| `DELETE /api/firm/update-watch/registries/<host>/secret` | admin | remove it |

Members get 403, anonymous callers and other token profiles 401; a coordinator token can read but never change anything.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `AIWERKSTATT_FIRM_UPDATE_WATCH` | `on` | area switch (only while `AIWERKSTATT_FIRM=on`) |
| `AIWERKSTATT_UPDATE_WATCH_MATURITY_DAYS` | `3` | default maturity time |
| `AIWERKSTATT_UPDATE_WATCH_WINDOW` | `02:00-06:00` | default maintenance window |
| `AIWERKSTATT_UPDATE_WATCH_CHECK_H` | `6` | hours between two registry checks of an item |
| `AIWERKSTATT_UPDATE_WATCH_SETTLE_S` | `600` | settle time of the after check (10–3600 s) |
| `AIWERKSTATT_UPDATE_WATCH_INSECURE` | empty | registries reached over plain HTTP (comma-separated `host:port`) |
| `AIWERKSTATT_COMPOSE_PROJECT` | empty | name of the own compose project when it is not `aiwerkstatt` and not detectable |
| `TZ` | `UTC` | local time of the maintenance window |

## Tests and probe run

- `cd backend && python3 -m unittest tests.test_update_watch` — registry client against a registry stand-in (token
  flow, tag pages, missing digest header, credentials only over HTTPS, no redirect to HTTP), the watcher with an in-memory
  Docker stand-in (inventory, maturity, observe never changes anything, unregistered containers never touched, own stack
  only shown, green apply, red after check rolls back and blocks, early red, lost executor, window, busy updater, kill
  switch also during a verification, switches off), the executor script with a recording `docker` stub (argument checks,
  `not_mounted`, `busy`, restore after a failed recreate, rollback) and the API (switches, roles, write-only credential).
- `python3 scripts/update_watch_probe.py` — a real run with throw-away containers (`wk.wegwerf=1`, CPU cap): local
  registry, an opted-in compose service and an unregistered bystander; observe, green apply, broken image → red → rollback,
  bystander untouched, kill switch; everything is removed at the end. Needs docker with compose.
