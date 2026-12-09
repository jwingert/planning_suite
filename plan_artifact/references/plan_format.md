# Plan .md format

Read before writing or editing a plan, and when `--lint` reports a rule you don't recognise.
A complete lint-clean plan: `examples/widget_cache.md` in this skill's folder, with its
decisions file `examples/widget_cache.decisions.md`. It plans against a `widgets` package with
`engine.py` and `render.py`; copied into a repository without them, it fails `file-unknown` and
`modify-missing`, as it should.

The `.md` is the only file the executor reads. Each task goes to it as the text `task_brief`
extracts (from its `### Task N` heading up to the next task heading), with the plan's Goal and
Global Constraints. The Plan View block feeds the page only.

## 1. Layout and syntax

In this order:

1. `# <Title>` and the header lines
2. `## Global Constraints`
3. `## Review Focus`
4. `## Plan View`
5. a `---` line, then the tasks, one `---` line between tasks

- Backtick fences only, never `~~~`.
- Task headings `### Task N: <name>` at column 0, outside any fence, numbered 1, 2, 3 … in
  order with no gaps or duplicates.
- After Task 1 the only headings are task headings. Any other heading, `## ` included, is sent
  with the task above it (flag `leaked-heading`).
- A plan without `## Plan View` still renders; lint reports only `no-plan-view` for it. Add the
  block and every rule below applies.

## 2. Header

```
# <Title>

**Goal:** <one sentence: what exists when the plan is done>
**Decisions:** `<plans>/YYYY-MM-DD-<topic>.decisions.md`
**View:** <page URL>
```

- The page title is the H1 cut at " — " or ": ". Name the deliverable.
- `**Decisions:**` names the decisions file by a path from the repo root (recommended: it
  resolves during a worktree run), or a bare name next to the plan. Lint looks from the repo
  root, the root of the repo the plan sits in, then the plan's folder (section 9, Decisions file).
- Add `**View:**` after the first publish. It is left out of `sha8`.

## 3. Global Constraints

```
## Global Constraints
- Only `widgets/`, `tests/` and `docs/` change.
- Standard library only; no new dependencies.
- Python 3.9: signatures write `Optional[X]`, never `X | None`.
- Failure model: data is never silently lost or wrong; a stopped or contended command fails loudly and a rerun fixes it.
- Test command: `python -m pytest tests -q`
```

- One line each, exact values: folders that may change, dependencies, versions, data paths,
  limits, rules every task obeys. Every task's implementer, reviewer and fixer receive them.
- ``- Only `a/`, `b/` and `c.md` change.``: a line that starts `Only `, lists backticked paths and
  ends `change.` or `changes.` bounds the plan. Every Files path sits under a folder it names or
  is a file it names (`outside-scope`).
- Write a ``- Failure model: …`` line whenever the plan writes files, state or records: what
  must never happen (silent loss, a wrong record) and what may simply fail loudly for a rerun
  to fix. Reviewers rate a loud failure that needs no repair as low unless a task names its
  handling, so name only the handling the plan needs; prefer write once, refuse and one
  writer over swap, rollback and recovery.
- Write ``- Test command: `<command>` ``. plan_execute and lint read it loosely: a Global
  Constraints bullet containing `Test command` (any case, bold allowed), then a backticked
  command (`test-command-missing`).
- The test command: one command that runs from the repo root and covers the whole plan. Run it
  once on the base commit: it passes there in the executor's shell, except failures listed as
  pre-existing, each in its own constraint line. Pin the interpreter (full path or env
  activation) and use the same interpreter in every Done-when command.
- A file the test command names is in the repository at the base, or the first task creates
  it (`test-command-file`). A file a later task creates is guarded, so the command passes
  after each earlier task:
  `{ [ ! -e tests/test_new.py ] || python tests/test_new.py; }`.

## 4. Review Focus

```
## Review Focus
1. Spec changes after a cached render → next render misses. Pinned by `test_key_changes_with_spec` in Task 2.
```

- ``N. <input or condition> → <expected behaviour>. Pinned by `test_x` in Task N.``
- `test_x` is a test name in Task N's `**Tests:**` (`focus-unpinned`).
- Only the behaviours where a bug would be costly or hard to see; usually 2–6 lines.
- Each line gets one `### Risks` line, same order. The whole-branch review receives Goal,
  Global Constraints and Review Focus.

## 5. Plan View

Between Review Focus and the `---` before Task 1. Sections in this order; any other section is
a lint error (`unknown-section`); text in a list section outside a list item is `stray-text`.

````markdown
## Plan View

**Headline:** Repeat renders read one on-disk cache

### Asked
Cache rendered widgets on disk so repeat renders of the same spec are fast

### Phases
- Store and keys · Task 1, Task 2
- Read-through render · Task 3
- Operator notes · Task 4

### Architecture
Before · Every render calls the slow renderer
```mermaid
flowchart LR
  b_caller["caller"] -->|calls| b_render["render.py"]
  b_render -->|draws with| b_engine["renderer"]
  %% ⓘ b_caller: any code that renders a widget: `app.py`, `cli.py`.
  %% file b_engine: widgets/engine.py
```
After · Render reads through one cache
```mermaid
flowchart LR
  subgraph a_pkg["widgets/"]
    a_render["render.py"] -->|looks up| a_cache["cache.py"]
    a_cache -->|hashes with| a_key["spec_key"]
  end
  a_caller["caller"] -->|calls| a_render
  a_render -.->|on miss| a_engine["renderer"]
  %% ⓘ a_caller: any code that renders a widget: `app.py`, `cli.py`.
  %% file a_key: widgets/keys.py::spec_key
  %% file a_engine: widgets/engine.py
```

### Workflow
A miss renders once, then caches · Task 2, Task 3
```mermaid
flowchart TB
  w_spec["widget spec"] -->|hashed by| w_key["spec key"]
  w_key -->|looked up in| w_store["cache store"]
  w_store -->|hit returns| w_out["rendered widget"]
  w_store -.->|miss calls| w_engine["renderer"]
  w_engine -->|stored in| w_store
```

### Decisions
- D1 cache lives under `~/.cache/widgets` · Task 1
  - Keeps generated files out of the repository · rejected: a repo folder, which git would track
- D2 key is sha256 of the canonical spec · Task 2

### Assumptions
- A1 renderer output is identical for one spec · Task 3
  - fails if the renderer embeds a timestamp · check: rendered one spec twice, bytes equal

### Not in this plan
- N1 size-based eviction
  - entry-count eviction covers current use; revisit if disk use grows

### Risks
- stale entry served after a spec change · Task 2

### Operator steps
- clear the old folder `/data/widgets/tmp` by hand · Task 4
  - Only after Task 3 lands.

### Terms
- spec key · sha256 of the canonical widget spec
- read-through · a lookup that renders and stores on a miss
````

Counting (every limit in SKILL.md and here): whitespace-separated tokens; a backticked
identifier is 1 word; `·` `→` `|` and `#n` chips are 0; an item's leading id (`D1`) is 0.
Sentences split at `.` `?` `!` followed by a space and a capital, digit or code span.

**Headline** (`headline-missing`, `headline-length`): one line, ≤ 8 words, what the plan
achieves.

**Asked** (`asked-missing`, `asked-length`, `asked-mismatch`): one line, ≤ 25 words, exactly
the decisions file's `**Asked:**` text, whitespace aside (a trailing period counts).

**Phases** (`phases-missing`, `phases-count`, `phase-*`): 2–7 lines in task order (a one-task
plan: 1), `name · Task a, Task b`, name ≤ 4 words. Every task in exactly one phase; phases are
contiguous runs of task numbers.

**Diagrams** (Architecture, Workflow)
- Caption = the single non-empty line above the fence: the claim the figure proves, ≤ 8 words.
  Architecture captions start `Before · ` / `After · `; all-new code has only an After.
  Workflow captions end ` · Task N`, or ` · Task a, Task b` for a flow that spans tasks: the
  figure's steps trace to those tasks and carry no ⓘ or `%% file`.
- Architecture needs at least one After figure, Workflow at least one figure
  (`diagram-missing`).
- `flowchart LR` or `flowchart TB`. Node labels quoted `id["label"]`, ≤ 4 words.
- Every edge labelled `-->|label|`, ≤ 3 words: a verb, or on a branch the condition that picks
  it (`valid`, `unknown id`). Dashed `-.->|label|` = optional or failure path.
- Ids unique across the plan, prefixed per figure kind: `b_` Before, `a_` After, `w_` Workflow.
- No node cap: draw every component and edge the change touches. Dense → one level of
  `subgraph` (a folder or subsystem, title ≤ 4 words), or split by concern. Each drawing fits
  1064 × 860 px at 1280 wide (measure_page fails past it); over → split.
- Several `After · ` (or `Before · `) figures are fine, one per concern; several Workflow
  figures too. A node drawn in two figures repeats its label under a new id (`a_job2`).
- **Tracing an Architecture node** (`node-unresolved`, `file-ambiguous`, `file-unknown`,
  `info-and-file`). A node that is exactly one repo file, or one name in one:
  - label = the file name: nothing to add (the Files lists resolve it; the node's folder
    subgraph breaks ties);
  - other label, or an ambiguous name: `%% file <id>: <repo path>`;
  - one function, class or constant: `%% file <id>: <repo path>::<name>`; the path must be in
    this plan's Files (`file-unknown`).

  Any other node needs `%% ⓘ <id>: <what it is>` (≤ 40 words, 3 sentences): an external actor,
  a stream, a folder, a package, several files (name them in code spans).
- New / changed / gone come from the node's file: created, or absent at `--base` → new;
  modified, moved in or committed → changed; deleted, or moved away and not rewritten → gone.
  A `path::name` node is new when the file at `--base` (else the working tree) has no line
  starting `def name`, `class name`, `name =` or `name:`, else changed. An After ⓘ node whose
  label no Before figure has is new, whatever files it names; any other ⓘ node takes the facts
  of the plan files its code spans name. A node with no plan file (installed packages,
  temp files, anything outside the repo) compares labels between Before and After: keep the
  same label for the same thing.
- The Architecture heading counts drawn parts, not files: `2 new parts · 1 changed · 1 gone`
  (a part = one file, one `path::name`, else one label).
- Every source `.py` file in a Files list is drawn: a node label, a `%% file` line, or a path in
  a node's ⓘ (`file-undrawn`; `tests/`, `test_*`, `__init__.py`, `conftest.py` exempt).
- A caption claims only what the figure draws. The numbers rule binds all Plan View text, not
  only captions: a number counts drawn parts or appears verbatim in the plan body (SKILL.md
  exactness rule 2). Lint does not check numbers.

**Ids** (`id-mismatch`): each Decisions, Assumptions and Not in this plan item starts with its
decisions-file id (`D1 `, `A1 `, `N1 `). Every id under the decisions file's Decided,
Assumptions and Not in this plan appears exactly once, in the matching section; no other ids.
The page shows the id as a tag beside the label.

**Decisions / Operator steps**
- Top line: (decisions: the id, then) label ≤ 10 words, then ` · Task N[, Task M]` (omit for
  plan-wide items).
- Optional sub-bullets: the reason or detail → the item's ⓘ, ≤ 40 words, 3 sentences in total.
- A decision whose decisions-file line reads `rejected: none (no real choice)` shows as a quiet
  row and is not counted under "need you".
- A decision whose decisions-file line states its state carries a marker on the top line, before
  or after the task chips, 0 words; the page shows it as a chip:

  | decisions-file line says | top line adds | lint when missing |
  |---|---|---|
  | `overruled by user` | ` · overruled` | `overrule-hidden` |
  | `added by user` | ` · added` | `added-hidden` |
  | `default on proceed` | ` · default` | `default-hidden` |
  | `inherited from repo` | ` · inherited` | `inherited-hidden` |

  `- D4 evict by entry count, newest 500 kept · added · Task 4`. A marker the decisions-file line
  does not state is `marker-unfounded`. Added decisions also show as `+ N added` on the Asked
  line.
- Operator steps = anything done by hand, or touching data or folders outside the repo. Omit
  the section when there are none.

**Assumptions** (`assumption-label`, `info-length`)
- `- A1 <label ≤ 10 words>` with ` · Task N` when a task would expose the failure.
- One sub-bullet `fails if <condition> · check: <how, or unchecked>` → ⓘ, ≤ 40 words,
  3 sentences.

**Not in this plan** (`scope-label`, `info-length`)
- `- N1 <label ≤ 10 words>`, no task chips.
- One sub-bullet: why it is deferred → ⓘ, ≤ 40 words, 3 sentences.

**Risks** (`risks-count`): one line per Review Focus item, in its order:
`label ≤ 10 words · Task N`. The page shows the label; the Review Focus line is its ⓘ.

**Terms** (`term-*`): `term · definition`, definition ≤ 20 words. Only terms a reviewer new to
the project would not know. Each term must be used in a caption, row label, behavior change,
task label or `**Why:**` line (`term-unused`: cut it). Its first visible use gets a dotted
underline that opens the definition.

## 6. Tasks

```
### Task 2: Spec keys
**Why:** stale entries never match a changed spec
**Depends on:** Task 1
**Patches:** Task 1 · `widgets/cache.py` · entries keyed by `spec_key`
**Behavior changes:** cache key: spec object id → sha256 of the spec

**Files:**
- Create: `widgets/keys.py`
- Modify: `widgets/cache.py`
- Test: `tests/test_keys.py`

**Interfaces:**
- Consumes: `Store.put(key: str, data: bytes) -> None` (Task 1)
- Produces: `spec_key(spec: dict) -> str`
- Produces: `Store.put_spec(spec: dict, data: bytes) -> None`

**Do:**
1. Add `spec_key` to `widgets/keys.py`: sha256 hex digest of
   `json.dumps(spec, sort_keys=True, separators=(",", ":"))` encoded UTF-8.
2. In `widgets/cache.py`, `Store.put_spec(spec, data)` calls `Store.put(spec_key(spec), data)`.

**Tests:**
- `test_key_ignores_dict_order`: `a = {"a": 1, "b": 2}`, `b = {"b": 2, "a": 1}` → `spec_key(a) == spec_key(b)`
- `test_key_changes_with_spec`: `a = {"a": 1}`, `b = {"a": 2}` → `spec_key(a) != spec_key(b)`

**Done when:** `python -m pytest tests -q` passes; `python -c "from widgets.keys import spec_key; print(len(spec_key({})))"` prints `64`
```

| Field | Rule |
|---|---|
| heading | `### Task N: <name ≤ 10 words>`; longer → add `**Label:** <≤ 10 words>` for the row |
| `**Why:**` | required, ≤ 10 words, a fragment |
| `**Depends on:**` | required: `none`, or every earlier task whose output this one uses. The page draws the transitive reduction |
| `**Patches:**` | when this task edits a file an earlier task created or edited: ``Task N · `path` · what changes``, several separated by `;`. Name at least the latest earlier task that listed the file |
| `**Behavior changes:**` | when behaviour visible to users or other code changes: `subject: old → new`, each side ≤ 6 words, several separated by `;`. Subject starts `!` when existing callers break (row turns red) |
| `**Needs:**` | when the task needs something the executor cannot take without the user: a download or install (name, version, source, size), network access, a GPU, a program outside the repo's env, a permission. One line, items separated by `;`. plan_execute shows every Needs line and asks the user once before the run starts |
| `**Files:**` | every file the task touches, one per line, repo-relative, backticked: `Create:` `Modify:` `Delete:` `Test:`. A move: `Delete:` the old path, `Create:` the new one, and a Do step `git mv <old> <new>`. `task_brief --list --json` reports a `Move:` / `Rename:` line as kind `move` and an entry with no kind as `other` |
| `**Interfaces:**` | required when the task produces or consumes something another task uses. `- Produces: <signature>`, one signature per line; `- Consumes: <signature> (Task N)` (lint also accepts `(from Task N)`), where the signature equals one of Task N's `Produces:` lines character for character (`interface-mismatch`) |
| `**Do:**` | numbered imperative steps. Exact values verbatim: names, numbers, strings, columns, paths |
| `**Tests:**` | one item per test: `` `test_name`: <input> → <expected> ``. `tests-expectation` is mechanical: an arrow, then a code span or a number, anywhere in the item. Still write the value the test asserts, not "works". Required when Files has a `Test:` entry. The executor writes them first and watches them fail |
| `**Done when:**` | required: the command that must pass, backticked or as the words `the test command`, then a second check: a runnable command in backticks followed by an output clause, `prints` / `outputs` / `returns` / `shows` / `exits` then a code span or a number, or the words `no output` / `prints nothing`: `` `python cli.py x` prints `error: x` ``, ``exits `2` `` (`done-command`). Never a grep over source files (a source file or type, a recursive search of a folder unless `--include` / `-t` / `-g` limits it to other files, or a source file piped from `cat` / `head` / `tail` / `sed` / `less`): that checks code shape, not behaviour |

- **Lean.** No boilerplate code. A code block only where it pins behaviour: a regex, a formula,
  a schema, a signature block, a short tricky algorithm. No `git add` / `git commit` steps
  (the executor commits per task; fix rounds add commits). No checkbox steps.
- **Stands alone.** The executor sees this task's text plus the Goal and Global Constraints,
  nothing else of the plan. Every value it needs is written here, not "as above".
- **Signatures follow the repo's Python version.** Below 3.10, write `Optional[X]` and
  `Union[X, Y]`, or state `from __future__ import annotations` in Global Constraints; name the
  version in Global Constraints either way.
- The Tests tile counts distinct test names per task: `def test_…` in code blocks plus the
  backticked `test_…` names that start `**Tests:**` items.

### Which tests

- A **core** test pins one behaviour the Asked line, a Decided item or a Review Focus line needs,
  on the input a user actually gives. Write one per such behaviour.
- An **edge** test pins a rare input. List one only when its failure would silently lose or
  corrupt data or give a wrong result, or the user asked for it. A loud failure (it raises or
  refuses, a rerun fixes it) gets no test.
- Never add a test to catch a hypothetical wrong implementation of another test's code.

### Test table

At the handoff (SKILL.md step 6), post every listed test in one chat table, in task order:

| Task | Test | Checks (input → expected) | Why it gates | Kind |
|---|---|---|---|---|
| 2 | `test_key_ignores_dict_order` | reordered dict → same key | D3: cache hits across callers | core |

- **Why it gates** names the Asked clause, the `D` / `R` id or the Review Focus line it serves.
  A test with no such reason is cut before the table is posted.
- The user cuts or adds tests in reply; edit the plan, then lint, render and republish. The
  approved table is the whole test gate: plan_execute's reviewers check these tests and ask for
  no others.

## 7. Sizing tasks

- A task = the smallest unit with its own test cycle (failing test → code → passing test) that
  a reviewer could reject on its own.
- Fold setup (a skeleton file, a fixture, a config key) into the first task that needs it. No
  setup-only tasks.
- Split when a reviewer could approve one half and reject the other. Merge when a task can't be
  tested without the next one.
- Each task leaves the Test command green.
- A task depends only on earlier tasks (`depends-order`). One that uses no other task's output
  says `none`.

## 8. No placeholders

Error `placeholder`, anywhere in the plan outside code fences and code spans:
- `TBD`, `TODO`, `FIXME` (exact case);
- any case of "similar to Task", "same as Task", "as in Task" (each also with "Tasks"),
  "handle edge cases", "as needed", "etc.";
- stand-ins: `<`, a capital, then one or more capitals, digits, `_` or spaces, then `>` (`<ID>`,
  `<KEY_V2>`; a one-letter `<N>` is fine), also inside code fences and code spans except after
  a `#` or `//` comment marker.

Lint can't see these; never write them either:
- "add error handling": name the error, the input that raises it and the outcome.
- "appropriate", "the usual checks": say which.
- A cross-reference to another task: repeat what is needed.

## 9. Lint

`<skill>` = the folder holding this skill's SKILL.md.

`python3 <skill>/scripts/render_plan.py PLAN --lint` prints `ERRORS (n)` and
`BODY FLAGS (n, informational)`, one line each: `L<plan line> · <rule> · …`. Exit 1 on any
error.

**Errors** (block the handoff):

| Area | Rules |
|---|---|
| Plan View | `no-plan-view` `unknown-section` `stray-text` `headline-missing` `headline-length` `asked-missing` `asked-length` |
| Decisions file | `decisions-missing` (no `**Decisions:**` line, or no file at that path from the repo root, the root of the repo the plan sits in, or the plan's folder) `asked-mismatch` `id-mismatch` `open-items` (a `- ` item under `## Open` without `· deferred:` and at least one word after it; prose under `## Open` is not read) `overrule-hidden` `added-hidden` `default-hidden` `marker-unfounded` (section 5, Decisions) |
| Constraints and focus | `test-command-missing` `test-command-file` (a repo-relative file the test command names that is not in the repository: no task creates it, or a task after the first creates it and the command has no `[ ! -e <path> ]` guard; checked like `modify-missing`) `outside-scope` `focus-unpinned` `modify-missing` (a `Modify:` or `Delete:` file that is neither in the repository nor created by an earlier task; checked only when the plan sits in a repository: plain `--lint` checks the working tree, untracked files count; with `--base REV`, the commit) |
| Phases | `phases-missing` `phases-count` `phase-format` `phase-name-length` `phase-unknown-task` `phase-duplicate` `phase-coverage` `phase-order` |
| Captions | `diagram-missing` `caption-missing` `caption-side` `caption-task` `caption-unknown-task` `caption-length` |
| Nodes and ids | `subgraph-label-length` `id-prefix` `id-duplicate` `node-label-missing` `node-label-quote` `node-label-length` |
| Tracing | `node-unresolved` `file-ambiguous` `file-unknown` `info-and-file` `file-on-workflow` `file-unknown-id` `info-on-workflow` `info-unknown` `file-undrawn` |
| Edges | `edge-label-missing` `edge-label-length` |
| ⓘ text | `info-length` `info-sentences` `item-detail-length` `item-detail-sentences` |
| Items | `item-label-length` `item-unknown-task` `risks-count` `assumption-label` `scope-label` |
| Terms | `term-format` `term-length` `term-sentences` `term-unused` |
| Tasks | `why-missing` `why-length` `depends-missing` `depends-unknown` `depends-order` `patches-unknown` `patches-order` `label-empty` `task-label-length` `done-missing` `done-command` `tests-missing` `tests-expectation` `interface-mismatch` `placeholder` |
| Behavior changes | `bc-format` `bc-length` `bc-subject-length` |
| Fences | `fence-unclosed` |
| Roadmap | `roadmap-ambiguous` `roadmap-title` `roadmap-format` `roadmap-id` `roadmap-label-length` `roadmap-info-length` `roadmap-plan-unknown` `roadmap-duplicate` (section 12) |

Each error message names the limit or the fix. Not lint: measure_page checks every visible
text block ≤ 25 words (`blocks_le_25`).

**Body flags** (shown on the page, do not block; fix each one that is not intended):

| Flag | Means |
|---|---|
| `tilde-fence` | a `~~~` fence; use backticks |
| `unclosed-fence` | a Plan View mermaid fence never closes (also the error `fence-unclosed`) |
| `task-number` | task number not plain, unique and in order |
| `leaked-heading` | a non-task heading after Task 1 is sent with that task's text |
| `hidden-task` | a task heading inside a fence or indented: `task_brief` never sees it |
| `unresolved-path` | a Files path matches no file the plan names; write the full repo path |
| `patches-missing` | the task lists a file an earlier task listed; `**Patches:**` omits the latest such task |
| `files-entry` | a Files entry without a path or kind |
| `git-folder` / `git-path` | a git step stages a folder, or a path missing from the task's Files |
| `code-heavy` | a task's fenced code exceeds 40 lines or half its lines |

## 10. sha8

`sha8` = the first 8 hex digits of sha256 over the `.md` after removing every line that starts
with `**View:**` and turning every `- [x]` / `- [X]` into `- [ ]`. The page shows it;
plan_execute records it and stops when the plan changes mid-run.

## 11. Self-check (before lint)

- Every task traces to the Asked line or a Decided item. A Decided item beyond the Asked line
  is marked `added` (the user confirmed it: `references/discussion.md` section 7). Anything else
  goes to Not in this plan.
- The other way: each clause of the Asked line has a task and a named test that delivers it.
- For every catch-all, `else` or default branch in a pinned code block, name what falls through
  (which inputs, what the user then sees). Put it in Review Focus, pinned by a test, or in Not
  in this plan.
- Every Decided item has a task that implements it, or a Global Constraints line.
- Every Assumption names the task that would expose its failure, or says `unchecked`.
- Every Review Focus line is pinned by a named test in the task it names.
- Every `**Behavior changes:**` line names, in the task's Files list, the test files that pin
  the old behavior.
- Names match across tasks: a function, file, column or key is spelled the same everywhere;
  every `Consumes` matches a `Produces`.
- Every Create / Modify / Delete file is touched by a Do step; every Test file is covered by the
  Tests list. Every file a Do step touches is listed.
- No placeholders (section 8).
- `python3 <skill>/scripts/task_brief.py PLAN N` for two tasks reads as a complete instruction.

## 12. Roadmap file

A project split into several plans keeps one roadmap: `<plans>/<project>.roadmap.md`, in the
same folder as its plans. Every plan it names opens its page with one chip row of the
project's stages.

```text
# widgets · roadmap
- S1 Engine contract · done 2026-01-05
- S2 Cache layer · plan: 2026-02-01-widget-cache
  - Adds the read-through cache in front of the engine.
- S3 Render hooks · plan: 2026-02-10-render-hooks
- S4 Bulk import · next
- S5 Export formats · later
- S6 Remote sync · deferred
```

Line rules:
- Title, the first non-blank line: `# <project> · roadmap`.
- Stage: `- S<k> <label> · plan: <plan stem>`, or `· done [YYYY-MM-DD]` / `· next` /
  `· later` / `· deferred` in place of `plan:`. `k` counts 1, 2, 3 … in file order; the label
  is 4 words or fewer. The plan stem is a bare file name without `.md`, of a plan in the same
  folder; a stem appears on one stage only.
- An indented `- ` line under a stage is its ⓘ: 40 words, 3 sentences at most.
- Any other non-blank line is a `roadmap-format` error.

Discovery: only the plan's own folder is searched. The roadmap is the one `*.roadmap.md` there
with a stage `plan: <this plan's stem>`. Two such files → `roadmap-ambiguous`; none → no strip,
and the page and sidecar are those of a plan without a roadmap. `--lint` reports the roadmap's
errors with the plan's.

States: a written stage shows its word. A `plan:` stage reads its plan_execute run folder
`<git common dir>/plan_runs/<stem>/` and goes by its latest run-level event: no events →
`planned`; latest run event `run_done` → `done`, `run_stopped` → `stopped`, unless task events
follow it (a resumed run reads `running`); else `running`. A set-aside run folder `<stem>.<sha8>/` is
never read. The stage of the plan being rendered reads `--progress` instead, when given. A
run folder's progress file that cannot be read shows its stage `planned` and prints one
`roadmap:` warning; a `--progress` file that is missing or cannot be read stops the render.
Rendering never writes a run folder.

The roadmap is its own file: adding or editing a stage line never edits the plan `.md`, so
`sha8` is unchanged.
