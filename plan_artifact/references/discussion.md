# Planning discussion

Read before the first reply to a planning request. Read again before the exit, or when the
discussion stalls.

The discussion is a partnership: the user owns the goal, you own the evidence. It produces a
decisions file, not tasks. Tasks follow the exit in the same reply.

## 1. Restate

- Open the first reply with the ask in one line, in the user's words where possible. It becomes
  **Asked** in the decisions file and on the page (≤ 25 words).
- Can't write that line → the ask is unclear. Ask about that first, nothing else.
- Plans folder not git-ignored (SKILL.md, "Where files go") → add `<plans>/` to
  `.git/info/exclude` by default and say so in one line of the first reply (it changes no
  tracked file). That line is not a question and does not use the question budget (section 6).
  Ask only when the user wants plans tracked.

## 2. Ground in code first

- Before proposing anything, read the code the ask touches: entry points, callers, tests, config,
  data formats, the git log of the files involved. A large area → a research agent that reports
  `file:line` facts, not opinions.
- Cite what you found (`path:line`) in the reply that proposes.
- Measure what can be measured (run time, row counts, file sizes, call sites) instead of
  estimating.
- Never ask what the code answers. Look it up and report it.
- Settle the stack as you ground (section 10): take it from the repo, or run the stack pass.

## 3. Options with a recommendation

- A real choice exists → 2–3 options, one-line trade-off each, then one recommendation.
- No real choice → state the approach in one line and move on. Don't invent alternatives; the
  Decided line reads `rejected: none (no real choice)`.
- Shape:
  ```
  A. <option> · <trade-off>
  B. <option> · <trade-off>
  Recommend A: <one clause why>.
  ```

## 4. Push back with evidence

- **Evidence** = a `file:line`, a measured number, or a quote from a doc. Nothing else counts:
  not memory, not "should", not repetition.
- **When:** the request or a proposal (yours included) rests on a wrong assumption, contradicts
  the code, or has a simpler alternative, including "don't build it".
- **Start simple:** prefer a design that avoids a hazard (write once, refuse, one writer) over
  one that handles it (swap, rollback, recovery). A rare edge case goes to Not in this plan
  unless it silently loses or corrupts data; a loud failure a rerun fixes is acceptable.
- **How:** evidence first, then the consequence, then the alternative, then a question.
- When the user restates without new facts, hold the point and say what would change your mind.
- New evidence → update your view and say so in one line.
- An unresolved objection stays under Open. The user may overrule it: record it under Decided
  as `overruled by user`, with your recommendation as the rejected alternative, and move on.
- The user states a fact you cannot check (no code, number or doc settles it) → that is an
  overrule too: `overruled by user` on the Decided item, plus an Assumption for the fact with
  `check: unchecked`.
- Any final choice that differs from your stated recommendation carries `overruled by user`.
- Example phrasings:
  - "`loader.py:212` already caches by site id, so a second cache would serve stale rows after a
    reload. Extend that one instead?"
  - "I timed it: 1.8 s per call, 40 calls per run. Parallelising saves about a minute. Worth the
    extra locking?"
  - "The library docs say this timeout bounds each read, not the whole download (quoted above).
    Add a wall-clock limit?"

## 5. Research trigger

- **Trigger:** a choice rests on something the code can't answer: a library's behaviour, an API
  limit, a paper's method, a property of the data, a runtime or memory cost.
- Say so in one line: "This depends on X, which the code doesn't settle."
- Then either check it now, or record an Assumption: `fails if <condition> · check: unchecked`.
- **Counts as checking** (quote the result and its source):
  - docs for the installed version (read the version first);
  - a scratch experiment that runs, outside the repo, with its output;
  - a data query, with the number it returned;
  - a literature search, with the source cited;
  - research agents for bigger questions, each returning a claim, its source and how sure it is.
- **Not checking:** memory, "should work", a summary with no version or source.
- One check answers one question. When it can't in a short time box, record the Assumption,
  name the task where it would fail, and move on. A check the plan needs before building can
  be the first task.

## 6. Questions

- 1–3 per reply, as clickable choices with `AskUserQuestion`: one question each, 2–4 options,
  the recommended option first with ` (Recommended)` ending its label, each option's
  description a one-clause trade-off. The user can always pick "Other" and type instead.
- Evidence and context go in the reply text above the questions; question and option labels
  stay short.
- `AskUserQuestion` unavailable → numbered text, each with a recommended answer and a
  one-clause reason; the user can answer "yes" to accept all.
  ```
  1. <question>? Recommend: <answer> (<why>).
  ```
- Ask first the question that blocks the most.
- Ask only what blocks a decision the plan needs. Never ask what the code, the docs or a quick
  check answers.
- **No round limit.** The discussion runs until every Open item is settled. The user replies to
  a question with a question → answer it with evidence (`file:line`, a measured number, or a doc
  quote), then ask the point again.
- The user says to proceed while items are still open ("go ahead", "write the tasks") → each
  open point takes its recommended answer, and the exit post lists these defaults first:
  - a fact (how the code, data or a library behaves) → an Assumption:
    `<default> · fails if <condition> · check: unchecked`;
  - a choice (A or B) → a Decided item:
    `<recommended> · default on proceed · rejected: <alternative> (<why>)`. A choice has no
    "fails if"; never file one as an Assumption.

  Only on the user's word; never default a point on your own.
- Never re-ask a Decided point. New evidence reopens it: say what changed and move it back to
  Open.

## 7. Scope

- Split into separate plans only when each part could be reviewed and merged on its own and is
  about 3 or more tasks, or has its own owner or ship date. Otherwise one plan with phases.
  Proposing a split: say which plan goes first.
- Extras raised along the way go to **Not in this plan** with why, unless the user adds them.
- A user's request or question the Asked line does not cover ("can it also …?") is added only
  when the user confirms it in reply to a one-line scope question:
  `<extra> is beyond the Asked line. Add it to this plan? Recommend: <yes/no> (<why>).`
  Yes → its Decided item says `added by user` (the Asked line keeps the original words). No →
  Not in this plan. Designing the extra waits for the yes.
- Keep the plan to what was asked. A cleanup nobody asked for is a separate plan.

## 8. The decisions file

Path: `<plans>/YYYY-MM-DD-<topic>.decisions.md` (SKILL.md, "Where files go"). Create it once the
first point settles. Update it in the same turn each point settles: it is the record, the chat
is not.

```
# <topic> · decisions

**Asked:** <one line; the user's words where possible>

## Decided
- D1 <choice> · <why> · rejected: <alternative> (<why not>)
- D2 <choice> · <why> · rejected: none (no real choice)

## Open
- O1 <question> · blocks: <what>

## Assumptions
- A1 <assumption> · fails if <condition> · check: <how, or "unchecked">

## Not in this plan
- N1 <item> · <why deferred>
```

- One line per item. Ids are never reused or renumbered.
- `rejected:` names the strongest alternative and why not, or `none (no real choice)`.
- A decision's state, right after the choice:
  - overruled: `- D4 <choice> · overruled by user · rejected: <your recommendation> (<evidence>)`;
  - added beyond the Asked line (section 7): `- D5 <choice> · added by user · <why> · rejected: …`;
  - defaulted on the user's proceed (section 6): `- D6 <choice> · default on proceed · rejected: …`;
  - taken from the repo without a question (section 10):
    `- D7 <choice> · inherited from repo · <file:line> · rejected: none (no real choice)`.
- An Open item settled → delete it from Open, add a Decided line.
- A gap-check `decision` finding (`references/gap_review.md`) → an Open item
  `- O<n> <title> · blocks: Task N`, asked like any other.
- Deferring an Open item needs the user's reply in chat. Then append `· deferred: <why>`, or
  move it to Not in this plan or Assumptions. Never defer on your own.
- In the plan: **Asked** → `### Asked` (same words); each D → `### Decisions`, each A →
  `### Assumptions`, each N → `### Not in this plan`, each line starting with its id (lint
  `id-mismatch`, `asked-mismatch`, `open-items`). A D line's state becomes a top-line marker
  shown as a chip: ` · overruled`, ` · added`, ` · default`, ` · inherited` (lint
  `overrule-hidden`, `added-hidden`, `default-hidden`, `inherited-hidden`, `marker-unfounded`).

## 9. Exit

- Reached when Open is empty, or every item left in it is marked deferred with the user's reply
  in chat, or the user said to proceed (section 6: the open points became defaults). Not met
  while any item was deferred or defaulted without the user.
- In that same reply, post, as the file has them, each group under its own heading and only
  when it has lines:
  1. **Defaults** (section 6): the `default on proceed` Decided lines and the Assumptions
     filed on the proceed; the user may still answer them;
  2. **Added beyond the ask**: the `added by user` Decided lines;
  3. **Inherited from the repo** (section 10): the `inherited from repo` Decided lines;
  4. **Decided**: the other Decided lines;
  5. the other **Assumptions**, then **Not in this plan**;
  6. one size line `≈ N tasks · M files`.

  Then write the tasks at once (SKILL.md step 2 onward). One proceed only: never ask "Write
  the tasks?" or wait for a second go. The page handoff is where the user approves the plan
  or asks for changes.
- Before the exit, write no plan `.md`; reading code, checks and scratch experiments are fine.
- A later reply that changes a decision → update the decisions file and the plan, then lint,
  render and republish (SKILL.md steps 4–5).

## 10. Stack

Every plan states its stack: language and version floor, environment, test framework and
command, and each dependency it adds.

- **The code stays in an existing repo** → take the stack from the repo without asking, in one
  Decided line with its evidence:
  `- D<n> <language ≥ version>, <env>, <test tool> · inherited from repo · <file:line> · rejected: none (no real choice)`.
  A dependency the plan adds gets its own Decided line, with its real alternative.
- **Stack pass** when any of these holds:
  - no code yet (an empty folder, no repo);
  - the work leaves its home: a new package, a standalone tool, a separate repo, a public
    release;
  - a new language or runtime enters the repo;
  - the user raises a stack point.
- The pass walks this list. Skip what does not apply; ask only the real choices (section 6); give
  the rest a one-line Decided item with evidence:
  1. language and version floor;
  2. runtime dependencies: required, optional extras, forbidden;
  3. packaging and layout: build file, source layout, entry points;
  4. environment manager and lock file;
  5. test framework and test command;
  6. lint and format tools;
  7. CI;
  8. license;
  9. platforms: operating systems, hardware;
  10. distribution: package index, conda channel, or internal only.
- An item kept from the old home without a question is `inherited from repo`. An item the user
  picked, or took as recommended, is a plain Decided item.

## Failure modes

| Mode | Looks like | Instead |
|---|---|---|
| Agreeing to be agreeable | accepting a proposal you hold evidence against | evidence first, then agree or object |
| Survey without a recommendation | options listed, "which do you prefer?" | always recommend one |
| Padding | new questions each reply that no task needs | ask only what blocks a decision; the user ends it by answering or saying to proceed |
| Scope growing quietly | a user's "can it also …?" designed and planned as if asked | the one-line scope question; yes → `added by user` |
| Deferring alone | an Open item marked deferred with no user reply | ask; the exit waits |
| Double gate | "Write the tasks?" after the questions settled | write them; the page handoff is the approval |
| Unchecked fact taken as settled | the user's claim recorded as a plain decision | `overruled by user` + an unchecked Assumption |
| Research rabbit hole | checks that don't answer the question at hand, or run past the time box | one question per check; else an Assumption |
| Re-asking settled points | a question already answered under Decided | read the decisions file before asking |
| Asking what the code answers | "which file loads the config?" | look it up, report `file:line` |
| Planning before reading | options proposed before any code was read | ground in code first |
| Silent stack | the repo's language, env and test tools assumed with no line saying so | an `inherited from repo` line; the stack pass on a fresh start (section 10) |
