# Take your data with you

Move to another machine or reinstall without losing your history: **Settings → Your data** (installations without the
company part: account dialog → Your data).

## What the updater keeps, and what it does not

The in-app updater keeps the previous *program* version (git ref or `.update/previous`). It never touches your data
volumes and it does not make a copy of them either. This export is the copy of your data.

## What is in the file

A zip with a manifest (format `aiwerkstatt-data/1`, app version, counts, SHA-256 of every member): projects and their
files, tasks, messages, read markers, publish and import bookkeeping, model usage, the review snapshots of projects with
an unreviewed task, and these settings: company switches, automatic night update, active worker slots, model tiers.

## What is not in the file

* Provider keys and sign-ins, GitHub and import tokens, PINs, passwords, passkeys, the secret key file. Enter them
  again; the preview lists which.
* Project files that look like a key (`.env`, key and credential files) or contain one that the leak scanner
  recognises. They are listed. Message texts are washed. **Git history inside a project is copied as it is:** what was
  committed once is still in it.
* Dependency folders (`node_modules`, `.venv`, caches), git hooks, deployed containers and the agents' session memory
  (a follow-up starts a new session).
* Company records: plans, issue watch, decision register, chat. Knowledge has its own export.

## Restoring

Pick the file, check the preview, restore. Nothing is overwritten: a project whose id or folder already exists is
skipped. Tasks that had not finished come back as failed, so nothing starts by itself. Restored projects are not live;
the next task deploys them again. A file from a newer version is refused: update first.

Admins only; export and restore ask for a fresh confirmation when sign-in security is on. Files on the server are
removed after one hour. Size limit: `AIWERKSTATT_DATA_MAX_MB` (default 2048).
