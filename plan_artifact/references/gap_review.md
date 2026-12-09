# Gap review

A check of a written plan before its first publish.

## Run it

```
python3 <skill>/../plan_execute/scripts/codex_review.py --gaps --repo REPO --plan PLAN --decisions DECISIONS --checklist <skill>/references/gap_review.md --out <scratchpad>/<plan-stem>.gaps.json
```

- Exit 0 → read the findings in `--out`.
- Exit 3 → one general-purpose Agent reads this file, the plan, the decisions file and the code
  the plan names in REPO, changes nothing, and writes the Output JSON to that path.
- Exit 1 or 2 → fix the command and rerun.

## Checklist

1. Each file, record or state a task writes: what a missing, malformed or concurrent input
   does, and what a writer killed part-way leaves behind (a temp file, a half record) and who
   clears it, or that it may fail loudly for a rerun.
2. A refusal, check, option, lock, retry, rollback, fallback or way of reading files a task
   needs but does not state.
3. Each parsed input: what a malformed value (wrong type, negative, path-like) does in every
   consumer.
4. A name, value, path or message spelled two ways, or a `Consumes` that matches no `Produces`.
5. A Do step that contradicts the code it names (a signature, a pinned test, a constant, a line
   limit), read from the files.
6. A removed or renamed id whose other uses are missing from Files.
7. A listed test whose oracle is the code under test.
8. A value saved with no reader, or read with no writer.
9. A doc that restates another task's rule in other words, or promises more than the code
   checks.
10. Each program, package or service outside the repository that a task calls: the plan or its
    decisions file shows the asserted call was run while planning (the version, the exact flag
    or file form, and once on a deliberately wrong input). An Assumption about it that reads
    `check: unchecked` is a `decision` finding: run the call now, or make it the plan's first
    task.
11. A decision that widens which inputs take a path (a new kind of file, record or caller):
    what the added inputs did before, and that each failure branch of the new path (tool
    missing, tool failed, worse result) still does it.
12. A task that downloads, installs, uses the network or a GPU, or needs a program that is not
    in the repository's env, with no `**Needs:**` line. A file the test command names that is
    not in the repository until a task after the first creates it, with no guard in the command.

## Output

Answer with one JSON object and nothing else:
`{"findings": [{"kind", "title", "task", "task_text", "gap", "options", "recommend"}]}`

- `kind`: `reading` when the plan's text or the code settles one answer; `decision` when closing
  the gap needs new behavior, a changed decision or data outside the repository.
- `title`: 12 words or fewer.
- `task`: the task number, or `null` for the plan as a whole.
- `task_text`: the words of the task the gap sits in.
- `gap`: what an implementer would have to guess.
- `options`: each starts `reading:`, `leave out:` or `add:`.
- `recommend`: the option you would take, and why.
- `{"findings": []}` when there are none.

## After the check

- A `reading` finding → fix the plan text.
- A `decision` finding → an Open item (`references/discussion.md` §8), asked in step 1, then
  steps 3–4 again.
- One check per plan, before its first publish.
