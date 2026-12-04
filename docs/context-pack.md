# Context pack 2.0 and reading proof per project

Behind `AIWERKSTATT_FIRM` and the knowledge area (`AIWERKSTATT_FIRM_KNOWLEDGE`). With either off, runs get the pack of
earlier versions (project `knowledge.md`, optional master-document and memory folders).

## What a new run gets (`backend/context_pack.py`, `build(..., store_dir=)`)

1. Excerpt of the store's `INDEX.md` (newest entries).
2. Project document `projects/<slug>*.md`: head, the three newest dated sections, one pitfalls section, each with path and line.
3. Up to 3 documents each from `memory/` and `lessons/` whose names or heads match key words of the order title. Words that
   occur in most documents do not count; topic `INDEX.md` files are never picked.

Total at most 12000 bytes; a document or section that looks like it holds a credential is replaced by a note.
Without a store folder nothing changes.

## Reading proof per project

`projects.reading_proof` is `on`, `off` or empty (follow `AIW_READING_PROOF`). Set it in the project settings or with
`POST /api/projects/<id>/settings {"reading_proof": "on|off|default"}` (owner or admin; refused with 409 while the
knowledge area is off). With the proof on, the first message lists the store places (project document, index, matches)
before the other places; the run must end with a `READ: <files>` line. The runner adds a progress line to the task:
ok with the files read, or still missing after the one follow-up. Nothing is aborted.
