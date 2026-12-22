# planning_suite

Two Claude Code skills that work as a pair:

- `plan_artifact`: planning discussion, decisions file, task plan, visual review page.
- `plan_execute`: runs the approved plan task by task, with reviews, fix rounds and a retro.

`SPEC.md` is the original build spec. Its absolute paths are from the first machine.

## Install

Needs git and python3 ≥ 3.9. Link both skills; they must sit side by side.

```bash
git clone git@github.com:jwingert/planning_suite.git ~/planning_suite
mkdir -p ~/.claude/skills
ln -s ~/planning_suite/plan_artifact ~/.claude/skills/plan_artifact
ln -s ~/planning_suite/plan_execute ~/.claude/skills/plan_execute
```

If either name already exists in `~/.claude/skills`, move it away first. Start a new Claude Code session to load the skills.

## Optional parts

- **Page measurement** (`measure_page`): node ≥ 18, Chromium or Chrome, and Pillow.

  ```bash
  mkdir -p ~/.cache/plan_artifact
  cp ~/planning_suite/plan_artifact/scripts/measure/package.json ~/.cache/plan_artifact/
  (cd ~/.cache/plan_artifact && npm install)
  python3 -m pip install pillow
  ```

- **Codex reviews**: node ≥ 18, the Codex CLI (logged in) and the Codex plugin. In Claude Code: `/plugin marketplace add openai/codex-plugin-cc`, `/plugin install codex@openai-codex`, then `/codex:setup`. Set the review model in `~/.codex/config.toml`. Without Codex, a Claude reviewer does the reviews.

## Keep machines in sync

Each plan run can add rules to `plan_artifact/lessons.md`. With the links above, those edits land in this clone: commit and push them, and pull before a run on another machine. Do not pull while a plan run is live.

## Tests

```bash
python3 -m pytest plan_artifact/tests plan_execute/tests
```
