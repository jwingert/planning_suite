# Plan suite: build spec

Two personal skills that work as a pair. `plan_artifact` turns a request into an approved,
focused plan of attack: a planning discussion, a decisions file, a lean task list and a
visual review page. `plan_execute` runs an approved plan task by task. Claude implements,
Codex reviews every task, the review page updates live, and the run ends with a whole-branch
review, retro notes and a merge / PR / keep choice.

Build root: `/home/wingertj/scratch/plan_suite/` (this file is not shipped).
Source material (read, copy from, never edit): `SRC = /tmp/claude-1000031/-auto-users-wingertj-nems-db/abaa7767-77fe-4204-a6db-c473884b2617/scratchpad/plan_view/`
- `SRC/v2/render_plan_v2.py`: renderer and lint (imports `SRC/render_plan.py` as `rp`)
- `SRC/render_plan.py`: parser, task-text extraction, graph helpers, plan-check flags, plus an
  older page renderer that is now dead code
- `SRC/v2/references/format.md`, `SRC/v2/references/design.md`, `SRC/v2/SKILL.md`
- `SRC/v2/measure/`: measure_page.mjs, color_profile.py, diagram_share.py, README.md, fixtures
- `SRC/v2/tests/`: test_render_plan_v2.py, test_facts_terms_keys.py, fixtures/good.md;
  `SRC/tests/test_render_plan.py`, `SRC/tests/fixtures/` (tests of the older module)
- Node deps for measure_page are installed at `/home/wingertj/.cache/plan_artifact/node_modules`
  (jsdom, mermaid 11.17.2, undici). Python: `/auto/users/wingertj/miniconda3/envs/psi_nems2/bin/python`
  (has pytest). Snap chromium: see measure_page.mjs defaults.
- Repo plans for regression (read-only): `/auto/users/wingertj/nems_db/docs/superpowers/plans/`
  (~50 plans in the older format).

## 0. Content rules (every shipped file: md, py, mjs, js, json, html, tests, fixtures)

1. **Banned strings:** these must not appear anywhere in the two skill folders (case-insensitive):
   `superpowers`, `make-it-visual`, `make_it_visual`, `harmonic`, `hemispheres`, `miv`,
   `writing-plans`, `subagent-driven`, `executing-plans`, `task-brief` (the hyphenated name of
   an outside script; our function/CLI is `task_brief`). Gate:
   `grep -rniE 'superpowers|make.it.visual|harmonic|hemispheres|\bmiv\b|writing-plans|subagent-driven|executing-plans|task-brief' plan_artifact plan_execute` → no output.
2. **No history:** no "adapted from", "ported from", "v1/v2" of this tool, "older renderer",
   review rounds, prior iterations, who asked for what, or why the skill was made. Say what to do.
   Give a reason only when it helps apply a rule, in one clause.
3. **No user- or machine-specific absolute paths** in SKILL.md or references, except
   `~/.claude/...`, `~/.codex/...` and `~/.cache/plan_artifact` where a real location is needed.
   Scripts find everything relative to their own file, through env vars, or through `~`.
4. **Self-contained:** the pair depends only on: python3 ≥ 3.9 (stdlib; pytest for tests), git,
   node ≥ 18 + the measure deps, the Artifact tool, the Workflow tool, and optionally the Codex
   plugin (`openai-codex`). Each skill names the other where they hand off. Nothing else is
   referenced.
5. Terse. SKILL.md ≤ 200 lines each. References are loaded on demand; each one says when to read it.

## 1. Layout

```
plan_artifact/
  SKILL.md
  lessons.md                       # rules learned from executed plans (appended by plan_execute)
  references/
    discussion.md                  # the planning discussion + the decisions file
    plan_format.md                 # plan .md: header, Plan View block, lean tasks, limits
    page_design.md                 # what the renderer emits (read only to change the renderer)
  scripts/
    plan_core.py                   # parser, task_brief(), graph helpers, flags (only what's used)
    render_plan.py                 # render + lint (+ --progress overlay)
    task_brief.py                  # CLI: one task's text; --list --json
    render_all.py                  # regression: render every plan in a folder
    measure/                       # measure_page.mjs, color_profile.py, diagram_share.py,
                                   # README.md, fixture_ok.html, fixture_bad.html, package.json
  examples/
    widget_cache.md                # a complete plan in the lean format, lint-clean
    widget_cache.decisions.md      # its decisions file
    widget_cache.progress.jsonl    # a mid-run progress file for the --progress demo
  tests/
    test_render_plan.py            # renderer + lint
    test_facts_terms_keys.py
    test_plan_core.py              # parser, task_brief, flags
    test_progress_overlay.py
    fixtures/...
plan_execute/
  SKILL.md
  references/
    review.md                      # Codex review: command, JSON, fix rounds, fallback reviewer
    retro.md                       # retro file + lessons rules
  scripts/
    prepare_run.py
    progress.py
    codex_review.py
    record_fix.py                  # writes a fix round's report section and declined lines
    resume_run.py                  # Workflow args, launch record, overrules, rulings
  workflow/
    execute_plan.js                # the Workflow script
  prompts/
    implementer.md
    fixer.md
    reviewer.md                    # fallback reviewer when Codex is unavailable
  tests/
    test_prepare_run.py
    test_progress.py
    test_codex_review.py           # with a fake companion
    test_record_fix.py
    test_resume_run.py
    fixtures/...
```

## 2. Planning flow (plan_artifact)

1. **Discuss** in chat as planning partners (references/discussion.md):
   - Restate the ask in one line. Read the code the ask touches before proposing anything.
   - When a real choice exists, give 2–3 options, a recommendation and a one-line trade-off each.
   - **Push back** when a request or proposal rests on a wrong assumption, contradicts the code,
     or has a simpler alternative. Start simple: prefer a design that avoids a hazard (write
     once, refuse, one writer) over one that handles it (swap, rollback, recovery). Give the
     evidence (`file:line`, a measured number, a doc quote)
     before agreeing. Don't yield to repetition without new evidence. An objection stays under
     Open in the decisions file until it is resolved, or the user overrules it (recorded as
     "overruled by user").
   - **Research trigger:** when a choice rests on something the code can't answer (a library's
     behaviour, an API limit, a paper's method, a property of the data), say so. Then check it
     (docs, a scratch experiment, a data query, a literature search, research agents for bigger
     questions) or record it as an Assumption with how it would fail.
   - **Stack:** every plan states language and version, env, test tool and added dependencies.
     Code staying in its repo → one Decided line marked `inherited from repo` (page chip, lint
     `inherited-hidden`). A fresh start or work leaving its repo → a stack pass over a
     10-item checklist (discussion.md §10), asking only the real choices.
   - Ask 1–3 questions at a time as clickable choices (`AskUserQuestion`), the recommended
     option first and marked `(Recommended)`; numbered text only when the tool is unavailable.
     No round limit. Never ask what the code answers.
   - Scope: if the ask spans independent deliverables, propose one plan per deliverable.
   - Update the **decisions file** as each point settles.
   - **Exit:** when Open is empty (or every remaining item is deferred explicitly), or the user
     says to proceed, post the Decided list and write the tasks in the same reply. One proceed
     only: no "Write the tasks?" question; the page handoff is the approval.
2. Read `lessons.md`; apply every rule that fits.
3. Write the plan .md (references/plan_format.md).
4. `render_plan.py PLAN --lint` → 0 errors. Then `render_plan.py PLAN --out PAGE --json SIDE
   --repo-root REPO --base REV` and `measure_page.mjs PAGE OUTDIR` → 0 failures.
5. Publish the page privately (Artifact). Republish to the same URL after every edit.
6. Handoff: the link, one line `N tasks · N files · N flags · N decisions · N assumptions`, and
   "approve and I'll run it with plan_execute".

**Where files go.** Use the repo's existing git-ignored plans folder if it has one (look for
`docs/*/plans/` or `docs/plans/` that `git check-ignore` reports). Otherwise use `docs/plans/`,
and tell the user if git doesn't ignore it. Plan: `<plans>/YYYY-MM-DD-<topic>.md`. Decisions:
`<plans>/YYYY-MM-DD-<topic>.decisions.md`. Retro: `<plans>/YYYY-MM-DD-<topic>.retro.md`.
Rendered page and sidecar: the session scratchpad, or `<plans>/` if the user asks.

### Decisions file format
```
# <topic> · decisions

**Asked:** <one line; the user's words where possible>

## Decided
- D1 <choice> · <why> · rejected: <alternative> (<why not>)

## Open
- O1 <question> · blocks: <what>

## Assumptions
- A1 <assumption> · fails if <condition> · check: <how, or "unchecked">

## Not in this plan
- N1 <item> · <why deferred>
```

## 3. Plan .md format (lean)

```
# <Title>

**Goal:** <one sentence>
**Decisions:** `<plans>/YYYY-MM-DD-<topic>.decisions.md`

## Global Constraints
- <one line each; exact values>
- Test command: `<command>`          # this exact prefix; prepare_run reads it

## Review Focus
1. <input or condition> → <expected behaviour>. Pinned in Task N.

## Plan View
**Headline:** <≤ 8 words>

### Asked
<one line, ≤ 25 words>

### Phases / ### Architecture / ### Workflow / ### Decisions      (unchanged rules)

### Assumptions
- <label ≤ 10 words> · Task N              (tasks optional)
  - fails if … · check: …                 (ⓘ, ≤ 40 words)

### Not in this plan
- <label ≤ 10 words>
  - <why deferred>                        (ⓘ, ≤ 40 words)

### Risks / ### Operator steps / ### Terms                        (unchanged rules)

---

### Task 1: <name ≤ 10 words>
**Why:** <≤ 10 words>
**Depends on:** none | Task 2, Task 3
[**Patches:** … / **Behavior changes:** … / **Label:** …]         (unchanged rules)

**Files:**
- Create: `path`
- Modify: `path`
- Delete: `path`
- Test: `tests/path.py`

**Interfaces:**
- Consumes: `name(args) -> type` (Task M)
- Produces: `name(args) -> type`

**Do:**
1. <imperative step; exact values verbatim: names, numbers, strings, columns>

**Tests:**
- `test_name`: <input> → <expected>

**Done when:** `<command>` passes; <other observable check>
```

Rules:
- **Lean:** no boilerplate code. A code block only where it pins behaviour: a regex, a
  formula, a schema, a signature block, or a short tricky algorithm. No `git add` / `git commit`
  steps (the executor commits once per task). No checkbox steps.
- `Interfaces` is required when the task produces or consumes something another task uses.
- Tests are named and specified as `input → expected`, and written test-first by the executor.
- Old sections still parse: a plan without the new fields renders. The new lint rules below apply
  to every plan.
- Lint **errors** (new): `asked-missing` (a Plan View without `### Asked`), `asked-length`
  (> 25 words or > 1 line), `assumption-label`/`scope-label` (> 10 words), `done-missing`
  (a task without `**Done when:**`), `tests-missing` (a task with a `Test:` file but no `**Tests:**`
  list), `info-length` for the new ⓘ sub-bullets (> 40 words / 3 sentences).
- Lint **body flag** (shown, not blocking): `code-heavy`, when a task's fenced code exceeds 40
  lines or 50% of its lines.
- Tests tile = distinct test names per task, from `def test_…` in code blocks plus backticked
  `test_…` names that start the items of a `**Tests:**` list.
- `task_brief(text, N)` extraction semantics are fixed. It returns the lines from the column-0
  `### Task N` heading up to, not including, the next task heading or `## ` heading,
  fence-aware, exactly as the current `rp.task_brief`. The new fields are inside that range.

## 4. Page additions (render_plan.py)

- **Asked:** one line directly under the headline: `asked` caption label, then the text.
  Hook `data-m="asked"`. Caption size, muted. Must stay on the first screen.
- **Needs-you strip** gains `N assumptions` (icon `circle-help`), grouped with decisions and
  manual steps. The Needs-you section gains two blocks after Operator steps:
  **Assumptions** (icon `circle-help`, the row label, task chips, ⓘ from the sub-bullet) and
  **Not in this plan** (icon `ban`, the row label, ⓘ from the sub-bullet). Lucide paths are
  inlined like the others.
- Sidecar JSON gains `asked`, `assumptions[]` and `out_of_scope[]`.
- The measure_page `first_screen` check accepts the optional `asked` hook. When present, it
  must end above y = 900. Keep every other check unchanged. `fixture_ok.html` still scores
  all-pass; `fixture_bad.html` still fails nearly all.

### Progress overlay: `render_plan.py PLAN --progress FILE --out PAGE …`
Input: the progress JSONL (§5). Without `--progress`, the page is byte-identical to a render
without it.
- Under the tiles: a progress line, hook `data-m="progress"`, e.g.
  `3 of 13 done · Task 4 in review · 1 failed`, plus a static bar. No motion. First screen.
- Phases: each phase shows `k/n done`. A phase whose tasks are all done shows the `check` icon
  in the accent color.
- Task rows get a state chip: done = accent + `check`; queued/running/review/fixing = neutral;
  `fixing` and `question` = warn, no icon; failed/blocked = danger + `x`. Also the short commit
  sha in code, the verdict (`approve` / `needs-attention`; the review `summary` on hover) with
  finding counts `c/h/m/l`, the test result tag (`tests`), the fix round, and the note.
- Sidecar gains `progress: {task: {state, commit, verdict, findings, round, note, summary, tests}}` and run-level
  `{started, done, failed, current}`.
- Colours stay within the 4 families (neutral, accent, amber = warn, red = danger).
  measure_page must pass on a page rendered with the example progress file.

### scripts/task_brief.py
`python3 task_brief.py PLAN N [--out FILE]` → task N's text (stdout, or FILE). Exit 2 if no task N.
`python3 task_brief.py PLAN --list [--json]` → one line per task, `N<TAB>title<TAB>depends`
(`-` when none). With `--json`, an array
`[{"n": 1, "title": "…", "depends": [..], "files": [{"kind": "create|modify|delete|test", "path": "…"}]}]`.
It imports plan_core from its own folder.

## 5. Progress file (shared contract)

Path: `<run_dir>/progress.jsonl`, where
`run_dir = $(git -C REPO rev-parse --path-format=absolute --git-common-dir)/plan_runs/<plan-stem>/`.
One JSON object per line, appended, never rewritten:
```
{"t":"2026-09-24T16:30:00Z","task":3,"state":"review","commit":"abc1234","verdict":"needs-attention","findings":{"critical":0,"high":1,"medium":0,"low":2},"round":1,"note":"≤ 12 words"}
{"t":"…","task":null,"state":"run_started","base":"<sha>","note":"…"}
```
- Task states: `queued` `running` `review` `fixing` `done` `failed` `blocked` `question` `skipped`.
- Run states (`task: null`): `run_started` `final_review` `run_done` `run_stopped`.
- All keys except `t`, `task`, `state` are optional. The latest event per task wins.
  Unknown keys are ignored.
- Event keys beyond the example: `ruled` (`true` on a `done` recorded with `--ruled`),
  `summary` (the review JSON's `summary`, ≤ 25 words, from `--findings-json`), `tests` (the
  test result line from `--tests`, ≤ 12 words), `base` (from `--base-from`).
- `progress.py` writes it (`add`); render_plan.py only reads it (stdlib parsing, no import of
  plan_execute).

## 6. plan_execute

### scripts/prepare_run.py
`python3 prepare_run.py PLAN [--repo REPO] [--base SHA] [--carry-over] [--questions-to orchestrator|user] [--json]`
- REPO = `--repo` or the git root of cwd. BASE = `--base` or `HEAD` of REPO.
- Finds `plan_artifact/scripts/` as the sibling skill folder:
  `Path(__file__).resolve().parents[2] / 'plan_artifact' / 'scripts'`. Env `PLAN_ARTIFACT_DIR`
  overrides this.
- Runs `render_plan.py PLAN --lint`. On lint errors, prints them and exits 1.
- Refuses (exit 1, nothing written) when `git status --porcelain` lists any path: every
  review would report it as a high finding. Names up to 20 paths and the task files among
  them. Applies to a resume too.
- Creates run_dir (§5). Writes `briefs/task-N.md` for every task via `task_brief.py`. Writes
  `run.json`:
  `{plan, plan_sha8, repo, branch, base, run_dir, test_command, reviewer, companion, questions_to, tasks:[{n, title, depends, brief, report, reviews}], created, workflow_run_id: null}`.
  - `questions_to` = `--questions-to` (`orchestrator` by default, or `user`): who rules the
    run's questions; kept on resume and carry-over. `--carry-over` also keeps run.json
    `settings` and copies `reviews/final-declined.md`.
  - `reviewer` = "codex" when `codex_review.py --check` succeeds, else "claude".
  - `test_command` comes from the Global Constraints line `Test command: `…``. Null if absent.
  - `report` = `<run_dir>/reports/task-N.md`; `reviews` = `<run_dir>/reviews/`.
- If run.json exists with the same `plan_sha8`, keeps it and prints which tasks are done (from
  progress.jsonl). With a different sha8, exits 2: the plan changed mid-run and the user decides.
- Appends `run_started` (first time only). Prints `run_dir`, then one summary line; with
  `--json`, prints the run.json content.

### scripts/progress.py
`python3 progress.py RUN_DIR add --task N|--run --state S [--commit SHA] [--verdict V] [--findings-json REVIEW.json] [--round K] [--note TEXT] [--base-from REPO] [--ruled] [--tests TEXT]`
(`--findings-json` reads a review JSON (§6 codex_review) and stores the severity counts, the
verdict and the summary.) `--state done` needs a readable `--findings-json` or `--ruled`; the
rule and when to pass `--ruled`: `plan_execute/references/review.md` (The loop per task).
`python3 progress.py RUN_DIR show` (a table, one row per task, latest state)
`python3 progress.py RUN_DIR done` (the done task numbers, space-separated)
`python3 progress.py RUN_DIR summary --json`
Atomic append (open with `a`, one `write` per line). Validates the state names.

### scripts/record_fix.py
`python3 record_fix.py --report PATH --declined PATH --review REVIEW.json --round K --fix JSON`
- `--fix` = the fixer's result `{head, commits, fixed, declined, tests, questions}`. Appends one
  `- <title> (<severity>, <loc>) · reason: <reason>` line per declined finding to `--declined`,
  then the `## Fix round K` section and its `### Question:` blocks to `--report`. Exit 0 written
  (or `already recorded` when the report already ends with that section), 1 refused with nothing
  written.

### scripts/resume_run.py
`python3 resume_run.py RUN_DIR overrule|rule|args|launched …`
- `args [--settings JSON]` prints the Workflow args (stores the settings in run.json `settings`);
  `launched --run-id ID --script PATH` records the launch; `overrule` appends the declined lines
  and records `done --ruled` when nothing critical or high stays open; `rule` appends the ruling
  line for a `### Question:` of the report and, with `--stands`, records a `question` task
  `done --ruled`. Every refusal exits 1 and writes nothing. When to run each: SKILL.md (step 4,
  Stop rules, Rulings).

### scripts/codex_review.py
`python3 codex_review.py --check` → prints `ready` or `unavailable: <why>`; exit 0 / 1.
`python3 codex_review.py --repo REPO --base SHA --out OUT.json (--brief BRIEF | --plan PLAN) [--declined FILE] [--model M]`
- Companion: env `CODEX_COMPANION`, else the newest (version-sorted)
  `~/.claude/plugins/cache/openai-codex/codex/*/scripts/codex-companion.mjs`.
- `--check` runs `node COMPANION setup --json` on a private broker (below) and requires
  `"ready": true`.
- Private broker: each review and gap check runs the companion with `CLAUDE_PLUGIN_DATA` set
  to a new `plan-codex-*` folder in the temp dir, so the plugin starts a broker only that run
  uses; your own `/codex` broker is never reused or stopped.
- MCP servers off: a `codex` shim first on `PATH` adds `-c features.plugins=false` and
  `-c mcp_servers.<name>.enabled=false` for each server `codex mcp list --json` names; a name
  with characters other than letters, digits, `_` and `-` gets no flag. A server still
  enabled, a failed listing or no `codex` on `PATH` → a stderr warning; the review runs.
- Teardown: after a result, no result, a timeout, or a SIGTERM, SIGHUP or SIGINT, every
  process whose environment carries this run's `PLAN_SUITE_CODEX_OWNER`, and every
  descendant, gets SIGTERM, then SIGKILL after 5 s, and a stderr warning names any survivor;
  then the private folder goes.
- Sweep: every review, gap check and `--check` (and so every prepare) first stops the trees
  of runs whose `codex_review.py` has exited, such as one killed by SIGKILL, and removes their
  `plan-codex-*` folders; stderr says `stopped N process(es) left by earlier Codex reviews`.
- Without `/proc` (not Linux) the review runs as before, with one warning, and may leave MCP
  servers running.
- Review: `node COMPANION adversarial-review --wait --json --cwd REPO --base SHA [--model M] "<focus>"`.
  The model and reasoning effort come from `~/.codex/config.toml` unless `--model` is given.
- Focus text for `--brief` (task scope, `TASK_FRAME`): "Review the commits since <base> as the
  implementation of the task below", then a numbered checklist with severities that it calls
  material despite the plugin's no-style rule: spec and exact values (high / critical), tests
  under their names (high), tests that assert what their items state, with no tests asked beyond the list (high / medium,
  titled `test: ...`), callers found by read-only grep (high), named inputs (medium), scope
  (medium), written conventions (medium), quality and docs with a concrete cost (medium, else
  low), performance only where named; taste stays out. Failure in real use is judged simple
  first: lost or corrupted data or a silently wrong result is critical, a loud failure that
  needs no repair (a rerun succeeds) is low unless the task names it, the rest medium; a
  lock, retry, rollback or fallback the task does not name is a scope finding. Then the
  `plan:` rule and the Goal rule,
  the sandbox rule and "do not run the test command" (the implementer and fixer run it; a
  small read-only probe is fine), any declined findings with reasons, then the task text
  (≤ 60 000 chars).
- Focus text for `--plan` (branch scope, final review, `PLAN_FRAME`): the same checklist over
  the whole branch plus each Review Focus line (handled and pinned by a test) and interfaces
  between tasks, with the plan's Goal, Global Constraints, Review Focus and every task section
  (not the Plan View) instead of one task.
- Uncommitted changes: `git -C REPO status --porcelain` runs first (15 s limit). Any line: the
  focus tells Codex to ignore them, and a parsed result gains one high finding `uncommitted
  changes at review` (the lines, at most 20; `file` the first path, unquoted; recommendation
  "commit by path what the task needs; never delete a file this run did not create"; verdict
  needs-attention), whatever the declined file says. A failed git status only warns.
- OUT.json = the companion result object `{verdict, summary, findings[], next_steps}`, with
  findings `{severity, title, body, file, line_start, line_end, confidence, recommendation}`.
  Prints `verdict · N findings (c/h/m/l)`. Exit 0 with a verdict. Exit 3 when Codex returned no
  parseable result (the caller falls back to the Claude reviewer). Timeout 20 min.

`python3 codex_review.py --gaps --repo REPO --plan PLAN --checklist FILE --out OUT.json [--decisions FILE] [--model M] [--timeout SECONDS]`
- Gap check: `node COMPANION task --json --cwd REPO --prompt-file <out stem>.prompt.md [--model M]`,
  read-only; the answer is the first JSON object with `findings` in `rawOutput`; exit 3 when there
  is none.

### workflow/execute_plan.js (Workflow script; plain JS, no file access)
`export const meta = {name: 'execute-plan', description: …, phases: [{title:'Tasks'},{title:'Final review'}]}`.
`args` = the one JSON line `resume_run.py RUN_DIR args` prints: the run.json object plus its
stored settings (`max_fix_rounds` (default 2), the efforts, `codex_model`, `python`, `page`),
`skill_dir` and `done` (task numbers already done).
For each task in plan order that is not in `done`, sequentially:
1. **Implement:** an agent reads `prompts/implementer.md`, then its brief, and follows them.
   Schema `{status: DONE|DONE_WITH_CONCERNS|BLOCKED, base, head, commits[], tests, deviations[], concerns[], questions[]}`
   (`questions[]`: `{title, task_text, gap, options, recommend}` each, for a gap the task text
   does not settle; the implementer builds the rest of the task around it).
   It records `running` at its start. BLOCKED → record `blocked` + note, stop the run
   (`run_stopped`), return.
2. **Review:** an agent (effort low) runs `codex_review.py … --brief` into
   `reviews/task-N-r<k>.json`. On exit 3, or with reviewer "claude", it reviews the diff itself
   following `prompts/reviewer.md` and writes the same JSON shape. It records `review` with
   `--findings-json`; a review counts only once recorded (`plan_execute/references/review.md`, The loop per task).
   Schema `{verdict, counts:{critical,high,medium,low}, path, recorded, summary}`.
3. **Fix loop:** while the verdict is needs-attention, critical+high+medium > 0 and k <
   max_fix_rounds, a fixer agent reads `prompts/fixer.md`, the findings, the brief and the
   report. It fixes, commits, and may decline a finding with a reason. The workflow then writes the
   round's records from the fixer's result with `record_fix.py` (`Task N · fix K · record`);
   records not written fail the task (`plan_execute/references/review.md`, The loop per task). Simplest fix first: refuse, fail loudly or allow less
   before a new lock, retry, rollback, recovery or fallback; one the task does not name is
   declined as a plan defect, and a loud rerunnable failure the task does not name may be
   declined. A `plan defect` decline is also a question. Records `fixing` round k. A task
   fixer runs only the tests that cover its fixes. Re-review, the round with no commits that
   ends the loop, and the suite gate after fix rounds: `plan_execute/references/review.md` (The loop per task).
4. **Record:** an agent (effort low) appends the final state with `--tests`. The end states
   (`done`, `failed`, `question`) and their notes: `plan_execute/references/review.md` (The loop per task, end states).
After all tasks: a **final review** with `--plan`, scope = whole branch from `base`. Record
`final_review`. If needs-attention with critical/high/medium, one fix round (its records
written by `record_fix.py`, `Final fix · record`) and one re-review.
Record `run_done`.
Return `{tasks:[{n,state,commits,verdict,counts,rounds}], final:{verdict,counts}, stopped_at, questions:[{task,from,title,task_text,gap,options,recommend}]}`
(final-review questions have `task: null`).
Agents never merge, push, or touch other branches. Implementers stage only the task's files, by
path; never `git add -A` / `.`, never images, never secrets.

### Main loop (plan_execute SKILL.md)
1. Isolation: if already in a worktree on a feature branch, use it. Otherwise EnterWorktree (or
   ask when the user prefers working in place). Never run on main/master without consent.
2. `prepare_run.py PLAN --json` → run.json. On exit 2, ask the user.
3. Arm a Monitor on progress.jsonl that wakes on every progress event (`"state":"`: task
   start, review, fix round, question, final review, run end). On each event, re-render with `--progress`, republish the plan page to its URL, and post one
   status line. The Monitor runs only when the Workflow cannot publish the page; otherwise the
   Workflow refreshes and publishes it itself (`args.page`): `plan_execute/references/review.md` (Page).
4. Launch the Workflow with args from `resume_run.py RUN_DIR args`, record the launch with
   `resume_run.py RUN_DIR launched`, and resume or relaunch: SKILL.md step 4. Overrules and
   rulings go through `resume_run.py`: SKILL.md (Stop rules, Rulings).
5. When the Workflow ends: report per task, the final verdict, and the open findings.
6. Retro (references/retro.md): write `<plans>/<stem>.retro.md` (per task: state, commits, fix
   rounds, findings fixed / declined / left open, deviations from reports, `plan:` findings).
   Distil ≤ 5 general rules into `plan_artifact/lessons.md` as
   `- YYYY-MM-DD · <rule> · <plan-stem>`, skipping duplicates. Keep the file ≤ 40 rules; when it
   is full, merge rules that say the same thing.
7. Finish: run the test command on the final tree. Then offer exactly: merge locally · push and
   open a PR · keep the branch. The user chooses. Never merge or push without that choice.

## 7. Verification gates (all must hold at the end)
- `pytest plan_artifact/tests plan_execute/tests` green.
- `render_plan.py examples/widget_cache.md --lint` → 0 errors.
- The example renders; `measure_page.mjs` → all-pass, with and without
  `--progress examples/widget_cache.progress.jsonl`.
- `render_all.py <repo plans dir>` renders every repo plan without an exception. The HTML for
  each repo plan is byte-identical to the current renderer's output, except where the new
  sections or rules intentionally change it (list which).
- `task_brief` output is byte-identical to the current `rp.task_brief` for every task of every
  repo plan and fixture.
- The banned-string grep (§0.1) is empty.
