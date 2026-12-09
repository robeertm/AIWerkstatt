"""The setup files a machine runs once to pair (docs/remote-machines.md).

``render(machine, code, system)`` fills the templates next to this file with the values of one machine: the address of
this AIWerkstatt, the one-time pairing code, the machine id and name, the access level, the public key and the folders.
Every value is checked or quoted for the target language, so a name or a folder can never become code on the machine.
"""
import io
import os
import re
import time
import zipfile

import machines as M

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = {
    "linux": ("setup.sh", "aiwerkstatt-setup-%s.sh", "text/x-shellscript"),
    # a zip keeps the "executable" mark of the .command file (a plain download loses it; Safari unpacks it by itself)
    "macos": ("setup.command", "aiwerkstatt-setup-%s.zip", "application/zip"),
    "windows": ("setup.cmd", "aiwerkstatt-setup-%s.cmd", "application/octet-stream"),
}
CMD_HEAD = ("@echo off\r\n"
            "rem AIWerkstatt setup for Windows (the PowerShell part is below). Double-click, then allow the prompt.\r\n"
            "net session >nul 2>&1 || (powershell -NoProfile -Command \"Start-Process -Verb RunAs -FilePath '%~f0'\""
            " & exit /b)\r\n"
            "powershell -NoProfile -ExecutionPolicy Bypass -Command \"$t=[IO.File]::ReadAllText('%~f0');"
            " $i=$t.IndexOf('#AIW-PS'+'-START'); iex $t.Substring($i)\"\r\n"
            "exit /b\r\n"
            "#AIW-PS-START\r\n")


def _read(name):
    with open(os.path.join(HERE, name), "r", encoding="utf-8") as f:
        return f.read()


def sh_quote(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def _safe_text(s):
    """Names and folders: printable, one line (the setup files show them, never run them)."""
    s = str(s or "")
    if re.search(r"[\x00-\x1f\x7f]", s):
        raise M.Invalid("Names and folders must not contain control characters.")
    return s


def values(m, code):
    level, roots = M.install_values(m)
    if level not in M.LEVELS:
        raise M.Invalid("Unknown access level.")
    if not re.match(r"^[A-Za-z0-9_-]{20,64}$", code or ""):
        raise M.Invalid("Bad pairing code.")
    if not re.match(r"^ssh-ed25519 [A-Za-z0-9+/=]+ aiwerkstatt-m[a-z0-9]{10}$", m.get("public_key") or ""):
        raise M.Invalid("Bad public key.")
    return {"URL": M.clean_origin(m.get("origin")), "CODE": code, "ID": m["id"], "NAME": _safe_text(m["name"]),
            "LEVEL": level, "KEY": m["public_key"], "FOLDERS": [_safe_text(r) for r in roots]}


def render(m, code, system=None):
    """(file name, mime type, bytes) of the setup file for the machine's system (or ``system``)."""
    system = system or m["system"]
    if system not in FILES:
        raise M.Invalid("System must be one of: %s." % ", ".join(FILES))
    v = values(m, code)
    template, name, mime = FILES[system]
    if system == "windows":
        text = _read("setup.ps1")
        gate = _read("gate.ps1")
        if "\n'@" in gate:
            raise M.Invalid("gate.ps1 must not contain a here-string end")
        rep = {k: ps_quote(v[k]) for k in ("URL", "CODE", "ID", "NAME", "LEVEL", "KEY")}
        rep["FOLDERS"] = ", ".join(ps_quote(f) for f in v["FOLDERS"]) or "''"
        rep["GATE"] = gate.rstrip("\n")
        text = _fill(text, rep)
        body = CMD_HEAD + text.replace("\r\n", "\n").replace("\n", "\r\n")
    else:
        text = _read("setup.sh")
        gate = _read("gate.sh")
        if "\nAIW_GATE_EOF" in gate:
            raise M.Invalid("gate.sh must not contain the here-document end")
        rep = {k: sh_quote(v[k]) for k in ("URL", "CODE", "ID", "NAME", "LEVEL", "KEY")}
        rep["FOLDERS"] = sh_quote("\n".join(v["FOLDERS"]))
        rep["GATE"] = gate.rstrip("\n")
        body = _fill(text, rep)
    data = body.encode("utf-8")
    if system == "macos":
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            info = zipfile.ZipInfo("aiwerkstatt-setup-%s.command" % m["id"], time.gmtime()[:6])
            info.external_attr = (0o100755 << 16)
            info.create_system = 3              # unix: the mode bits above count
            z.writestr(info, data)
        data = buf.getvalue()
    return name % m["id"], mime, data


def _fill(text, rep):
    """One pass over the template: a value is never searched again, so a name cannot smuggle in a placeholder."""
    return re.sub(r"@@([A-Z]+)@@", lambda x: rep[x.group(1)] if x.group(1) in rep else x.group(0), text)


def links(origin, code):
    """Download address and the one-line fallbacks for a terminal (the code is the only secret in them)."""
    base = "%s/api/machines/pair/%s" % (M.clean_origin(origin), code)
    return {
        "linux": base + "/setup.sh", "macos": base + "/setup.zip", "windows": base + "/setup.cmd",
        "line_unix": "curl -fsSL %s/setup.sh | sh" % base,
        "line_windows": "powershell -NoProfile -ExecutionPolicy Bypass -Command \"iwr -UseBasicParsing %s/setup.cmd "
                        "-OutFile $env:TEMP\\aiw-setup.cmd; Start-Process $env:TEMP\\aiw-setup.cmd\"" % base,
    }
