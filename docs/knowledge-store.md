# Knowledge store

Plan entry M1 of the company part (see [firm-blueprint.md](firm-blueprint.md), section 4.3 and decision AD-6). Everything
here runs only while `AIWERKSTATT_FIRM=on` and the area switch `AIWERKSTATT_FIRM_KNOWLEDGE` is not `off`. With the master
switch off the app behaves exactly as before: no folder is created, the routes answer 404, the worker job is skipped.

## Files are the source

The knowledge lives in plain markdown files in one folder: the `knowledge` volume, mounted at `/knowledge-store` in the
`web` and `firm` containers (`AIWERKSTATT_KNOWLEDGE_ROOT`; without it `<data>/knowledge`). The files stay readable and
editable outside the app and can be backed up with any file tool. The database only holds an index that can be rebuilt
from the files at any time.

```
memory/       kind memory     facts and preferences
lessons/      kind lesson     rule + why + how to apply
handover/     kind handover   daily handover
projects/     kind project    one master document per project (projects/<slug>.md)
notes/        kind note       everything else (the night report writes notes/reports/<date>.md)
INDEX.md                      written automatically
<folder>/INDEX.md             topic index per kind, written automatically
.history/<path>/              revisions (append-only copies) and revisions.jsonl
```

The folder decides the kind. A document uses the common agent memory format; all three fields are optional (without
`name` the file name counts, without `description` the first paragraph):

```markdown
---
name: dark-mode
description: Users want both themes
metadata:
  type: feedback
---

The text, with links like [[release-rules]] or [the handover](../handover/2026-12-01.md).
```

Names and paths may use letters of every script (`memory/Übergabe.md`). Paths with `..`, absolute paths, backslashes,
hidden parts (`.history`), other file types, symlinks and the generated `INDEX.md` files are refused.

## Index, search and links

* `knowledge_index`: one row per file (path, kind, name, title, description, type, revision, hash, size, date, who).
* `knowledge_fts`: SQLite FTS5 with `unicode61 remove_diacritics 2`, so `uber` finds `Über`. Every word must match as a
  prefix; name, title and description weigh more than the text. Results carry a short snippet.
* `knowledge_links`: `[[name]]` (also `[[name|label]]`, `[[name#part]]`) and relative markdown links to `.md` files.
  A wiki link resolves by front matter name, then by file name, then by path; links in code blocks are no links. The
  reverse direction gives the backlinks. A link to a document that appears later resolves on its own.

`INDEX.md` lists the documents newest first and never has more than 150 lines; the rest is pointed to in the topic
indexes (one per kind folder, at most 400 lines). Both are rewritten only when their text changes, so a second build
leaves every file untouched.

## The file watcher

The company worker runs the job `firm-knowledge` every tick (`AIWERKSTATT_FIRM_TICK`, default 30 s). It compares size and
modification time of every file with the index (no inotify, so it works the same on every host and volume driver), reads
only what changed, records a revision for a changed text, re-indexes it and rewrites the indexes. The web app scans on its
own at most every ten seconds before a read, so the store also works when the worker is not running (running from source).

## Revisions

Every saved text is copied to `.history/<path>/000001.md`, `000002.md` ... before the file itself is replaced (atomic
rename). Copies are created exclusively and never changed; `revisions.jsonl` next to them records revision, time, who,
hash and size. A change made outside the app gets its own revision (`by: outside`), also when the app saves on top of it.
Restoring an earlier revision writes it as a NEW revision; deleting a document keeps its history, so it can be restored.
A save names the revision it edited (`base_rev`, 0 for a new document); a different current revision is a conflict (409).

## Washing on save

Every save is checked with the rules of the leak scanner (`backend/firm/wash.py`, profile for text between people, so
commit hashes stay). A finding refuses the save with status 422 and the names of the rules; the value is never stored,
logged or returned. A file written outside the app that contains a credential is indexed with washed text only, shown
washed and marked not editable, and its revision is recorded without a copy.

## Adopting the old places

Once per source (marker in `firm_kv`), byte for byte and keeping the file date, the store copies in:

| Source | Target |
| --- | --- |
| `<vault>/<slug>/knowledge.md` (the per-project knowledge file) | `projects/<slug>.md` |
| `AIWERKSTATT_KNOWLEDGE_DIR` (master documents for the context pack) | `projects/<same path>` |
| `AIWERKSTATT_MEMORY_DIR` (memory files and topic indexes) | `memory/<same path>` |
| `<data>/knowledge` (night reports from before the volume) | the same path |

Nothing is ever overwritten: an existing equal file is left alone, an existing different file is reported as a conflict.
Files with a credential, non-UTF-8 files and files over 1 MB are skipped with the reason. Running it twice changes
nothing. The worker mounts the vault read only; mount your own folders read only into the `firm` service as well (see the
comments in `docker-compose.yml`), or start the adoption from the web app (`POST /api/firm/knowledge/adopt`).

The context pack of new runs still reads the old places; plan entry M3 switches it to the store.

## Import and export

`GET /api/firm/knowledge/export` returns a zip of every document plus the generated indexes, byte for byte
(`?history=1` adds `.history`). `POST /api/firm/knowledge/import` takes a zip (raw body or form field `file`). Every
entry is checked before anything is written: path (no `../`, no absolute paths, no links), size (1 MB per document, 50 MB
per archive, 200 MB unpacked, 5000 entries), UTF-8 and washing. Equal files are left alone, different ones are conflicts
unless `?overwrite=1` (then a new revision, history kept). `INDEX.md` files and `.history` in the archive are ignored.
Importing the same archive twice changes nothing.

## Routes and roles

| Route | Who |
| --- | --- |
| `GET /api/firm/knowledge` (list, counts, `?kind=`) | members and admins |
| `GET /api/firm/knowledge/search?q=&kind=` | members and admins |
| `GET /api/firm/knowledge/doc?path=` (text, links, backlinks) | members and admins |
| `GET /api/firm/knowledge/index[?kind=]` (the generated `INDEX.md`, or one topic index) | members and admins |
| `GET /api/firm/knowledge/revisions?path=[&rev=]` | members and admins |
| `GET /api/firm/knowledge/export` | members and admins |
| `PUT /api/firm/knowledge/doc` (`path` + `content`, or `kind` + `name` + `description` + `body` + `type`; `base_rev`) | admins |
| `DELETE /api/firm/knowledge/doc` | admins |
| `POST /api/firm/knowledge/restore` (`path`, `rev`; fresh confirmation, purpose `knowledge.restore`) | admins |
| `POST /api/firm/knowledge/import` | admins |
| `POST /api/firm/knowledge/adopt` (`force`) | admins |
| `POST /api/firm/knowledge/rebuild` | admins |

Guests have no access to knowledge at all, and no service token reaches these routes yet. Every write leaves a line in
the audit chain (`knowledge.save`, `knowledge.delete`, `knowledge.restore`, `knowledge.import`, `knowledge.adopt`). The
rows are in `backend/firm/access.py`; the view in the app is described in [knowledge-view.md](knowledge-view.md).

## Files

* `backend/firm/knowledge.py`: store, index, revisions, adoption, zip.
* `backend/knowledge_api.py`: routes.
* `backend/tests/test_knowledge_store.py`: round trip byte-equal, kinds, INDEX.md, links and backlinks, umlauts, search,
  canary credential refused, path and symlink escape refused, revisions and restore, adoption twice, zip, roles, switch.

## Context pack 2.0 and reading proof per project

With the knowledge area on, the context pack of a new run reads from the store: an excerpt of `INDEX.md`, the project
document (`projects/<slug>*.md`: head, newest dated sections, pitfalls) and up to three `memory/` and three `lessons/`
documents that match key words of the order. The pack stays within 12 KB, cites paths and lines and leaves out
documents and sections that look like they hold a secret. Without the store folder the pack is the same as before.

The reading proof can be set per project (project page: default, on, off). It overrides `AIW_READING_PROOF` while the
knowledge area is on; the reading list then names the same store places. The result (ok, or still missing after the
follow-ups) is posted to the task's live feed; a missing proof never aborts a run.
