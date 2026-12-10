# Your own machines (remote machines)

AIWerkstatt runs in containers. With **Machines** you let its agents work on, or only read from, computers of your
own: a desktop or laptop, a server, a NAS. You add a machine in the web interface with a few clicks; the machine runs a
small setup file once, and from then on a task can name that machine and a folder, and the agent works there (files,
git, and commands if you allowed them).

Page: **Machines** in the header menu (admins). API: `/api/machines*`. Code: `backend/machines/`, `backend/machines_api.py`,
agent command `aiw-machine` (`agent-runner/machine.py`).

## Design decision

Two ways were weighed:

| | A. SSH key + gate script (chosen) | B. Own helper service on the machine |
|---|---|---|
| What runs on the machine | nothing new: the SSH server the system already has (Linux, macOS "Remote Login", Windows "OpenSSH Server", every NAS) plus one small script that only runs while AIWerkstatt calls | a new long-running program with its own port or an outbound connection |
| Install for a beginner | one download, double-click (or one line); Windows asks once for admin rights to switch on its built-in SSH server | install a service per OS, start at boot, firewall rule |
| Updates | none needed on the machine (the gate script is plain shell / PowerShell; a newer AIWerkstatt pairs again when it needs a newer gate) | the helper needs its own updater on every machine |
| Security surface | sshd (maintained by the OS vendor, audited for decades); the key can only start the gate (forced command) | a new network service written by us, a new attack surface on every machine |
| Revocation | delete the private key in AIWerkstatt (immediate); the key line on the machine is removed as well when it is reachable | needs a revocation protocol of its own |
| Reachability | AIWerkstatt must reach the machine's SSH port (same network, or a VPN) | a helper could dial out (works behind NAT) |

**A** is simpler for beginners (nothing to keep running or updated), uses software the operating system already ships
and maintains, and keeps the attack surface small. Its one weakness, reachability across networks, is the same as for
every other self-hosted service and is solved the usual way (same network or VPN). A helper service would add a
program we would have to keep secure and up to date on every machine for the rare NAT case.

## How pairing works

1. An admin clicks **Add machine**, gives it a name and kind (desktop, laptop, server, NAS), its system (Linux, macOS,
   Windows) and the **access level** with the folders (below).
2. AIWerkstatt creates a fresh ed25519 key pair for this machine. The private key is stored **encrypted** in the
   secrets table (`backend/secret_box.py`, AES-256-GCM) and never leaves the web container: agents never see it. It
   also creates a one-time **pairing code** (valid 30 minutes, used once, stored only as a SHA-256 digest).
3. The page offers the setup file for the machine's system as a **download** (Linux `.sh`, macOS `.command`, Windows
   `.cmd`) and, as a fallback, one line to paste into a terminal. Both contain the pairing code, the public key, the
   access level and the folders; nothing secret beyond the one-time code.
4. On the machine the setup file
   * checks that the SSH server runs (Windows: switches on the built-in OpenSSH Server after one admin prompt; macOS:
     opens the "Remote Login" setting; Linux: offers to install `openssh-server`),
   * checks the folders (refuses the home folder itself, its parents, `/` and hidden or system folders),
   * installs the **gate** (`~/.aiwerkstatt/<machine-id>/gate.sh`, PowerShell on Windows) with the access level and
     the folders in a file next to it,
   * adds **one** line to `~/.ssh/authorized_keys`: the public key, bound to the gate
     (`command="…gate.sh",no-port-forwarding,no-agent-forwarding,no-X11-forwarding,no-pty,no-user-rc`),
   * reports back to AIWerkstatt with the pairing code: user name, host name, addresses, SSH port and the machine's
     **host keys** (AIWerkstatt pins them; a different host key later refuses every connection).
5. AIWerkstatt tries the addresses (the address the report came from first) and shows the machine as **ready**, with
   the host key fingerprint the setup file printed on the machine.

If the machine cannot reach AIWerkstatt over HTTP, the setup file prints a short reply block; the page has a field to
paste it (the only fallback that involves copying).

## Access levels

There are two walls, and both must agree:

* **On the machine (the ceiling):** the gate allows at most the level that was chosen when the setup file ran, and only
  inside its folders. AIWerkstatt cannot raise this without the setup file running on the machine again.
  A compromised AIWerkstatt therefore never gets more than the owner installed.
* **In AIWerkstatt (the grant):** each project gets a level and folders on a machine, **at most** the ceiling. Agents of
  projects without a grant cannot use the machine at all. `*` grants all projects.

| Level | Files | Git | Commands |
|---|---|---|---|
| `read` (read only) | list and read inside the folders | `status`, `log`, `diff`, `show`, `blame`, `ls-files`, `rev-parse`, `describe`, `shortlog`, listing branches, tags and remotes | no |
| `folders` (work in folders) | also write, create folders, delete, move inside the folders | also `add`, `commit`, `checkout`, `switch`, `restore`, `reset`, `stash`, `merge`, `cherry-pick`, `revert`, `fetch`, `pull`, `push`, `clone`, `init`, `branch`, `tag`, `remote`, `mv`, `rm` | no |
| `full` (full access) | everywhere the user may | every subcommand | any command, as the user who ran the setup file |

Why `folders` has **no commands**: a program started in a folder (a build script, a test runner, `make`, `npm`) runs
code from that folder, which the agent can write. It could then do anything the user can, outside the folders too.
A level that allows commands is therefore full access in disguise; the page says so and offers `full` for it.

What the gate refuses on `read` and `folders` (`backend/machines/gate.sh`):

* any path outside the folders, after resolving symbolic links (`cd -P`); paths with `..`; symbolic links as the
  final part of a path; the folder itself is never deleted or moved;
* writing to anything named `.git` (a `.git` file can point git at a repository the agent prepared, whose settings
  could start programs);
* every git option that is not on the **allow list** of its subcommand (`GIT_ALLOW` in `backend/machines/gateway.py`,
  `git_allow` in `gate.sh`, `$GitAllow` in `gate.ps1`; a test keeps the three equal). It is an allow list on purpose:
  git accepts any unique abbreviation of a long option (`--upl=` is `--upload-pack=`) and hidden aliases
  (`--recv-pack`), so a deny list can always be walked around. Options must be spelled out in full, one per word
  (`-a -m x`, not `-am x`); an option with a value either glues it on (`--format=%h`, `-n5`) or, only where git
  requires a value, takes the next word (`-m <message>`, `-b <branch>`), which git then reads literally. Nothing on
  the list takes a file name, starts a program or names another repository or config (`-c`, `-C`, `--git-dir`,
  `--upload-pack`, `--receive-pack`, `--exec`, `--template`, `--output`, `--no-index`, `--ext-diff`, merge
  strategies, `-F`, `--pathspec-from-file`, blame `--contents`, … are simply absent);
* git words that are not options must be relative and stay inside (no leading `/` or `~`, no `..` part) and must
  not name a remote helper (`<transport>::…`); on Windows a word must not be empty, contain a double quote or end
  with a backslash (Windows PowerShell 5.1 joins native arguments without escaping, which could split one word into
  several for git);
* a repository whose work tree or git folder lies outside the shared folder the task works in (the app sends that
  folder with each git call; the gate checks it against its own folders too): git changes and shows the whole
  repository, so a grant on a sub-folder never reaches the rest of it;
* git always runs with hooks off (`core.hooksPath` = an empty folder of the gate), `core.fsmonitor=false`,
  `safe.bareRepository=explicit` (a folder written to look like a bare repository, with its own config, is never
  opened), `protocol.allow=never` with only `https`, `http`, `ssh` and `git` allowed (no reading other repositories
  on the disk, no other transports), no pager, no editor, no terminal prompt;
* folders that are the home folder itself, a parent of it, `/`, a hidden folder or one of `~/.ssh`, `~/.config`,
  `~/.local`, `~/Library`, `~/.aiwerkstatt` (checked by the setup file **and** again by the gate on every call): a
  folder like that would let the agent change files that the system runs by itself (shell start files, autostart,
  `authorized_keys`).

`git push` and `git pull` use the user's own git credentials on that machine; that is the point of letting an agent
work there. Give `read` if that is not wanted.

## Agents use the machines

A task can name a machine and a folder (task form: **Machine**; API: `"machine": "<id>", "folder": "<path>"` on
`POST /api/projects/<id>/threads`). Only machines the project has a grant for are offered and accepted. The run then:

* gets a short-lived **run token** (written as a 0600 file into the run container before it starts, never in argv,
  the environment or a shared volume; made invalid **on the server** when the run ends, so a copy of it answers `401`
  afterwards, also when the run ended before the pool noticed; at most 24 h valid in any case) that allows exactly that machine
  with that project's grant;
* joins the network that reaches the web app (never the Docker proxy);
* is told in its first message which machine, level and folder it has, and how to use `aiw-machine`:

```
aiw-machine info                         machine, level, folders, reachability
aiw-machine ls [path]                    list a folder (relative paths start at the task's folder)
aiw-machine cat <path>                   print a file
aiw-machine get <path> <local file>      copy a file from the machine into the workspace
aiw-machine put <local file> <path>      copy a file from the workspace to the machine (folders, full)
aiw-machine write <path>                 write stdin to a file (folders, full)
aiw-machine mkdir <path> | rm <path> | mv <from> <to>
aiw-machine git [--dir <path>] <args...> git in the task's folder (or --dir)
aiw-machine run [--dir <path>] [--timeout S] -- <command>   (full only)
```

Every call goes through the web app, which checks the grant, writes the **audit line**, and runs the operation over SSH
with the machine's key and pinned host key. For the length of one call the key is written into a private file in memory
(`/dev/shm`, folder 0700, file 0600) and removed right after; it is never on a disk, in a command line or in a run. A machine that does not answer fails fast with a plain sentence
("Machine 'NAS' is not reachable: connection timed out after 8 s. Nothing was changed.") and exit code 4; there is no
hang: SSH connect timeout 8 s, keep-alive 2×5 s, a hard limit per call (file operations 60 s, commands up to 600 s).

## Audit

Every operation lands in the append-only audit log of machines (`machine_audit` table in `engine.db`, a hash chain;
database triggers refuse changes and deletions): time, machine, who (`user:<name>` or
`task:<thread>/<project>`), operation, path or command (secrets washed out, shortened), result (`ok`, `refused`,
`unreachable`, `error`) and duration. Pairing, grants, address changes and revocation are logged the same way. While the
company part is on, each line is also written to the company audit chain. The page shows the log per machine. The gate
on the machine keeps its own short log in `~/.aiwerkstatt/<machine-id>/gate.log`.

## Revocation

**Remove access** on the page (one click, no further question):

1. the private key is deleted from the secrets table, all grants and run tokens of the machine are deleted; from this
   moment nothing can connect any more;
2. if the machine is reachable, the gate is asked to remove its own key line and folder (`unpair`);
3. the page says whether step 2 worked. If the machine was offline, the left-over key line is useless (its private key
   no longer exists); the page offers a small removal file for the machine.

The audit log of a removed machine stays.

## Limits (honest)

* AIWerkstatt must reach the machine's SSH port. Laptops that change networks need a VPN or the same network.
* The host keys come from the setup file through the pairing code. Someone who can read and change the traffic between
  the machine and AIWerkstatt during the 30 minutes of pairing (plain HTTP in a hostile network) could swap them;
  compare the fingerprint shown on the page with the one the setup file printed, or use AIWerkstatt over HTTPS
  (`COMPOSE_PROFILES=tls`).
* On `full`, a command that ignores the hang-up keeps running on the machine after its time limit (where the machine
  has `timeout`, the gate uses it).
* Windows: the gate is PowerShell; it is written to the same protocol as the shell gate, but the test suite runs the
  shell gate only (Linux test machine in a container).
* The Chief does not use machines; tasks do.

## Tests

* `backend/tests/test_machines.py` - rights matrix (every level × every operation, folders, ceiling vs. grant), no
  escalation through grants, pairing codes (single use, expiry, digest only), private key encrypted at rest (raw bytes
  of the database never contain it), run tokens, audit chain, revocation, the gate's lists match the server's lists.
* `backend/tests/test_machines_gate.py` - the real `gate.sh` against a temporary home (no SSH): refusals of `..`,
  symbolic links, `.git`, git options, levels, folder checks.
* `backend/tests/test_machine_container.py` - a **test machine as a container** (Alpine with OpenSSH, user without
  root): the real setup file runs in it and pairs, then reads, writes, git, a refused write on `read`, an unreachable
  machine without a hang, revocation removes the key line, and the audit log has every step. Skipped when Docker is not
  available.
