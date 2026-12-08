# Night report

One report per local day (default 05:30; a time missed because the worker was down is caught up the same day). It covers the
window since the previous report, at most 7 days.

## Sections

Every part of the company registers its own section; a part that is switched off, missing or failing leaves its section out
and never blocks the report. Built in: tasks, releases, updates, quota, heals and stalls, open questions, decisions due, other
notices. Items are ordered overdue, attention, info, each with a plain-language message that the app translates (English and
German).

## In the app and on disk

The report is a page you can tick through; ticks are stored with the report. It is also written as a knowledge note
`notes/reports/<date>.md` with one `- [ ]` line per item (a tick rewrites it as `[x]`). At most 120 reports are kept. After
building, one short message announces it through the notifier (level A, respecting quiet hours); the default channel is none.
The Chief is woken by the `night_report.ready` event, so a morning handover can build on it.

Building by hand replaces today's report, keeps the ticks and sends nothing. Admins and the coordinator token read; members
see nothing.

See [notify.md](notify.md) for the section register, notifier channels, washing of outgoing text and the routes.
