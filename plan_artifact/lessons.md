# Lessons

Rules learned from executed plans, one per line as `- YYYY-MM-DD · <rule> · <plan-stem>`; plan_execute appends them after each run.
- 2026-09-28 · State a failure model in Global Constraints: what must never be silently lost, what may fail loudly and be rerun instead of rolled back, and each accepted hazard (a race, a stale read) as a decision. · 2026-09-25-multiphy-project-folder, 2026-09-28-plan-roadmap
- 2026-09-28 · When a task removes, renames or changes what an id can do, grep tests and docs for the id and list every hit in Files. · 2026-09-25-multiphy-project-folder, 2026-09-26-functional-likelihood
- 2026-09-26 · Check each task's Do steps against each other and against its consumed interfaces; no step may break another's guarantee or a consumed signature. · 2026-09-25-multiphy-project-folder
- 2026-09-26 · Scope every promise in docs, docstrings and log or error contracts to what the code checks, and name the cases it excludes. · 2026-09-25-multiphy-project-folder
- 2026-09-26 · When a Done-when check prints a pass count, select the named tests by node id so fix-round regression tests cannot change it. · 2026-09-25-multiphy-project-folder
- 2026-09-28 · Define every metric with the frame and population it compares within, and test the case where it is undefined. · 2026-09-26-functional-likelihood
- 2026-09-28 · Pin each produced signature, including its return annotation, with a test against the task's Interfaces block. · 2026-09-26-functional-likelihood
- 2026-09-28 · Give every listed test an oracle independent of the code under test: injected truth or a hand count, never reported values. · 2026-09-26-functional-likelihood
- 2026-09-29 · For each added state or file, name how every reader (reviewers, resume, carry-over) handles it, or list that reader under Not in this plan. · 2026-09-26-functional-likelihood, 2026-09-28-plan-questions
- 2026-09-28 · For each parsed input, state what malformed values (wrong type, negative, path-like) do in every consumer, not only in lint, and pin one test each. · 2026-09-28-plan-roadmap
- 2026-09-29 · For each listed test, name one wrong implementation it must fail; give fixture values no default or alternate source shares. · 2026-09-28-plan-roadmap, 2026-09-28-multiphy-project-runs
- 2026-09-28 · When a docs task restates behavior another task defines, copy that task's exact rule, edge cases included, rather than paraphrasing it. · 2026-09-28-plan-roadmap
- 2026-09-28 · Name in Global Constraints which instruction wins when a session-wide convention (edit tags, headers) conflicts with a shipped-file rule. · 2026-09-28-plan-roadmap
- 2026-09-29 · Give an edit-tag or header convention as one literal line to paste, and say which date and suffix fix rounds write. · 2026-09-28-multiphy-project-runs
- 2026-09-29 · Make required tests import optional dependencies unconditionally, and state that a skipped required test fails the task. · 2026-09-28-multiphy-project-runs
- 2026-09-29 · Derive every literal and lookup path (dict keys, attribute chains) a test uses from the code that sets it, citing file:line, including pre-plan behavior. · 2026-09-28-multiphy-project-runs, 2026-09-29-multiphy-runs-followups
- 2026-09-29 · When a display depends on how a value was produced, save the producing method beside it and branch on that, never on the value. · 2026-09-28-multiphy-project-runs
- 2026-09-29 · When a Do step pins code that fills defaults (a placeholder title, empty string), check each default against every dedupe key and the failure model. · 2026-09-28-plan-questions
- 2026-09-29 · For each CLI mode, state the check order (incompatible flags, early exits like --check, value choices) and that an explicit empty value counts as supplied. · 2026-09-28-plan-questions
- 2026-09-29 · When a test fakes an external tool, make the fake resolve and read every path argument the way the real tool does. · 2026-09-28-plan-questions
- 2026-09-29 · For a test that asserts one refusal, list every earlier check on the path from its entry point and make the fixture pass each. · 2026-09-29-multiphy-runs-followups
- 2026-09-29 · To test an ordering or locking guarantee, observe state at the guarded call (a spy on the lock or writer), never only after it returns. · 2026-09-29-multiphy-runs-followups
- 2026-09-29 · Check each failure-model promise against every mode of each command it covers, batch modes included, and name the exceptions. · 2026-09-29-multiphy-runs-followups
