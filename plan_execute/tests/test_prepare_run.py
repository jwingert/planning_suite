import importlib.util
import json
import re
import subprocess
import sys

import pytest

from conftest import (FAKE_COMPANION, LEAN_PLAN, REAL_PA_SCRIPTS, base_env, git, needs_node,
                      run)
import prepare_run


def prep(plan, repo, *extra, env=None):
    return run("prepare_run.py", plan, "--repo", repo, *extra, env=env)


def events(run_dir):
    return [json.loads(ln) for ln in (run_dir / "progress.jsonl").read_text().splitlines() if ln]


def run_dir_of(repo):
    return repo / ".git" / "plan_runs" / "2026-09-24-temp-units"


TASKS_SECTION = (
    "## Tasks in this plan\n"
    "- Task 1 · Conversion helpers · depends on: none\n"
    "- Task 2 · Unit string parser · depends on: Task 1\n"
    "\n"
    "The Goal is delivered by all tasks together. Review this task against its brief; a `plan:` "
    "finding must name a gap that no listed task covers.\n")


def progress_add(run_dir, *args):
    res = run("progress.py", run_dir, "add", *args)
    assert res.returncode == 0, res.stderr
    return res.stdout


@needs_node
def test_prepare_writes_run_json_and_briefs(repo, plan):
    res = prep(plan, repo, "--json")
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    run_dir = repo / ".git" / "plan_runs" / "2026-09-24-temp-units"
    assert set(data) == {"plan", "plan_sha8", "repo", "branch", "base", "run_dir", "test_command",
                         "reviewer", "companion", "questions_to", "tasks", "attempt", "created",
                         "workflow_run_id", "workflow_script"}
    assert data["attempt"] == 1
    assert data["plan"] == str(plan.resolve())
    assert data["plan_sha8"] == prepare_run.plan_sha8(plan.read_text())
    assert re.fullmatch(r"[0-9a-f]{8}", data["plan_sha8"])
    assert data["repo"] == str(repo.resolve())
    assert data["branch"] == "work"
    assert data["base"] == git(repo, "rev-parse", "HEAD")
    assert data["run_dir"] == str(run_dir.resolve())
    assert data["test_command"] == "python -m pytest tests -q"
    assert data["reviewer"] == "codex"
    assert data["companion"] == str(FAKE_COMPANION)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", data["created"])
    assert data["workflow_run_id"] is None and data["workflow_script"] is None
    assert data["questions_to"] == "orchestrator"
    assert [t["n"] for t in data["tasks"]] == [1, 2]
    assert [t["title"] for t in data["tasks"]] == ["Conversion helpers", "Unit string parser"]
    assert [t["depends"] for t in data["tasks"]] == [[], [1]]
    t2 = data["tasks"][1]
    assert t2["brief"] == str(run_dir.resolve() / "briefs" / "task-2.md")
    assert t2["report"] == str(run_dir.resolve() / "reports" / "task-2.md")
    assert t2["reviews"].rstrip("/") == str(run_dir.resolve() / "reviews")
    # stdout JSON is the file's content
    assert json.loads((run_dir / "run.json").read_text()) == data
    # briefs: each holds its own task only
    b1 = (run_dir / "briefs" / "task-1.md").read_text()
    b2 = (run_dir / "briefs" / "task-2.md").read_text()
    assert b1.startswith("### Task 1: Conversion helpers")
    assert "### Task 2" not in b1 and "Plan View" not in b1
    assert b2.startswith("### Task 2: Unit string parser")
    assert (run_dir / "reports").is_dir() and (run_dir / "reviews").is_dir()
    # plan context: title, Goal, Global Constraints, the task list; no task text
    ctx = (run_dir / "briefs" / "context.md").read_text()
    assert ctx.startswith("# Temperature units\n**Goal:** Convert temperatures")
    assert "## Global Constraints\n- Only `temps/` and `tests/` change." in ctx
    assert ctx.endswith(TASKS_SECTION)
    assert ctx.index("## Global Constraints") < ctx.index("## Tasks in this plan")
    assert "Review Focus" not in ctx and "### Task" not in ctx and "Plan View" not in ctx
    # first progress event
    ev = events(run_dir)
    assert len(ev) == 1
    assert ev[0]["task"] is None and ev[0]["state"] == "run_started"
    assert ev[0]["base"] == data["base"]
    # human lines go to stderr with --json
    assert str(run_dir.resolve()) in res.stderr


@needs_node
def test_plain_output_prints_run_dir_then_summary(repo, plan):
    res = prep(plan, repo)
    assert res.returncode == 0, res.stderr
    lines = res.stdout.splitlines()
    assert lines[0] == str((repo / ".git" / "plan_runs" / "2026-09-24-temp-units").resolve())
    assert lines[1].startswith("2 tasks · 0 done · reviewer codex · branch work")
    assert "test: python -m pytest tests -q" in lines[1]


@needs_node
def test_run_dir_under_git_common_dir_from_a_worktree(repo, plan, tmp_path):
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "feat", str(wt))
    res = run("prepare_run.py", plan, "--repo", wt, "--json")
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert data["run_dir"] == str((repo / ".git" / "plan_runs" / "2026-09-24-temp-units").resolve())
    assert data["repo"] == str(wt.resolve())
    assert data["branch"] == "feat"


@needs_node
def test_repo_defaults_to_git_root_of_cwd(repo, plan):
    sub = repo / "docs"
    res = run("prepare_run.py", plan, "--json", cwd=sub)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["repo"] == str(repo.resolve())


DONE_WHEN_T2 = ("**Done when:** `python -m pytest tests -q` passes; "
                "`python -c \"from temps.parse import parse; print(parse('21.5C'))\"` prints `(21.5, 'C')`\n")


def test_lint_failure_exits_1(repo, plan):
    text = plan.read_text()
    assert DONE_WHEN_T2 in text
    plan.write_text(text.replace(DONE_WHEN_T2, ""))
    res = prep(plan, repo, "--json")
    assert res.returncode == 1
    assert "done-missing" in res.stderr
    assert res.stdout == ""
    assert not (repo / ".git" / "plan_runs").exists()


def test_needs_lines_of_the_tasks_still_to_run_are_printed(repo, plan):
    text = plan.read_text()
    why = "**Why:**"
    first = text.index(why, text.index("### Task 1"))
    second = text.index(why, text.index("### Task 2"))
    text = (text[:second] + "**Needs:** a GPU\n" + text[second:])
    text = text[:first] + "**Needs:** download `x` 1.2 (3 MB) from example.org; network\n" + text[first:]
    plan.write_text(text)
    res = prep(plan, repo)
    assert res.returncode == 0, res.stderr
    lines = res.stdout.splitlines()
    k = lines.index(prepare_run.NEEDS_HEAD)
    assert lines[k + 1:k + 3] == ["  Task 1: download `x` 1.2 (3 MB) from example.org; network",
                                  "  Task 2: a GPU"]
    # a done task's needs are not asked again
    progress_add(run_dir_of(repo), "--task", "1", "--state", "done", "--ruled")
    lines = prep(plan, repo).stdout.splitlines()
    assert lines[lines.index(prepare_run.NEEDS_HEAD) + 1:] == ["  Task 2: a GPU"]


def test_no_needs_lines_prints_no_needs_head(repo, plan):
    res = prep(plan, repo)
    assert res.returncode == 0 and prepare_run.NEEDS_HEAD not in res.stdout


NO_TEST_COMMAND = "- Test command: `python -m pytest tests -q`\n"


def test_plan_without_test_command_exits_1(repo, plan):
    # the test double's lint does not check the line: prepare_run refuses on its own
    text = plan.read_text()
    assert NO_TEST_COMMAND in text
    plan.write_text(text.replace(NO_TEST_COMMAND, ""))
    res = prep(plan, repo, "--json")
    assert res.returncode == 1
    assert ("the plan has no ``- Test command: `…` `` line in its Global Constraints"
            in res.stderr)
    assert res.stdout == ""
    assert not (repo / ".git" / "plan_runs").exists()


@needs_node
def test_changed_plan_exits_2_and_keeps_run_json(repo, plan):
    assert prep(plan, repo).returncode == 0
    run_file = repo / ".git" / "plan_runs" / "2026-09-24-temp-units" / "run.json"
    before = run_file.read_text()
    plan.write_text(plan.read_text() + "\nOne more line.\n")
    res = prep(plan, repo, "--json")
    assert res.returncode == 2
    assert "plan changed" in res.stderr
    assert run_file.read_text() == before


@needs_node
def test_changed_plan_exits_2_even_when_the_edit_breaks_lint(repo, plan):
    assert prep(plan, repo).returncode == 0
    text = plan.read_text()
    assert DONE_WHEN_T2 in text
    plan.write_text(text.replace(DONE_WHEN_T2, ""))
    res = prep(plan, repo)
    assert res.returncode == 2
    assert "plan changed" in res.stderr and "--carry-over" in res.stderr


@needs_node
def test_resume_from_another_worktree_exits_2(repo, plan, tmp_path):
    assert prep(plan, repo).returncode == 0
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "other", str(wt))
    res = run("prepare_run.py", plan, "--repo", wt)
    assert res.returncode == 2
    assert "this run belongs to %s on branch work" % repo.resolve() in res.stderr
    assert "--repo %s" % repo.resolve() in res.stderr


@needs_node
def test_resume_on_another_branch_exits_2(repo, plan):
    assert prep(plan, repo).returncode == 0
    git(repo, "checkout", "-q", "-b", "other")
    res = prep(plan, repo)
    assert res.returncode == 2
    assert "on branch other" in res.stderr


@needs_node
def test_resume_with_another_base_exits_2(repo, plan):
    assert prep(plan, repo).returncode == 0
    git(repo, "commit", "-q", "--allow-empty", "-m", "later")
    res = prep(plan, repo, "--base", "HEAD")
    assert res.returncode == 2
    assert "Leave out --base" in res.stderr
    assert prep(plan, repo).returncode == 0


@needs_node
def test_resume_rechecks_the_reviewer(repo, plan):
    res = prep(plan, repo, env=base_env(FAKE_CODEX_READY=0))
    assert res.returncode == 0 and "reviewer claude" in res.stdout
    res = prep(plan, repo, "--json")
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert data["reviewer"] == "codex" and data["companion"] == str(FAKE_COMPANION)
    assert "reviewer: codex (was claude)" in res.stderr
    assert json.loads((run_dir_of(repo) / "run.json").read_text()) == data


@needs_node
def test_attempt_counts_the_stops(repo, plan):
    assert prep(plan, repo).returncode == 0
    run_dir = run_dir_of(repo)
    progress_add(run_dir, "--task", "1", "--state", "failed")
    progress_add(run_dir, "--run", "--state", "run_stopped")
    res = prep(plan, repo, "--json")
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["attempt"] == 2
    assert "attempt 2" in res.stderr


@needs_node
def test_an_uncommitted_tree_is_refused_and_task_files_are_named(repo, plan):
    (repo / "temps").mkdir()
    (repo / "temps" / "convert.py").write_text("x = 1\n")
    res = prep(plan, repo)
    assert res.returncode == 1
    assert "1 uncommitted paths in" in res.stderr
    assert "would report them as a high finding and fail each task" in res.stderr
    assert "Task files among them: temps/convert.py." in res.stderr
    assert "\n  temps/convert.py" in res.stderr
    assert "temps/parse.py" not in res.stderr
    assert not (run_dir_of(repo) / "run.json").exists()


@needs_node
def test_a_resume_on_an_uncommitted_tree_is_refused(repo, plan):
    assert prep(plan, repo).returncode == 0
    before = (run_dir_of(repo) / "progress.jsonl").read_text()
    for i in range(23):
        (repo / ("stray%02d.txt" % i)).write_text("x\n")
    res = prep(plan, repo)
    assert res.returncode == 1
    assert "23 uncommitted paths" in res.stderr
    assert "Task files among them" not in res.stderr
    assert res.stderr.count("\n  stray") == 20 and "... and 3 more" in res.stderr
    assert (run_dir_of(repo) / "progress.jsonl").read_text() == before


def test_dirty_paths_are_unquoted(repo):
    git(repo, "mv", "README.md", "new name.md")
    (repo / "été.txt").write_text("x\n")
    (repo / "x -> y.txt").write_text("x\n")
    with open(bytes(repo) + b"/caf\xe9.txt", "wb") as fh:
        fh.write(b"x\n")
    paths = prepare_run.dirty_paths(repo)
    assert sorted(paths) == sorted(["new name.md", "été.txt", "x -> y.txt", "caf�.txt"])


@needs_node
def test_carry_over_keeps_unchanged_done_tasks(repo, plan):
    assert prep(plan, repo).returncode == 0
    run_dir = run_dir_of(repo)
    old = json.loads((run_dir / "run.json").read_text())
    progress_add(run_dir, "--task", "1", "--state", "running", "--base-from", repo)
    git(repo, "commit", "-q", "--allow-empty", "-m", "task 1")
    c1 = git(repo, "rev-parse", "--short", "HEAD")
    (run_dir / "reports" / "task-1.md").write_text("# Task 1 · Conversion helpers\n")
    (run_dir / "reviews" / "task-1-r1.json").write_text("{}\n")
    progress_add(run_dir, "--task", "1", "--state", "done", "--ruled", "--commit", c1, "--note", "approve")
    b2 = git(repo, "rev-parse", "HEAD")
    progress_add(run_dir, "--task", "2", "--state", "running", "--base-from", repo)
    git(repo, "commit", "-q", "--allow-empty", "-m", "task 2, part")
    (run_dir / "reports" / "task-2.md").write_text("# Task 2 · Unit string parser\n")
    (run_dir / "reviews" / "task-2-r1.json").write_text("{}\n")
    progress_add(run_dir, "--task", "2", "--state", "failed", "--note", "open: 1 high")
    progress_add(run_dir, "--run", "--state", "run_stopped")
    plan.write_text(plan.read_text().replace("Any other unit raises", "Every other unit raises"))

    assert prep(plan, repo).returncode == 2
    res = prep(plan, repo, "--json", "--carry-over")
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert data["base"] == old["base"] and data["plan_sha8"] != old["plan_sha8"]
    assert data["attempt"] == 1 and data["run_dir"] == old["run_dir"]
    moved = run_dir.with_name(run_dir.name + "." + old["plan_sha8"])
    assert json.loads((moved / "run.json").read_text()) == old
    assert "carried over: 1" in res.stderr and "runs again: 2" in res.stderr
    ev = events(run_dir)
    assert [(e["task"], e["state"]) for e in ev] == [(None, "run_started"), (1, "done"), (2, "queued")]
    assert ev[1]["commit"] == c1 and ev[1]["note"] == "carried over · approve"
    assert ev[2]["base"] == b2
    assert (run_dir / "reports" / "task-1.md").is_file()
    assert (run_dir / "reviews" / "task-1-r1.json").is_file()
    assert (run_dir / "reports" / "task-2.md").is_file()          # the stopped task keeps its report
    assert not (run_dir / "reviews" / "task-2-r1.json").exists()  # but not its old reviews
    assert run("progress.py", run_dir, "done").stdout.strip() == "1"
    # the task base survives into the new run
    out = progress_add(run_dir, "--task", "2", "--state", "running", "--base-from", repo)
    assert out.strip().endswith("base " + b2)


@needs_node
def test_carry_over_keeps_summary_and_tests(repo, plan, tmp_path):
    assert prep(plan, repo).returncode == 0
    run_dir = run_dir_of(repo)
    git(repo, "commit", "-q", "--allow-empty", "-m", "task 1")
    c1 = git(repo, "rev-parse", "--short", "HEAD")
    rv = tmp_path / "review.json"
    rv.write_text(json.dumps({"verdict": "approve", "summary": "looks right", "findings": []}))
    progress_add(run_dir, "--task", "1", "--state", "done", "--commit", c1, "--findings-json", rv,
                 "--tests", "14 passed in 0.52s")
    plan.write_text(plan.read_text().replace("Any other unit raises", "Every other unit raises"))
    res = prep(plan, repo, "--carry-over")
    assert res.returncode == 0, res.stderr
    assert "carried over: 1" in res.stdout
    done = [e for e in events(run_dir) if e["task"] == 1 and e["state"] == "done"]
    assert len(done) == 1
    assert done[0]["summary"] == "looks right" and done[0]["tests"] == "14 passed in 0.52s"


@needs_node
def test_carry_over_keeps_settings_and_final_declined(repo, plan):
    assert prep(plan, repo).returncode == 0
    run_dir = run_dir_of(repo)
    data = json.loads((run_dir / "run.json").read_text())
    data["settings"] = {"max_fix_rounds": 2}
    (run_dir / "run.json").write_text(json.dumps(data, indent=1) + "\n")
    body = "- H (high, h.py:4) · reason: overruled by user\n".encode("utf-8")
    (run_dir / "reviews" / "final-declined.md").write_bytes(body)
    plan.write_text(plan.read_text().replace("Any other unit raises", "Every other unit raises"))
    res = prep(plan, repo, "--carry-over")
    assert res.returncode == 0, res.stderr
    assert json.loads((run_dir / "run.json").read_text())["settings"] == {"max_fix_rounds": 2}
    assert (run_dir / "reviews" / "final-declined.md").read_bytes() == body


@needs_node
def test_carry_over_reruns_a_changed_task_and_its_dependents(repo, plan):
    assert prep(plan, repo).returncode == 0
    run_dir = run_dir_of(repo)
    git(repo, "commit", "-q", "--allow-empty", "-m", "tasks 1 and 2")
    sha = git(repo, "rev-parse", "--short", "HEAD")
    progress_add(run_dir, "--task", "1", "--state", "done", "--ruled", "--commit", sha)
    progress_add(run_dir, "--task", "2", "--state", "done", "--ruled", "--commit", sha)
    plan.write_text(plan.read_text().replace("`to_f(c)` returns", "`to_f(c)` must return"))
    res = prep(plan, repo, "--carry-over")
    assert res.returncode == 0, res.stderr
    assert "carried over: none" in res.stdout and "runs again: 1 2" in res.stdout
    assert [e["state"] for e in events(run_dir)] == ["run_started"]


@needs_node
def test_carry_over_skips_a_done_task_whose_commit_left_the_branch(repo, plan):
    assert prep(plan, repo).returncode == 0
    run_dir = run_dir_of(repo)
    progress_add(run_dir, "--task", "1", "--state", "done", "--ruled", "--commit", "0123abc")
    plan.write_text(plan.read_text().replace("Any other unit raises", "Every other unit raises"))
    res = prep(plan, repo, "--carry-over")
    assert res.returncode == 0, res.stderr
    assert "carried over: none" in res.stdout


@needs_node
def test_carry_over_on_an_unchanged_plan_is_a_resume(repo, plan):
    assert prep(plan, repo).returncode == 0
    res = prep(plan, repo, "--carry-over")
    assert res.returncode == 0 and "resumed run" in res.stdout
    assert not list(run_dir_of(repo).parent.glob("*.*"))


@needs_node
def test_view_lines_and_ticks_do_not_change_sha8(repo, plan):
    assert prep(plan, repo).returncode == 0
    plan.write_text("**View:** https://example.invalid/page\n" + plan.read_text())
    assert prep(plan, repo).returncode == 0


@needs_node
def test_rerun_keeps_run_and_reports_done_tasks(repo, plan):
    assert prep(plan, repo).returncode == 0
    run_dir = repo / ".git" / "plan_runs" / "2026-09-24-temp-units"
    before = (run_dir / "run.json").read_text()
    add = run("progress.py", run_dir, "add", "--task", "1", "--state", "done", "--ruled", "--commit", "abc1234")
    assert add.returncode == 0, add.stderr
    git(repo, "commit", "-q", "--allow-empty", "-m", "task 1")
    res = prep(plan, repo)
    assert res.returncode == 0, res.stderr
    assert "done: 1" in res.stdout
    assert "resumed run" in res.stdout
    assert (run_dir / "run.json").read_text() == before
    starts = [e for e in events(run_dir) if e["state"] == "run_started"]
    assert len(starts) == 1
    assert (run_dir / "briefs" / "context.md").read_text().endswith(TASKS_SECTION)


@needs_node
def test_reviewer_claude_when_codex_not_ready(repo, plan):
    res = prep(plan, repo, "--json", env=base_env(FAKE_CODEX_READY=0))
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert data["reviewer"] == "claude"
    assert data["companion"] is None
    assert "reviewer: claude" in res.stderr


def test_reviewer_claude_when_companion_missing(repo, plan, tmp_path):
    res = prep(plan, repo, "--json", env=base_env(CODEX_COMPANION=tmp_path / "none.mjs"))
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["reviewer"] == "claude"


@needs_node
def test_base_option_resolves_to_full_sha(repo, plan):
    first = git(repo, "rev-parse", "HEAD")
    git(repo, "commit", "-q", "--allow-empty", "-m", "second")
    res = prep(plan, repo, "--json", "--base", "HEAD~1")
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["base"] == first


def test_bad_base_exits_1(repo, plan):
    res = prep(plan, repo, "--base", "no-such-ref")
    assert res.returncode == 1
    assert "not a commit" in res.stderr


def test_not_a_git_repo_exits_1(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    p = d / "plan.md"
    p.write_text(LEAN_PLAN.read_text())
    res = run("prepare_run.py", p, "--repo", d)
    assert res.returncode == 1
    assert "not a git repository" in res.stderr


def test_missing_plan_exits_1(repo):
    res = prep(repo / "nope.md", repo)
    assert res.returncode == 1
    assert "plan not found" in res.stderr


def test_missing_plan_artifact_exits_1(repo, plan, tmp_path):
    res = prep(plan, repo, env=base_env(PLAN_ARTIFACT_DIR=tmp_path))
    assert res.returncode == 1
    assert "plan_artifact scripts not found" in res.stderr


def test_usage_error_exits_1_not_2():
    res = run("prepare_run.py", "--bogus")
    assert res.returncode == 1


@pytest.mark.parametrize("text, expected", [
    ("## Global Constraints\n- Test command: `pytest -q`\n", "pytest -q"),
    ("## Global Constraints\n- Test command: `python -m pytest tests -q`.\n",
     "python -m pytest tests -q"),
    ("## Global Constraints\n**Test command:** `make test`\n", "make test"),
    ("## Global Constraints\n- test command: `npm test`\n", "npm test"),
    ("## Global Constraints\n- Standard library only.\n", None),
    ("## Other\n- Test command: `pytest -q`\n", None),
    ("## Global Constraints\n```\n- Test command: `fenced`\n```\n", None),
    ("## Global Constraints\n- a\n## Review Focus\n- Test command: `later`\n", None),
    ("# Title\n- Test command: `pytest`\n", None),
])
def test_test_command_parsing(text, expected):
    assert prepare_run.test_command(text) == expected


def test_plan_sha8_normalization():
    a = "# P\n- [ ] one\n"
    assert prepare_run.plan_sha8(a) == prepare_run.plan_sha8("# P\n- [x] one\n")
    assert prepare_run.plan_sha8(a) == prepare_run.plan_sha8("**View:** url\n# P\n- [ ] one\n")
    assert prepare_run.plan_sha8(a) != prepare_run.plan_sha8("# P\n- [ ] two\n")


# ---------------------------------------------------------------- with the real plan_artifact

real_pa = pytest.mark.skipif(
    not ((REAL_PA_SCRIPTS / "render_plan.py").is_file() and (REAL_PA_SCRIPTS / "task_brief.py").is_file()),
    reason="plan_artifact scripts not installed next to plan_execute")


@real_pa
@needs_node
def test_real_plan_artifact_briefs_match_task_brief(repo, plan):
    env = base_env(PLAN_ARTIFACT_DIR=None)
    res = prep(plan, repo, "--json", env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    data = json.loads(res.stdout)
    assert [t["n"] for t in data["tasks"]] == [1, 2]
    assert [t["depends"] for t in data["tasks"]] == [[], [1]]
    for t in data["tasks"]:
        direct = subprocess.run([sys.executable, str(REAL_PA_SCRIPTS / "task_brief.py"), str(plan),
                                 str(t["n"])], capture_output=True, text=True)
        assert direct.returncode == 0, direct.stderr
        with open(t["brief"], encoding="utf-8") as fh:
            assert fh.read() == direct.stdout
    ctx = (run_dir_of(repo) / "briefs" / "context.md").read_text(encoding="utf-8")
    assert ctx.endswith(TASKS_SECTION)


@real_pa
def test_lean_plan_passes_the_real_lint(repo, plan):
    res = subprocess.run([sys.executable, str(REAL_PA_SCRIPTS / "render_plan.py"), str(plan), "--lint"],
                         capture_output=True, text=True, env=base_env())
    assert res.returncode == 0, res.stdout + res.stderr
    assert res.stdout.startswith("ERRORS (0)")


@real_pa
def test_plan_sha8_matches_plan_core():
    spec = importlib.util.spec_from_file_location("plan_core_for_test", REAL_PA_SCRIPTS / "plan_core.py")
    plan_core = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = plan_core     # its dataclasses look their module up here
    try:
        spec.loader.exec_module(plan_core)
    finally:
        sys.modules.pop(spec.name, None)
    texts =["# P\n- [x] one\n", "**View:** url\n# P\n- [ ] one\n", "é → ✓\n**View:**", "",
             LEAN_PLAN.read_text(encoding="utf-8")]
    for text in texts:
        assert prepare_run.plan_sha8(text) == plan_core.plan_sha8(text), text[:20]


@real_pa
@needs_node
def test_a_resumed_run_lints_the_plan_at_its_base(repo, plan):
    """Task 1 deleted a file the plan names under Delete; the resume's lint still finds it."""
    (repo / "temps").mkdir()
    (repo / "temps" / "old.txt").write_text("old\n")
    git(repo, "add", "temps/old.txt")
    git(repo, "commit", "-q", "-m", "old")
    text = plan.read_text()
    plan.write_text(text.replace("- Create: `temps/convert.py`\n",
                                 "- Create: `temps/convert.py`\n- Delete: `temps/old.txt`\n", 1))
    env = base_env(PLAN_ARTIFACT_DIR=None)
    first = prep(plan, repo, "--json", env=env)
    assert first.returncode == 0, first.stdout + first.stderr
    git(repo, "rm", "-q", "temps/old.txt")
    git(repo, "commit", "-q", "-m", "task 1 deletes old.txt")
    run_dir = run_dir_of(repo)
    progress_add(run_dir, "--task", "1", "--state", "failed")
    progress_add(run_dir, "--run", "--state", "run_stopped")
    res = prep(plan, repo, "--json", env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    data = json.loads(res.stdout)
    assert data["base"] == json.loads(first.stdout)["base"] and data["attempt"] == 2


@real_pa
@pytest.mark.parametrize("old, new, rule", [
    (DONE_WHEN_T2, "", "done-missing"),
    (DONE_WHEN_T2, "**Done when:** `python -m pytest tests -q` passes\n", "done-command"),
    (NO_TEST_COMMAND, "", "test-command-missing"),
], ids=["done-missing", "done-command", "test-command-missing"])
def test_real_plan_artifact_lint_failure_exits_1(repo, plan, old, new, rule):
    text = plan.read_text()
    assert old in text
    plan.write_text(text.replace(old, new))
    res = prep(plan, repo, env=base_env(PLAN_ARTIFACT_DIR=None))
    assert res.returncode == 1
    assert rule in res.stderr
    assert not (repo / ".git" / "plan_runs").exists()


@needs_node
def test_questions_to_defaults_to_orchestrator(repo, plan):
    res = prep(plan, repo)
    assert res.returncode == 0, res.stderr
    assert "· questions to orchestrator · test: python -m pytest tests -q" in res.stdout.splitlines()[1]
    assert json.loads((run_dir_of(repo) / "run.json").read_text())["questions_to"] == "orchestrator"


@needs_node
def test_questions_to_user_is_kept_on_resume(repo, plan):
    run_file = run_dir_of(repo) / "run.json"
    res = prep(plan, repo, "--questions-to", "user")
    assert res.returncode == 0, res.stderr
    assert json.loads(run_file.read_text())["questions_to"] == "user"
    before = run_file.read_bytes()
    res = prep(plan, repo)
    assert res.returncode == 0, res.stderr
    assert run_file.read_bytes() == before
    res = prep(plan, repo, "--questions-to", "orchestrator")
    assert res.returncode == 0, res.stderr
    assert "questions to: orchestrator (was user)" in res.stdout
    assert json.loads(run_file.read_text())["questions_to"] == "orchestrator"


def test_questions_to_rejects_other_values(repo, plan):
    res = prep(plan, repo, "--questions-to", "bob")
    assert res.returncode == 1
    assert "invalid choice" in res.stderr
    assert not (run_dir_of(repo) / "run.json").exists()


@needs_node
@pytest.mark.parametrize("stored, was", [(None, "unset"), ("bob", "bob")], ids=["missing", "bob"])
def test_old_run_json_gets_the_default_mode(repo, plan, stored, was):
    assert prep(plan, repo).returncode == 0
    run_file = run_dir_of(repo) / "run.json"
    data = json.loads(run_file.read_text())
    if stored is None:
        del data["questions_to"]
    else:
        data["questions_to"] = stored
    run_file.write_text(json.dumps(data, indent=1) + "\n")
    res = prep(plan, repo)
    assert res.returncode == 0, res.stderr
    assert "questions to: orchestrator (was %s)" % was in res.stdout
    assert json.loads(run_file.read_text())["questions_to"] == "orchestrator"


@needs_node
def test_carry_over_keeps_questions_to(repo, plan):
    assert prep(plan, repo, "--questions-to", "user").returncode == 0
    plan.write_text(plan.read_text().replace("Any other unit raises", "Every other unit raises"))
    res = prep(plan, repo, "--carry-over")
    assert res.returncode == 0, res.stderr
    assert json.loads((run_dir_of(repo) / "run.json").read_text())["questions_to"] == "user"


@needs_node
def test_carry_over_reruns_a_question_task_from_its_base(repo, plan):
    assert prep(plan, repo).returncode == 0
    run_dir = run_dir_of(repo)
    progress_add(run_dir, "--task", "1", "--state", "running", "--base-from", repo)
    git(repo, "commit", "-q", "--allow-empty", "-m", "task 1")
    c1 = git(repo, "rev-parse", "--short", "HEAD")
    progress_add(run_dir, "--task", "1", "--state", "done", "--ruled", "--commit", c1)
    b2 = git(repo, "rev-parse", "HEAD")
    progress_add(run_dir, "--task", "2", "--state", "running", "--base-from", repo)
    git(repo, "commit", "-q", "--allow-empty", "-m", "task 2, part")
    progress_add(run_dir, "--task", "2", "--state", "question")
    progress_add(run_dir, "--run", "--state", "run_stopped")
    plan.write_text(plan.read_text().replace("Any other unit raises", "Every other unit raises"))
    res = prep(plan, repo, "--json", "--carry-over")
    assert res.returncode == 0, res.stderr
    json.loads(res.stdout)
    ev = events(run_dir)
    assert [(e["task"], e["state"]) for e in ev] == [(None, "run_started"), (1, "done"), (2, "queued")]
    assert ev[2]["base"] == b2
    assert "runs again: 2" in res.stderr


@needs_node
def test_resume_names_question_tasks(repo, plan):
    assert prep(plan, repo).returncode == 0
    progress_add(run_dir_of(repo), "--task", "2", "--state", "question")
    res = prep(plan, repo)
    assert res.returncode == 0, res.stderr
    assert "question: 2" in res.stdout
