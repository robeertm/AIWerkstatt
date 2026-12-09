#!/bin/sh
# AIWerkstatt: add this computer as a machine (docs/remote-machines.md).
#
# Made for ONE machine. The pairing code inside works once and only for 30 minutes. What this does:
#   1. checks that the SSH server of this computer runs (it offers to switch it on);
#   2. checks the folders the agents may use;
#   3. installs a small gate in ~/.aiwerkstatt/<id>/ that allows only the chosen access level and folders;
#   4. adds ONE line to ~/.ssh/authorized_keys: AIWerkstatt's key, bound to that gate;
#   5. tells AIWerkstatt the user name, addresses and host keys of this computer.
# Nothing is sent anywhere else. To undo: "Remove access" on the Machines page, or delete the line with
# "aiwerkstatt-<id>" from ~/.ssh/authorized_keys and the folder ~/.aiwerkstatt/<id>.
set -u
AIW_URL=@@URL@@
AIW_CODE=@@CODE@@
AIW_ID=@@ID@@
AIW_NAME=@@NAME@@
AIW_LEVEL=@@LEVEL@@
AIW_KEY=@@KEY@@
AIW_FOLDERS=@@FOLDERS@@
NL='
'
TTY=""
if [ -r /dev/tty ] && (exec < /dev/tty) 2>/dev/null; then TTY=/dev/tty; fi

say() { printf '%s\n' "$*"; }
stop() {
    printf '\nAIWerkstatt: %s\nNothing else was changed.\n' "$*" >&2
    [ -n "$TTY" ] && { printf 'Press Enter to close.' >&2; read -r _ < "$TTY"; }
    exit 1
}
ask() {   # ask "question" default(y|n) -> 0 for yes
    [ -n "$TTY" ] || { [ "$2" = "y" ]; return; }
    printf '%s ' "$1"
    read -r a < "$TTY" || a=""
    case "$a" in [Yy]*) return 0 ;; [Nn]*) return 1 ;; *) [ "$2" = "y" ] ;; esac
}

say "AIWerkstatt: adding this computer as \"$AIW_NAME\" (access: $AIW_LEVEL)"
[ "$(id -u)" != "0" ] || stop "Run this as the user the agents should work as, not as root or with sudo."
[ -n "${HOME:-}" ] && [ -d "$HOME" ] || stop "Your home folder was not found."
HOME_R=$(cd -P -- "$HOME" && pwd)
OS=$(uname -s 2>/dev/null || echo unknown)

# ---- 1. SSH server
port_open() {
    if command -v nc >/dev/null 2>&1; then
        nc -z -w 2 127.0.0.1 "$1" >/dev/null 2>&1 && return 0
        nc -z -G 2 127.0.0.1 "$1" >/dev/null 2>&1 && return 0
    fi
    if command -v python3 >/dev/null 2>&1; then
        python3 -c "import socket,sys; s=socket.create_connection(('127.0.0.1', int(sys.argv[1])), 2)" "$1" >/dev/null 2>&1 && return 0
    fi
    command -v pgrep >/dev/null 2>&1 && pgrep -x sshd >/dev/null 2>&1 && return 0
    return 1
}
PORT=$(grep -Ei '^[[:space:]]*Port[[:space:]]+[0-9]+' /etc/ssh/sshd_config 2>/dev/null | head -n 1 | awk '{print $2}')
[ -n "$PORT" ] || PORT=22
if ! port_open "$PORT"; then
    case "$OS" in
        Darwin)
            say ""
            say "The SSH server of this Mac is off. Switch on \"Remote Login\":"
            say "System Settings > General > Sharing > Remote Login (the settings open now)."
            open "x-apple.systempreferences:com.apple.Sharing-Settings.extension" 2>/dev/null \
                || open "/System/Library/PreferencePanes/SharingPref.prefPane" 2>/dev/null
            tries=0
            while ! port_open "$PORT"; do
                tries=$((tries + 1))
                [ "$tries" -le 3 ] && [ -n "$TTY" ] || stop "Remote Login is still off. Switch it on and run this file again."
                printf 'Press Enter when Remote Login is on. '
                read -r _ < "$TTY"
            done ;;
        *)
            say ""
            say "The SSH server of this computer is not running."
            if command -v apt-get >/dev/null 2>&1; then inst="apt-get install -y openssh-server"
            elif command -v dnf >/dev/null 2>&1; then inst="dnf install -y openssh-server"
            elif command -v zypper >/dev/null 2>&1; then inst="zypper --non-interactive install openssh"
            elif command -v pacman >/dev/null 2>&1; then inst="pacman -S --noconfirm openssh"
            else inst=""; fi
            if [ -n "$inst" ] && command -v sudo >/dev/null 2>&1 && ask "Install and start it now? It asks for your password. [Y/n]" y; then
                # shellcheck disable=SC2086
                sudo $inst || stop "The SSH server could not be installed."
                sudo systemctl enable --now ssh 2>/dev/null || sudo systemctl enable --now sshd 2>/dev/null \
                    || sudo service ssh start 2>/dev/null || true
                sleep 2
            fi
            port_open "$PORT" || stop "Please switch on the SSH server (on a NAS: in its control panel, \"SSH service\"), then run this file again." ;;
    esac
fi

# ---- 2. folders
root_ok() {
    r=$1
    [ "$r" != "/" ] || return 1
    case "$r" in */.*) return 1 ;; esac
    [ "$r" != "$HOME_R" ] || return 1
    case "$HOME_R/" in "$r"/*) return 1 ;; esac
    case "$r/" in "$HOME_R/Library/"*) return 1 ;; esac
    return 0
}
ROOTS=""
old_ifs=$IFS
IFS=$NL
for f in $AIW_FOLDERS; do
    IFS=$old_ifs
    [ -n "$f" ] || continue
    case "$f" in "~") f=$HOME ;; "~/"*) f="$HOME/${f#\~/}" ;; esac
    case "$f" in /*) ;; *) stop "Folder $f is not an absolute path." ;; esac
    if [ ! -d "$f" ]; then
        if ask "Folder $f does not exist. Create it? [Y/n]" y; then mkdir -p -- "$f" || stop "Could not create $f."
        else stop "Folder $f does not exist."; fi
    fi
    r=$(cd -P -- "$f" && pwd) || stop "Cannot open folder $f."
    if [ "$AIW_LEVEL" != "full" ] && ! root_ok "$r"; then
        stop "Folder $r cannot be shared on this level (the home folder itself, its parents, hidden or system folders). Pick a project folder."
    fi
    ROOTS="$ROOTS$r$NL"
done
IFS=$old_ifs
[ "$AIW_LEVEL" = "full" ] || [ -n "$ROOTS" ] || stop "No folder was named."

# ---- 3. gate
G="$HOME/.aiwerkstatt/$AIW_ID"
umask 077
mkdir -p -- "$G/no-hooks" || stop "Could not create $G."
chmod 700 "$HOME/.aiwerkstatt" "$G" 2>/dev/null
cat > "$G/gate.sh" <<'AIW_GATE_EOF'
@@GATE@@
AIW_GATE_EOF
{
    printf 'id=%s\nlevel=%s\n' "$AIW_ID" "$AIW_LEVEL"
    printf '%s' "$ROOTS" | while IFS= read -r r; do [ -n "$r" ] && printf 'root=%s\n' "$r"; done
} > "$G/gate.conf"
chmod 600 "$G/gate.conf"
chmod 700 "$G/gate.sh"

# ---- 4. the key line
mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh" || stop "Could not prepare ~/.ssh."
AK="$HOME/.ssh/authorized_keys"
touch "$AK" && chmod 600 "$AK" || stop "Could not prepare $AK."
gq=$(printf '%s' "$G/gate.sh" | sed "s/'/'\\\\''/g")
LINE="command=\"/bin/sh '$gq'\",no-port-forwarding,no-agent-forwarding,no-X11-forwarding,no-pty,no-user-rc $AIW_KEY"
tmp="$AK.aiw.$$"
grep -v -F "aiwerkstatt-$AIW_ID" "$AK" > "$tmp" 2>/dev/null || true
printf '%s\n' "$LINE" >> "$tmp"
cat "$tmp" > "$AK" && rm -f "$tmp"
perm=$(ls -ld "$HOME_R" 2>/dev/null | cut -c6,9)
case "$perm" in *w*) say "Note: your home folder can be written by other users; many SSH servers then ignore authorized_keys (chmod 755 \"$HOME_R\")." ;; esac

# ---- 5. report back
TMPD=$(mktemp -d 2>/dev/null || echo "/tmp/aiw-$$")
mkdir -p "$TMPD" && chmod 700 "$TMPD"
trap 'rm -rf "$TMPD"' EXIT
js() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
keys=""
for k in /etc/ssh/ssh_host_ed25519_key.pub /etc/ssh/ssh_host_ecdsa_key.pub /etc/ssh/ssh_host_rsa_key.pub; do
    [ -r "$k" ] || continue
    keys="$keys$(awk '{print $1" "$2}' "$k")$NL"
done
if [ -z "$keys" ] && command -v ssh-keyscan >/dev/null 2>&1; then
    keys=$(ssh-keyscan -T 3 -p "$PORT" 127.0.0.1 2>/dev/null | awk '!/^#/{print $2" "$3}')
fi
[ -n "$keys" ] || stop "The SSH host keys of this computer could not be read."
addrs=""
if command -v ip >/dev/null 2>&1; then
    addrs=$(ip -o -4 addr show 2>/dev/null | awk '{split($4,a,"/"); print a[1]}')
elif command -v ifconfig >/dev/null 2>&1; then
    addrs=$(ifconfig 2>/dev/null | awk '/inet /{sub("addr:","",$2); print $2}')
fi
jlist() { first=1; printf '%s' "$1" | while IFS= read -r x; do [ -n "$x" ] || continue
    [ "$first" = 1 ] || printf ','; first=0; printf '"%s"' "$(js "$x")"; done; }
HN=$(hostname 2>/dev/null || uname -n)
cat > "$TMPD/report.json" <<EOF
{"code":"$AIW_CODE","id":"$AIW_ID","gate":1,"level":"$AIW_LEVEL","user":"$(js "$(id -un)")","home":"$(js "$HOME_R")","hostname":"$(js "$HN")","os":"$(js "$OS $(uname -r 2>/dev/null)")","port":$PORT,"roots":[$(jlist "$ROOTS")],"addresses":[$(jlist "$addrs")],"host_keys":[$(jlist "$keys")]}
EOF
printf 'Authorization: Bearer aiw-pairing\nContent-Type: application/json\n' > "$TMPD/headers"
ok=""
if command -v curl >/dev/null 2>&1; then
    curl -fsS -m 20 -H @"$TMPD/headers" --data-binary @"$TMPD/report.json" "$AIW_URL/api/machines/pair" > "$TMPD/answer" 2>"$TMPD/err" && ok=1
fi
if [ -z "$ok" ] && command -v wget >/dev/null 2>&1; then
    wget -q -T 20 -O "$TMPD/answer" --header="Authorization: Bearer aiw-pairing" --header="Content-Type: application/json" \
        --post-file="$TMPD/report.json" "$AIW_URL/api/machines/pair" 2>"$TMPD/err" && ok=1
fi
if [ -z "$ok" ] && command -v python3 >/dev/null 2>&1; then
    python3 - "$TMPD/report.json" "$AIW_URL/api/machines/pair" > "$TMPD/answer" 2>"$TMPD/err" <<'PYEOF' && ok=1
import sys, urllib.request
data = open(sys.argv[1], "rb").read()
req = urllib.request.Request(sys.argv[2], data=data, headers={"Authorization": "Bearer aiw-pairing",
                                                              "Content-Type": "application/json"})
print(urllib.request.urlopen(req, timeout=20).read().decode())
PYEOF
fi
say ""
say "Host key fingerprints of this computer (the Machines page shows the same):"
printf '%s' "$keys" | while IFS= read -r k; do
    [ -n "$k" ] || continue
    printf '%s\n' "$k" > "$TMPD/k.pub"
    ssh-keygen -lf "$TMPD/k.pub" 2>/dev/null | awk '{print "  "$2" ("$NF")"}'
done
if [ -n "$ok" ]; then
    say ""
    say "Done. AIWerkstatt knows this computer now as \"$AIW_NAME\"; the Machines page shows when it is reachable."
else
    say ""
    say "AIWerkstatt could not be reached at $AIW_URL from this computer."
    say "Copy the next line into the field \"Reply from the machine\" on the Machines page:"
    say ""
    printf 'AIW-PAIR-REPLY:%s\n' "$(base64 < "$TMPD/report.json" | tr -d '\n')"
fi
[ -n "$TTY" ] && [ "${AIW_NO_PAUSE:-}" = "" ] && { printf '\nPress Enter to close.'; read -r _ < "$TTY"; }
exit 0
