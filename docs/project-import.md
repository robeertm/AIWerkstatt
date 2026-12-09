# Importing existing projects

A project that was made outside AIWerkstatt becomes an ordinary AIWerkstatt project in a few clicks: **New project →
Import project** on the home page. Nothing is typed into a terminal. The import never starts an agent run; the first run
happens when you give the project its first order.

## Three sources

| Source | Who | What it needs |
| --- | --- | --- |
| **Repository** by address | every signed-in member | an `https://` address; a token for a private repository |
| **Folder** | admins | a folder with your projects mounted read-only into the web container |
| **Editor workspaces** | admins | the same folder; optionally the editor's user-data folder |

Scanning host folders and copying from them is an admin act: it exposes file names and contents of the machine, so the
two folder tabs are shown to admins only (`import_scan`, `import_workspaces`, `import_folders` are admin routes in
`firm/access.py`). A repository import is a project like a new one (member).

### Repository by address

Enter `https://github.com/owner/name` (a host name without `https://` is completed). Rules, all enforced on the server
(`project_import.validate_url`):

- https only; no user name, password or token inside the address (there is a field for the token);
- the host must not resolve to this machine, a link-local or reserved range; a private-network address only with
  `AIWERKSTATT_IMPORT_ALLOW_PRIVATE=on`;
- git runs with `protocol.allow=never` plus `https` only, without hooks, filters or a pager that the repository could
  bring along.

**Token.** A typed token (or, for an admin and a `github.com` address, the connected GitHub account) is handed to git
through the environment of that one process (`http.<host>/.extraheader`, the same method as publishing), never in a
command line or a remote URL. It is kept in the encrypted secrets table as `import:token:<project>` so the project can
fetch later, and it is deleted with the project. The clone's `origin` carries no credentials.

### Folder

Mount the folder that holds your projects read-only at `/import`:

```
# .env
AIWERKSTATT_IMPORT_FOLDER=/home/you/projects
```

and restart (`docker compose up -d`). The web container reads as an unprivileged user, so the folder must be readable by others. The tab lists every project below it, three levels deep, recognised by `.git`,
`package.json`, `pyproject.toml`, `requirements.txt`, `go.mod`, `Cargo.toml`, `pom.xml`, `Gemfile`, `composer.json`,
`pubspec.yaml`, `index.html`, `Dockerfile` or a `.sln`/`.csproj`. A found project is not searched further; dependency and
build folders (`node_modules`, `.venv`, `dist`, `build`, `target`, `vendor` …) and hidden folders are skipped. Paths are
resolved against the real folder: `..` and symlinks that leave it are refused.

### Editor workspaces

Two things are read, both only below the import folder:

1. `.code-workspace` files (JSON with comments): every folder they list that exists below the import folder.
2. The recently opened folders and workspaces of the editor, from its storage file. Mount the editor's user-data folder
   read-only at `/editor` (`AIWERKSTATT_EDITOR_FOLDER`; it is the folder in the editor's configuration directory that contains `User`); the file is
   `User/globalStorage/storage.json`.

The editor knows the path on your machine (`/home/you/projects/shop`), the container knows it below `/import`. The path is
matched by its longest tail that exists below the import folder (`…/projects/shop` → `/import/shop`); a folder that does
not exist there is not listed. Texts in the app say "editor workspaces" and name no product.

## What the import does

1. **Recognises** the stack (Node.js, Python, Go, Rust, Java, .NET, Ruby, PHP, Dart, static web, Docker), a README, tests
   (test folders and files, `npm test` script) with a hint how to run them, and the Git remote (read from `.git/config`,
   never by running git in a folder that is not trusted).
2. **Makes the project card**: name = folder (or repository) name, emoji by stack, description = the first paragraph of the
   README (badges, images and links removed, 140 characters) or the description of `package.json`/`pyproject.toml`.
3. **Copies** the project into its workspace. Not copied: dependency and cache folders, symlinks, `.git/hooks`, and files
   that look like secrets (`.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `id_*`, `.npmrc`, `.netrc`, `.pypirc`; examples such
   as `.env.example` stay). The result says how many were left out. The copy is limited to
   `AIWERKSTATT_IMPORT_MAX_MB` (500) and `AIWERKSTATT_IMPORT_MAX_FILES` (20000); a bigger project is refused and nothing is
   left behind.
4. **Works on a branch.** A Git working tree gets the branch `aiwerkstatt` in the copy (`git checkout -b`, with the
   file-system monitor and hooks switched off for that call); the original history is untouched.
5. **Tells the agent** that the project is an existing one (a different first-message preamble: read first, keep the
   structure, run the existing tests; no "build a small web app from scratch").

The original is never changed: a folder is only read (and mounted read-only), a repository only cloned. Writing results
back is a separate, explicit act (publish to GitHub or copying the workspace out); the import never does it.

## Duplicates

Every import is recorded (`project_imports`: source, normalised repository address, stack, branch). The same **folder** or
the same **repository** (https and ssh spellings compare equal) is blocked with "already imported as …"; the list greys
the row. The same project **name** only warns. Deleting a project removes its record and its stored token.

## API

| Route | Role | Purpose |
| --- | --- | --- |
| `GET /api/import/sources` | member | roots, hint for the mount path, whether a GitHub account is connected, size limit |
| `GET /api/import/scan` | admin | projects found below the import folder |
| `GET /api/import/workspaces` | admin | editor workspaces and recent folders |
| `POST /api/import/repo` | member | `{url, token?, use_github?, provider, force?}` |
| `POST /api/import/folders` | admin | `{items: [{root, path, force?}], provider}`; one result row each, a failure never stops the rest |

Tokens (coordinator, reporter …) have no access to these routes.

## Checks

- `backend/tests/test_project_import.py`: recognising, scanning, path escapes, copy rules, duplicates, size limit,
  URL rules, token handling (environment only, never in the command line or the clone's config, encrypted at rest),
  a real local clone, editor workspace files and storage mapping, roles over the API.
- `scripts/import_rundgang.py`: click walk-through (WebKit 390, Chromium 1512) with the layout checker: both entry
  buttons, the three tabs, a blocked duplicate, ticking and importing, the repository import with a token (the field is
  empty afterwards, the token is only in the request body), a partial failure, a member (repository tab only), German.
