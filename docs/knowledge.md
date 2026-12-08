# Knowledge

The company's memory is a folder of plain markdown files, not a database. The files stay readable and editable with any
editor and can be backed up with any file tool; the database only holds an index that can be rebuilt at any time.

## Layout

| Folder | Kind | Use |
| --- | --- | --- |
| `memory/` | memory | facts and preferences |
| `lessons/` | lesson | rule, why, how to apply |
| `handover/` | handover | the Chief's daily handover |
| `projects/` | project | one master document per project |
| `notes/` | note | everything else, including `notes/reports/<date>.md` from the night report |

`INDEX.md` files are written automatically. Revisions are kept append-only under `.history`. Paths with `..`, hidden parts,
symlinks, other file types and the generated index files are refused.

## In the app

`#/knowledge` offers search with marked hits, a tree by kind, a safe markdown reader (no raw HTML), backlinks, history with a
line diff and restore (fresh confirmation), and an editor with the front matter as a form. Members read, admins write, guests
see nothing. A phone shows the list first, then the document as a sheet.

## Use by agents

Every task gets a context pack: the index excerpt, the project document and matching memory and lesson documents (capped at
12 KB, paths cited, secret-like parts left out). A project can ask for a reading proof (`READ:` line in the live feed).
Lessons the Chief proposes only become documents after a person accepts them.

Details: [knowledge-store.md](knowledge-store.md) (files, rebuild, history), [knowledge-view.md](knowledge-view.md) (the page).
