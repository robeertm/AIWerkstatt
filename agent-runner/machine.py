#!/usr/bin/env python3
"""aiw-machine - work on the task's target machine from inside an agent run (docs/remote-machines.md). Standard library.

The run token is read from the file ``AIW_MACHINE_TOKEN_FILE`` (written 0600 into this container before it started); it
is never taken from the command line or printed. ``AIW_MACHINE_API`` is the address of the web app. Every call is
checked against the project's grant, logged, and run on the machine through its gate.

    aiw-machine info                          machine, access level, folders
    aiw-machine ls [path]                     list a folder (relative paths start at the task's folder)
    aiw-machine cat <path>                    print a file
    aiw-machine get <path> <local file>       copy a file from the machine into this workspace
    aiw-machine put <local file> <path>       copy a file from this workspace to the machine
    aiw-machine write <path>                  write stdin to a file on the machine
    aiw-machine mkdir <path> | rm <path> | mv <from> <to>
    aiw-machine git [--dir <path>] <args...>  git on the machine (in the task's folder, or --dir)
    aiw-machine run [--dir <path>] [--timeout S] -- <command>   any command (full access only)

Exit codes: 0 done, 2 wrong use, 3 refused (outside the rights of this task: report it, do not work around it),
4 the machine (or the web app) is not reachable, otherwise the exit code of git or of the command.
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request


class Fail(Exception):
    def __init__(self, msg, code=3):
        super().__init__(msg)
        self.code = code


def token():
    path = os.environ.get("AIW_MACHINE_TOKEN_FILE", "")
    if not path:
        raise Fail("this task has no target machine (AIW_MACHINE_TOKEN_FILE is not set)", 2)
    try:
        with open(path, "r", encoding="ascii") as f:
            t = f.read().strip()
    except OSError as e:
        raise Fail("cannot read the token file: %s" % e.strerror, 2)
    if not t:
        raise Fail("the token file is empty", 2)
    return t


def call(req, timeout):
    url = os.environ.get("AIW_MACHINE_API", "http://web:8095").rstrip("/") + "/api/machines/run"
    data = json.dumps(req).encode("utf-8")
    r = urllib.request.Request(url, data=data, method="POST",
                               headers={"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error") or ""
        except Exception:   # noqa: BLE001
            msg = ""
        code = 4 if e.code in (502, 503, 504) else (2 if e.code == 400 else 3)
        raise Fail(msg or "the web app answered %d" % e.code, code)
    except (urllib.error.URLError, OSError) as e:
        raise Fail("the web app is not reachable from this run (%s)" % getattr(e, "reason", e), 4)


def emit(resp, to=None):
    out = base64.b64decode(resp.get("out") or "")
    if to:
        with open(to, "wb") as f:
            f.write(out)
    else:
        sys.stdout.buffer.write(out)
        sys.stdout.flush()
    if resp.get("err"):
        sys.stderr.write(resp["err"] if resp["err"].endswith("\n") else resp["err"] + "\n")
    if resp.get("truncated"):
        sys.stderr.write("aiw-machine: the output was cut (too large)\n")
    return int(resp.get("code") or 0)


def take(args, flag, default=None):
    if flag in args:
        i = args.index(flag)
        if i + 1 >= len(args):
            raise Fail("%s needs a value" % flag, 2)
        v = args[i + 1]
        del args[i:i + 2]
        return v
    return default


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0 if argv else 2
    cmd, args = argv[0], list(argv[1:])
    if cmd == "info":
        resp = call({"op": "info"}, 60)
        m = resp.get("machine") or {}
        print("machine: %s (%s)\naccess: %s\nfolders: %s\nyour folder: %s" % (
            m.get("name"), m.get("system"), m.get("level"), ", ".join(m.get("folders") or []) or "(any)",
            m.get("folder") or (m.get("folders") or ["~"])[0]))
        return 0
    if cmd == "ls":
        return emit(call({"op": "ls", "path": args[0] if args else ""}, 90))
    if cmd == "cat":
        if len(args) != 1:
            raise Fail("usage: aiw-machine cat <path>", 2)
        return emit(call({"op": "read", "path": args[0]}, 120))
    if cmd == "get":
        if len(args) != 2:
            raise Fail("usage: aiw-machine get <path> <local file>", 2)
        return emit(call({"op": "read", "path": args[0]}, 180), to=args[1])
    if cmd in ("put", "write"):
        if cmd == "put":
            if len(args) != 2:
                raise Fail("usage: aiw-machine put <local file> <path>", 2)
            with open(args[0], "rb") as f:
                data, path = f.read(), args[1]
        else:
            if len(args) != 1:
                raise Fail("usage: aiw-machine write <path>  (content on stdin)", 2)
            data, path = sys.stdin.buffer.read(), args[0]
        return emit(call({"op": "write", "path": path, "data": base64.b64encode(data).decode("ascii")}, 180))
    if cmd in ("mkdir", "rm"):
        if len(args) != 1:
            raise Fail("usage: aiw-machine %s <path>" % cmd, 2)
        return emit(call({"op": cmd, "path": args[0]}, 90))
    if cmd == "mv":
        if len(args) != 2:
            raise Fail("usage: aiw-machine mv <from> <to>", 2)
        return emit(call({"op": "mv", "path": args[0], "to": args[1]}, 90))
    if cmd == "git":
        cwd = take(args, "--dir", "")
        if not args:
            raise Fail("usage: aiw-machine git [--dir <path>] <args...>", 2)
        return emit(call({"op": "git", "cwd": cwd, "args": args}, 360))
    if cmd == "run":
        cwd = take(args, "--dir", "")
        t = take(args, "--timeout", "")
        if args and args[0] == "--":
            args = args[1:]
        if not args:
            raise Fail("usage: aiw-machine run [--dir <path>] [--timeout S] -- <command>", 2)
        command = args[0] if len(args) == 1 else " ".join(args)
        limit = int(t) if t.isdigit() else 120
        return emit(call({"op": "exec", "cwd": cwd, "command": command, "timeout": limit}, limit + 60))
    raise Fail("unknown command %r (see aiw-machine --help)" % cmd, 2)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Fail as e:
        sys.stderr.write("aiw-machine: %s\n" % e)
        sys.exit(e.code)
    except KeyboardInterrupt:
        sys.exit(130)
