import json
import os
import re
import signal
import subprocess
import sys
import time

import pytest

from conftest import LEAN_DECISIONS, LEAN_PLAN, SCRIPTS, SKILL, base_env, git, needs_node, run
import codex_review

pytestmark = needs_node

BRIEF = """### Task 1: Conversion helpers
**Why:** one place converts units
**Depends on:** none

**Tests:**
- `test_to_f_minus_40`: `to_f(-40)` → `-40.0`

**Done when:** `python -m pytest tests/test_convert.py -q` passes; `python -c "from temps.convert import to_f; print(to_f(-40))"` prints `-40.0`
"""

GOAL_RULE = ("The Goal is delivered by all tasks together. Review this task against its brief; "
             "a `plan:` finding must name a gap that no listed task covers.")
SANDBOX_RULE = ("Your sandbox is read-only: a test that fails only because it cannot write "
                "(caches, capture temp files) is not a finding.")


@pytest.fixture
def ctx(repo, tmp_path):
    brief = tmp_path / "task-1.md"
    brief.write_text(BRIEF, encoding="utf-8")
    argv_file = tmp_path / "argv.json"
    out = tmp_path / "reviews" / "task-1-r1.json"
    base = git(repo, "rev-parse", "HEAD")
    return {"repo": repo, "brief": brief, "argv": argv_file, "out": out, "base": base,
            "tmp": tmp_path}


def review(s, *extra, **env):
    env.setdefault("FAKE_CODEX_ARGV", s["argv"])
    return run("codex_review.py", "--repo", s["repo"], "--base", s["base"], "--out", s["out"],
               *extra, env=base_env(**env))


def received(s):
    return json.loads(s["argv"].read_text())


def test_check_ready():
    res = run("codex_review.py", "--check")
    assert res.returncode == 0
    assert res.stdout.strip() == "ready"


def test_check_not_ready():
    res = run("codex_review.py", "--check", env=base_env(FAKE_CODEX_READY=0))
    assert res.returncode == 1
    assert res.stdout.startswith("unavailable: ")
    assert "codex login" in res.stdout


def test_check_missing_companion(tmp_path):
    res = run("codex_review.py", "--check", env=base_env(CODEX_COMPANION=tmp_path / "x.mjs"))
    assert res.returncode == 1
    assert res.stdout.startswith("unavailable: companion not found")


def test_brief_review_writes_result_and_prints_counts(ctx):
    s = ctx
    res = review(s, "--brief", s["brief"])
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "needs-attention · 3 findings (0/1/0/2)"
    data = json.loads(s["out"].read_text())
    assert set(data) == {"verdict", "summary", "findings", "next_steps"}
    assert data["verdict"] == "needs-attention"
    assert [f["severity"] for f in data["findings"]] == ["high", "low", "low"]
    assert set(data["findings"][0]) == {"severity", "title", "body", "file", "line_start",
                                        "line_end", "confidence", "recommendation"}
    argv = received(s)
    assert argv[:7] == ["adversarial-review", "--wait", "--json", "--cwd",
                        str(s["repo"].resolve()), "--base", s["base"]]
    assert len(argv) == 8


def test_brief_focus_text(ctx):
    s = ctx
    assert review(s, "--brief", s["brief"]).returncode == 0
    focus = received(s)[-1]
    assert focus.startswith("Review the commits since %s as the implementation of the task below."
                            % s["base"])
    assert "The plan's design is settled" in focus
    assert "Report a defect in the task text itself as a finding whose title starts `plan:`." in focus
    assert GOAL_RULE in focus
    assert SANDBOX_RULE in focus
    assert focus.endswith(BRIEF)
    assert "\nTask:\n" + BRIEF in focus
    assert "declined" not in focus
    assert "uncommitted" not in focus      # the ctx repo is clean


# The approved rubric: (the words of each checklist item, its severity words) in both frames.
RUBRIC = [
    ("1. Spec: every Do step, exact value (names, numbers, strings, paths, messages, signatures), "
     "Interface and Done-when check is present and exact.",
     "high; critical when the core requirement is unmet."),
    ("2. Tests exist under their listed names.", "high when missing."),
    ("3. Tests assert what their listed items state.",
     "high when a listed test does not assert what its item states; medium when weaker than "
     "specified. Title these `test: ...`."),
    ("The listed tests are the approved gate: do not construct wrong implementations to attack "
     "a test", ""),
    ("asserts only that nothing raises, asserts on mocks or on the code's own output, skipped "
     "or xfail, a fixture that makes it pass trivially", ""),
    ("4. Callers outside the diff: search the repo (read-only git grep / rg) for callers of every "
     "changed signature, return value or behaviour.", "high when a caller breaks."),
    ("(edge cases, errors, empty input): trace each through the code.", "medium when mishandled."),
    ("(a file outside its Files list, behaviour it does not require, a lock, retry, rollback "
     "or fallback it does not name).", "medium."),
    ("7. Conventions: a broken written rule of the repository (AGENTS.md / CLAUDE.md, e.g. "
     "agent-edit comment tags, snake_case) or of the plan's Global Constraints.", "medium."),
    ("8. Quality, only with a concrete cost: re-implements a helper the repository already has, "
     "swallows or silences an error.", "medium; no cost beyond that"),
    ("9. Comments and docs: a wrong or stale comment, docstring or doc.",
     "medium; a missing docstring or wording = low."),
    ("Review Focus names a size or time.", ""),
    ("every quality or docs finding names its concrete cost", ""),
]


@pytest.mark.parametrize("frame,what", [(codex_review.TASK_FRAME, "task"),
                                        (codex_review.PLAN_FRAME, "plan")], ids=["task", "plan"])
def test_frames_carry_the_rubric_with_severities(frame, what):
    text = frame.format(base="B")
    for item, severity in RUBRIC:
        line = next((ln for ln in text.split("\n") if item in ln), None)
        assert line is not None, item
        if severity:      # the severity sits on the item's own line, after the item
            assert severity in line[line.index(item) + len(item):], severity
    assert "5. Inputs the %s names" % what in text
    assert "6. Scope: a change the %s does not ask for" % what in text
    assert "10. Performance only where the %s text" % what in text
    # the plugin prompt excludes style and low-value cleanup; the frame says the checklist is material
    assert "every checklist item below is a material finding here" in text
    assert ("Taste stays out: a point with no concrete cost is not a finding, apart from the lows "
            "in items 8 and 9") in text
    assert "naming" not in text      # the plugin already drops naming feedback; item 7 needs it kept
    # simple first: silent loss is critical, a loud failure that needs no repair is low
    flat = " ".join(text.split())
    assert "critical when data is lost or corrupted or a result is silently wrong" in flat
    assert ("low when the failure is loud (it raises or refuses and leaves nothing wrong "
            "recorded) and needs no repair") in flat
    assert "unless the %s names it; otherwise medium." % what in flat
    assert "Prefer a design that avoids a hazard over machinery that handles it." in flat
    assert "Keep your own method" not in flat
    assert "Report a defect in the %s text itself as a finding whose title starts `plan:`." % what in text
    head = text + " " + SANDBOX_RULE + " " + codex_review.TEST_RULE
    assert len(head.encode("utf-8")) < codex_review.FOCUS_BYTES // 20


def test_plan_frame_adds_review_focus_and_interfaces():
    plan = codex_review.PLAN_FRAME
    assert ("11. Review Focus: each line's input is handled (medium when not, as a named input "
            "mishandled) and pinned by a test (high when no test pins it, as a listed test "
            "missing).") in plan
    assert "12. Interfaces between tasks match" in plan
    assert "high when they differ, as a caller broken." in plan
    assert "Review Focus: each line" not in codex_review.TASK_FRAME
    assert GOAL_RULE in codex_review.TASK_FRAME and GOAL_RULE not in plan


DIRTY_TITLE = "uncommitted changes at review"


def test_claude_reviewer_prompt_carries_the_rubric():
    text = (SCRIPTS.parent / "prompts" / "reviewer.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    for item in ("`git -C <repo> status --porcelain`", "`uncommitted changes at review`",
                 "do not construct wrong implementations to attack a test",
                 "Title these findings `test: ...`", "callers outside the diff",
                 "Scope: a change the specification does not ask for",
                 "(`AGENTS.md` / `CLAUDE.md`", "Global Constraints",
                 "names its concrete cost", "Performance only where the specification names",
                 "Run the test command once", "Read the declined file",
                 "title starts `plan:`", "uncommitted changes at review;",
                 "a change outside the scope; a broken written convention",
                 "never delete a file this run did not create",
                 "step 1's finding stands while the tree is dirty",
                 "agent-edit comment tags, snake_case",
                 "a Review Focus line no test pins; an interface between tasks that differs",
                 "a named input (or a Review Focus line's input) mishandled"):
        assert item in flat, item
    # the fallback stands in for Codex, so it carries the same failure-in-real-use rule;
    # naming is a written convention, not taste
    assert "partial failure, races, timeouts" in flat and "naming rules" not in flat
    for item in ("critical when data is lost or corrupted or a result is silently wrong",
                 "low when the failure is loud", "unless the specification names it",
                 "a lock, retry, rollback or fallback it does not name",
                 "a failure in real use that needs repair",
                 "a loud failure the specification does not name that needs no repair"):
        assert item in flat, item
    assert "an error path with a realistic trigger left unhandled" not in flat


def test_fixer_prompt_prefers_the_simplest_fix():
    text = (SCRIPTS.parent / "prompts" / "fixer.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    for item in ("**Simplest fix first:** refuse, fail loudly or allow less before adding a "
                 "lock, retry, rollback, recovery or fallback",
                 "`plan defect: needs <mechanism>; left for the user`",
                 "`loud and rerunnable; the task names no handling`",
                 "Never decline because a fix is hard or large."):
        assert item in flat, item


def test_fixer_prompt_declines_a_plan_finding_that_needs_new_behavior():
    text = (SCRIPTS.parent / "prompts" / "fixer.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    for item in ("A finding whose title starts `plan:` is a defect in the task text, and the task text is "
                 "the user's.",
                 "Fix it only when the fix follows words already in the task text",
                 "(a new refusal, check, option, lock, retry, rollback, fallback or way of reading files) "
                 "is declined before you write any code, with the reason "
                 "`plan defect: needs <what>; left for the user`."):
        assert item in flat, item


def test_implementer_prompt_asks_instead_of_guessing():
    text = (SCRIPTS.parent / "prompts" / "implementer.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    items = ("Do not build that part and do not guess.",
             "Build the rest, then ask: a `### Question: <title>` block under `## Questions` in the "
             "report, and the same question in `questions`, with options each starting `reading:`, "
             "`leave out:` or `add:`.",
             "## Questions",
             "questions (`{title, task_text, gap, options, recommend}` each; `[]` when none)")
    found = [item for item in items if item in flat]
    assert len(found) == 4, [item for item in items if item not in flat]


def test_fixer_prompt_turns_a_plan_defect_decline_into_a_question():
    text = (SCRIPTS.parent / "prompts" / "fixer.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    items = ("Every decline whose reason starts `plan defect` is also a question: return it in "
             "`questions`",
             "is also a question",
             "Finish every other finding first",
             "The workflow writes your `## Fix round K` section, question blocks and declined lines",
             "`plan defect: needs <mechanism>; left for the user`",
             "`plan defect: needs <what>; left for the user`",
             "`plan defect: <what>; left for the user`")
    found = [item for item in items if item in flat]
    assert len(found) == 7, [item for item in items if item not in flat]


def dirty_findings(s):
    return [f for f in json.loads(s["out"].read_text())["findings"] if f["title"] == DIRTY_TITLE]


def test_dirty_repo_adds_one_high_finding(ctx):
    s = ctx
    (s["repo"] / "scratch.py").write_text("x = 1\n")
    (s["repo"] / "README.md").write_text("changed\n")
    res = review(s, "--brief", s["brief"])
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "needs-attention · 4 findings (0/2/0/2)"
    data = json.loads(s["out"].read_text())
    assert [f["title"] for f in data["findings"]][:3] == [
        "to_f ignores negative input", "docstring", "plan: test name differs"]
    found = dirty_findings(s)
    assert len(found) == 1
    f = found[0]
    assert set(f) == set(codex_review.FINDING_KEYS)
    assert f["severity"] == "high" and f["confidence"] == 1
    assert f["line_start"] is None and f["line_end"] is None
    assert f["body"].split("\n") == [" M README.md", "?? scratch.py"]
    assert f["file"] == "README.md"
    assert f["recommendation"] == ("commit by path what the task needs; never delete a file this "
                                   "run did not create; the review covers committed code only")
    focus = received(s)[-1]
    assert ("The working tree has uncommitted changes: review only the committed code since %s "
            "and ignore them" % s["base"]) in focus


def test_dirty_repo_flips_an_approve(ctx):
    s = ctx
    (s["repo"] / "scratch.py").write_text("x = 1\n")
    ok = s["tmp"] / "ok.json"
    ok.write_text(json.dumps({"verdict": "approve", "summary": "fine", "findings": [],
                              "next_steps": []}))
    res = review(s, "--brief", s["brief"], FAKE_CODEX_RESULT=ok)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "needs-attention · 1 findings (0/1/0/0)"
    data = json.loads(s["out"].read_text())
    assert data["verdict"] == "needs-attention"
    assert set(data) == {"verdict", "summary", "findings", "next_steps"}
    assert [f["title"] for f in data["findings"]] == [DIRTY_TITLE]
    assert data["findings"][0]["file"] == "scratch.py"


def test_dirty_body_is_capped_at_20_lines(ctx):
    s = ctx
    for i in range(23):
        (s["repo"] / ("f%02d.txt" % i)).write_text("x\n")
    assert review(s, "--brief", s["brief"]).returncode == 0
    lines = dirty_findings(s)[0]["body"].split("\n")
    assert len(lines) == 21
    assert lines[0] == "?? f00.txt" and lines[19] == "?? f19.txt"
    assert lines[20] == "... and 3 more"


@pytest.mark.parametrize("line,path", [
    (" M README.md", "README.md"),
    ("?? scratch.py", "scratch.py"),
    ("R  a.txt -> b.txt", "b.txt"),
    ('R  "old name.txt" -> "new name.txt"', "new name.txt"),
    ('R  README.md -> "new name.md"', "new name.md"),
    ('?? "x -> y.txt"', "x -> y.txt"),
    ('?? "\\303\\251t\\303\\251.txt"', "été.txt"),
    ('?? "a\\"b\\\\c\\td.txt"', 'a"b\\c\td.txt'),
    ('?? "caf\\351.txt"', "caf�.txt"),
], ids=["modified", "untracked", "rename", "quoted-rename", "rename-to-quoted", "arrow-in-name",
        "octal-utf8", "escapes", "not-utf8"])
def test_porcelain_path_unquotes(line, path):
    assert codex_review._porcelain_path(line) == path


def test_dirty_finding_names_a_renamed_and_a_non_ascii_path(ctx):
    s = ctx
    git(s["repo"], "mv", "README.md", "new name.md")
    (s["repo"] / "été.txt").write_text("x\n")
    assert review(s, "--brief", s["brief"]).returncode == 0
    f = dirty_findings(s)[0]
    assert f["file"] == "new name.md"
    assert f["body"].split("\n") == ['R  README.md -> "new name.md"',
                                     '?? "\\303\\251t\\303\\251.txt"']
    git(s["repo"], "mv", "new name.md", "README.md")
    assert review(s, "--brief", s["brief"]).returncode == 0
    assert dirty_findings(s)[0]["file"] == "été.txt"


def test_non_utf8_path_with_quotepath_off_is_reported_not_fatal(ctx):
    s = ctx
    git(s["repo"], "config", "core.quotePath", "false")
    with open(bytes(s["repo"]) + b"/caf\xe9.txt", "wb") as fh:
        fh.write(b"x\n")
    res = review(s, "--brief", s["brief"])
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "needs-attention · 4 findings (0/2/0/2)"
    found = dirty_findings(s)
    assert len(found) == 1 and found[0]["file"] == "caf�.txt"
    assert found[0]["body"] == "?? caf�.txt"


def test_review_fits_under_the_bash_cap():
    # sweep and teardown each wait once; the companion gets 10 s to die; 30 s for start-up and
    # /proc scans; the Bash tool caps a command at 600 s
    js = (SKILL / "workflow" / "execute_plan.js").read_text(encoding="utf-8")
    c = int(re.search(r"const CODEX_TIMEOUT = (\d+)", js).group(1))
    assert c == 480
    cr = codex_review
    assert (cr.GIT_STATUS_TIMEOUT + 2 * cr.MCP_LIST_TIMEOUT + 2 * (cr.STOP_WAIT + cr.KILL_WAIT)
            + c + 10 + 30 <= 600) is True


def test_focus_tells_codex_not_to_run_the_tests(ctx):
    s = ctx
    assert review(s, "--brief", s["brief"]).returncode == 0
    focus = received(s)[-1]
    assert SANDBOX_RULE + " " + codex_review.TEST_RULE in focus
    assert "Do not run the test command" in codex_review.TEST_RULE
    assert "read-only probe that confirms a suspected bug is fine" in codex_review.TEST_RULE


def test_clean_repo_adds_nothing(ctx):
    s = ctx
    res = review(s, "--brief", s["brief"])
    assert res.stdout.strip() == "needs-attention · 3 findings (0/1/0/2)"
    assert dirty_findings(s) == []


def test_git_status_failure_only_warns(ctx):
    s = ctx
    (s["repo"] / ".git" / "index").write_bytes(b"not an index")   # status fails, rev-parse works
    (s["repo"] / "scratch.py").write_text("x = 1\n")
    res = review(s, "--brief", s["brief"])
    assert res.returncode == 0, res.stderr
    assert "git status failed" in res.stderr and "uncommitted check skipped" in res.stderr
    assert res.stdout.strip() == "needs-attention · 3 findings (0/1/0/2)"
    assert dirty_findings(s) == []
    assert "uncommitted" not in received(s)[-1]


@pytest.mark.parametrize("mode", ["garbage", "noresult"])
def test_dirty_repo_with_no_result_still_exits_3(ctx, mode):
    s = ctx
    (s["repo"] / "scratch.py").write_text("x = 1\n")
    res = review(s, "--brief", s["brief"], FAKE_CODEX_MODE=mode)
    assert res.returncode == 3
    assert not s["out"].exists()
    assert s["out"].with_name(s["out"].name + ".raw.txt").is_file()
    assert not s["out"].with_name("task-1-r1.codex.json").exists()


def test_declined_findings_come_before_the_task(ctx):
    s = ctx
    declined = s["tmp"] / "task-1-declined.md"
    declined.write_text("- docstring · reason: the task names no docstring\n")
    assert review(s, "--brief", s["brief"], "--declined", declined).returncode == 0
    focus = received(s)[-1]
    i_decl = focus.index("the task names no docstring")
    i_task = focus.index("### Task 1")
    assert focus.index("Findings the implementer declined") < i_decl < i_task


def test_missing_declined_file_is_skipped(ctx):
    s = ctx
    res = review(s, "--brief", s["brief"], "--declined", s["tmp"] / "none.md")
    assert res.returncode == 0
    assert "no declined file" in res.stderr


def test_context_comes_before_the_task(ctx):
    s = ctx
    context = s["tmp"] / "context.md"
    context.write_text("# Temps\n**Goal:** g\n\n## Global Constraints\n- Standard library only.\n")
    declined = s["tmp"] / "task-1-declined.md"
    declined.write_text("- docstring · reason: the task names no docstring\n")
    assert review(s, "--brief", s["brief"], "--context", context, "--declined", declined).returncode == 0
    focus = received(s)[-1]
    assert focus.endswith("\nTask:\n" + BRIEF)
    i_ctx = focus.index(codex_review.CONTEXT_HEAD)
    assert focus.index("Standard library only.") > i_ctx
    assert focus.index("the task names no docstring") < i_ctx < focus.index("\nTask:\n")


def test_missing_context_file_exits_1(ctx):
    s = ctx
    res = review(s, "--brief", s["brief"], "--context", s["tmp"] / "none.md")
    assert res.returncode == 1
    assert "context file not found" in res.stderr


def test_plan_context_sections_can_be_chosen():
    text = LEAN_PLAN.read_text()
    only = codex_review.plan_context(text, ("Global Constraints",))
    assert "**Goal:** Convert temperatures" in only and "## Global Constraints" in only
    assert "## Review Focus" not in only and "### Task" not in only


def test_model_flag_is_passed(ctx):
    s = ctx
    assert review(s, "--brief", s["brief"], "--model", "gpt-x").returncode == 0
    argv = received(s)
    assert argv[7:9] == ["--model", "gpt-x"]
    assert argv[-1].startswith("Review the commits since")


def test_effort_flag_is_passed(ctx):
    s = ctx
    assert review(s, "--brief", s["brief"], "--model", "gpt-x", "--effort", "xhigh").returncode == 0
    assert received(s)[7:11] == ["--model", "gpt-x", "--effort", "xhigh"]


def plain_companion(s):
    """The fake companion without the review command's `effort` option (upstream 1.0.6)."""
    plain = s["tmp"] / "plain_companion.mjs"
    fake = (SCRIPTS.parent / "tests" / "fixtures" / "fake_companion.mjs").read_text(encoding="utf-8")
    plain.write_text("\n".join(l for l in fake.splitlines() if "handleReviewCommand" not in l), encoding="utf-8")
    return plain


def test_effort_needs_a_companion_that_takes_it(ctx):
    s = ctx
    res = review(s, "--brief", s["brief"], "--effort", "high", CODEX_COMPANION=str(plain_companion(s)),
                 CODEX_HOME=str(s["tmp"] / "no_codex_home"))
    assert res.returncode == 3
    assert "does not accept --effort" in res.stderr
    assert not s["argv"].exists()


def test_effort_the_codex_config_sets_runs_without_the_flag(ctx):
    s = ctx
    home = s["tmp"] / "codex_home"
    home.mkdir()
    config = home / "config.toml"
    config.write_text('model = "gpt-x"\nmodel_reasoning_effort = "high"\n\n'
                      '[profiles.deep]\nmodel_reasoning_effort = "xhigh"\n', encoding="utf-8")
    env = dict(CODEX_COMPANION=str(plain_companion(s)), CODEX_HOME=str(home))
    assert review(s, "--brief", s["brief"], "--effort", "high", **env).returncode == 0
    assert "--effort" not in received(s)[:-1]
    res = review(s, "--brief", s["brief"], "--effort", "xhigh", **env)
    assert res.returncode == 3 and "does not set xhigh" in res.stderr
    config.write_text('profile = "deep"\nmodel_reasoning_effort = "high"\n', encoding="utf-8")
    assert review(s, "--brief", s["brief"], "--effort", "high", **env).returncode == 3


def test_effort_outside_codex_tiers_is_refused(ctx):
    s = ctx
    res = review(s, "--brief", s["brief"], "--effort", "max")
    assert res.returncode == 2 and "invalid choice" in res.stderr


def test_plan_focus_uses_goal_constraints_and_review_focus(ctx):
    s = ctx
    assert review(s, "--plan", LEAN_PLAN).returncode == 0
    focus = received(s)[-1]
    assert focus.startswith("Review the commits since %s as the implementation of the plan below."
                            % s["base"])
    assert "# Temperature units" in focus
    assert "**Goal:** Convert temperatures" in focus
    assert "## Global Constraints" in focus and "Test command: `python -m pytest tests -q`" in focus
    assert "## Review Focus" in focus and "Pinned by `test_unknown_unit` in Task 2." in focus
    # every task section, so items 1-3, 6 and 12 have their Files, Interfaces, Do and Tests
    assert "### Task 1: Conversion helpers" in focus and "### Task 2: Unit string parser" in focus
    assert "- Consumes: `to_f(c: float) -> float` (Task 1)" in focus
    assert "- Create: `temps/parse.py`" in focus and "`test_unknown_unit`: `\"3K\"` → `ValueError`" in focus
    assert "2. Any other unit raises `ValueError(\"unknown unit: <u>\")`." in focus
    assert "## Plan View" not in focus and "mermaid" not in focus and "### Risks" not in focus
    assert focus.index("## Review Focus") < focus.index("### Task 1") < focus.index("### Task 2")
    assert SANDBOX_RULE in focus
    assert GOAL_RULE not in focus   # the branch review covers every task
    assert "Report a defect in the plan text itself as a finding whose title starts `plan:`." in focus
    assert "11. Review Focus: each line's input is handled" in focus
    assert "12. Interfaces between tasks match" in focus


def test_task_sections_skip_plan_view_and_fences():
    text = ("# P\n\n## Plan View\n### Phases\n- a · Task 1\n---\n\n### Task 1: t\n**Files:**\n"
            "- Create: `a.py`\n```\n## inside a fence\n```\n\n---\n\n### Task 2: u\nbody\n\n"
            "## Review Focus\n1. x\n")
    assert codex_review.task_sections(text) == (
        "### Task 1: t\n**Files:**\n- Create: `a.py`\n```\n## inside a fence\n```\n\n"
        "### Task 2: u\nbody\n")
    assert codex_review.task_sections("# P\n## Global Constraints\n- a\n") == ""


def test_plan_context_stops_at_task_headings():
    text = ("# P\n\n**Goal:** g\n\n## Global Constraints\n- a\n```\n## not a heading\n```\n- b\n\n"
            "---\n\n### Task 1: t\nbody\n## Review Focus\n1. x\n\n## Plan View\nview\n")
    ctx_text = codex_review.plan_context(text)
    assert ctx_text == ("# P\n**Goal:** g\n\n## Global Constraints\n- a\n```\n## not a heading\n```\n"
                        "- b\n\n## Review Focus\n1. x\n")


def test_long_brief_is_capped(ctx):
    s = ctx
    s["brief"].write_text("### Task 1: Big\n" + "x" * 70000 + "\nEND-MARKER\n")
    assert review(s, "--brief", s["brief"]).returncode == 0
    focus = received(s)[-1]
    assert "END-MARKER" not in focus
    assert "[truncated at 60000 characters]" in focus
    assert len(focus.encode("utf-8")) <= codex_review.FOCUS_BYTES + 20


def test_multibyte_focus_stays_under_the_argv_limit(ctx):
    s = ctx
    s["brief"].write_text("### Task 1: Arrows\n" + "→" * 59000 + "\n")
    assert review(s, "--brief", s["brief"]).returncode == 0
    focus = received(s)[-1]
    assert len(focus.encode("utf-8")) <= codex_review.FOCUS_BYTES + 20


@pytest.mark.parametrize("mode", ["garbage", "noresult"])
def test_no_parseable_result_exits_3(ctx, mode):
    s = ctx
    res = review(s, "--brief", s["brief"], FAKE_CODEX_MODE=mode)
    assert res.returncode == 3
    assert not s["out"].exists()
    raw = s["out"].with_name(s["out"].name + ".raw.txt")
    assert raw.is_file()
    assert not s["out"].with_name("task-1-r1.codex.json").exists()


def test_the_whole_payload_is_kept_beside_the_review(ctx):
    s = ctx
    res = review(s, "--brief", s["brief"])
    assert res.returncode == 0, res.stderr
    kept = json.loads(s["out"].with_name("task-1-r1.codex.json").read_text())
    assert kept["review"] == "Adversarial Review" and kept["codex"] == {"status": 0}
    assert kept["result"]["verdict"] == "needs-attention" and len(kept["result"]["findings"]) == 3
    assert sorted(p.name for p in s["out"].parent.iterdir()) == ["task-1-r1.codex.json", "task-1-r1.json"]


def test_a_payload_that_cannot_be_kept_only_warns(ctx):
    s = ctx
    s["out"].parent.mkdir(parents=True)
    s["out"].with_name("task-1-r1.codex.json").mkdir()      # a folder where the file goes
    res = review(s, "--brief", s["brief"])
    assert res.returncode == 0
    assert res.stdout.strip() == "needs-attention · 3 findings (0/1/0/2)"
    assert "payload not kept" in res.stderr and s["out"].is_file()


def test_invalid_result_shape_exits_3(ctx):
    s = ctx
    bad = s["tmp"] / "bad_result.json"
    bad.write_text(json.dumps({"verdict": "ship it", "findings": []}))
    res = review(s, "--brief", s["brief"], FAKE_CODEX_RESULT=bad)
    assert res.returncode == 3


def test_approve_with_no_findings(ctx):
    s = ctx
    ok = s["tmp"] / "ok.json"
    ok.write_text(json.dumps({"verdict": "approve", "summary": "fine", "findings": [],
                              "next_steps": []}))
    res = review(s, "--brief", s["brief"], FAKE_CODEX_RESULT=ok)
    assert res.returncode == 0
    assert res.stdout.strip() == "approve · 0 findings (0/0/0/0)"


def test_timeout_exits_3(ctx):
    s = ctx
    t0 = time.time()
    res = review(s, "--brief", s["brief"], FAKE_CODEX_MODE="slow", CODEX_REVIEW_TIMEOUT=1)
    assert res.returncode == 3
    assert time.time() - t0 < 20
    assert "timed out" in res.stderr


def test_timeout_flag_wins_over_the_environment(ctx):
    s = ctx
    t0 = time.time()
    res = review(s, "--brief", s["brief"], "--timeout", "1", FAKE_CODEX_MODE="slow",
                 CODEX_REVIEW_TIMEOUT=600)
    assert res.returncode == 3
    assert time.time() - t0 < 20
    assert "timed out after 1 s" in res.stderr
    assert review(s, "--brief", s["brief"], "--timeout", "0").returncode == 2


def test_signal_kills_the_companion_group(ctx):
    s = ctx
    pid_file = s["tmp"] / "companion.pid"
    env = base_env(FAKE_CODEX_MODE="slow", FAKE_CODEX_PID=pid_file)
    proc = subprocess.Popen([sys.executable, str(SCRIPTS / "codex_review.py"), "--repo", str(s["repo"]),
                             "--base", s["base"], "--out", str(s["out"]), "--brief", str(s["brief"])],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    deadline = time.time() + 15
    while not (pid_file.is_file() and pid_file.read_text().strip()) and time.time() < deadline:
        time.sleep(0.1)
    companion = int(pid_file.read_text())
    proc.send_signal(signal.SIGTERM)
    _, err = proc.communicate(timeout=15)
    assert proc.returncode == 128 + signal.SIGTERM
    assert "companion killed" in err
    gone = False
    while time.time() < deadline + 5:
        try:
            os.kill(companion, 0)
        except ProcessLookupError:
            gone = True
            break
        time.sleep(0.1)
    assert gone, "the companion outlived codex_review.py"
    assert not s["out"].exists()


def test_missing_companion_exits_3(ctx):
    s = ctx
    res = review(s, "--brief", s["brief"], CODEX_COMPANION=s["tmp"] / "none.mjs")
    assert res.returncode == 3


def test_missing_brief_exits_1(ctx):
    s = ctx
    assert review(s, "--brief", s["tmp"] / "none.md").returncode == 1


def test_bad_base_exits_1(ctx):
    s = ctx
    res = run("codex_review.py", "--repo", s["repo"], "--base", "nope", "--out", s["out"],
              "--brief", s["brief"])
    assert res.returncode == 1
    assert "not a commit" in res.stderr


def test_scope_is_required(ctx):
    s = ctx
    assert review(s).returncode != 0
    assert review(s, "--brief", s["brief"], "--plan", LEAN_PLAN).returncode != 0


def test_companion_found_by_newest_version(tmp_path, monkeypatch):
    root = tmp_path / ".claude" / "plugins" / "cache" / "openai-codex" / "codex"
    for v in ("1.0.9", "1.0.10", "0.9.99"):
        p = root / v / "scripts"
        p.mkdir(parents=True)
        (p / "codex-companion.mjs").write_text("")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CODEX_COMPANION", raising=False)
    found = codex_review.find_companion()
    assert found == root / "1.0.10" / "scripts" / "codex-companion.mjs"


def test_companion_found_under_claude_config_dir(tmp_path, monkeypatch):
    home, conf = tmp_path / "home", tmp_path / "conf"
    home.mkdir()
    p = conf / "plugins" / "cache" / "openai-codex" / "codex" / "2.0.0" / "scripts"
    p.mkdir(parents=True)
    (p / "codex-companion.mjs").write_text("")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(conf))
    monkeypatch.delenv("CODEX_COMPANION", raising=False)
    assert codex_review.find_companion() == p / "codex-companion.mjs"


def test_companion_falls_back_to_home_when_config_dir_has_none(tmp_path, monkeypatch):
    home, conf = tmp_path / "home", tmp_path / "conf"
    conf.mkdir()
    p = home / ".claude" / "plugins" / "cache" / "openai-codex" / "codex" / "1.0.0" / "scripts"
    p.mkdir(parents=True)
    (p / "codex-companion.mjs").write_text("")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(conf))
    monkeypatch.delenv("CODEX_COMPANION", raising=False)
    assert codex_review.find_companion() == p / "codex-companion.mjs"


def test_env_companion_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_COMPANION", str(tmp_path / "mine.mjs"))
    assert codex_review.find_companion() == tmp_path / "mine.mjs"


# --gaps: a read-only Codex check of a plan before its first publish.
GAP_REVIEW = SKILL.parent / "plan_artifact" / "references" / "gap_review.md"
SPEC = SKILL.parent / "SPEC.md"
GAPS_USAGE = ("codex_review.py --gaps --repo REPO --plan PLAN --checklist FILE --out OUT.json "
              "[--decisions FILE] [--model M] [--timeout SECONDS]")
READING = {"kind": "reading", "title": "one", "task": 1, "task_text": "t", "gap": "g",
           "options": ["reading: a"], "recommend": "reading: a"}


@pytest.fixture
def gctx(repo, tmp_path):
    return {"repo": repo, "argv": tmp_path / "argv.json", "out": tmp_path / "gaps.json",
            "tmp": tmp_path}


def gap_run(s, *extra, **env):
    env.setdefault("FAKE_CODEX_ARGV", s["argv"])
    return run("codex_review.py", "--gaps", "--repo", s["repo"], "--plan", LEAN_PLAN,
               "--checklist", GAP_REVIEW, "--out", s["out"], *extra, env=base_env(**env))


def gaps_text(s, text):
    path = s["tmp"] / "gaps_answer.txt"
    path.write_text(text, encoding="utf-8")
    return path


def test_gaps_writes_findings_and_prints_counts(gctx):
    s = gctx
    res = gap_run(s)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "2 gaps · 1 reading · 1 decision"
    findings = json.loads(s["out"].read_text())["findings"]
    assert findings[0]["title"] == "plan: to_f name differs between Do and Tests"
    assert findings[1]["title"] == "plan: parser has no rule for empty input"
    assert findings[0]["options"] == ["reading: use to_f"] and findings[1]["task"] == 2
    for f in findings:
        assert list(f) == list(codex_review.GAP_KEYS)
    assert (s["tmp"] / "gaps.codex.json").is_file()


def test_gaps_runs_a_read_only_task_with_a_prompt_file(gctx):
    s = gctx
    assert gap_run(s).returncode == 0
    argv = received(s)
    assert argv == ["task", "--json", "--cwd", str(s["repo"].resolve()), "--prompt-file",
                    str(s["tmp"] / "gaps.prompt.md")]
    assert gap_run(s, "--model", "m").returncode == 0
    argv = received(s)
    assert argv[-2:] == ["--model", "m"]
    assert argv.count("--write") == 0


def test_gap_review_sections_reach_the_prompt(gctx):
    s = gctx
    res = gap_run(s, "--decisions", LEAN_DECISIONS)
    assert res.returncode == 0, res.stderr
    prompt = (s["tmp"] / "gaps.prompt.md").read_text(encoding="utf-8")
    text = GAP_REVIEW.read_text(encoding="utf-8")
    # Expected values are cut from the file by plain string slicing and the frame is the
    # brief's wording, so neither comes from the code under test.
    frame = ("Check the plan below before anyone implements it. Read the code it names in this "
             "repository; change nothing and do not run the test command. A gap is a place where "
             "an implementer following one task's text would have to guess, or would need "
             "behavior the plan does not state. Use the checklist, report each gap once in the "
             "output format, and answer with nothing else.")
    checklist = text[text.index("## Checklist"):text.index("## Output")].rstrip()
    output = text[text.index("## Output"):text.index("## After the check")].rstrip()
    assert prompt.startswith(frame + "\n\n" + checklist + "\n\n" + output + "\n\n")
    assert "   clears it, or that it may fail loudly for a rerun." in checklist
    assert "\n12. A task that downloads, installs" in checklist
    assert "  the gap needs new behavior" in output
    assert "Decisions file:\n" + LEAN_DECISIONS.read_text(encoding="utf-8") in prompt
    assert "Plan:\n" in prompt and "### Task 1" in prompt
    assert prompt.count("## Run it") == 0 and prompt.count("## Plan View") == 0


def test_gap_review_output_names_every_key():
    text = GAP_REVIEW.read_text(encoding="utf-8")
    output = "\n".join(codex_review.md_sections(text, ("Output",)))
    for key in codex_review.GAP_KEYS:
        assert "`%s`" % key in output, key
    for prefix in ("reading:", "leave out:", "add:"):
        assert prefix in output, prefix
    checklist = codex_review.md_sections(text, ("Checklist",))
    assert len([ln for ln in checklist if re.match(r"\d+\. ", ln)]) == 12
    assert "--gaps" in "\n".join(codex_review.md_sections(text, ("Run it",)))


def test_gaps_prose_answer_exits_3(gctx):
    s = gctx
    res = gap_run(s, FAKE_CODEX_MODE="noresult")
    assert res.returncode == 3
    assert not s["out"].exists()
    raw = s["tmp"] / "gaps.json.raw.txt"
    assert "described in prose" in raw.read_text(encoding="utf-8")


@pytest.mark.parametrize("finding", [
    dict(READING, kind="style"), dict(READING, title="  "), dict(READING, task="2"),
    dict(READING, task=True), "a finding as prose"],
    ids=["kind", "title", "task-str", "task-bool", "string"])
def test_gaps_invalid_finding_exits_3(gctx, finding):
    s = gctx
    answer = gaps_text(s, json.dumps({"findings": [finding]}))
    res = gap_run(s, FAKE_CODEX_GAPS=answer)
    assert res.returncode == 3
    assert not s["out"].exists()


def test_gaps_findings_are_cleaned(gctx):
    s = gctx
    one = dict(READING, title="x", options=["reading: a", 3, None])
    two = {"kind": "decision", "title": "plan: y", "task": None, "options": "add: b"}
    res = gap_run(s, FAKE_CODEX_GAPS=gaps_text(s, json.dumps({"findings": [one, two]})))
    assert res.returncode == 0, res.stderr
    findings = json.loads(s["out"].read_text())["findings"]
    assert findings[0]["title"] == "plan: x" and findings[1]["title"] == "plan: y"
    assert findings[0]["options"] == ["reading: a"]
    assert findings[1]["options"] == []
    assert findings[1]["gap"] == "" and findings[1]["task"] is None
    assert list(findings[1]) == list(codex_review.GAP_KEYS)


def test_gaps_first_json_object_wins(gctx):
    s = gctx
    two = dict(READING, title="two")
    raw = 'see {"note": 1} then %s and %s' % (json.dumps({"findings": [READING]}),
                                              json.dumps({"findings": [READING, two]}))
    res = gap_run(s, FAKE_CODEX_GAPS=gaps_text(s, raw))
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "1 gaps · 1 reading · 0 decision"
    assert len(json.loads(s["out"].read_text())["findings"]) == 1


@pytest.mark.parametrize("flag", ["--base", "--brief", "--context", "--declined", "--effort"])
def test_gaps_refuses_review_flags(gctx, flag):
    s = gctx
    value = {"--base": "abc123", "--effort": "high"}.get(flag, str(GAP_REVIEW))
    res = gap_run(s, flag, value)
    assert res.returncode == 2
    assert "--gaps does not take" in res.stderr and flag in res.stderr


@pytest.mark.parametrize("extra", [["--check", "--base", "abc123"], ["--base", ""],
                                   ["--effort", "high", "--check"]])
def test_gaps_refuses_review_flags_with_check_or_empty_value(gctx, extra):
    s = gctx
    res = gap_run(s, *extra)
    assert res.returncode == 2
    flag = [f for f in extra if f.startswith("--") and f != "--check"][0]
    assert "--gaps does not take " + flag in res.stderr


def test_checklist_empty_or_with_check_needs_gaps(ctx):
    s = ctx
    for extra in (["--checklist", ""], ["--check", "--decisions", str(GAP_REVIEW)]):
        res = review(s, "--brief", s["brief"], *extra)
        assert res.returncode == 2, extra
        assert "needs --gaps" in res.stderr, extra


def test_review_flags_need_gaps(ctx):
    s = ctx
    res = review(s, "--brief", s["brief"], "--checklist", GAP_REVIEW)
    assert res.returncode == 2
    assert "--checklist needs --gaps" in res.stderr


def test_gaps_missing_flags_exit_2(gctx):
    s = gctx
    res = run("codex_review.py", "--gaps", "--repo", s["repo"], "--out", s["tmp"] / "g.json")
    assert res.returncode == 2
    assert "missing --plan, --checklist" in res.stderr


def test_gaps_with_check_still_validates_and_runs_the_gap_check(gctx):
    s = gctx
    res = run("codex_review.py", "--gaps", "--check", "--repo", s["repo"], "--out", s["out"])
    assert res.returncode == 2
    assert "missing --plan, --checklist" in res.stderr
    res = gap_run(s, "--check")
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "2 gaps · 1 reading · 1 decision"
    assert len(json.loads(s["out"].read_text())["findings"]) == 2


def test_gaps_empty_decisions_exits_1_before_the_companion(gctx):
    s = gctx
    res = gap_run(s, "--decisions", "")
    assert res.returncode == 1
    assert "decisions file not found" in res.stderr
    assert not s["argv"].exists() and not s["out"].exists()


def test_gaps_checklist_without_sections_exits_1(gctx):
    s = gctx
    checklist = s["tmp"] / "checklist.md"
    checklist.write_text("## Checklist\n1. x\n", encoding="utf-8")
    res = run("codex_review.py", "--gaps", "--repo", s["repo"], "--plan", LEAN_PLAN,
              "--checklist", checklist, "--out", s["out"])
    assert res.returncode == 1
    assert "needs a ## Checklist and a ## Output section" in res.stderr


def test_gaps_timeout_exits_3(gctx):
    s = gctx
    t0 = time.time()
    res = gap_run(s, "--timeout", "1", FAKE_CODEX_MODE="slow")
    assert res.returncode == 3
    assert time.time() - t0 < 20
    raw = s["tmp"] / "gaps.json.raw.txt"
    assert raw.read_text(encoding="utf-8").startswith("exit: timeout")


def test_spec_names_the_gaps_mode():
    spec = " ".join(SPEC.read_text(encoding="utf-8").split())
    assert spec.count(GAPS_USAGE) == 1
