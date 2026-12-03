# Knowledge view (`#/knowledge`)

> Entry M2 of the company blueprint ([firm-blueprint.md](firm-blueprint.md), section 4.3). It is the face of the knowledge
> store ([knowledge-store.md](knowledge-store.md)): same switches (`AIWERKSTATT_FIRM` and `AIWERKSTATT_FIRM_KNOWLEDGE`), same
> routes, no new tables. With a switch off the page says so; the app behaves as before.
> **Rights:** admins read and write, members read, guests see nothing (no navigation entry, a short note on the page, no data
> call; the API answers them 403).

## Pages

| Page | Hash | What it shows |
| --- | --- | --- |
| List | `#/knowledge` | Left: search box (words match as prefixes, accents do not matter, hits are marked in a short snippet), a filter by kind with counts, and the documents as a tree by kind (each group folds). Right: a hint. On the phone only the list. |
| Document | `#/knowledge/doc/<path>` | Title, path, description, kind, type, revision, size, who changed it and when; **Edit** (admins) and **History**; the text drawn from markdown; **Linked from** (backlinks) and links without a document. On the phone the document is its own page with a back button. |
| Editor | `#/knowledge/edit/<path>` | Name, type and description as a form, the text below, **Write** and **Preview**, **Save**. A save names the revision it edited; a conflict shows the server's sentence and **Load the current version**. A credential in the text is refused with the rule names (never the value). A document that contains a credential cannot be edited here. |
| New | `#/knowledge/new/<kind>` | The same editor for a new document: pick the kind, give a name; the path (`<folder>/<name>.md`, letters of every script stay) is shown before saving. |
| History | `#/knowledge/history/<path>` | Every revision (who, when, size). Pick one: a line diff **against the current text** (what restoring would change) or **against the previous revision** (what it changed), long unchanged runs collapsed, added and removed lines marked with `+` and `−` and not by colour alone. **Restore revision n** (admins) writes the old text as a new revision after a fresh confirmation (purpose `knowledge.restore`, see [sign-in-security.md](sign-in-security.md)); the history stays. |
| Index | `#/knowledge/index[/<kind>]` | The generated `INDEX.md` or one topic index, drawn like any document; its entries link to the documents. |

## The markdown reader

The text is parsed into a small tree (headings, paragraphs, lists, quotes, fenced code, tables, rules; inline code,
strong, emphasis, links, `[[wiki]]` links) and drawn as React elements, never through `innerHTML`.

* Raw HTML is shown as the characters it is made of (`<script>` is text). HTML comments on their own line (the generated
  marker of the indexes) are not shown.
* An image shows its alt text; nothing is loaded from the text.
* A link goes only to `http`, `https`, `mailto`, or a markdown document inside the store (relative path against the
  document, `../` allowed while it stays inside; the generated indexes count). Everything else (`javascript:`, `data:`,
  `vbscript:`, `file:`, `//host`, disguised schemes with tabs or zero-width characters, a path leaving the store) becomes plain
  text. External links open in a new tab with `noopener noreferrer nofollow`.
* `[[name]]` resolves only through the links the server sends with the document; without a target it is drawn dotted.
* One line is read as markdown up to 4000 characters and link labels reach 2000, so a hostile document cannot make the
  page hang. A first level-1 heading equal to the title is not drawn a second time.

## Front matter as a form

The form edits `name`, `description` and the type (`metadata.type`, or a top-level `type`). Only a changed field changes its
line, quoting only where the plain value would not survive, lines the form does not know stay, line endings are kept, so a
document saved without a change is byte for byte the same text. A document without front matter gets one only when a field
is filled in.

## Backend changes

* `GET /api/firm/knowledge/index[?kind=]`: the generated `INDEX.md` or the topic index of one kind (washed like every read;
  nothing else can be named). Rule `firm_knowledge_index` (members and admins).
* New confirmation purpose `knowledge.restore` for `POST /api/firm/knowledge/restore`.

## Tests

`cd frontend && node --test tests/knowledge.test.mjs` pins the routes (also against the backend kinds), the rights and the
navigation (no entry for guests), the link rules with many disguised schemes, raw HTML and images staying text, no
`innerHTML` in the view files, the reader on a hostile document, the front matter round trips, the diff and the words in
both languages. `cd backend && python3 -m unittest tests.test_knowledge_view tests.test_access_roles` pins the index route,
the confirmation of a restore and the roles. `scripts/knowledge_rundgang.py` walks list, search, a document with hostile
markdown, editor and preview, save, history with diff and restore, index, a new document, German, a member and a guest at 390
and 1512 px, light and dark, and measures the layout.
