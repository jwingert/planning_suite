# Lessons

Rules learned from executed plans, one per line as `- YYYY-MM-DD · <rule> · <plan-stem>`; plan_execute appends them after each run.
- 2026-09-26 · State a failure model in Global Constraints: what must never be silently lost, and what may fail loudly and be rerun instead of rolled back. · 2026-09-25-multiphy-project-folder
- 2026-09-28 · When a task removes, renames or changes what an id can do, grep tests and docs for the id and list every hit in Files. · 2026-09-25-multiphy-project-folder, 2026-09-26-functional-likelihood
- 2026-09-26 · Check each task's Do steps against each other and against its consumed interfaces; no step may break another's guarantee or a consumed signature. · 2026-09-25-multiphy-project-folder
- 2026-09-26 · Scope every promise in docs, docstrings and log or error contracts to what the code checks, and name the cases it excludes. · 2026-09-25-multiphy-project-folder
- 2026-09-26 · When a Done-when check prints a pass count, select the named tests by node id so fix-round regression tests cannot change it. · 2026-09-25-multiphy-project-folder
- 2026-09-28 · Define every metric with the frame and population it compares within, and test the case where it is undefined. · 2026-09-26-functional-likelihood
- 2026-09-28 · Pin each produced signature, including its return annotation, with a test against the task's Interfaces block. · 2026-09-26-functional-likelihood
- 2026-09-28 · Give every listed test an oracle independent of the code under test: injected truth or a hand count, never reported values. · 2026-09-26-functional-likelihood
- 2026-09-28 · For every value a task saves, name the task that reads or displays it, or list that reader under Not in this plan. · 2026-09-26-functional-likelihood
