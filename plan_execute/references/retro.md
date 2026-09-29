# Retro and lessons

Read this at step 6 of the main loop, after the Workflow has ended (finished or stopped).

## Sources

- `python3 SKILL/scripts/progress.py RUN_DIR show` and `summary --json`: state, commit,
  verdict, counts, fix rounds and note per task (`SKILL` = the plan_execute folder).
- `RUN_DIR/reports/task-N.md`: commits, tests run, deviations, concerns, fix rounds;
  `RUN_DIR/reports/final.md`: the final fix round.
- `RUN_DIR/reviews/task-N-r*.json`, `task-N-a*-r*.json` (later attempts) and
  `task-N-declined.md`: findings per round, declined ones.
- `RUN_DIR/reviews/final-r*.json`, `final-a*-r*.json`: the whole-branch review.
- Earlier runs of an edited plan: `plan_runs/<plan-stem>.<sha8>/`, beside RUN_DIR.
- `git -C REPO log --oneline BASE..HEAD`.

## Retro file

Write `<plans>/<plan-stem>.retro.md` next to the plan:

````
# <plan title> · retro

**Plan:** `<plan file name>` · **Branch:** <branch> · **Base:** <sha7> → **Head:** <sha7>
**Tasks:** N · <d> done · <f> failed · <b> blocked · <q> question · **Final review:** <verdict> · open c/h/m/l

## Tasks
### Task N · <title> · <state>
- commits: <sha7> <subject>; …
- fix rounds: K
- fixed: <finding title> (<severity>); …
- declined: <finding title> · <reason>
- left open: <finding title> (<severity>, <file>:<line>)
- deviations: <from the report, with reasons>
- plan findings: <`plan:` titles, or none>

## Final review
- <each open finding: severity, title, file:line>

## Rulings
- Task N · <title> · ruled by <orchestrator|user>: <ruling>

## Lessons
- <rule> · added | duplicate of "<existing rule>" | not general
````

Keep each bullet to one line. Write "none" rather than dropping a field.

## Distil lessons

Look for what a better plan would have prevented: `plan:` findings, questions and their
rulings, deviations, BLOCKED causes, findings that needed fix rounds, the same finding kind
on several tasks.

Write at most 5 rules. Each rule:
- applies to future plans in general, not only to this codebase's details;
- can be followed while writing a plan (a thing to state, pin, test or check);
- is one imperative sentence, ≤ 25 words.

Examples:
- `Pin every error message a test asserts on as an exact string in the task's Do step.`
- `Name the fixture files a test reads, with their paths, in the task's Files list.`

## lessons.md

File: `lessons.md` in the plan_artifact skill folder (the sibling of this skill). Create it
with the heading `# Lessons` if it is missing. plan_artifact reads it before
writing every plan.

One rule per line:

```
- YYYY-MM-DD · <rule> · <plan-stem>
```

- Skip a rule that says the same thing as an existing line; if the new wording is sharper,
  replace the old line's rule text and append this plan's stem: `· <stem-a>, <stem-b>`.
- Keep the file at 40 rules or fewer. When adding would pass 40, merge lines that say the same
  thing (keep the newest date, join the stems). If nothing merges, ask the user which rule to
  drop.
