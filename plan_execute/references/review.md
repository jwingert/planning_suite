# Review loop

Read this when a review result looks wrong, when you explain a task's end state to the user, or
when you rerun a review by hand. `SKILL` = the plan_execute folder; `RUN_DIR` = the run folder.

## Who reviews

- **Codex** (run.json `reviewer: "codex"`): a low-effort agent relays one command,
  `SKILL/scripts/codex_review.py`, which runs the Codex companion's adversarial review over the
  commits since the task's base, with the plan context and the task text as its focus. The
  relay does not review the code itself. `prepare_run.py` picks Codex when
  `codex_review.py --check` prints `ready`, and checks again on every prepare. `--check` runs
  the companion's setup on a private broker (below), so a busy `/codex` broker does not make
  Codex unavailable.
- **Claude** (`reviewer: "claude"`, or Codex gave no review): a separate agent on
  `reviewer_model` (default `opus`, the newest Opus) at `claude_review_effort` (else the review
  effort of its scope, else `max`) follows `prompts/reviewer.md` and writes the same JSON shape
  itself; retried once.

```
python3 SKILL/scripts/codex_review.py --check
python3 SKILL/scripts/codex_review.py --repo REPO --base SHA --out OUT.json --brief BRIEF [--context CONTEXT] [--declined FILE] [--model M] [--timeout S]
python3 SKILL/scripts/codex_review.py --repo REPO --base SHA --out OUT.json --plan PLAN [--declined FILE] [--model M] [--timeout S]
```

- `--context`: the plan's Goal, Global Constraints and task list (`RUN_DIR/briefs/context.md`);
  placed before the task text. A failure the constraints list as pre-existing is not a
  finding. The Goal is delivered by all tasks together: a task-scope `plan:` finding must name
  a gap that no listed task covers.
- Codex's sandbox is read-only: the focus text says a test that fails only because it cannot
  write (caches, capture temp files) is not a finding.
- `--declined`: the declined-findings file; every review of the task (or of the branch) gets it.
- `--timeout`: seconds before Codex is given up (default 1200, or `$CODEX_REVIEW_TIMEOUT`). The
  Workflow passes 480, under the Bash tool's 10-minute cap.
- A SIGTERM, SIGHUP or SIGINT to `codex_review.py` kills the companion's process group, so a
  cut-off review never writes OUT.json late.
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

| exit | meaning |
|---|---|
| 0 | OUT.json written; prints `verdict · N findings (c/h/m/l)` |
| 1 / 2 | bad arguments, missing file, base not a commit |
| 3 | Codex gave no parseable result or timed out; what it printed is in `OUT.json.raw.txt`; the Claude reviewer takes over |

The companion is `$CODEX_COMPANION`, else the newest
`<config>/plugins/cache/openai-codex/codex/*/scripts/codex-companion.mjs`, where `<config>` is
`$CLAUDE_CONFIG_DIR` when it is set and holds one, else `~/.claude`. The Codex model and
reasoning effort come from `~/.codex/config.toml` unless `--model` is given (Workflow arg
`codex_model`). Keep a model family in that file (`gpt-6-astra`), not a version, so reviews move
to each new release of the family.

## Review JSON

```json
{"verdict": "approve | needs-attention",
 "summary": "…",
 "findings": [{"severity": "critical | high | medium | low", "title": "…", "body": "…",
               "file": "path", "line_start": 1, "line_end": 3, "confidence": 0.8,
               "recommendation": "…"}],
 "next_steps": ["…"]}
```

A finding whose title starts `plan:` reports a defect in the task text, not the code. Collect
these for the retro.

## Severity

- **critical:** data loss or corruption, security hole, crash or wrong result on the main path,
  core requirement not met.
- **high:** required behaviour or exact value wrong or missing; existing caller broken; a listed
  test missing or not asserting what its Tests item states (the listed tests are the approved
  gate; reviews ask for no others); uncommitted changes at review (added by `codex_review.py`, or by the
  Claude reviewer at `prompts/reviewer.md` step 1; it stands even when declined); a Review
  Focus line no test pins; an interface between tasks that differs.
- **medium:** a named input mishandled; a realistic error path unhandled; a test weaker than
  specified; a change outside the task's scope; a broken written convention (`AGENTS.md` /
  `CLAUDE.md`, Global Constraints); a re-implemented helper or swallowed error; a wrong or stale
  comment or doc.
- **low:** no concrete cost (wording, missing docstring, dead code). Taste is not a finding.

## Files

In `RUN_DIR/reviews/` (`-a<attempt>` appears from the run's second attempt on, so earlier
attempts' files stay):

| file | written by |
|---|---|
| `task-N[-a<attempt>]-r1.json` | first review of Task N |
| `task-N[-a<attempt>]-r<k+1>.json` | re-review after fix round k (none after a round with no commits) |
| `OUT.json.raw.txt` | only when Codex ran and gave no parseable result |
| `task-N-declined.md` | the workflow's `record_fix.py` (fixer declines) and `resume_run.py` (overrules, rulings): declined findings with reasons; passed to every review of Task N |
| `final[-a<attempt>]-r1.json`, `-r2.json`, `final-declined.md` | the whole-branch review and its one fix round |

The final fix round's report is `RUN_DIR/reports/final.md`.

## The loop per task

A review counts only once recorded: the review agent runs the `progress.py … --state review
--findings-json` command and returns `recorded = true` only when it exited 0. A Codex review
that is not recorded counts as no review (the Claude reviewer takes over); a Claude review that
is not recorded is retried once, then counts as no review result.

1. Review 1 of the commits since the task base.
2. While the verdict is `needs-attention`, critical + high + medium > 0, and fix rounds <
   `max_fix_rounds` (default 2): the fixer addresses the findings (or declines them with a
   reason citing the task text or code) and runs only the tests that cover its fixes. The
   workflow then writes the round's records from the fixer's result (`Task N · fix K · record`,
   `scripts/record_fix.py`: the report's `## Fix round K` section, question blocks and declined
   lines); records not written fail the task with no re-review. A fix
   round with commits gets a re-review. A fix round with no commits ends the loop: the last
   review stands and no re-review runs.
3. Suite gate: a task with fix rounds whose last review would end it `done` runs the full test
   command once (`Task N · suite`, log `logs/task-N[-a<attempt>]-suite.log`); a failing gate fails the task.
4. The record command stores the end state with the last review (`--findings-json`), the fix
   rounds and `--tests` (the suite gate's result line, else the last fixer's, else the
   implementer's). `progress.py` refuses `--state done` without a readable `--findings-json`
   or `--ruled` (a ruling or an overrule, no new review), and writes nothing.
5. End state:

| what happened | state | note |
|---|---|---|
| last review `approve` | done | `approve` (plus any open counts) |
| only low findings left | done | `open: N low` |
| only medium left (fix rounds used up, or a fix round with no commits) | done | `open: N medium` |
| done, and an agent asked questions | question | `N question(s) · <end note>`; the run stops (`run_stopped`) |
| critical or high left (fix rounds used up, or a fix round with no commits) | failed | `open: …`; the run stops (`run_stopped`) |
| no review result (Codex and Claude both gave none, or none was recorded) | failed | `no review result`; the run stops |
| the fixer gave no result | failed | `fixer gave no result in round K`; the run stops |
| the fix round's records were not written | failed | `fix round K records not written`; the run stops |
| the re-review after a fix gave no result | failed | `no review result after fix round K`; the run stops |
| the suite gate failed | failed | `suite failed after fix rounds: <result line>`; the run stops |

An implementer that returns BLOCKED (or no result) ends the task `blocked` and stops the run.
A blocked or failed task keeps its state; its questions still come back in the result.

## Final review

After the last task: one review with `--plan` over the whole branch from the run's base
(`final_review` event). If it needs attention with critical, high or medium findings: one fix
round and one re-review. Then `run_done` with the note `final: <verdict> · open c/h/m/l`
(`· before the fix` when the fixer or the re-review gave no result, or the fix records
(`Final fix · record`) were not written, so the counts are the first review's). Open final findings go to the user; they are not fixed further automatically.

## Page

The Workflow keeps the plan page current itself when SKILL.md step 4 passes `args.page`
(`{cmd, file, url, publish}`): after the implementer, each review, fix, suite gate and record,
a low-effort `Page · refresh` agent runs `cmd`, which writes only `RUN_DIR/page.html` and
`RUN_DIR/page.json`, and with `publish` publishes `file` to `url`. One refresh runs at a time,
at most one waits. A refresh that fails is logged and the run goes on; a publish refused once
turns publishing off for the rest of the run. The main session arms its Monitor (SKILL.md step
3) only when the Workflow cannot publish (`publish` false).

## Rerun a review by hand

```
python3 SKILL/scripts/codex_review.py --repo REPO --base <task base> --out RUN_DIR/reviews/task-N-r9.json --brief RUN_DIR/briefs/task-N.md --context RUN_DIR/briefs/context.md --declined RUN_DIR/reviews/task-N-declined.md
python3 SKILL/scripts/progress.py RUN_DIR add --task N --state review --findings-json <that file>
```

- The task base is the `base` on the task's first `running` event in `RUN_DIR/progress.jsonl`,
  also the **Base:** line of `RUN_DIR/reports/task-N.md`.
- A `review` event takes a finished task out of `done`. For a task that is already done, record
  nothing, or record its end state again afterwards
  (`… add --task N --state done --findings-json <that file> --note '<note>'`).
