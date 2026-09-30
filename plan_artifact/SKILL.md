---
name: plan_artifact
description: Use when the user asks for a plan, spec or design before coding, or when the work needs a design choice and several reviewable tasks (file count alone is not a reason). Runs a planning discussion in chat, keeps a decisions file, writes a lean task plan, lints and renders it, and publishes a visual review page. Hands the approved plan to plan_execute.
---

# Plan artifact

Turn a request into an approved, focused plan of attack: decisions settled in chat, a lean task
list an executor runs task by task, and a review page where every unit of information starts as
a visual and text is what is left over. The plan `.md` is the only file the executor reads; the
page is what the user reviews.

Skip this skill for one obvious edit, unless the user asks for a plan.

## Scripts

`<skill>` = the folder containing this SKILL.md. Write its absolute path into commands; no shell
variables. Needs python3 ≥ 3.9, git and the Artifact tool. `measure_page` also needs node ≥ 18
with its deps in `~/.cache/plan_artifact/node_modules`, a Chromium or Chrome binary, and Pillow
for `python3` (setup: `<skill>/scripts/measure/README.md`).

| Script | Does |
|---|---|
| `scripts/render_plan.py` | lint; HTML page; JSON sidecar; `--progress FILE` run overlay |
| `scripts/task_brief.py` | `PLAN N`: task N's text exactly as the executor gets it; `PLAN --list [--json]` |
| `scripts/measure/measure_page.mjs` | scores a rendered page against every limit below |
| `scripts/render_all.py` | renders every plan in a folder (regression) |

## Where files go

- REPO = the git root of the repository the plan changes.
- `<plans>` = the repo's existing git-ignored plans folder: a `docs/*/plans/` or `docs/plans/`
  that `git -C REPO check-ignore` reports. None → `docs/plans/`. Not ignored → add `<plans>/`
  to `.git/info/exclude` by default (no tracked file changes) and say so in one line of the
  first reply: not a question, outside the question budget. Ask only when plans should be tracked.
- Plan: `<plans>/YYYY-MM-DD-<topic>.md`. Decisions: `<plans>/YYYY-MM-DD-<topic>.decisions.md`,
  named in the plan header `**Decisions:**` by a path from the repo root (recommended: it
  resolves during a worktree run), or a bare name next to the plan. Lint looks from the repo
  root, the root of the repo the plan sits in, then the plan's folder.
  Retro (plan_execute writes it): `<plans>/YYYY-MM-DD-<topic>.retro.md`.
- Roadmap: `<plans>/<project>.roadmap.md`, one per multi-plan project; every plan it names
  shows it on top (`references/plan_format.md` §12).
- Page, sidecar, measure output: the session scratchpad, or `<plans>/` if the user asks.

## Flow

1. **Discuss** in chat as planning partners. Read `references/discussion.md` before the first reply.
   - Restate the ask in one line. Read the code it touches before proposing anything.
   - Real choice → 2–3 options, a one-line trade-off each, and a recommendation. No real
     choice → one line; its Decided line reads `rejected: none (no real choice)`.
   - Push back with evidence when the ask rests on a wrong assumption, contradicts the code, or
     has a simpler alternative. Evidence = a `file:line`, a measured number, or a doc quote;
     repetition is not evidence.
   - The user states a fact you can't check, or picks other than your recommendation → the
     Decided item says `overruled by user`; an unchecked fact is also an Assumption.
   - A choice resting on a fact the code can't settle → check the fact, or record the fact as an
     Assumption with how it fails.
   - Stack: every plan states language and version, env, test tool and added dependencies. Code
     staying in its repo → one Decided line marked `inherited from repo`, with its evidence. A
     fresh start, or work leaving its repo (new package, standalone tool, public release) → the
     stack pass (`references/discussion.md` §10).
   - Ask 1–3 questions per reply, the one that blocks most first, as clickable choices
     (`AskUserQuestion`): 2–4 options each, the recommended option first with ` (Recommended)`
     ending its label. Numbered text questions only when that tool is unavailable. Ask only
     what blocks a decision the plan needs; never what the code answers.
   - No round limit: the discussion runs until every Open item is settled. A question back →
     answer it with evidence, then ask the point again.
   - A user's extra beyond the Asked line ("can it also …?") → one-line scope question with a
     recommendation. Yes → its Decided item says `added by user`; no → Not in this plan.
   - Separate plans only when each part is reviewable and mergeable alone and about 3+ tasks,
     or has its own owner or ship date.
   - Update the decisions file as each point settles. Defer an Open item only on the user's reply.
   - **Exit:** Open is empty (or every item in it was deferred by the user; Open points are `- `
     list items, prose under `## Open` is not read), or the user says to proceed while items
     are open ("go ahead"): then an open choice becomes a Decided item marked
     `default on proceed`, an open fact an Assumption. Post, each under its own heading:
     defaults, added items, inherited items, the other Decided lines, Assumptions, Not in this
     plan, then one size line `≈ N tasks · M files`, and go straight on to step 2 in the same
     reply. One proceed only: never ask "Write the tasks?". A later change request edits the
     decisions file and the plan, then steps 4–5 again.
2. Read `lessons.md` (next to this file). Apply every rule that fits.
3. Write the plan `.md` (`references/plan_format.md`). Run its self-check. A plan that is one
   stage of a larger project gets its stage line (`plan: <stem>`) added or updated in that roadmap.
4. Lint, render, measure:
   ```
   python3 <skill>/scripts/render_plan.py PLAN --lint
   python3 <skill>/scripts/render_plan.py PLAN --out PAGE --json SIDE --repo-root REPO --base REV
   node <skill>/scripts/measure/measure_page.mjs PAGE OUTDIR
   ```
   - `--lint` → 0 errors (exit 0). Body flags do not block; fix every one that is not intended.
   - REV = the commit the plan starts from (`git -C REPO rev-parse HEAD` while planning).
   - measure_page → last line `PASS n/N` with n = N; failures listed in `OUTDIR/measure.md`. Over a
     limit → cut or split, never raise. Run one measure_page at a time (shared browser profile).
   - measure_page cannot run (exit 1 or 2, no `PASS` line) → fix the setup if you can; else write
     `measure not run: <why>` in the handoff and take the desktop 1280×900 and phone 390×844
     first-screen shots with the same Chromium (`scripts/measure/README.md`, "Fallback"). No
     Chromium → `first screen not checked: <why>` in the handoff. Never claim it passed.
   - Before the first publish: the gap check (`references/gap_review.md`), Codex else a Claude
     agent. A `reading` finding → fix the plan text; a `decision` → an Open item (step 1).
5. **Publish** PAGE privately with the Artifact tool, as rendered (the renderer emits the page
   contract). First publish: `icon` `checklist`, `description` = the Goal line. Then add
   `**View:** <url>` to the plan header (it does not change `sha8`). After every plan edit,
   repeat step 4 and republish to the same URL (same `file_path` in this session; in a new
   session `read` the URL, then publish with `url`).
6. **Hand off:** the link; one sidecar line `counts.tasks · counts.files · counts.flags ·
   counts.decisions · counts.assumptions`; the test table (`references/plan_format.md` §6);
   then "Approve and I'll run it with plan_execute." On approval, hand PLAN to plan_execute.

## The one rule

> Show it if it can be shown. Say it in ≤ 10 words if it must be said. Put anything longer on
> demand, **unless missing it could cause a mistake**; then it stays visible, in one line.

## Exactness rules (never traded for brevity)

1. **Identifiers verbatim**, in code font (backticks in captions and labels; diagram node labels
   are the one exception). Never paraphrase a path, function, column or value.
2. **Numbers are computed** by the renderer from the `.md`. A number written in the Plan View
   either counts parts its figure draws ("four copies") or appears verbatim in the plan body.
3. **Must-know stays visible**, one line each: decisions (an overruled, added or defaulted one
   with its chip: `references/plan_format.md` §5), assumptions, behavior changes, manual steps,
   anything touching data outside the repo, plan-check flags. Rationale goes behind ⓘ.
4. **Diagrams draw reality.** Every component and edge the change touches is drawn; every node
   traces to a file or task. Never merge away a real part to look simpler.
5. **Every claim is true.** A caption, title or label says only what the drawing and the plan
   show: counts match what is drawn; "one", "every", "never" are checked against task text.

## Decision ladder

For each thing the Plan View must convey, use the first form that works:

1. **Diagram**: structure before/after, workflow (`### Architecture`, `### Workflow`)
2. **Before → after pair**: any behavior change (`**Behavior changes:** old → new`)
3. **Item label ≤ 10 words**: decision, assumption, manual step, risk, out-of-scope item
4. **ⓘ sub-bullet**: rationale, caveats (≤ 3 sentences)
5. **Term**: a word a reviewer new to the project would not know (`### Terms`)
6. **Task text**: everything else; the page shows it verbatim, one click from its row

Never a paragraph in the Plan View. The renderer fixes colour, type, icons, layout and every
count; the author controls words and diagrams.

## Text limits (hard: `--lint` and measure_page fail on any overrun)

Limits, not targets. Over → cut, never raise.

| Surface | Limit |
|---|---|
| Headline | 8 words; states the takeaway |
| Asked | 25 words, one line |
| Diagram caption | 8 words; the claim the figure proves |
| Phase name, node label | 4 words |
| Edge label | 3 words: a verb, or on a branch the condition that picks it |
| Row / chip / task label, `**Why:**`, decision, step, risk | 10 words |
| Assumption label, Not-in-this-plan label | 10 words |
| Behavior change | 6 words per side of `old → new` |
| Any visible text block | 25 words |
| ⓘ popup (sub-bullets, `%% ⓘ` lines) | 40 words, 3 sentences |
| Terms definition | 20 words |
| Diagram drawing | 1064 × 860 px at 1280 wide |

How words and sentences are counted: `references/plan_format.md` §5. Plan-body text shown on
the page (task headings, Review Focus lines) obeys the same limits: when it runs over, the Plan
View supplies a short label and the original sits one click away. Cut filler first ("in order
to", "note that", hedges, adjectives). Then cut again.

## Diagrams

`Before · ` and `After · ` Architecture figures (all-new code: After only) and at least one
Workflow figure. Every source `.py` file in a Files list is drawn (lint `file-undrawn`;
`tests/`, `test_*`, `__init__.py`, `conftest.py` exempt). A caption claims only what its
figure draws. Syntax, ids, tracing, density and the new / changed / gone marks:
`references/plan_format.md` §5.

## Before handoff

- [ ] First screen: read `OUTDIR/desktop-light-first.png` and `OUTDIR/phone-light-first.png`
      (from measure_page or the fallback shots). From the images alone, within 5 seconds: what
      it builds, how big, what needs me? The Asked line matches the user's words. No images
      possible → the handoff says `first screen not checked: <why>`.
- [ ] Decisions file current; every Decided, Assumption and Not-in-this-plan item is in the
      Plan View under its id (lint `id-mismatch`).
- [ ] Stack stated: a Decided line names the language and version, env and test tool, inherited
      or chosen.
- [ ] The self-check in `references/plan_format.md` §11 still passes after the last edit, both
      ways: every task traces to the ask, and every clause of the Asked line has a task and a
      named test.
- [ ] Each caption re-read against its drawing and the task text it cites.
- [ ] Handoff numbers come from the sidecar, not memory.

If the first box fails, you are not done.

## References

- `references/discussion.md`: before the first reply to a planning request; again before the
  exit or when the discussion stalls.
- `references/plan_format.md`: before writing or editing a plan `.md`; when `--lint` reports a
  rule you don't recognise.
- `references/page_design.md`: only to change the renderer or measure_page.
- `lessons.md`: before writing tasks (step 2). plan_execute appends to it.
- `examples/widget_cache.md` + `examples/widget_cache.decisions.md`: a lint-clean plan + decisions.
