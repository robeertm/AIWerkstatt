#!/bin/sh
# AIWerkstatt gate, protocol 1 (docs/remote-machines.md).
#
# Installed by the AIWerkstatt setup file. The key of the paired AIWerkstatt can only start this script (forced command
# in ~/.ssh/authorized_keys). It allows at most the level and the folders written in gate.conf next to it, whatever
# AIWerkstatt asks for. Requests arrive in SSH_ORIGINAL_COMMAND as:  aiw1 <op> <base64 argument>...
# ("=" stands for an empty argument). Run the setup file again to change the level or the folders; do not edit by hand.
#
# Exit codes: 0 done, 64 bad request, 66 not found, 77 refused (stderr starts with "aiw-gate: refused:"),
# anything else is the exit code of git or of the command.
set -u
umask 077
NL='
'
GATE_DIR=$(cd -P -- "$(dirname -- "$0")" 2>/dev/null && pwd) || { echo "aiw-gate: refused: no gate folder" >&2; exit 77; }
CONF="$GATE_DIR/gate.conf"
LOG="$GATE_DIR/gate.log"
NOHOOKS="$GATE_DIR/no-hooks"
HOME_R=$(cd -P -- "${HOME:-/nonexistent}" 2>/dev/null && pwd) || HOME_R=""
LEVEL=""
ROOTS=""
MID=""
READ_MAX=52428800

refuse() { echo "aiw-gate: refused: $*" >&2; log_line "refused" "$OP"; exit 77; }
bad() { echo "aiw-gate: bad request: $*" >&2; log_line "bad" "$OP"; exit 64; }
log_line() {
    [ -n "$GATE_DIR" ] || return 0
    if [ -f "$LOG" ] && [ "$(wc -c < "$LOG" | tr -d ' ')" -gt 1048576 ]; then mv -f "$LOG" "$LOG.1" 2>/dev/null; fi
    printf '%s %s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null)" "$1" "$2" >> "$LOG" 2>/dev/null
    return 0
}

OP="-"
[ -f "$CONF" ] || refuse "gate.conf is missing"
while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
        level=read|level=folders|level=full) LEVEL=${line#level=} ;;
        root=/*) ROOTS="$ROOTS${line#root=}$NL" ;;
        id=*) MID=${line#id=} ;;
    esac
done < "$CONF"
[ -n "$LEVEL" ] || refuse "gate.conf names no level"

rank() { case "$1" in read) echo 1 ;; folders) echo 2 ;; full) echo 3 ;; *) echo 0 ;; esac; }
need() { [ "$(rank "$LEVEL")" -ge "$(rank "$1")" ] || refuse "this needs access level '$1', the machine allows '$LEVEL'"; }

# A folder must not let the agent change what the system runs by itself (shell start files, autostart, ssh keys).
root_ok() {
    r=$1
    case "$r" in /*) ;; *) return 1 ;; esac
    [ "$r" != "/" ] || return 1
    case "$r" in */.*) return 1 ;; esac
    if [ -n "$HOME_R" ]; then
        [ "$r" != "$HOME_R" ] || return 1
        case "$HOME_R/" in "$r"/*) return 1 ;; esac
        case "$r/" in "$HOME_R/Library/"*) return 1 ;; esac
    fi
    real=$(cd -P -- "$r" 2>/dev/null && pwd) || return 1
    [ "$real" = "$r" ] || return 1
    return 0
}
if [ "$LEVEL" != "full" ]; then
    [ -n "$ROOTS" ] || refuse "gate.conf names no folder"
    printf '%s' "$ROOTS" | while IFS= read -r r; do
        root_ok "$r" || { echo "aiw-gate: refused: folder $r is not allowed (home folder, its parents, hidden or system folders)" >&2; exit 77; }
    done || { log_line refused conf; exit 77; }
fi

b64d() {
    [ "$1" = "=" ] && return 0
    printf '%s' "$1" | base64 -d 2>/dev/null || printf '%s' "$1" | base64 -D 2>/dev/null
}

# --- the request
REQ=${SSH_ORIGINAL_COMMAND:-}
case "$REQ" in *"$NL"*) bad "more than one line" ;; esac
set -f
# shellcheck disable=SC2086
set -- $REQ
set +f
[ "${1:-}" = "aiw1" ] || bad "unknown protocol (AIWerkstatt only talks to this key through its gate)"
shift
OP=${1:-}
[ -n "$OP" ] || bad "no operation"
shift
for tok in "$@"; do
    case "$tok" in *[!A-Za-z0-9+/=]*) bad "arguments must be base64" ;; esac
done
n=$#
i=0
while [ "$i" -lt "$n" ]; do
    a=$(b64d "$1") || bad "an argument is not base64"
    shift
    set -- "$@" "$a"
    i=$((i + 1))
done

# --- paths
expand() {
    p=$1
    case "$p" in "~") p=$HOME ;; "~/"*) p="$HOME/${p#\~/}" ;; esac
    case "$p" in /*) ;; *) bad "paths must be absolute" ;; esac
    case "$p" in *"$NL"*) bad "a path must not contain a line break" ;; esac
    case "/$p/" in */../*) refuse "paths must not contain '..'" ;; esac
    printf '%s' "$p"
}
in_roots() {
    [ "$LEVEL" = "full" ] && return 0
    printf '%s' "$ROOTS" | {
        while IFS= read -r r; do
            [ -n "$r" ] || continue
            case "$1/" in "$r"/*) exit 0 ;; esac
        done
        exit 1
    }
}
is_root() {
    printf '%s' "$ROOTS" | {
        while IFS= read -r r; do
            [ -n "$r" ] || continue
            [ "$1" = "$r" ] && exit 0
            case "$r/" in "$1"/*) exit 0 ;; esac      # a parent of a folder counts as the folder
        done
        exit 1
    }
}
no_git_part() {
    low=$(printf '%s' "$1" | tr 'A-Z' 'a-z')
    case "/$low/" in */.git/*) refuse "nothing named .git may be written" ;; esac
}
# resolve an existing path: symbolic links in the folders are followed (cd -P), a link as the last part is refused
resolve() {
    p=$(expand "$1") || exit $?
    if [ -d "$p" ] && [ ! -L "$p" ]; then
        (cd -P -- "$p" 2>/dev/null && pwd) || refuse "cannot open $p"
        return 0
    fi
    [ -e "$p" ] || [ -L "$p" ] || { echo "aiw-gate: not found: $p" >&2; exit 66; }
    [ ! -L "$p" ] || refuse "a symbolic link as the last part of a path is not followed: $p"
    d=$(cd -P -- "$(dirname -- "$p")" 2>/dev/null && pwd) || refuse "cannot open the folder of $p"
    printf '%s/%s' "${d%/}" "$(basename -- "$p")"
}
# resolve the folder of a path (the last part itself may not exist yet and is never followed)
resolve_parent() {
    p=$(expand "$1") || exit $?
    b=$(basename -- "$p")
    case "$b" in .|..|/) refuse "not a file name: $p" ;; esac
    d=$(cd -P -- "$(dirname -- "$p")" 2>/dev/null && pwd) || { echo "aiw-gate: not found: folder of $p" >&2; exit 66; }
    printf '%s/%s' "${d%/}" "$b"
}
inside() { in_roots "$1" || refuse "outside the allowed folders: $1"; }

stat_line() {
    f=$1
    name=$2
    if [ -L "$f" ]; then t=l; elif [ -d "$f" ]; then t=d; else t=f; fi
    s=$(stat -c '%s %Y' -- "$f" 2>/dev/null || stat -f '%z %m' -- "$f" 2>/dev/null || echo "0 0")
    printf '%s\t%s\t%s\t%s\n' "$t" "${s% *}" "${s#* }" "$name"
}

git_safe() {
    sub=${1:-}
    case "$sub" in ""|-*) refuse "git needs a subcommand first" ;; esac
    case "$sub" in
        status|log|diff|show|blame|ls-files|rev-parse|describe|shortlog) want="read" ;;
        branch|tag|remote)
            want="read"
            shift
            for a in "$@"; do
                case "$a" in -a|-r|-v|-vv|-l|--list|--all|--remotes|--verbose) ;; *) want=folders ;; esac
            done
            set -- "$sub" "$@" ;;
        add|commit|checkout|switch|restore|reset|stash|merge|cherry-pick|revert|fetch|pull|push|clone|init|mv|rm) want=folders ;;
        *) want=full ;;
    esac
    need "$want"
    [ "$LEVEL" = "full" ] && return 0
    shift
    pos=0
    for a in "$@"; do
        case "$a" in
            -c|-C|--git-dir*|--work-tree*|--exec-path*|--upload-pack*|--receive-pack*|--template*|--separate-git-dir*|\
            --output*|--no-index|--ext-diff|--textconv|-F|-F*|--file|--file=*|--pathspec-from-file*|--exec|--exec=*|\
            -x|--config*|--namespace*|--super-prefix*)
                refuse "git option $a is not allowed on this level" ;;
            *::*) refuse "git remote helpers are not allowed on this level" ;;
        esac
        case "$sub:$a" in
            fetch:-u*|pull:-u*|clone:-u*|commit:-t|commit:-t*) refuse "git option $a is not allowed on this level" ;;
        esac
        case "$a" in -*) ;; *) pos=$((pos + 1)); last=$a ;; esac
    done
    if [ "$sub" = "clone" ] || [ "$sub" = "init" ]; then
        min=0
        [ "$sub" = "clone" ] && min=2
        [ "$pos" -ge "$min" ] || refuse "git $sub needs a folder name (relative, inside the task's folder)"
        [ "$pos" -gt 0 ] || return 0
        case "$last" in /*|~*|..|../*|*/..|*/../*) refuse "git $sub: the folder must be relative and stay inside" ;; esac
        no_git_part "$last"
    fi
}

log_line req "$OP"
case "$OP" in
    hello)
        printf 'gate=1\nlevel=%s\nid=%s\nuser=%s\nhome=%s\nos=%s\nhost=%s\n' "$LEVEL" "$MID" "$(id -un 2>/dev/null)" \
            "$HOME_R" "$(uname -s 2>/dev/null)" "$(hostname 2>/dev/null)"
        command -v git >/dev/null 2>&1 && echo "git=yes" || echo "git=no"
        printf '%s' "$ROOTS" | while IFS= read -r r; do [ -n "$r" ] && printf 'root=%s\n' "$r"; done
        exit 0 ;;
    ls)
        need read
        p=$(resolve "${1:-}") || exit $?
        inside "$p"
        if [ -d "$p" ]; then
            count=0
            for f in "$p"/* "$p"/.[!.]* "$p"/..?*; do
                [ -e "$f" ] || [ -L "$f" ] || continue
                b=$(basename -- "$f")
                case "$b" in *"$NL"*) continue ;; esac
                stat_line "$f" "$b"
                count=$((count + 1))
                [ "$count" -lt 2000 ] || { echo "aiw-gate: listing cut at 2000 entries" >&2; break; }
            done
        else
            stat_line "$p" "$(basename -- "$p")"
        fi
        exit 0 ;;
    read)
        need read
        p=$(resolve "${1:-}") || exit $?
        inside "$p"
        [ -f "$p" ] || refuse "not a file: $p"
        max=${2:-1048576}
        case "$max" in ""|*[!0-9]*) bad "the size limit must be a number" ;; esac
        [ "$max" -le "$READ_MAX" ] || max=$READ_MAX
        exec head -c "$max" -- "$p" ;;
    write)
        need folders
        no_git_part "${1:-}"
        p=$(resolve_parent "${1:-}") || exit $?
        inside "$p"
        no_git_part "$p"
        [ ! -L "$p" ] || refuse "a symbolic link is not written through: $p"
        [ ! -d "$p" ] || refuse "a folder is in the way: $p"
        if is_root "$p"; then refuse "the allowed folder itself cannot be replaced"; fi
        cat > "$p" || exit 1
        exit 0 ;;
    mkdir)
        need folders
        p=$(expand "${1:-}") || exit $?
        no_git_part "$p"
        a=$p
        while [ ! -e "$a" ] && [ ! -L "$a" ]; do a=$(dirname -- "$a"); done
        [ ! -L "$a" ] || [ -d "$a" ] || refuse "a symbolic link is in the way: $a"
        ra=$(cd -P -- "$a" 2>/dev/null && pwd) || refuse "not a folder: $a"
        inside "$ra"
        mkdir -p -- "$p" || exit 1
        exit 0 ;;
    rm)
        need folders
        no_git_part "${1:-}"
        p=$(resolve_parent "${1:-}") || exit $?
        inside "$p"
        no_git_part "$p"
        if is_root "$p"; then refuse "the allowed folder itself cannot be deleted"; fi
        [ -e "$p" ] || [ -L "$p" ] || { echo "aiw-gate: not found: $p" >&2; exit 66; }
        rm -rf -- "$p" || exit 1
        exit 0 ;;
    mv)
        need folders
        no_git_part "${1:-}"
        no_git_part "${2:-}"
        s=$(resolve_parent "${1:-}") || exit $?
        d=$(resolve_parent "${2:-}") || exit $?
        inside "$s"
        inside "$d"
        no_git_part "$s"
        no_git_part "$d"
        if is_root "$s" || is_root "$d"; then refuse "the allowed folder itself cannot be moved"; fi
        [ -e "$s" ] || [ -L "$s" ] || { echo "aiw-gate: not found: $s" >&2; exit 66; }
        [ ! -e "$d" ] && [ ! -L "$d" ] || refuse "the target exists already: $d"
        mv -- "$s" "$d" || exit 1
        exit 0 ;;
    git)
        need read
        cwd=$(resolve "${1:-}") || exit $?
        inside "$cwd"
        [ -d "$cwd" ] || refuse "not a folder: $cwd"
        shift
        git_safe "$@"
        command -v git >/dev/null 2>&1 || { echo "aiw-gate: git is not installed on this machine" >&2; exit 66; }
        cd -- "$cwd" || exit 1
        export GIT_TERMINAL_PROMPT=0 GIT_EDITOR=true GIT_SEQUENCE_EDITOR=true GIT_PAGER=cat PAGER=cat
        if [ "$LEVEL" = "full" ]; then
            exec git --no-pager "$@" < /dev/null
        fi
        mkdir -p -- "$NOHOOKS" 2>/dev/null
        exec git --no-pager -c core.hooksPath="$NOHOOKS" -c core.fsmonitor=false -c protocol.file.allow=never \
            -c protocol.ext.allow=never -c core.pager=cat "$@" < /dev/null ;;
    exec)
        need full
        cwd=$(resolve "${1:-}") || exit $?
        [ -d "$cwd" ] || refuse "not a folder: $cwd"
        cmd=${2:-}
        [ -n "$cmd" ] || bad "no command"
        t=${3:-600}
        case "$t" in ""|*[!0-9]*) bad "the time limit must be a number" ;; esac
        cd -- "$cwd" || exit 1
        # not exec: a command killed by a signal must still end with an exit code (ssh turns a signal into 255)
        if command -v timeout >/dev/null 2>&1; then
            timeout "$t" /bin/sh -c "$cmd" < /dev/null
        else
            /bin/sh -c "$cmd" < /dev/null
        fi
        rc=$?
        if [ "$rc" -eq 124 ] || [ "$rc" -eq 143 ]; then echo "aiw-gate: time limit of $t s reached" >&2; fi
        exit "$rc" ;;
    unpair)
        ak="$HOME/.ssh/authorized_keys"
        if [ -n "$MID" ] && [ -f "$ak" ]; then
            tmp="$ak.aiw.$$"
            grep -v -F "aiwerkstatt-$MID" "$ak" > "$tmp" || true
            cat "$tmp" > "$ak" && rm -f "$tmp"
        fi
        rm -rf -- "$GATE_DIR"
        echo "unpaired"
        exit 0 ;;
    *)
        bad "unknown operation: $OP" ;;
esac
