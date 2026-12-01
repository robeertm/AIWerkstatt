#!/bin/sh
# Fixed executor of the update watch (docs/update-watch.md). Runs inside the updater sidecar, started by
# the firm worker with `docker exec` exactly like the one-click updater. It can do two things and nothing
# else, for ONE service of ONE compose project the operator opted in and mounted read-only:
#
#   apply    <run-id> <workdir> <project> <service> <config-files> <repo> <tag> <digest> <old-image-id>
#            pull exactly <repo>@<digest> (the matured candidate), tag it as <repo>:<tag>, recreate the service
#            with --pull never. If the recreate fails, the old image gets the tag back and the service is
#            recreated again (code recreate_failed, or restore_failed when even that fails).
#   rollback <run-id> <workdir> <project> <service> <config-files> <repo> <tag> <old-image-id>
#            give the tag back to the old image (kept by its id) and recreate the service.
#
# <config-files> is the comma-separated list compose itself recorded in the container label
# com.docker.compose.project.config_files. Every path must be visible here at the SAME absolute path as on
# the host (mount the project folder read-only into the updater at its host path), otherwise relative
# bind mounts of that project would resolve wrongly; a missing file ends with not_mounted, nothing changed.
#
# The result goes to $WATCH_WORK/<run-id>.result as "<code> <epoch> <message>" (codes: running, ok, busy,
# invalid, not_mounted, pull_failed, tag_failed, recreate_failed, restore_failed, rollback_impossible,
# rollback_failed). Every argument is checked against a strict pattern before anything runs; no argument
# ever reaches a shell unquoted except the validated config file list (no spaces possible).
set -u
WORK="${WATCH_WORK:-/project/.update/watch}"
DOCKER="${DOCKER_BIN:-docker}"
SELF_UPDATE_LOCK="${WATCH_SELF_UPDATE_LOCK:-$(dirname "$WORK")/lock}"

ACTION="${1:-}"
RUN_ID="${2:-}"
mkdir -p "$WORK" || exit 1

say() { echo "[watch-apply] $(date -u +%FT%TZ) $*"; }
result() {
  [ -n "$RID_OK" ] || return 0
  printf '%s %s %s\n' "$1" "$(date +%s)" "$2" > "$WORK/$RUN_ID.result.tmp" && mv -f "$WORK/$RUN_ID.result.tmp" "$WORK/$RUN_ID.result"
}
die() { say "$2" >&2; result "$1" "$2"; exit 1; }
matches() { printf '%s' "$1" | grep -Eq "$2"; }

RID_OK=""
matches "$RUN_ID" '^[a-z0-9]{8,32}$' && RID_OK=1
[ -n "$RID_OK" ] || { say "invalid run id" >&2; exit 2; }

case "$ACTION" in
  apply)    [ "$#" -eq 10 ] || die invalid "apply needs 8 arguments after the run id" ;;
  rollback) [ "$#" -eq 9 ]  || die invalid "rollback needs 7 arguments after the run id" ;;
  *)        die invalid "unknown action" ;;
esac

W="$3"; P="$4"; S="$5"; CFG="$6"; REPO="$7"; TAG="$8"
if [ "$ACTION" = apply ]; then DIGEST="$9"; OLD="${10}"; else DIGEST=""; OLD="$9"; fi

path_ok() { matches "$1" '^/[A-Za-z0-9._/@+-]*$' && case "$1" in *..*) false ;; *) true ;; esac; }
path_ok "$W" || die invalid "invalid working directory"
matches "$P" '^[a-z0-9][a-z0-9_-]{0,62}$' || die invalid "invalid compose project name"
matches "$S" '^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$' || die invalid "invalid service name"
matches "$REPO" '^[A-Za-z0-9][A-Za-z0-9._/:-]{0,250}$' || die invalid "invalid image repository"
matches "$TAG" '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$' || die invalid "invalid tag"
matches "$OLD" '^sha256:[0-9a-f]{64}$' || die invalid "invalid old image id"
[ -z "$DIGEST" ] || matches "$DIGEST" '^sha256:[0-9a-f]{64}$' || die invalid "invalid digest"
matches "$CFG" '^/[A-Za-z0-9._/@+,-]*$' || die invalid "invalid config file list"

FILES=""
OLDIFS="$IFS"; IFS=","
for f in $CFG; do
  IFS="$OLDIFS"
  path_ok "$f" || die invalid "invalid config file path"
  [ -f "$f" ] || die not_mounted "compose file $f is not visible in the updater; mount the project read-only at its host path"
  FILES="$FILES -f $f"
  IFS=","
done
IFS="$OLDIFS"
[ -n "$FILES" ] || die invalid "no compose file"
[ -d "$W" ] || die not_mounted "working directory $W is not visible in the updater"

# One executor run at a time, and never while the one-click updater works.
[ -e "$SELF_UPDATE_LOCK" ] && die busy "the AIWerkstatt updater is running"
if ! mkdir "$WORK/lock" 2>/dev/null; then
  if [ -n "$(find "$WORK/lock" -maxdepth 0 -mmin +60 2>/dev/null)" ]; then
    rm -rf "$WORK/lock"; mkdir "$WORK/lock" || die busy "another update watch run is active"
  else
    die busy "another update watch run is active"
  fi
fi
trap 'rm -rf "$WORK/lock"' EXIT
result running "$ACTION started"

recreate() {
  # shellcheck disable=SC2086  # FILES holds validated "-f <path>" pairs without spaces
  "$DOCKER" compose -p "$P" --project-directory "$W" $FILES up -d --no-deps --force-recreate --pull never "$S"
}

if [ "$ACTION" = apply ]; then
  say "pull $REPO@$DIGEST"
  "$DOCKER" pull "$REPO@$DIGEST" || die pull_failed "pull of $REPO@$DIGEST failed; nothing changed"
  "$DOCKER" tag "$REPO@$DIGEST" "$REPO:$TAG" || die tag_failed "could not tag the new image; nothing changed"
  say "recreate $P/$S"
  if ! recreate; then
    if "$DOCKER" tag "$OLD" "$REPO:$TAG" && recreate; then
      die recreate_failed "recreating $P/$S failed; the previous image runs again"
    fi
    die restore_failed "recreating $P/$S failed and the previous image could not be started again"
  fi
  result ok "$P/$S runs $REPO@$DIGEST"
  exit 0
fi

"$DOCKER" image inspect "$OLD" >/dev/null 2>&1 || die rollback_impossible "the previous image $OLD is gone"
"$DOCKER" tag "$OLD" "$REPO:$TAG" || die rollback_failed "could not give the tag back to the previous image"
say "recreate $P/$S on the previous image"
recreate || die rollback_failed "recreating $P/$S on the previous image failed"
result ok "$P/$S runs the previous image again"
exit 0
