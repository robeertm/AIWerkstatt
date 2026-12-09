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

# Options allowed on read/folders, spelled out in full (git takes unique abbreviations, so only exact words count).
# --x exactly; --x= also --x=<value> (short: -x<value>); --x+ also takes the next word as its value.
# Same list as GIT_ALLOW in gateway.py (a test compares them).
git_allow() {
    case "$1" in
        status) echo "-s --short -b --branch --porcelain --porcelain= --long -u -u= --untracked-files --untracked-files= --ignored --ignored= -z --show-stash -v --verbose --ahead-behind --no-ahead-behind --renames --no-renames" ;;
        log) echo "--stat --stat= --shortstat --numstat --name-only --name-status --summary -p --patch -u -s --no-patch --format= --pretty= --pretty --oneline --abbrev-commit --no-abbrev-commit --decorate --decorate= --no-decorate --date= --relative-date -w --ignore-all-space --color --color= --no-color --no-ext-diff --no-textconv --diff-filter= -M --find-renames --find-renames= -U= --unified= --word-diff --word-diff= --raw --first-parent --graph --all --branches --tags --remotes -n+ --max-count= --skip= --since= --until= --after= --before= --author= --committer= --grep= -i --regexp-ignore-case --reverse --merges --no-merges --follow -S+ -G+ --pickaxe-all --left-right --cherry-pick --boundary --topo-order --date-order --full-history --simplify-by-decoration --source" ;;
        show) echo "--stat --stat= --shortstat --numstat --name-only --name-status --summary -p --patch -u -s --no-patch --format= --pretty= --pretty --oneline --abbrev-commit --no-abbrev-commit --decorate --decorate= --no-decorate --date= --relative-date -w --ignore-all-space --color --color= --no-color --no-ext-diff --no-textconv --diff-filter= -M --find-renames --find-renames= -U= --unified= --word-diff --word-diff= --raw --first-parent" ;;
        diff) echo "--stat --stat= --shortstat --numstat --name-only --name-status --summary --cached --staged -w --ignore-all-space -b --ignore-space-change --ignore-blank-lines --color --color= --no-color -U= --unified= --word-diff --word-diff= -p --patch -u -R --check --no-ext-diff --no-textconv --minimal --patience --histogram --diff-filter= -M --find-renames --find-renames= -z --raw --exit-code --quiet --merge-base --ignore-submodules --ignore-submodules= --relative --relative= --dirstat --dirstat=" ;;
        blame) echo "-L+ -w -e --show-email -s -l -t --porcelain --line-porcelain -M -M= -p --date= --root --show-name -n --show-number -f --show-stats --incremental" ;;
        ls-files) echo "-c --cached -d --deleted -m --modified -o --others -i --ignored --exclude-standard -s --stage -u --unmerged -k --killed -z -t -v --full-name --directory --no-empty-directory --error-unmatch --eol --deduplicate --format=" ;;
        rev-parse) echo "--show-toplevel --show-prefix --show-cdup --absolute-git-dir --git-common-dir --is-inside-work-tree --is-inside-git-dir --is-bare-repository --is-shallow-repository --abbrev-ref --abbrev-ref= --short --short= --verify -q --quiet --symbolic --symbolic-full-name --all --branches --tags --remotes --show-object-format --sq --not" ;;
        describe) echo "--tags --all --always --dirty --dirty= --broken --long --abbrev= --exact-match --contains --first-parent --match= --exclude= --candidates=" ;;
        shortlog) echo "-s --summary -n --numbered -e --email -c --committer --all --since= --until= --after= --before= --author= --no-merges --merges --format= -w= --group=" ;;
        branch) echo "-a -r -v -vv -l --list --all --remotes --verbose --show-current -d -D --delete -m -M --move -f --force --merged --no-merged --contains --no-contains --set-upstream-to= -u+ --unset-upstream --track --no-track --format= --sort= -q --quiet --color --color= --no-color --column --no-column" ;;
        tag) echo "-l --list -n -n= --sort= --contains --no-contains --merged --no-merged --points-at --format= -a --annotate -m+ --message+ -d --delete -f --force --column --no-column -i --ignore-case --color --color=" ;;
        remote) echo "-v --verbose -f --tags --no-tags -t+ -m+ --push --add --delete" ;;
        add) echo "-A --all -u --update -f --force -N --intent-to-add -n --dry-run -v --verbose --ignore-errors --no-all --ignore-removal" ;;
        commit) echo "-m+ --message+ -a --all --amend --no-edit --allow-empty --allow-empty-message -q --quiet -v --verbose -s --signoff --no-signoff --no-verify -n --author+ --date+ --fixup= --squash= --only -o --include -i --cleanup= --no-gpg-sign --dry-run --short --porcelain --reset-author --no-status --status" ;;
        checkout) echo "-b+ -B+ --orphan+ -f --force --detach -q --quiet --track --no-track -t --ours --theirs -m --merge --no-overlay --progress --no-progress" ;;
        switch) echo "-c+ -C+ --create+ --force-create+ --orphan+ --detach -d -f --force --discard-changes -q --quiet --track -t --no-track -m --merge --guess --no-guess --progress --no-progress" ;;
        restore) echo "-s+ --source+ -S --staged -W --worktree --ours --theirs -m --merge -q --quiet --no-overlay --overlay --progress --no-progress" ;;
        reset) echo "--hard --soft --mixed --keep --merge -q --quiet --no-refresh" ;;
        stash) echo "-m+ --message+ -u --include-untracked -a --all -k --keep-index --no-keep-index -q --quiet --index --staged -S" ;;
        merge) echo "--no-ff --ff --ff-only --squash --no-squash --abort --continue --quit -m+ --no-edit --no-commit --commit -q --quiet -v --stat --no-stat --allow-unrelated-histories --autostash --no-verify" ;;
        cherry-pick) echo "--continue --abort --skip --quit -n --no-commit --no-edit -m+ --mainline+ --ff --allow-empty --keep-redundant-commits -x" ;;
        revert) echo "--continue --abort --skip --quit -n --no-commit --no-edit -m+ --mainline+" ;;
        fetch) echo "--all --prune -p --prune-tags --tags -t --no-tags -q --quiet -v --verbose --depth+ --deepen= --unshallow --dry-run -f --force --multiple --progress --no-progress --shallow-since=" ;;
        pull) echo "--rebase --no-rebase --ff --ff-only --no-ff --no-edit --autostash --no-autostash --prune --tags --no-tags -q --quiet -v --verbose --depth+ --unshallow --squash --no-commit --commit --progress --no-progress --allow-unrelated-histories" ;;
        push) echo "-u --set-upstream --tags --follow-tags --force-with-lease --force-with-lease= --delete -d --dry-run -n -q --quiet -v --verbose --no-verify --atomic --porcelain --all --prune" ;;
        clone) echo "--depth+ -b+ --branch+ --single-branch --no-single-branch --no-tags -q --quiet -v --verbose --no-checkout -n --filter= --progress --no-progress --shallow-since= --sparse" ;;
        init) echo "-q --quiet -b+ --initial-branch+ --object-format=" ;;
        mv) echo "-f --force -k -n --dry-run -v --verbose" ;;
        rm) echo "-r -f --force --cached -n --dry-run -q --quiet --ignore-unmatch" ;;
        *) echo "" ;;
    esac
}

# prints "ok" or "next" (the following word is the value); fails when the option is not on the list
git_opt() {
    for t in $(git_allow "$1"); do
        case "$t" in
            *+) b=${t%+}
                if [ "$2" = "$b" ]; then echo next; return 0; fi ;;
            *=) b=${t%=} ;;
            *) if [ "$2" = "$t" ]; then echo ok; return 0; fi
               continue ;;
        esac
        case "$b" in
            --*) case "$2" in "$b="*) echo ok; return 0 ;; esac ;;
            *) case "$2" in "$b"?*) echo ok; return 0 ;; esac ;;
        esac
    done
    return 1
}
git_word() {
    case "$1" in *::*) refuse "git remote helpers are not allowed on this level" ;; esac
    case "$1" in /*|~*) refuse "git paths must be relative and stay inside the folder ($1)" ;; esac
    case "/$1/" in */../*) refuse "git paths must be relative and stay inside the folder ($1)" ;; esac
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
    skip=0
    ends=0
    last=""
    for a in "$@"; do
        if [ "$skip" = 1 ]; then skip=0; continue; fi
        if [ "$ends" = 1 ] || [ "$a" = "-" ]; then git_word "$a"; pos=$((pos + 1)); last=$a; continue; fi
        case "$a" in
            --) ends=1 ;;
            -*) how=$(git_opt "$sub" "$a") || refuse "git option $a is not allowed on this level (spell options out in full, one per word)"
                [ "$how" = next ] && skip=1 ;;
            *) git_word "$a"; pos=$((pos + 1)); last=$a ;;
        esac
    done
    if [ "$sub" = "clone" ] || [ "$sub" = "init" ]; then
        min=0
        [ "$sub" = "clone" ] && min=2
        [ "$pos" -ge "$min" ] || refuse "git $sub needs a folder name (relative, inside the task's folder)"
        [ "$pos" -gt 0 ] || return 0
        no_git_part "$last"
    fi
}
# git with nothing that can start a program from the repository or reach another one; implicit bare repositories
# (a folder written to look like one) are not opened
safe_git() {
    git --no-pager -c core.hooksPath="$NOHOOKS" -c core.fsmonitor=false -c safe.bareRepository=explicit \
        -c protocol.allow=never -c protocol.https.allow=always -c protocol.http.allow=always \
        -c protocol.ssh.allow=always -c protocol.git.allow=always -c core.pager=cat "$@"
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
        limit=""
        if [ -n "${2:-}" ]; then
            limit=$(resolve "$2") || exit $?
            inside "$limit"
            case "$cwd/" in "$limit"/*) ;; *) refuse "the folder $cwd is outside $limit" ;; esac
        fi
        [ "$#" -ge 3 ] || bad "git needs a folder, a limit and a subcommand"
        shift 2
        git_safe "$@"
        command -v git >/dev/null 2>&1 || { echo "aiw-gate: git is not installed on this machine" >&2; exit 66; }
        cd -- "$cwd" || exit 1
        export GIT_TERMINAL_PROMPT=0 GIT_EDITOR=true GIT_SEQUENCE_EDITOR=true GIT_PAGER=cat PAGER=cat
        if [ "$LEVEL" = "full" ]; then
            exec git --no-pager "$@" < /dev/null
        fi
        mkdir -p -- "$NOHOOKS" 2>/dev/null
        # the whole repository (work tree and git folder) must lie inside the folders: git changes and shows all of it
        where=$(safe_git rev-parse --show-toplevel --absolute-git-dir < /dev/null 2>/dev/null) || where=""
        if [ -n "$where" ]; then
            printf '%s\n' "$where" | while IFS= read -r w; do
                [ -n "$w" ] || continue
                w=$(cd -P -- "$w" 2>/dev/null && pwd) || exit 77
                in_roots "$w" || exit 77
                if [ -n "$limit" ]; then case "$w/" in "$limit"/*) ;; *) exit 77 ;; esac; fi
            done || refuse "the repository at $cwd reaches outside the shared folder; share the repository's own folder"
        fi
        safe_git "$@" < /dev/null
        exit $? ;;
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
