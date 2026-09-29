# measure_page: score a plan page against SKILL.md + references/page_design.md

## Install once

```bash
mkdir -p ~/.cache/plan_artifact
cp package.json ~/.cache/plan_artifact/      # from this folder
cd ~/.cache/plan_artifact && npm install
```

Needs node ≥ 18, a Chromium or Chrome binary, and Pillow in the python that runs `color_profile.py` (`python3 -m pip install pillow`).

Lookup order for the node deps (undici, mermaid): `$MEASURE_NODE_MODULES`, then `~/.cache/plan_artifact/node_modules`, then `node_modules` next to this file. Other env: `MEASURE_CHROMIUM` (default: the first of `chromium`, `chromium-browser`, `google-chrome`, `google-chrome-stable` on `PATH`), `MEASURE_PYTHON` (default `python3`).

## Run

`node measure_page.mjs PAGE.html OUT_DIR` → `measure.json`, `measure.md`, `desktop-{light,dark}-first.png`, `phone-light-first.png`, `desktop-{light,dark}-full.png` (≤ 16000 px). Exit 0 once scored, last line `PASS n/N · words W · height H screens`; exit 2 on a usage error or a missing dep (node modules, Chromium, Pillow), with the reason printed.

One run at a time: the Chromium profile `/tmp/measure-page-chrome-profile` is shared. The page is wrapped like the claude.ai host (doctype, viewport meta, `body{background:#fafaf9}`). `mermaid@*/dist/mermaid.min.js` from jsDelivr is served from the local copy. Runs: 1280×900 light, 1280×900 dark (`data-theme="dark"` + dark media), 1280 with reduced motion, and 390×844 mobile. Ready means `window.__planReady === true`; a page with bare `pre.mermaid` and no mermaid of its own gets mermaid injected. Timeout cap: 20 s, then 5 s after the first timeout.

## Fallback: first-screen shots only

When measure_page cannot run (node or its deps missing) but a Chromium binary exists, take the two first-screen shots with that same binary (`CHROMIUM` = `$MEASURE_CHROMIUM`, else the first of the names above on `PATH`). The page loads mermaid from jsDelivr, so this needs the network; nothing is scored.

```bash
CHROMIUM --headless=new --disable-gpu --no-first-run --hide-scrollbars --window-size=1280,900 --virtual-time-budget=15000 --screenshot=OUT_DIR/desktop-light-first.png file://PAGE.html
CHROMIUM --headless=new --disable-gpu --no-first-run --hide-scrollbars --window-size=390,844 --virtual-time-budget=15000 --screenshot=OUT_DIR/phone-light-first.png file://PAGE.html
```

`PAGE.html` and `OUT_DIR` are absolute paths. A snap Chromium writes only under the home folder. No Chromium at all → the handoff says `first screen not checked: <why>`.

`color_profile.py`: saturated pixel = HSV s ≥ .35 and v ≥ .35 (image downsampled 3×), 24 hue bins, family = adjacent bins each ≥ 2% of saturated pixels. `diagram_share.py measure.json` prints the share of page height taken by diagrams.

Words: whitespace tokens. One `<code>` element = 1 word. Tokens with no letter or digit (`·` `→` `|` `—`) and `#n` = 0. Skipped: `[data-m=verbatim]`, closed folds, closed popovers, SVG text. Blocks = nearest non-inline ancestor.

| check | pass when |
|---|---|
| `page_ready` | every run became ready within the cap |
| `blocks_le_25` | no visible text block > 25 words (1280, folds closed) |
| `popups_depth` | all `[popover]` text totals ≥ 30 words |
| `popups_open` | ≤ 25 reachable `[popovertarget]`: focus + real click opens, Escape closes. Every `[data-info]` node opens on click. Enter is counted but not required |
| `type_sizes_le_3` | ≤ 3 rendered font sizes (0.5 px) on visible text with letters, incl. SVG (× CTM scale) |
| `no_motion` | 0 running or declared animations, no transition > 0.12 s; with reduced motion, 0 of either |
| `no_emoji` | no Extended_Pictographic / Emoji_Presentation except ⓘ ℹ and arrows, in visible and popover text |
| `saturated_le_10pct` / `hues_le_4` | full-page light and dark: saturated pixels ≤ 10%, ≤ 4 hue families |
| `first_screen` | `headline`, `tiles` (4 × `tile`), `needs`, `phases` exist and end above y = 900; `roadmap`, `asked` and `progress` are optional and, when present, also end above y = 900 |
| `headline_le_8` `titles_le_8` `labels_le_10` `bc_sides_le_6` | `data-m` hooks within the SKILL.md limits (a hookless page fails `no hooks`) |
| `node_labels_le_4` `edge_labels_le_3` | `g.node` / `.edgeLabel` in `figure[data-m=diagram]` |
| `nodes_have_info` | every `g.node` in architecture figures (`[data-kind=architecture]`; with no `data-kind`, every figure outside a section whose id or heading says "workflow") has `data-info` naming a `[popover]`. Workflow and build nodes are exempt |
| `popups_le_40w_3s` | each popover ≤ 40 words, ≤ 3 sentences (split at `.?!` + space + capital / digit / code, never after `e.g.` / `i.e.`) |
| `no_hscroll` | scrollWidth ≤ viewport at 1280 and 390, folds closed and all open. Offenders = outermost overflow not inside a scroller |
| `hosts_allowed` | requests only to local, fonts.googleapis/gstatic, cdn.jsdelivr.net `/npm/`, cdnjs |
| `console_clean` | no console.error, uncaught exception or error log (offline font failures only noted) |
| `contrast_body` | ≤ 400 sampled HTML text elements: WCAG ≥ 4.5 (≥ 3 large) vs composited ancestor background, light and dark |
| `diagram_size` | every drawn diagram ≤ 1064 × 860 px at 1280 |
| `path_identity_once` | the plan path appears once, in `<code>`, never uppercased |

Numbers (not graded): visible words, page height in px and screens (÷900 at 1280, ÷844 at 390), details, popovers, triggers, diagrams with nodes / edges / labelled edges. `fixture_ok.html` scores 24/24; `fixture_bad.html` scores 1/24 (its two small diagrams pass `diagram_size`).
