---
name: plan_execute
description: Use when the user approves a plan page that plan_artifact handed off, or asks to run, execute or implement a named plan file. Runs the plan task by task in an isolated branch - Claude implements each task test-first, Codex reviews every task (a Claude reviewer when Codex is unavailable), fix rounds address findings, the plan page shows live progress - then a whole-branch review, a retro with lessons for future plans, and a merge / PR / keep choice.
---

# Plan execute

Run an approved plan: one Workflow drives every task through implement → review → fix →
record, in plan order, while you keep the plan page current and report to the user. The plan
`.md` is the specification; its design is settled. The plan comes from the plan_artifact skill.

## Paths and scripts

- `SKILL` = the folder containing this SKILL.md. `PA` = the sibling `plan_artifact` folder
  (normally both under `~/.claude/skills/`). Write absolute paths into commands; no shell
  variables.
- `REPO` = the root of the git checkout the plan changes (the worktree, after step 1).
  `<plans>` = the folder that holds the plan.
- `PLAN` = the plan's absolute path. `PLAN_URL` = its page: the `**View:**` line of the plan
  header (else ask). `PAGE`, `SIDE` = the rendered page and sidecar in the session scratchpad
  (`<scratchpad>/<plan-stem>.html` and `.json`).
- Needs: python3 ≥ 3.9, git, the plan_artifact skill beside this one, the Workflow, Monitor,
  Artifact and EnterWorktree tools (AskUserQuestion, and PushNotification when available, for
  runs whose questions go to the user); optionally the Codex plugin (`openai-codex`, node ≥ 18).

| Script | Does |
|---|---|
| `scripts/prepare_run.py PLAN [--repo R] [--base SHA] [--carry-over] [--questions-to orchestrator|user] [--json]` | lint (files at the run's base), run folder, briefs, run.json; exit 1 lint / no test command / bad input, 2 run folder does not match |
| `scripts/progress.py RUN_DIR add\|show\|done\|summary --json` | the run's progress.jsonl |
| `scripts/resume_run.py RUN_DIR args\|launched\|overrule\|rule …` | the Workflow args, the launch record, overrules and rulings; exit 1 refused, nothing written |
| `scripts/codex_review.py --check` / `--repo … --base … --out … --brief\|--plan …` | Codex review → JSON; exit 3 = no result |
| `scripts/run_tests.py RUN_DIR start\|wait LOG` | the test command, detached; `wait` blocks ≤ 100 s, exits with its code or 124 = still running |
| `workflow/execute_plan.js` | the Workflow script (its text is passed as `script`): tasks, reviews, fix rounds, final review |

Run files live in `RUN_DIR = <git common dir>/plan_runs/<plan-stem>/`: `run.json`,
`progress.jsonl`, `briefs/task-N.md`, `briefs/context.md` (the plan's Goal, Global
Constraints and task list), `reports/task-N.md`, `reports/final.md` (the final fix round),
`reviews/`, `logs/` (one test-command log per agent).

## Main loop

1. **Isolation.** Check `git -C REPO branch --show-current` and
   `git -C REPO rev-parse --path-format=absolute --git-dir --git-common-dir` (two different
   lines = a linked worktree).
   - In a linked worktree on a feature branch: use it.
   - Otherwise ask once: new worktree (recommended) or in place? For a worktree, create it from
     HEAD so it has the local commits the plan builds on:
     `git -C REPO worktree add -b <branch> REPO/.claude/worktrees/<name> HEAD`, then
     EnterWorktree with that `path`. Uncommitted changes stay behind: if
     `git -C REPO status --short` lists any the plan needs, ask the user to commit them first.
   - Never run on `main` / `master` without the user's consent.
   Pass PLAN by absolute path: a git-ignored plans folder is not in a new worktree.

2. **Prepare.** `python3 SKILL/scripts/prepare_run.py PLAN --repo REPO --json`
   - stdout = run.json; stderr = the run folder, a summary line, done tasks, warnings.
   - Exit 1: lint errors, no ``- Test command: `…` `` line, or bad input: show them; fix the
     plan with plan_artifact, then retry.
   - Exit 2 names the mismatch:
     - `the plan changed`: ask the user: restore the plan, or continue with `--carry-over`
       (Stop rules).
     - `this run belongs to … on branch …`: run it from that worktree (the `--repo` it names).
     - `this run started from base …`: leave out `--base`.
   - Exit 1 `N uncommitted paths in REPO`: every review would report them as a high finding
     and fail each task, so the run refuses to start or resume. Show the list (task files are
     named) and ask the user to commit them or set them aside, or use a worktree (step 1).
   - The user asks to rule questions themselves → add `--questions-to user`; run.json
     `questions_to` keeps the mode for every resume and carry-over.
   - `needs (…):` lists the `**Needs:**` lines of the tasks still to run (downloads, installs,
     network, GPU, programs, permissions). Ask the user once, before step 4, to allow them all
     (AskUserQuestion); do what the user allows now when it can be done from this session
     (a download, an install), so no task stops on it. A refused item → do not launch.
   - `reviewer: claude` means Codex is not ready; say so in one line (`/codex:setup` fixes it;
     every prepare checks again).

3. **Watch progress.** Arm the Monitor only when step 4's `publish` is false: the Workflow then
   re-renders the page but cannot publish it. With `publish` true, the Workflow refreshes and
   publishes the page itself and no Monitor runs. The Monitor (timeout_ms 1800000, description
   `plan run <stem>`) wakes on every progress event (task start, review, fix round, question,
   final review, run end), so the page follows each step:
   ```
   tail -n 0 -F RUN_DIR/progress.jsonl | grep --line-buffered '"state":"'
   ```
   On each event:
   - `python3 PA/scripts/render_plan.py PLAN --progress RUN_DIR/progress.jsonl --out PAGE --json SIDE --repo-root REPO --base BASE`
     (BASE = run.json `base`).
   - Republish PAGE to PLAN_URL with the Artifact tool (in a new session, `read` PLAN_URL once
     first).
   - Post one status line, e.g. `Task 4 done · approve · 4 of 13 done`.
   - When the Monitor expires before `run_done` / `run_stopped`, re-arm it and run
     `python3 SKILL/scripts/progress.py RUN_DIR show` to catch up.

4. **Launch the Workflow.** Read `SKILL/workflow/execute_plan.js` and pass its full text as
   `script` (a `scriptPath` outside the working directory is refused):
   `Workflow({script: <that text>, args: <the output of resume_run.py RUN_DIR args>})`
   - The first launch runs
     `python3 SKILL/scripts/resume_run.py RUN_DIR args --settings '<json>'`; it stores the
     settings as run.json `settings`. Every relaunch runs
     `python3 SKILL/scripts/resume_run.py RUN_DIR args`, which reuses them. Its one JSON line
     is the Workflow `args` (a JSON object, not a string): run.json, the settings, `skill_dir`
     and `done` (the done tasks as numbers). run.json's `attempt` keeps the review files of
     earlier attempts.
   - Settings keys: `max_fix_rounds` (2), the efforts below, and
     `page: {cmd: <step 3's render command with --out RUN_DIR/page.html --json RUN_DIR/page.json>,
     file: RUN_DIR/page.html, url: PLAN_URL, publish: <true only when the `permissions.allow`
     list in ~/.claude/settings.json holds the exact string "Artifact"; false when the file,
     key or entry is missing or unreadable>}`. The workflow writes only those two files, so it
     never races the main session's PAGE. How it refreshes: `references/review.md` (Page).
   - Optional settings: `python` (default `python3`).
   - **Models follow their family, never a version** (user, 2026-12-21), so a new release is
     used without an edit here. Pass none of these unless the user asks for another model:
     - implementers and fixers: `executor_model` (default `opus`, the newest Opus) at
       `executor_effort` (default `medium`);
     - reviews: Codex first, on the model of `~/.codex/config.toml` (keep a family name there,
       such as `gpt-6-astra`; `codex_model` passes another as `--model`);
     - when Codex gives no review, or the reviewer is `claude`: the Claude reviewer on
       `reviewer_model` (default `opus`) at `claude_review_effort` (default `max`).
     A model setting takes a family name (`opus`, `sonnet`), a full id (pins one version) or
     `session` (the session's own model). Never write a version number into a default.
   - Optional efforts (`low` … `max`): `review_effort` (task reviews), `final_review_effort`
     (whole-branch review). They reach Codex (`--effort`; `max` → `xhigh`, Codex's top tier;
     unset = the Codex config) and, when `claude_review_effort` is unset, the Claude reviewer.
     Codex needs a companion whose review command takes `--effort`, or a
     `~/.codex/config.toml` that already sets that effort; otherwise that review falls back to
     the Claude reviewer.
   - The result names the saved script path and the run id: run
     `python3 SKILL/scripts/resume_run.py RUN_DIR launched --run-id <id> --script <path>`.
   - **Resume.** Interrupted in this session:
     `Workflow({scriptPath: <workflow_script>, resumeFromRunId: <workflow_run_id>, args})` with
     the same args. In a new session: run step 2 again (it keeps run.json and reports the done
     tasks), then `resume_run.py RUN_DIR args` and launch fresh with `script`.

5. **Report.** When the Workflow returns `{tasks, final, stopped_at, questions}`:
   - one line per task: state, commits, verdict, `c/h/m/l`, fix rounds;
   - the final verdict, or where and why the run stopped (the task's report and last review);
   - every open finding: severity, title, `file:line`;
   - every question (task, title, options, the recommended one), then rule them (Rulings).
   Details: `references/review.md`.

6. **Retro.** Read `references/retro.md`. Write `<plans>/<plan-stem>.retro.md` (per task: state,
   commits, fix rounds, findings fixed / declined / left open, deviations from the reports,
   `plan:` findings). Distil at most 5 general rules into `PA/lessons.md` as
   `- YYYY-MM-DD · <rule> · <plan-stem>`, skipping duplicates; keep it at 40 rules or fewer by
   merging rules that say the same thing.

7. **Finish.** Run the test command (run.json `test_command`) on the final tree and report its
   result line. Find the main checkout `MAIN` (the first `worktree` line of
   `git -C REPO worktree list --porcelain`) and its branch `TARGET`
   (`git -C MAIN branch --show-current`). Offer exactly these three choices and wait:
   **merge locally** (into TARGET) · **push and open a PR** · **keep the branch**.
   If the tests failed, say so and recommend keeping the branch; the user still chooses.
   - merge locally: only when `git -C MAIN status --porcelain --untracked-files=no` prints
     nothing and TARGET is not the run's branch; otherwise ask. Untracked files do not block
     it. `git -C MAIN merge <branch>`; on a conflict, `git -C MAIN merge --abort`, list the
     conflicting files and stop; when git refuses because the merge would overwrite untracked
     files, list them and stop. After a clean merge, run the test command in MAIN, then offer
     to remove the worktree.
   - push and open a PR: push the branch, open the PR with the per-task summary and the retro
     path in the body.
   - keep the branch: leave branch and worktree; print both paths.
   Never merge or push without that choice.

## What the Workflow does

For each task in plan order not in `done`:
1. **Implement** (`prompts/implementer.md`): records `running` with the task's base (the same
   on every attempt), reads the plan context and the brief, writes the brief's tests first,
   implements, commits the task's files by path, then runs the test command detached and
   waits in bounded calls (`run_tests.py`: a suite can outlast one 10-min Bash call, and an
   agent's result returns when its turn ends), writes `reports/task-N.md`; at a gap the task
   text does not settle, it builds the rest around it and returns a question. BLOCKED →
   `blocked`, `run_stopped`, stop.
2. **Review** the commits since the task base: a low-effort agent runs `codex_review.py …
   --brief --context` into `reviews/task-N-r<k>.json` (`task-N-a<attempt>-r<k>.json` from
   attempt 2). When Codex gives no review, or the reviewer is `claude`, a separate Claude
   reviewer (newest Opus, effort `max` unless set) follows `prompts/reviewer.md`. Records `review`. Both check
   one rubric: spec and exact values, listed tests and whether they would catch a wrong
   implementation, callers, named inputs, scope, written conventions, quality and docs with a
   concrete cost; uncommitted changes at review are a high finding.
3. **Fix** (`prompts/fixer.md`) while `needs-attention` with critical + high + medium > 0 and
   rounds < `max_fix_rounds`; the fixer may decline a finding with a reason citing the task text
   or code (`reviews/task-N-declined.md`, passed to every review); a `plan defect` decline is
   also a question. Records `fixing`. Recorded reviews, a fix round with no commits and the
   suite gate after fix rounds: `references/review.md` (The loop per task).
4. **Record** `done` (approve, only low left, or only medium left with note `open: N medium`),
   `failed` (critical / high left, no review result, a fixer with no result, or a failing suite
   gate; the run stops)
   or `question` (done with questions: the run stops after the task's fixes).

Then a **final review** of the whole branch (`--plan`, from `base`), one fix round if it needs
attention, and `run_done`; final-review questions come back with `task: null`. Agents never
merge, push or touch other branches; implementers never start subagents or stage images or secrets.

## Stop rules

| event | what happens | what you do |
|---|---|---|
| task `blocked` | run stops | show the report's Concerns; ask the user; resume after the fix |
| task `failed` | run stops | show the open findings; the user fixes the code, overrules, or edits the plan |
| task `question` | run stops after the task's fixes | rule it (Rulings) |
| plan edited mid-run | prepare_run exits 2 | ask: restore the plan, or continue with `--carry-over` |
| Codex unavailable | Claude reviewer takes over | say so once |

After the user resolves a stop: re-run step 2, then `resume_run.py RUN_DIR args` and launch
(step 4); the stopped task runs again from its recorded base and its report.
- **Overrule** a finding:
  `python3 SKILL/scripts/resume_run.py RUN_DIR overrule --task N --title "<title>"` (one
  `--title` per finding). It declines the finding of the task's latest review in
  `reviews/task-N-declined.md` and `reviews/final-declined.md`, and prints `Task N done` once
  no critical or high finding of that review is left (it records the task `done`), else
  `Task N runs again · open: <titles>`.
- **Plan edited:** `python3 SKILL/scripts/prepare_run.py PLAN --repo REPO --carry-over --json`
  moves the old run folder to `plan_runs/<plan-stem>.<old sha8>/` and starts a new run from the
  old base. `carried over:` lists the done tasks that stay done (brief, commit and dependencies
  unchanged); `runs again:` the rest. run.json `settings` and `final-declined.md` carry over.
  Re-render and republish the page, then `resume_run.py RUN_DIR args` and launch.

## Rulings

Questions come back with `task` (`null`: final review), `from`, `title`, `task_text`, `gap`,
`options` and `recommend`. run.json `questions_to` says who rules:
- `orchestrator`: rule alone only on a `reading:` the task text supports or a `leave out:`;
  an `add:`, a changed Decided item or data outside the repository goes to the user.
- `user`: PushNotification when available, then AskUserQuestion, the recommended option first.
Record each ruling with
`python3 SKILL/scripts/resume_run.py RUN_DIR rule --task N --title "<title>" --by <orchestrator|user> --ruling "<ruling>"`
(`--final` in place of `--task N` for `task: null`); it writes
`- <title> (question, Task N) · reason: ruled by <orchestrator|user>: <ruling>` to
`reviews/task-N-declined.md` and `final-declined.md`. A `question` task that stands as built →
add `--stands` (`python3 SKILL/scripts/resume_run.py RUN_DIR rule … --stands` records it done),
then step 2 and launch; a failed or blocked task keeps its state (Stop rules). Code needed → edit
the plan with plan_artifact, then **Plan edited**. Rule `task: null` questions before step 7.

## References

- `references/review.md`: when a review result looks wrong, to explain an end state, or to
  rerun a review by hand; `references/retro.md`: at step 6.
- `prompts/implementer.md`, `prompts/fixer.md`, `prompts/reviewer.md`: read by the Workflow's
  agents; read them yourself only to change how agents work.
