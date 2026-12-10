# Layout check

`scripts/layout_check.py` is a standard-library script that drives Playwright (an **optional** dependency:
`pip install playwright && playwright install chromium webkit`) and measures a page the way a person sees it.

```
python3 scripts/layout_check.py --url http://localhost:8095 --widths 375,1512 --schemes light,dark --out shots/
python3 scripts/layout_check.py --file page.html --browsers chromium --out shots/
```

Options: `--click SELECTOR` (open a view before measuring), `--wait`, `--tap-min` (default 44), `--row-tolerance` (px, default 1.5),
`--max-per-kind`, `--exceptions FILE`. Exit 0 = clean, 1 = open findings, 2 = error (Playwright or browser missing, bad options).

## What it measures

| Kind | Meaning |
|---|---|
| `uneven_bottoms` | cards in one row end at different heights |
| `edges_misaligned` | full rows of a grid do not share left/right edges |
| `half_row` | the last row holds one lonely card |
| `hole_in_grid` | a gap wider than two grid gaps between neighbours |
| `duplicate` | two siblings with the same text |
| `clipped`, `clipped_ellipsis` | text cut off, or `...` although there is room |
| `select_clipped` | a drop-down shows its chosen option cut off |
| `sticks_out_of_card` | text runs past its card |
| `horizontal_overflow`, `outside_viewport` | page or element wider than the screen |
| `tap_target_small` | below the minimum, phone widths only |
| `raw_identifier` | slugs, entity ids, `undefined`, `NaN`, bare `unknown`, paths as link text |
| `page_error` | HTTP 400 or more instead of the page |

Hints (`empty_space_hint`, `ellipsis_hint`) are never red: look at the screenshot yourself. Not measurable: "inflated",
"postage stamp", readability, colour — always look at the photos.

## Exceptions

Only with a reason. In the page: `data-layout-ok="reason of at least 10 characters"` (covers children); raw text:
`data-layout-roh-ok`. As a file: `[{"kind": "half_row", "pattern": "part of element/text", "reason": "at least 15 characters", "width": 390}]`.
A missing or short reason is an error.

## Layout duty in review

Every change with visible effect is checked against: bottoms and edges aligned, no holes or lonely half rows, nothing cut off,
no raw identifiers or duplicates, tap targets of 44 px at phone width, widths 375 (small phone; 320 for the smallest, see [phone-layout.md](phone-layout.md)) and about 1500, light and dark, photos looked at.
The reviewer pastes the printed `LAYOUT: checked 375/1512 light/dark, findings n (...)` line into the finding's `layout` field;
a green decision with `n > 0` needs `override_reason` (see [review-runner.md](review-runner.md)).
