#!/bin/sh
# In-app update to the latest PUBLISHED release: check first, keep the old version, swap,
# verify, and roll back if the new version does not come up. Run INSIDE the `updater`
# sidecar (not web) so recreating web can't kill the process doing the work. Triggered
# by POST /api/update/install (the web app refuses while tasks run).
#
# Target: the release that `releases/latest` names. That is only ever a release that the
# promote step has checked as the artifact users download — never the branch head, so an
# install never receives commits that did not pass the release gate.
#
# Two install kinds, chosen automatically:
#   git checkout  -> fetch exactly the release tag, check that the version inside the tag
#                    is the version on the tag, then fast-forward to the tag commit (only
#                    when the tag is a descendant of what runs now).
#   release zip   -> no .git: download aiwerkstatt-<v>.tar.gz and its .sha256 file from the
#                    release, verify the checksum (no checksum file = no update), unpack into
#                    a stage folder, check the version inside, move the old files aside,
#                    move the new ones in.
#
# Compose changes travel with the release: every service of the new docker-compose.yml is
# built, created or recreated (new containers, new variables with defaults, changed mounts),
# except dockerproxy and updater, which carry this very run (see "Follow-up" below). The
# user's .env and docker-compose.override.yml are never touched; compose merges them, and
# the new file is checked together with them before anything is swapped. A
# docker-compose.yml edited in place is reported and the update refused (move the edits into
# docker-compose.override.yml), never overwritten.
#
# Steps
#   1. Pre-check (nothing is touched): release reachable, its version newer than the
#      running one, the target verified (tag version / checksum + archive version), the new
#      compose file valid with the install's .env and override, no in-place compose edits.
#   2. Backup: git -> refs/aiwerkstatt/pre-update; zip -> the replaced files are moved
#      into .update/backup (kept until the next update as .update/previous).
#   3. Swap, build the images, create/recreate the app services.
#   4. Verify: the health URL must answer with the new version within the timeout. Then
#      services the release no longer has are removed.
#   5. Failure in 3 or 4 -> services the new release added are removed, the old files come
#      back, rebuild, the old services are recreated.
#   Follow-up: when the release changed dockerproxy or updater (or the updater image), the
#      result says so; they are applied by the next `docker compose up -d` (the launchers
#      run it on every start). Recreating them from here would cut this run off.
# Data and configuration (named volumes, .env, data/, compose overrides) are never touched.
# The outcome of every run is written to .update/last-result ("<code> <epoch> <text>"),
# where the web app reads it through the updater container.
#
# Going back (second and third way to call the script, both without a release lookup):
#   sh self-update.sh --previous   only reads: prints the version one could go back to
#                                  (git: pyproject.toml at refs/aiwerkstatt/pre-update, when that
#                                  is a real ancestor of HEAD; zip: .update/previous), nothing
#                                  when there is none. Takes no lock, writes nothing, exit 0.
#   sh self-update.sh --rollback   goes back to that version with the guarantees of an update:
#                                  lock, pre-check without any change (nothing to go back to,
#                                  local changes, old compose file not usable with .env/override),
#                                  swap, build, verify on the health URL, automatic fall back to
#                                  the version before the attempt on failure. Services the old
#                                  version does not know are removed once it is healthy. Afterwards
#                                  no further "previous" exists. Files of the version left are kept
#                                  in .update/backup (zip) until the next update or going back.
#
# Exit codes: 0 updated or nothing to do · 2 local changes · 3 release/remote not reachable
# · 4 not a fast-forward · 5 version problem (--rollback: nothing to go back to) · 6 checksum or
# archive problem · 7 another update runs · 8 compose problem (new file invalid with
# .env/override, or edited in place; --rollback: the same for the old file) · 10 rolled back ·
# 11 rollback incomplete.
#
# Talks to Docker via the hardened proxy (DOCKER_HOST=tcp://dockerproxy:2375).
# The classic builder is forced (DOCKER_BUILDKIT=0) because BuildKit's session
# endpoints aren't exposed through the proxy. Uses only busybox tools, git and docker,
# so it runs in updater images built by any earlier release.
#
# Environment (all optional): UPDATE_REPO (owner/name), UPDATE_API (release info URL),
# UPDATE_DOWNLOAD_BASE (asset base URL), UPDATE_PROJECT (default /project),
# UPDATE_REMOTE (default origin), UPDATE_KEEP_SERVICES (default "dockerproxy updater"),
# UPDATE_UPDATER_IMAGE, DOCKER_BIN, HEALTH_CMD, HEALTH_TRIES, HEALTH_WAIT.
set -u
PROJECT="${UPDATE_PROJECT:-/project}"
REMOTE="${UPDATE_REMOTE:-origin}"
REPO="${UPDATE_REPO:-robeertm/AIWerkstatt}"
API="${UPDATE_API:-https://api.github.com/repos/$REPO/releases/latest}"
DOWNLOAD_BASE="${UPDATE_DOWNLOAD_BASE:-https://github.com/$REPO/releases/download}"
KEEP="${UPDATE_KEEP_SERVICES:-dockerproxy updater}"
UPDATER_IMAGE="${UPDATE_UPDATER_IMAGE:-aiwerkstatt-updater:latest}"
DOCKER="${DOCKER_BIN:-docker}"
HEALTH_TRIES="${HEALTH_TRIES:-40}"
HEALTH_WAIT="${HEALTH_WAIT:-3}"
HEALTH_CMD="${HEALTH_CMD:-wget -q -O - http://web:8095/api/health}"
# Never moved, replaced or deleted, whatever a release archive contains.
PROTECTED=".env .git .update data docker-compose.override.yml docker-compose.override.yaml"
OVERRIDES="docker-compose.override.yml docker-compose.override.yaml"
# --previous only reads: no work folder, no lock, nothing written (and never an error).
MODE=update
case "${1:-}" in --previous) MODE=previous ;; --rollback) MODE=rollback ;; esac
cd "$PROJECT" || { [ "$MODE" = previous ] && exit 0; exit 1; }
WORK="$PROJECT/.update"
CHECK="$WORK/check"
COMPOSE_NOTE=""

say() { echo "[updater] $(date -u +%FT%TZ) $*"; }
result() { printf '%s %s %s\n' "$1" "$(date +%s)" "$2" > "$WORK/last-result.tmp" && mv -f "$WORK/last-result.tmp" "$WORK/last-result"; }
die() { say "$1" >&2; result "${2:-1}" "$1"; exit "${2:-1}"; }

fetch() {  # fetch <url> <file>
  case "$1" in
    file://*) cp "${1#file://}" "$2" 2>/dev/null ;;
    *) if command -v curl >/dev/null 2>&1; then curl -fsSL --max-time 600 -o "$2" "$1"
       else wget -q -T 60 -O "$2" "$1"; fi ;;
  esac
}

version_in() {  # version_in <pyproject.toml file>
  sed -n 's/^version *= *"\([^"]*\)".*/\1/p' "$1" 2>/dev/null | head -n 1
}

version_of() {  # version_of <git-rev>  -> x.y.z from pyproject.toml at that revision
  git show "$1:pyproject.toml" 2>/dev/null | sed -n 's/^version *= *"\([^"]*\)".*/\1/p' | head -n 1
}

# true when $1 is strictly newer than $2 (numeric dotted compare)
newer() {
  [ "$1" = "$2" ] && return 1
  [ "$(printf '%s\n%s\n' "$1" "$2" | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1)" = "$1" ]
}

# sh has no local variables: every helper below uses its own loop variable names.
in_list() {  # in_list <word> <list...>
  _il_w="$1"; shift
  for _il_x in "$@"; do [ "$_il_w" = "$_il_x" ] && return 0; done
  return 1
}
is_protected() { in_list "$1" $PROTECTED; }
minus() {  # minus "<list a>" "<list b>"  -> words of a that are not in b
  for _mi_x in $1; do in_list "$_mi_x" $2 || printf '%s ' "$_mi_x"; done
}
sha_of() { sha256sum "$1" 2>/dev/null | awk '{print $1}'; }

# ---- compose helpers. Inside the container the install is always /project (no spaces). ----
override_args() { for o in $OVERRIDES; do [ -f "$PROJECT/$o" ] && printf -- '-f %s ' "$PROJECT/$o"; done; }
compose_file() {  # compose_file <compose file> <args...>: that file plus the install's .env and overrides
  f="$1"; shift
  # shellcheck disable=SC2046
  "$DOCKER" compose --project-directory "$PROJECT" -f "$f" $(override_args) "$@"
}
active_services() {  # active_services <compose file>
  compose_file "$1" config --services 2>/dev/null | tr '\n' ' '
}

compose_check() {  # compose_check <new compose file>: valid together with .env and overrides?
  out=$(compose_file "$1" config -q 2>&1) && return 0
  die "pre-check failed: the new docker-compose.yml does not work with this install's .env / docker-compose.override.yml: $(printf '%s' "$out" | tr '\n' ' ' | cut -c1-400); nothing changed" 8
}

deploy() {  # deploy: build the images, create/recreate every app service of the compose file in place
  export DOCKER_BUILDKIT=0
  say "building images"
  "$DOCKER" compose --profile build-only build || return 1
  svcs=$(minus "$(active_services "$PROJECT/docker-compose.yml")" "$KEEP")
  [ -n "$svcs" ] || { say "no app services in docker-compose.yml" >&2; return 1; }
  say "creating/recreating: $svcs"
  # --no-deps: never touch dockerproxy / updater — the proxy is the updater's own lifeline
  # to Docker; recreating it (or the updater) would sever this script mid-flight.
  # shellcheck disable=SC2086
  "$DOCKER" compose up -d --no-deps $svcs || return 1
}

remove_services() {  # remove_services <compose file> <services...>: stop and remove their containers
  f="$1"; shift
  [ $# -gt 0 ] || return 0
  say "removing services: $*"
  compose_file "$f" rm -s -f "$@" >/dev/null 2>&1 || say "could not remove $* (remove by hand: docker compose rm -s -f $*)" >&2
}

healthy() {  # healthy <expected-version>
  n=0
  while [ "$n" -lt "$HEALTH_TRIES" ]; do
    out=$(sh -c "$HEALTH_CMD" 2>/dev/null) && case "$out" in *"\"$1\""*) return 0 ;; esac
    n=$((n + 1)); sleep "$HEALTH_WAIT"
  done
  return 1
}

followup() {  # services the update could not recreate itself (they carry this run)
  pending=""
  for s in $KEEP; do
    want=$("$DOCKER" compose config --hash "$s" 2>/dev/null | awk '{print $2}')
    id=$("$DOCKER" compose ps -q "$s" 2>/dev/null | head -n 1)
    [ -n "$want" ] && [ -n "$id" ] || continue
    have=$("$DOCKER" inspect -f '{{index .Config.Labels "com.docker.compose.config-hash"}}' "$id" 2>/dev/null)
    changed=0
    [ "$want" != "$have" ] && changed=1
    if [ "$s" = "updater" ]; then
      img=$("$DOCKER" image inspect -f '{{.Id}}' "$UPDATER_IMAGE" 2>/dev/null)
      run=$("$DOCKER" inspect -f '{{.Image}}' "$id" 2>/dev/null)
      [ -n "$img" ] && [ -n "$run" ] && [ "$img" != "$run" ] && changed=1
    fi
    [ "$changed" = 1 ] && pending="$pending $s"
  done
  [ -n "$pending" ] && printf '; changed:%s - applied by the next "docker compose up -d" (the launcher does it on start)' "$pending"
  return 0
}

finish() {  # finish <old services> <new services> <old compose copy>: after a healthy swap
  gone=$(minus "$(minus "$1" "$2")" "$KEEP")
  # shellcheck disable=SC2086
  [ -n "$gone" ] && remove_services "$3" $gone
  note="$(followup)$COMPOSE_NOTE"
  sha_of "$PROJECT/docker-compose.yml" > "$WORK/compose.sha256"
  say "done, now running $NEWV$note"; result 0 "updated $OLDV -> $NEWV$note"
  exit 0
}

# ---- going back to the previous version ----
git_trust() {  # the mounted project dir is owned by the host user; allow git to operate on it
  git config --global --get-all safe.directory 2>/dev/null | grep -qxF "$PROJECT" \
    || git config --global --add safe.directory "$PROJECT" 2>/dev/null || true
}

previous_version() {  # prints the version one could go back to; nothing when there is none. Only reads.
  _pv_cur=$(version_in "$PROJECT/pyproject.toml")
  _pv_v=""
  if [ -d .git ]; then
    git_trust
    if git rev-parse -q --verify "refs/aiwerkstatt/pre-update^{commit}" >/dev/null 2>&1 \
       && git merge-base --is-ancestor refs/aiwerkstatt/pre-update HEAD 2>/dev/null; then
      _pv_v=$(version_of refs/aiwerkstatt/pre-update)
    fi
  elif [ -d "$WORK/previous" ]; then
    _pv_v=$(tr -d '\n\r\t ' < "$WORK/previous/.aiwerkstatt-version" 2>/dev/null)
  fi
  printf '%s' "$_pv_v" | grep -Eq '^[0-9A-Za-z._+-]+$' || return 0
  [ "$_pv_v" != "$_pv_cur" ] && printf '%s\n' "$_pv_v"
  return 0
}

if [ "$MODE" = previous ]; then
  previous_version
  exit 0
fi

go_back_names() {  # go_back_names: top-level names of the previous tree that may be moved (never protected)
  for _gn_n in $(ls -A "$WORK/previous" 2>/dev/null); do
    case "$_gn_n" in ""|.|..|*/*|.aiwerkstatt-version) continue ;; esac
    is_protected "$_gn_n" || printf '%s\n' "$_gn_n"
  done
}

go_back_fail() {  # go_back_fail <reason>: put the version from before the attempt back
  say "ROLLBACK to $GB_CUR: $1" >&2
  _gf_ok=1
  # shellcheck disable=SC2046
  remove_services "$CHECK/target-compose.yml" $(minus "$(minus "$GB_TGTSVC" "$GB_CURSVC")" "$KEEP")
  if [ -d .git ]; then
    if [ "$GB_BRANCH" = "HEAD" ]; then git checkout -q -f --detach "$GB_CURC" >/dev/null 2>&1 || _gf_ok=0
    else git reset -q --hard "$GB_CURC" >/dev/null 2>&1 || git checkout -q -f "$GB_CURC" >/dev/null 2>&1 || _gf_ok=0; fi
  else
    # what came from .update/previous goes back there, the running files come back from .update/backup
    while IFS= read -r _gf_n; do
      [ -n "$_gf_n" ] && { mv "$PROJECT/$_gf_n" "$WORK/previous/$_gf_n" || _gf_ok=0; }
    done < "$WORK/moved-in"
    for _gf_p in "$GB_BACKUP"/* "$GB_BACKUP"/.[!.]* "$GB_BACKUP"/..?*; do
      [ -e "$_gf_p" ] || [ -L "$_gf_p" ] || continue
      _gf_n=${_gf_p##*/}
      [ "$_gf_n" = ".aiwerkstatt-version" ] && continue
      mv "$_gf_p" "$PROJECT/$_gf_n" || _gf_ok=0
    done
  fi
  if [ "$_gf_ok" = 1 ] && deploy; then say "rolled back, version $GB_CUR restored" >&2; result 10 "rolled back to $GB_CUR: $1"
  else say "rollback incomplete — run: docker compose up -d --build (files of the run before are in .update/backup)" >&2
       result 11 "rollback incomplete after: $1"; exit 11; fi
  exit 10
}

mkdir -p "$WORK" || exit 1

printf '%s' "$REPO" | grep -Eq '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$' || die "pre-check failed: invalid repository name; nothing changed" 1

# One run at a time. A lock older than two hours is left over from a killed run.
if ! mkdir "$WORK/lock" 2>/dev/null; then
  if [ -n "$(find "$WORK/lock" -maxdepth 0 -mmin +120 2>/dev/null)" ]; then
    rm -rf "$WORK/lock"; mkdir "$WORK/lock" || die "another update is running; nothing changed" 7
  else
    say "another update is running; nothing changed" >&2; exit 7
  fi
fi
trap 'rm -rf "$WORK/lock" "$WORK/stage" "$CHECK"' EXIT
if [ "$MODE" = rollback ]; then result running "going back to the previous version"
else result running "update started"; fi

# ================= --rollback: go back to the previous version =================
if [ "$MODE" = rollback ]; then
  GB_CUR=$(version_in "$PROJECT/pyproject.toml")
  GB_PREV=$(previous_version)
  [ -n "$GB_PREV" ] || die "pre-check failed: nothing to go back to (no previous version, or it is the running one); nothing changed" 5
  rm -rf "$CHECK" && mkdir -p "$CHECK" || die "pre-check failed: cannot create the check folder; nothing changed" 1
  cp "$PROJECT/docker-compose.yml" "$CHECK/cur-compose.yml" 2>/dev/null \
    || die "pre-check failed: this install has no docker-compose.yml; nothing changed" 8
  GB_CURSVC=$(active_services "$CHECK/cur-compose.yml")
  GB_BRANCH=""; GB_CURC=""; GB_BACKUP="$WORK/backup"
  if [ -d .git ]; then
    git_trust
    if [ -n "$(git status --porcelain --untracked-files=no -- docker-compose.yml)" ]; then
      die "pre-check failed: docker-compose.yml was changed in this checkout. Move your changes into docker-compose.override.yml and restore the file with: git checkout -- docker-compose.yml; nothing changed" 2
    fi
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
      die "pre-check failed: local changes in tracked files; nothing changed" 2
    fi
    GB_TARGET=$(git rev-parse "refs/aiwerkstatt/pre-update^{commit}") \
      || die "pre-check failed: the recorded previous state is gone; nothing changed" 5
    GB_CURC=$(git rev-parse HEAD)
    GB_BRANCH=$(git rev-parse --abbrev-ref HEAD)
    git show "$GB_TARGET:docker-compose.yml" > "$CHECK/target-compose.yml" 2>/dev/null \
      || die "pre-check failed: the previous version has no docker-compose.yml; nothing changed" 8
  else
    GB_SHIPPED=$(cat "$WORK/compose.sha256" 2>/dev/null || true)
    if [ -n "$GB_SHIPPED" ] && [ "$GB_SHIPPED" != "$(sha_of "$PROJECT/docker-compose.yml")" ]; then
      die "pre-check failed: docker-compose.yml was changed in this install. Move your changes into docker-compose.override.yml and put the original file back; nothing changed" 8
    fi
    [ -f "$WORK/previous/docker-compose.yml" ] \
      || die "pre-check failed: the previous version is incomplete (no docker-compose.yml); nothing changed" 5
    cp "$WORK/previous/docker-compose.yml" "$CHECK/target-compose.yml" \
      || die "pre-check failed: cannot read the previous docker-compose.yml; nothing changed" 1
  fi
  # the old compose file must work with this install's .env and override, like a new one does
  if ! GB_OUT=$(compose_file "$CHECK/target-compose.yml" config -q 2>&1); then
    die "pre-check failed: the previous docker-compose.yml does not work with this install's .env / docker-compose.override.yml: $(printf '%s' "$GB_OUT" | tr '\n' ' ' | cut -c1-400); nothing changed" 8
  fi
  GB_TGTSVC=$(active_services "$CHECK/target-compose.yml")
  say "going back $GB_CUR -> $GB_PREV"

  # ---- swap ----
  if [ -d .git ]; then
    if [ "$GB_BRANCH" = "HEAD" ]; then git checkout -q --detach "$GB_TARGET" || go_back_fail "checkout failed"
    else git reset -q --hard "$GB_TARGET" || go_back_fail "reset failed"; fi
  else
    GB_PNAMES=$(go_back_names)
    GB_ONAMES=$(cat "$WORK/manifest" 2>/dev/null || true)
    rm -rf "$GB_BACKUP"
    mkdir -p "$GB_BACKUP" || die "pre-check failed: cannot create the backup folder; nothing changed" 1
    echo "$GB_CUR" > "$GB_BACKUP/.aiwerkstatt-version"
    : > "$WORK/moved-in"
    for _gb_n in $(printf '%s\n%s\n' "$GB_PNAMES" "$GB_ONAMES" | sort -u); do
      case "$_gb_n" in ""|.|..|*/*|.aiwerkstatt-version) continue ;; esac
      is_protected "$_gb_n" && continue
      if [ -e "$PROJECT/$_gb_n" ] || [ -L "$PROJECT/$_gb_n" ]; then
        mv "$PROJECT/$_gb_n" "$GB_BACKUP/$_gb_n" || go_back_fail "could not move $_gb_n aside"
      fi
    done
    for _gb_n in $GB_PNAMES; do
      mv "$WORK/previous/$_gb_n" "$PROJECT/$_gb_n" || go_back_fail "could not move $_gb_n in"
      echo "$_gb_n" >> "$WORK/moved-in"
    done
  fi
  deploy || go_back_fail "build or recreate failed"

  # ---- verify ----
  healthy "$GB_PREV" || go_back_fail "the previous version did not answer on the health URL"
  # services the old version does not know are removed now (the current compose file names them)
  GB_GONE=$(minus "$(minus "$GB_CURSVC" "$GB_TGTSVC")" "$KEEP")
  # shellcheck disable=SC2086
  [ -n "$GB_GONE" ] && remove_services "$CHECK/cur-compose.yml" $GB_GONE
  # no further "previous" after going back
  if [ -d .git ]; then
    git update-ref -d refs/aiwerkstatt/pre-update
    rm -f .git/aiwerkstatt-update-previous
  else
    printf '%s\n' "$GB_PNAMES" | grep . > "$WORK/manifest"
    rm -rf "$WORK/previous" "$WORK/moved-in"
  fi
  sha_of "$PROJECT/docker-compose.yml" > "$WORK/compose.sha256"
  GB_NOTE=$(followup)
  say "done, now running $GB_PREV$GB_NOTE"; result 0 "went back $GB_CUR -> $GB_PREV$GB_NOTE"
  exit 0
fi

say "starting self-update"

# ---- 1. pre-check: which release, and is it newer? ----
fetch "$API" "$WORK/latest.json" || die "pre-check failed: release information not reachable; nothing changed" 3
TAG=$(tr -d '\n\r' < "$WORK/latest.json" | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)
printf '%s' "$TAG" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$' \
  || die "pre-check failed: the latest release has no valid version tag; nothing changed" 5
NEWV="${TAG#v}"
OLDV=$(version_in "$PROJECT/pyproject.toml")
if [ "$NEWV" = "$OLDV" ]; then
  say "already up to date ($OLDV); nothing changed"; result 0 "already up to date ($OLDV)"; exit 0
fi
if [ -n "$OLDV" ] && ! newer "$NEWV" "$OLDV"; then
  die "pre-check failed: released version $NEWV is not newer than $OLDV; nothing changed" 5
fi
rm -rf "$CHECK" && mkdir -p "$CHECK" || die "pre-check failed: cannot create the check folder; nothing changed" 1
cp "$PROJECT/docker-compose.yml" "$CHECK/old-compose.yml" 2>/dev/null \
  || die "pre-check failed: this install has no docker-compose.yml; nothing changed" 8
OLD_SERVICES=$(active_services "$CHECK/old-compose.yml")

if [ -d .git ]; then
  # ================= git checkout: go to the release tag =================
  # The mounted project dir is owned by the host user; allow git to operate on it.
  git config --global --add safe.directory "$PROJECT" 2>/dev/null || true
  if [ -n "$(git status --porcelain --untracked-files=no -- docker-compose.yml)" ]; then
    die "pre-check failed: docker-compose.yml was changed in this checkout. Move your changes into docker-compose.override.yml (kept and merged on every update) and restore the file with: git checkout -- docker-compose.yml; nothing changed" 2
  fi
  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    die "pre-check failed: local changes in tracked files; nothing changed" 2
  fi
  git fetch --no-tags "$REMOTE" "+refs/tags/$TAG:refs/aiwerkstatt/release" \
    || die "pre-check failed: tag $TAG not reachable on the remote; nothing changed" 3
  TARGET=$(git rev-parse "refs/aiwerkstatt/release^{commit}") \
    || die "pre-check failed: tag $TAG does not name a commit; nothing changed" 5
  PREV=$(git rev-parse HEAD)
  [ "$(version_of "$TARGET")" = "$NEWV" ] \
    || die "pre-check failed: the version inside $TAG is not $NEWV; nothing changed" 5
  [ "$TARGET" != "$PREV" ] || { say "already on $TAG; nothing changed"; result 0 "already on $TAG"; exit 0; }
  git merge-base --is-ancestor "$PREV" "$TARGET" \
    || die "pre-check failed: $TAG is not a fast-forward of this checkout (local commits?); nothing changed" 4
  git show "$TARGET:docker-compose.yml" > "$CHECK/new-compose.yml" 2>/dev/null \
    || die "pre-check failed: $TAG has no docker-compose.yml; nothing changed" 8
  compose_check "$CHECK/new-compose.yml"
  NEW_SERVICES=$(active_services "$CHECK/new-compose.yml")
  BRANCH=$(git rev-parse --abbrev-ref HEAD)
  say "update $OLDV -> $NEWV ($PREV -> $TAG $TARGET)"

  # ---- 2. backup ----
  git update-ref refs/aiwerkstatt/pre-update "$PREV"
  echo "$PREV" > .git/aiwerkstatt-update-previous

  rollback() {
    say "ROLLBACK to $OLDV ($PREV): $1" >&2
    # shellcheck disable=SC2046
    remove_services "$CHECK/new-compose.yml" $(minus "$(minus "$NEW_SERVICES" "$OLD_SERVICES")" "$KEEP")
    if [ "$BRANCH" = "HEAD" ]; then git checkout -q -f --detach "$PREV" >/dev/null 2>&1
    else git reset -q --hard "$PREV" >/dev/null 2>&1 || git checkout -q -f "$PREV" >/dev/null 2>&1; fi
    if deploy; then say "rolled back, old version $OLDV restored" >&2; result 10 "rolled back to $OLDV: $1"
    else say "rollback rebuild failed — old source is restored, run: docker compose up -d --build" >&2
         result 11 "rollback rebuild failed after: $1"; exit 11; fi
    exit 10
  }

  # ---- 3. swap ----
  if [ "$BRANCH" = "HEAD" ]; then
    say "git checkout --detach $TAG"
    git checkout -q --detach "$TARGET" || rollback "checkout failed"
  else
    say "git merge --ff-only $TAG"
    git merge -q --ff-only "$TARGET" || rollback "fast-forward failed"
  fi
  deploy || rollback "build or recreate failed"

  # ---- 4. verify ----
  healthy "$NEWV" || rollback "new version did not answer on the health URL"
  finish "$OLD_SERVICES" "$NEW_SERVICES" "$CHECK/old-compose.yml"
fi

# ================= release zip / archive install (no .git) =================
ARCHIVE="aiwerkstatt-$NEWV.tar.gz"
STAGE="$WORK/stage"
rm -rf "$STAGE" && mkdir -p "$STAGE/x" || die "pre-check failed: cannot create the stage folder; nothing changed" 1
fetch "$DOWNLOAD_BASE/$TAG/$ARCHIVE.sha256" "$STAGE/$ARCHIVE.sha256" \
  || die "pre-check failed: release $TAG publishes no checksum file; nothing changed (update by hand, see README)" 6
WANT=$(awk 'NR==1 {print tolower($1)}' "$STAGE/$ARCHIVE.sha256")
printf '%s' "$WANT" | grep -Eq '^[0-9a-f]{64}$' || die "pre-check failed: the checksum file is not readable; nothing changed" 6
fetch "$DOWNLOAD_BASE/$TAG/$ARCHIVE" "$STAGE/$ARCHIVE" || die "pre-check failed: download of $ARCHIVE failed; nothing changed" 3
GOT=$(sha_of "$STAGE/$ARCHIVE")
[ "$GOT" = "$WANT" ] || die "pre-check failed: checksum mismatch for $ARCHIVE; nothing changed" 6
# Every entry must live below aiwerkstatt-<v>/ — no absolute paths, no "..".
tar tzf "$STAGE/$ARCHIVE" > "$STAGE/list" 2>/dev/null || die "pre-check failed: the archive cannot be read; nothing changed" 6
if grep -Ev "^aiwerkstatt-$NEWV(/|$)" "$STAGE/list" | grep -q . || grep -Eq '(^|/)\.\.(/|$)' "$STAGE/list"; then
  die "pre-check failed: the archive contains paths outside aiwerkstatt-$NEWV/; nothing changed" 6
fi
tar xzf "$STAGE/$ARCHIVE" -C "$STAGE/x" || die "pre-check failed: the archive cannot be unpacked; nothing changed" 6
TREE="$STAGE/x/aiwerkstatt-$NEWV"
[ -f "$TREE/docker-compose.yml" ] && [ -f "$TREE/scripts/self-update.sh" ] \
  || die "pre-check failed: the archive is incomplete; nothing changed" 6
[ "$(version_in "$TREE/pyproject.toml")" = "$NEWV" ] \
  || die "pre-check failed: the version inside $ARCHIVE is not $NEWV; nothing changed" 5

# Was docker-compose.yml edited in place? Compare with what the running release shipped: the
# checksum recorded by the last update, or (first update of this install) the running
# release's own archive. Unknown (no archive reachable) = go on; the old file stays in
# .update/previous and the result says so.
CUR=$(sha_of "$PROJECT/docker-compose.yml")
SHIPPED=""
if [ -f "$WORK/compose.sha256" ]; then
  SHIPPED=$(cat "$WORK/compose.sha256")
elif [ -n "$OLDV" ] && mkdir -p "$STAGE/old" \
     && fetch "$DOWNLOAD_BASE/v$OLDV/aiwerkstatt-$OLDV.tar.gz" "$STAGE/old/a.tgz" \
     && tar xzf "$STAGE/old/a.tgz" -C "$STAGE/old" "aiwerkstatt-$OLDV/docker-compose.yml" 2>/dev/null; then
  SHIPPED=$(sha_of "$STAGE/old/aiwerkstatt-$OLDV/docker-compose.yml")
fi
if [ -n "$SHIPPED" ] && [ "$SHIPPED" != "$CUR" ]; then
  die "pre-check failed: docker-compose.yml was changed in this install. Move your changes into docker-compose.override.yml (kept and merged on every update) and put the original file back; nothing changed" 8
fi
[ -z "$SHIPPED" ] && COMPOSE_NOTE="; the previous docker-compose.yml is kept in .update/previous"
cp "$TREE/docker-compose.yml" "$CHECK/new-compose.yml"
compose_check "$CHECK/new-compose.yml"
NEW_SERVICES=$(active_services "$CHECK/new-compose.yml")
# New files belong to the owner of the install folder, not to the updater's root.
OWNER=$(stat -c '%u:%g' "$PROJECT" 2>/dev/null) && chown -R "$OWNER" "$TREE" 2>/dev/null
say "update $OLDV -> $NEWV (archive $ARCHIVE, sha256 $GOT)"

# Names to take out: everything the new release brings plus what the last archive update
# installed (so files dropped by a release disappear). Top-level names only, never protected.
NEW_NAMES=$(ls -A "$TREE")
OLD_NAMES=$(cat "$WORK/manifest" 2>/dev/null || true)

# ---- 2. backup: the replaced files are moved aside (same disk, nothing is copied) ----
BACKUP="$WORK/backup"
rm -rf "$BACKUP"
mkdir -p "$BACKUP" || die "pre-check failed: cannot create the backup folder; nothing changed" 1
echo "$OLDV" > "$BACKUP/.aiwerkstatt-version"
: > "$WORK/moved-in"

rollback() {
  say "ROLLBACK to $OLDV: $1" >&2
  ok=1
  # shellcheck disable=SC2046
  remove_services "$CHECK/new-compose.yml" $(minus "$(minus "$NEW_SERVICES" "$OLD_SERVICES")" "$KEEP")
  while IFS= read -r n; do [ -n "$n" ] && rm -rf "${PROJECT:?}/$n"; done < "$WORK/moved-in"
  for p in "$BACKUP"/* "$BACKUP"/.[!.]* "$BACKUP"/..?*; do
    [ -e "$p" ] || [ -L "$p" ] || continue
    n=${p##*/}
    [ "$n" = ".aiwerkstatt-version" ] && continue
    mv "$p" "$PROJECT/$n" || ok=0
  done
  if [ "$ok" = 1 ] && deploy; then say "rolled back, old version $OLDV restored" >&2; result 10 "rolled back to $OLDV: $1"
  else say "rollback incomplete — old files are in .update/backup, run: docker compose up -d --build" >&2
       result 11 "rollback incomplete after: $1"; exit 11; fi
  exit 10
}

# ---- 3. swap ----
for n in $(printf '%s\n%s\n' "$NEW_NAMES" "$OLD_NAMES" | sort -u); do
  case "$n" in ""|.|..|*/*) continue ;; esac
  is_protected "$n" && continue
  if [ -e "$PROJECT/$n" ] || [ -L "$PROJECT/$n" ]; then
    mv "$PROJECT/$n" "$BACKUP/$n" || rollback "could not move $n aside"
  fi
done
for n in $NEW_NAMES; do
  is_protected "$n" && continue
  mv "$TREE/$n" "$PROJECT/$n" || rollback "could not move $n in"
  echo "$n" >> "$WORK/moved-in"
done
deploy || rollback "build or recreate failed"

# ---- 4. verify ----
healthy "$NEWV" || rollback "new version did not answer on the health URL"
for n in $NEW_NAMES; do is_protected "$n" || echo "$n"; done > "$WORK/manifest"
rm -rf "$WORK/previous" && mv "$BACKUP" "$WORK/previous"
rm -rf "$STAGE" "$WORK/moved-in"
finish "$OLD_SERVICES" "$NEW_SERVICES" "$CHECK/old-compose.yml"
