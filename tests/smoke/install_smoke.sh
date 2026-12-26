#!/usr/bin/env bash
# First-install smoke test: follows the README quickstart in a fresh throw-away container.
#
#   tests/smoke/install_smoke.sh [--keep]
#
# Steps (each prints OK / FINDING):
#   1. README vs. reality: documented port, launchers, compose file, `docker compose config`.
#   2. Build the web image from the checkout exactly as `docker compose up --build` does (Dockerfile).
#   3. Start it (label wk.wegwerf=1, random loopback port, empty data volume = first run).
#   4. Health: GET /api/health -> ok, version equals the version of the checkout, secrets store ok.
#   5. First run: /api/me says first_run, default admin signs in, sets a PIN, new PIN works, old one is refused.
#   6. Create a project with the zero-key demo provider and read it back.
#   7. Clean up container, volume and image (unless --keep).
# Exit 0 = every check passed; 1 = at least one FINDING (README and reality differ). Needs docker, curl, python3.
set -u
KEEP=0; [ "${1:-}" = "--keep" ] && KEEP=1
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TS="$(date +%s)-$$"
NAME="probe-aiwerkstatt-smoke-$TS"
IMG="aiwerkstatt-smoke:$TS"
VOL="$NAME-data"
JAR="$(mktemp -d)/jar"
FINDINGS=0
ok()      { echo "OK      $*"; }
finding() { echo "FINDING $*"; FINDINGS=$((FINDINGS+1)); }
cleanup() {
  [ "$KEEP" = 1 ] && { echo "kept: container $NAME, image $IMG, volume $VOL"; return; }
  docker rm -f "$NAME" >/dev/null 2>&1
  docker volume rm "$VOL" >/dev/null 2>&1
  docker rmi "$IMG" >/dev/null 2>&1
  rm -rf "$(dirname "$JAR")"
}
trap cleanup EXIT
jget() { python3 -c 'import sys,json
d=json.load(sys.stdin)
for k in sys.argv[1].split("."): d=d.get(k) if isinstance(d,dict) else None
print("" if d is None else d)' "$1"; }
api() { # method path [json]  -> body in $BODY, http status in $STATUS (no subshell, so both stay set)
  local out; out="$(curl -sS -m 20 -b "$JAR" -c "$JAR" -X "$1" -H 'Content-Type: application/json' \
      ${3:+-d "$3"} -w '\n%{http_code}' "http://127.0.0.1:$PORT$2" 2>&1)"
  STATUS="${out##*$'\n'}"; BODY="${out%$'\n'*}"
}

# 1 ── README vs. reality
cd "$ROOT" || exit 1
grep -q 'localhost:8095' README.md && ok "README names http://localhost:8095" || finding "README does not name localhost:8095"
grep -Eq '8095\}?:8095' docker-compose.yml && ok "compose publishes 8095" || finding "compose does not publish 8095 (README says 8095)"
for f in AIWerkstatt.command AIWerkstatt.bat AIWerkstatt.sh; do
  grep -q "$f" README.md || finding "README does not mention launcher $f"
  [ -f "$f" ] && ok "launcher $f exists" || finding "launcher $f missing (README promises it)"
done
if [ -d .git ] || git rev-parse --git-dir >/dev/null 2>&1; then
  git ls-files -s AIWerkstatt.sh AIWerkstatt.command | grep -q '^100644' && finding "a launcher is not executable in git (README: ./AIWerkstatt.sh)" || ok "launchers are executable in git"
fi
if docker compose version >/dev/null 2>&1; then
  docker compose -f docker-compose.yml config -q >/dev/null 2>&1 && ok "docker compose config is valid" || finding "docker compose config fails"
fi
README_ADMIN="$(grep -n 'AIWERKSTATT_ADMIN_PIN' .env.example | head -1 | cut -d= -f2)"

# 2 ── build as the install does
echo "building web image (first build takes minutes)…"
if docker build -q -t "$IMG" --label wk.wegwerf=1 . >/dev/null; then ok "image builds from Dockerfile"; else finding "image build failed"; exit 1; fi

# 3 ── start fresh
docker volume create --label wk.wegwerf=1 "$VOL" >/dev/null
RUN=(docker run -d --label wk.wegwerf=1 --name "$NAME" -p 127.0.0.1::8095 -v "$VOL:/data" -e AIWERKSTATT_DATA=/data)
# --cpus is not supported by every kernel (some NAS builds): try with, fall back without
"${RUN[@]}" --cpus 2 "$IMG" >/dev/null 2>&1 || { docker rm -f "$NAME" >/dev/null 2>&1; "${RUN[@]}" "$IMG" >/dev/null; } \
  || { finding "container did not start"; exit 1; }
PORT="$(docker port "$NAME" 8095/tcp | head -1 | sed 's/.*://')"

# 4 ── health
STATUS=""
for _ in $(seq 1 60); do api GET /api/health; [ "$STATUS" = 200 ] && break; sleep 2; done
H="$BODY"
if [ "$STATUS" = 200 ] && [ "$(echo "$H" | jget ok)" = "True" ]; then ok "/api/health answers ok"; else finding "/api/health not ok (HTTP ${STATUS:-none})"; docker logs --tail 20 "$NAME" 2>&1 | sed 's/^/        /'; exit 1; fi
WANT="$(sed -n 's/^version *= *"\([^"]*\)".*/\1/p' pyproject.toml | head -1)"
GOT="$(echo "$H" | jget version)"
[ -n "$WANT" ] && [ "$GOT" = "$WANT" ] && ok "version $GOT matches the checkout" || finding "version reported '$GOT', checkout says '${WANT:-?}'"
[ "$(echo "$H" | jget secrets.ok)" = "True" ] && ok "secret store ok" || finding "secret store not ok: $(echo "$H" | jget secrets.reason)"
STATE="$(docker inspect -f '{{.State.Health.Status}}' "$NAME" 2>/dev/null)"
for _ in $(seq 1 20); do [ "$STATE" = healthy ] && break; sleep 5; STATE="$(docker inspect -f '{{.State.Health.Status}}' "$NAME" 2>/dev/null)"; done
[ "$STATE" = healthy ] && ok "container HEALTHCHECK is healthy" || finding "container health is '$STATE'"

# 5 ── first run and sign-in
api GET /api/me; M="$BODY"
[ "$(echo "$M" | jget first_run)" = "True" ] && ok "fresh data folder reports first_run" || finding "first_run not set on an empty data folder"
ADMIN="$(echo "$M" | python3 -c 'import sys,json; u=json.load(sys.stdin).get("users") or []; print(u[0]["name"] if u else "")')"
[ -n "$ADMIN" ] && ok "default admin exists" || finding "no admin account after first start"
api POST /api/login "{\"name\":\"$ADMIN\",\"pin\":\"${README_ADMIN:-1234}\"}" >/dev/null
[ "$STATUS" = 200 ] && ok "default admin signs in" || finding "default admin cannot sign in (HTTP $STATUS)"
NEWPIN="$(python3 -c 'import secrets; print("".join(secrets.choice("0123456789") for _ in range(8)))')"
api POST /api/me/pin "{\"pin\":\"$NEWPIN\"}" >/dev/null
[ "$STATUS" = 200 ] && ok "PIN can be changed" || finding "PIN change failed (HTTP $STATUS)"
api POST /api/logout >/dev/null
api POST /api/login "{\"name\":\"$ADMIN\",\"pin\":\"${README_ADMIN:-1234}\"}" >/dev/null
[ "$STATUS" = 401 ] && ok "old PIN is refused" || finding "old PIN still accepted (HTTP $STATUS)"
api POST /api/login "{\"name\":\"$ADMIN\",\"pin\":\"$NEWPIN\"}" >/dev/null
[ "$STATUS" = 200 ] && ok "new PIN signs in" || finding "new PIN does not sign in (HTTP $STATUS)"
api GET /api/me; M="$BODY"
[ "$(echo "$M" | jget logged_in)" = "True" ] && ok "session is kept" || finding "session lost after sign-in"

# 6 ── first project (zero-key demo provider)
api POST /api/projects '{"name":"Smoke project","provider":"demo"}'; P="$BODY"
[ "$STATUS" = 201 ] && ok "project created with the demo provider" || finding "project creation failed (HTTP $STATUS): $(echo "$P" | head -c 200)"
api GET /api/projects; L="$BODY"
[ "$(echo "$L" | python3 -c 'import sys,json; print(sum(1 for p in json.load(sys.stdin).get("projects",[]) if p.get("name")=="Smoke project"))')" = 1 ] \
  && ok "project is listed" || finding "created project not in the list"

echo "---"
if [ "$FINDINGS" = 0 ]; then echo "SMOKE GREEN"; exit 0; fi
echo "SMOKE RED: $FINDINGS finding(s)"; exit 1
