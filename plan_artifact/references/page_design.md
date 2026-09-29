# Review page design

Read only to change the renderer (`scripts/render_plan.py`) or measure_page. Plan authors need
SKILL.md and `plan_format.md`, nothing here.

Job: one reviewer approves or rejects a plan. The first screen answers in 5 seconds: what it
builds, how big, what needs me. Everything else is one click away, never gone.

## Page contract (claude.ai Artifact)

- No `<!DOCTYPE>`/`<html>`/`<head>`/`<body>`. File order: `<title>`, Google Fonts `<link>`,
  `<style>`, content, the pinned mermaid `<script>`, one inline `<script>`. No other external
  scripts; code folds use plain mono, no highlighter.
- `<title>` = plan H1 cut at " — " / ": ", markdown stripped, a trailing "(Implementation) Plan"
  dropped.
- Light tokens on bare `:root`; dark under
  `@media (prefers-color-scheme: dark){:root:not([data-theme="light"])}` and
  `:root[data-theme="dark"]`, both `color-scheme: dark`.
  `body{background:var(--ground);color:var(--ink)}`.
- One wrapper with `padding-inline:16px`. The page never scrolls sideways at 390 px; wide SVGs
  and tables scroll in their own `overflow-x:auto` box. Sticky nav `top: env(safe-area-inset-top,0px)`.
- No motion: no transitions except 120 ms hover/focus colour; none under
  `prefers-reduced-motion: reduce`.
- Never use a class name mermaid injects (`label`, `node`, `edgeLabel` …).
- Without `--progress`, output is byte-identical to a render that never had the option.

## Tokens (4 hue families max: neutral, accent, amber, red)

Light: `--ground #F2F4F6 --surface #FFFFFF --sunken #E8ECF0 --ink #17202A --muted #5A6573 --rule #D3D9E0
--accent #0E6A87 --accent-soft #DDEEF3 --warn #8A4500 --warn-soft #F6E9DA --danger #A4261C --danger-soft #F7E1DE`

Dark: `--ground #0E1217 --surface #151A21 --sunken #1C232C --ink #E3E7ED --muted #97A2B0 --rule #2A323C
--accent #5DB7D5 --accent-soft #15313B --warn #F2A457 --warn-soft #3A2A17 --danger #F08A80 --danger-soft #3B1D1A`

- Accent only on: new nodes (outline), changed nodes (`--accent-soft` fill), longest-chain steps
  (only when the chain spans ≤ half the phases), active nav item, focus ring, done progress
  states.
- Warn: the flags tile when > 0; the `fixing` and `question` progress states and the progress line's
  question count.
- Danger: delete counts, `!` behavior-change rows, `failed` / `blocked` progress states.
- Everything else neutral. Saturated pixels ≤ 10% of the page.

## Type (exactly 3 sizes)

IBM Plex Sans / Plex Mono (Google Fonts) with system fallbacks.
display 24px/1.2 (600): headline, section titles, stat numbers · body 15px/1.5 ·
caption 12.5px/1.35 (labels, chips, diagram text, key lines, the asked line, the progress line).
Code spans inherit the size of their context. Uppercase + .06em tracking only on caption-size
labels.

## Icons

Lucide paths inlined as `<svg class="ic" viewBox="0 0 24 24">` (stroke currentColor, width 1.75,
no fill), 16 px, always beside a text label. Keep the Lucide ISC notice in a comment.

| Icon | Marks |
|---|---|
| `git-branch` | decision |
| `circle-help` | assumption |
| `ban` | not in this plan |
| `hand` | manual step |
| `arrow-right-left` | behavior change |
| `flag` | flag |
| `shield-alert` | risk |
| `file-plus` `file-pen` `file-x` | create, modify, delete |
| `flask-conical` | test |
| `database` | outside the repo |
| `layers` `list-checks` `files` | phase, tasks, files |
| `info` | ⓘ trigger |
| `check` `x` | done; failed or blocked (progress) |

## ⓘ popups and terms

- `<button class="info" popovertarget="p-…" aria-label="about …">` with the `info` icon, next to
  the thing it explains; `<div id="p-…" popover>` holds ≤ 3 sentences.
- Opens on click/tap and keyboard (native popover). A small script positions it under its
  trigger and also opens it on hover (desktop only; never hover-only).
- Popup text is verbatim from the `.md` sub-bullet or `%% ⓘ` line.
- A term's first visible use (figure captions, row labels, behavior changes, task labels, Why
  lines) is a `<button class="tm" popovertarget>` with a dotted underline that opens the
  definition. Never in the header or phases, never inside `<code>`, never inside a popup.

## Diagrams (pinned mermaid, themed from the page tokens)

- No node cap; one level of `subgraph`.
- Load `https://cdn.jsdelivr.net/npm/mermaid@11.17.2/dist/mermaid.min.js`, then `import()`
  `https://cdn.jsdelivr.net/npm/@mermaid-js/layout-elk@0.2.0/dist/mermaid-layout-elk.esm.min.mjs`
  and `registerLayoutLoaders` it. Call `mermaid.initialize({startOnLoad:false, theme:'base',
  themeVariables: <read from CSS tokens>, layout:'elk', flowchart:{useMaxWidth:false,
  htmlLabels:false, padding:8}})`, render each block to SVG, re-render on theme change. ELK
  draws subgraph-heavy diagrams far narrower than dagre. No ELK within 8 s, or ELK fails on one
  diagram → dagre for that diagram.
- Load the Plex faces with `document.fonts.load` before the first render: labels are measured
  then, and `fonts.ready` alone can resolve before any face is requested.
- Natural size (each ≤ 1064 × 860 px), centred in an `overflow-x:auto` box; never shrink text
  below 12 px. A drawing wider than the column widens into the page margins, up to the viewport
  less 24 px a side; past that it scrolls inside its box.
- Figures of a section sit in one two-column grid in authored order, each full width; two in a
  row that each fit half the column (`w + 24 ≤ half`) pair up, greedy, left to right. One
  column under 640 px.
- Diff by file: the renderer appends `classDef` + `class` lines to the source it embeds (never
  to the `.md`): new → `pvnew` 2px `--accent` stroke; changed → `pvmod` `--accent-soft` fill
  (After only); gone → `pvgone` dashed stroke + `--muted` text (Before only). A node's fact
  comes from its file row (created or absent at `--base` = new; modified, moved in or committed
  = changed; deleted or moved away = gone), a `path::name` node's from that name in the file at
  `--base` (else the working tree; no `def`/`class`/`name =`/`name:` line = new, else changed),
  an ⓘ node's from the plan files its ⓘ names, any other node's (including parts outside the
  repository) from its label against the other side.
- Each figure's key names only the marks it draws: "accent = new", "tinted = changed",
  "dashed box = gone", "dashed arrow = failure or optional path".
- Node popups: an ⓘ node shows its written `%% ⓘ` text; a single-file node shows a
  computed one: `<repo path>` · `created #n` / `modified #n, #m` / `moved #n` / `deleted #n`,
  one entry per verb in task order, or `not changed by this plan`. A task that only commits the
  file reads `created` / `modified #n (git add only)` by `--base`, else
  `committed #n (git add only)`. A `path::name` node: `<path::name>` · `new symbol` /
  `changed symbol` · the file's entries.
- After render the script finds each node by id, adds `role="button" tabindex="0"` and a small
  info glyph, and opens the popover on click/Enter. Workflow steps get no popup; the caption's
  task chip carries the trace.
- Fallback: if the script fails to load, the `<pre>` mermaid source stays visible (never blank).
- `<figure>` + `<figcaption>` (the takeaway caption); `role="img"` + `aria-label` on the svg.

## Layout (max-width 1120 px)

1. **Header**: caption-size eyebrow `plan · <title> · <code>sha8</code>` (code never
   uppercased) · headline (display) · **asked line** directly under the headline: an `asked`
   caption label, then the Asked text, caption size, muted; label and text are separate blocks
   (a flex row), so a 25-word Asked stays within the block limit; when decisions are marked
   `added`, a warn-coloured `+ N added` link to `#decisions` ends the row · 4 **stat tiles** (tasks, files,
   test functions, flags; number display, label caption; flags tile warn and a link to `#flags`
   when > 0) · the **progress line** under the tiles when `--progress` is given.
2. **Needs-you strip** (first screen): `needs you` chips for decisions with a real choice (not
   `rejected: none`), manual steps and assumptions (`circle-help`), then `check` and a chip for
   behavior changes (merged rows); each links to its block.
3. **Build phases** (first screen): horizontal stepper, one step per phase: `layers` icon, phase
   name, task chips `#n`. Steps on the longest chain carry an accent top bar only when the chain
   spans ≤ half the phases. Wraps to vertical under 640 px. Key line: "#n = task, runs in this
   order" (+ " · accent = longest chain" when drawn).
4. **Needs you**, titled "N need you · M to check" (N = decisions with a real choice + manual
   steps + assumptions, M = behavior changes): decisions (id tag + label + marker chips + task
   chips + ⓘ; a marker chip is caption size in warn: `overruled by user`, `added by user`,
   `default on proceed`, `inherited from repo`; a no-choice decision is a quiet row: muted icon
   and label, a `no real choice` tag), manual
   steps (label + task chips + ⓘ), **Assumptions** (`circle-help`, id tag, label, task chips, ⓘ
   from the sub-bullet), **Not in this plan** (`ban`, id tag, label, ⓘ from the sub-bullet). The
   id tag (`D1`, `A1`, `N1`) is mono caption size, muted, outside the counted label. Then
   behavior changes as a 4-column table
   `subject · old → new · #n` (one row per distinct change, every task that writes it; `!` rows
   in danger with a key line "! red = breaks existing callers"), flags grouped by rule: `flag`
   icon, rule text ≤ 10 words, count, task chips; the paths in the group's ⓘ.
5. **Architecture**, titled with the non-zero counts of drawn parts, the noun on the first:
   "2 new parts · 1 changed · 1 gone", "1 changed part" (a part = one `path::name`, else one
   file, else one label; counted once however many figures draw it); "No part changes" when
   none: every Before / After figure in authored order, paired as above; titles are the
   captions.
6. **Workflow**, titled "N steps, M failure or optional paths": every figure, paired as above.
7. **Build order** (≥ 2 tasks), titled "Longest chain: k of n tasks": the task graph (transitive
   reduction), each node a link to its task row (`data-linkmap`). The longest chain is in accent
   under the same rule as the phase steps; key: "A → B = B needs A · implied arrows left out"
   (+ " · accent = longest chain" when drawn).
8. **Files**: one row per top-level area (common prefix up to depth 3), `files` icon, path, only
   the non-zero counts of `+n ~n −n`, `n run only`, `tests n` (−n in danger), task chips (more
   than 6 → "N tasks"). The full tree in a closed fold whose legend explains `C M T D R ?`.
9. **Risks**: one row per `### Risks` line: `shield-alert` icon, label, owning task chip; the
   verbatim Review Focus line in ⓘ. Global Constraints: closed fold with count.
10. **Tasks**, titled "Task text as executors get it": one row per task: `#n` · `**Label:**` or
    heading · Why (muted) · `needs #a #b` (the build-order arrows into it) · the progress chip
    when given. Row is a `<details>`; open = verbatim `task_brief` text, code blocks in nested
    folds. Expand/collapse-all buttons in the section heading.
11. **Terms**: closed fold ("show"), `term · definition` rows.
12. **Footer**: caption `rendered from <code>path</code> · spec <code>file</code> · sha
    <code>sha8</code>`: the only place the plan's path appears.

Section heads: display-size title, computed from the plan (counts), no eyebrows. Claims live in
the diagram captions. Cards (border + radius) only for stat tiles and phase steps. No emoji, no
accent rails, no shadows.

## Roadmap strip (a plan named by a roadmap)

Emitted only when a `<project>.roadmap.md` names the plan (`references/plan_format.md` §12).

- **Place**: above the eyebrow, the page's first row: `<project> · roadmap`, then one chip per
  stage in roadmap order, caption size, wrapping.
- **Chip**: `check` icon (accent) for `done`; the stage label; on this plan's chip, once its
  run has events, the task bar (one segment per task, coloured as the progress overlay); `k/N`
  done on a `running` or `stopped` chip; every chip not `done` ends with `· <state>`
  (`running`, `stopped`, `planned`, `next`, `later`, `deferred`); a stage with an indented line
  gets an ⓘ popover.
- **Colours**: this plan's chip active (`--accent` border, `--accent-soft` fill); `stopped` in
  danger; every other chip muted. Only the page's tokens, no motion.
- **Hooks**: `data-m="roadmap"` on the strip; every strip part (the strip, its style, its
  popovers) carries `data-rm`. The `first_screen` check includes the strip when present.

## Progress overlay (`--progress FILE`)

Input: plan_execute's `progress.jsonl`, parsed with the stdlib; render_plan never imports
plan_execute. One JSON object per line: `t`, `task` (a number, or `null` for run events),
`state`, and optional `commit`, `verdict`, `findings` `{critical, high, medium, low}`, `round`,
`note`, `base`. The latest event per task wins; keys it omits carry forward from earlier events;
unknown keys are ignored.

- Task states: `queued` `running` `review` `fixing` `done` `failed` `blocked` `question` `skipped`.
  Run states: `run_started` `final_review` `run_done` `run_stopped`.
- **Progress line** under the tiles, hook `data-m="progress"`, caption size, first screen:
  `3 of 13 done · Task 4 in review · 1 failed`, plus a static bar. No motion.
- **Phases**: each step shows `k/n done`; a phase whose tasks are all done shows `check` in
  accent.
- **Task rows** get a state chip: `done` = accent + `check`; `queued` `running` `review`
  `skipped` = neutral; `fixing` `question` = warn; `failed` `blocked` = danger + `x`. Then the short commit sha in
  code, the verdict (`approve` / `needs-attention`) with finding counts `c/h/m/l`, the fix round,
  and the note.
- Colours stay within the 4 families. measure_page passes on a page rendered with
  `examples/widget_cache.progress.jsonl`.

## Sidecar JSON (`--json`)

Title, headline, `sha8`, path, counts (`tasks`, `files`, `tests`, `flags`, `decisions`,
`choices`, `overruled`, `added`, `defaults` …), lint errors, flags, phases, operator steps,
risks, behavior changes, terms, areas, tasks (with `brief_sha256` of each `task_brief` text),
plus:
- `asked`; `decisions[]` (id, label, tasks, detail, `choice`: false for `rejected: none`,
  `markers`: `overruled` / `added` / `default`);
  `assumptions[]` (id, label, tasks, detail); `out_of_scope[]` (id, label, detail);
- `diagrams[]`: block, side, caption, claim, tasks, node and edge counts, new / changed / gone
  labels, `files` (node id → path), `symbols` (node id → name), `info_nodes` (ids with a
  written ⓘ);
- with `--progress`: `progress: {task: {state, commit, verdict, findings, round, note}}` and the
  run-level `{started, done, failed, current}`;
- with a roadmap: `roadmap: {project, path, stages[]}`, each stage `id`, `label`, `state`,
  `date`, `plan`, `done`, `total`, `active`, `info`.

## Measure checks (measure_page; any failure = not done)

Every text limit in SKILL.md · 0 visible blocks > 25 words · popups reveal ≥ 30 words and open
on click/focus · ≤ 3 text sizes · no emoji · saturated ≤ 10% · ≤ 4 hue families · first screen
holds headline + tiles + needs-you + phases, and the roadmap strip, asked and progress lines when present (all
end above y = 900 at 1280 × 900) · every Architecture node opens a popup (written or computed) · page never
wider than the viewport · each diagram drawn ≤ 1064 × 860 px · the plan path appears once, in
code font, not uppercased. `scripts/measure/README.md` lists each check.

## Measurement hooks (renderer emits; measure_page reads)

The page sets `window.__planReady = true` after every diagram has rendered (or failed to).

| Hook | On | Limit checked |
|---|---|---|
| `data-m="roadmap"` | the roadmap strip (when a roadmap names the plan) | first screen |
| `data-m="headline"` | the headline | 8 words |
| `data-m="asked"` | the asked line | first screen |
| `data-m="tiles"` > 4 × `data-m="tile"` | stat tiles | first screen |
| `data-m="progress"` | the progress line (with `--progress`) | — |
| `data-m="needs"` | needs-you strip | first screen |
| `data-m="phases"` | build-phase stepper | first screen |
| `data-m="title"` | every section title and figcaption | 8 words |
| `data-m="label"` | every row / card / chip / task label and `**Why:**` text | 10 words |
| `data-m="bc-old"`, `data-m="bc-new"` | the two sides of a behavior change | 6 words each |
| `data-m="verbatim"` | plan text shown as-is (task bodies, constraints, code) | exempt |
| `figure[data-m="diagram"]` | each diagram; mermaid `g.node` / `.edgeLabel` inside | node 4, edge 3 words |
| `[popover]` + `[popovertarget]` | ⓘ popups and their triggers | 40 words, 3 sentences |
| `data-info="<popover id>"` | each diagram node with an ⓘ | — |
| `data-linkmap` on the build-order figure | node id → task row id | — |

Word counting as in `plan_format.md` §5; on the page, one rendered `<code>` = 1 word.
