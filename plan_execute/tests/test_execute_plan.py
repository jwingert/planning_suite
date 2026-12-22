"""The Workflow script, run under node with stubbed agent()/phase()/log()/args."""
import json
import os
import re
import subprocess
import sys

import pytest

from conftest import FIXTURES, SKILL, base_env, git, needs_node

pytestmark = needs_node

SCRIPT = SKILL / "workflow" / "execute_plan.js"
HARNESS = FIXTURES / "workflow_harness.mjs"
RUN = "/r/.git/plan_runs/p"


def run_args(**over):
    a = {
        "plan": "/r/docs/plans/p.md", "plan_sha8": "12345678", "repo": "/r", "branch": "feat",
        "base": "d" * 40, "run_dir": RUN, "test_command": "python -m pytest tests -q",
        "reviewer": "codex", "companion": "/c/codex-companion.mjs",
        "tasks": [
            {"n": 1, "title": "One", "depends": [], "brief": RUN + "/briefs/task-1.md",
             "report": RUN + "/reports/task-1.md", "reviews": RUN + "/reviews/"},
            {"n": 2, "title": "Two", "depends": [1], "brief": RUN + "/briefs/task-2.md",
             "report": RUN + "/reports/task-2.md", "reviews": RUN + "/reviews/"},
        ],
        "created": "2026-09-24T00:00:00Z", "workflow_run_id": None, "workflow_script": None,
        "skill_dir": "/skills/plan_execute", "max_fix_rounds": 2, "done": [],
    }
    a.update(over)
    return a


CONTEXT = RUN + "/briefs/context.md"


def review(verdict="needs-attention", c=0, h=0, m=0, low=0, path="p.json", recorded=True):
    return {"codex_ok": True, "verdict": verdict,
            "counts": {"critical": c, "high": h, "medium": m, "low": low}, "path": path,
            "recorded": recorded}


def rv_path(name):
    return "%s/reviews/%s" % (RUN, name)


def simulate(tmp_path, args=None, responses=None):
    scen = tmp_path / "scenario.json"
    scen.write_text(json.dumps({"args": args if args is not None else run_args(),
                                "responses": responses or {}}))
    res = subprocess.run(["node", str(HARNESS), str(SCRIPT), str(scen)], capture_output=True,
                         text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


def labels(out):
    return [c["label"] for c in out["calls"]]


def prompt(out, label):
    return next(c["prompt"] for c in out["calls"] if c["label"] == label)


def test_node_check_passes(tmp_path):
    src = SCRIPT.read_text()
    m = re.match(r"(export const meta = \{[\s\S]*?\n\})\n", src)
    assert m, "script must begin with export const meta = {...}"
    wrapped = tmp_path / "check.mjs"
    wrapped.write_text(m.group(1) + "\nexport async function body(agent, parallel, phase, log, args) {\n"
                       + src[m.end():] + "\n}\n")
    res = subprocess.run(["node", "--check", str(wrapped)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_script_rules():
    src = SCRIPT.read_text()
    assert src.startswith("export const meta = {")
    for banned in ("Date.now", "Math.random", "new Date(", "require(", "import ", "readFile",
                   "writeFile", "process."):
        assert banned not in src, banned


def test_meta_and_phases_match(tmp_path):
    out = simulate(tmp_path)
    assert out["error"] is None
    meta = out["meta"]
    assert meta["name"] == "execute-plan" and meta["description"]
    titles = [p["title"] for p in meta["phases"]]
    assert titles == ["Tasks", "Final review"]
    assert out["phases"] == titles
    assert all(c["phase"] in titles for c in out["calls"])


def test_happy_path_sequence_and_return(tmp_path):
    out = simulate(tmp_path)
    assert labels(out) == ["Task 1 · implement", "Task 1 · review 1", "Task 1 · record",
                           "Task 2 · implement", "Task 2 · review 1", "Task 2 · record",
                           "Final review 1", "Run · record"]
    r = out["result"]
    assert r["stopped_at"] is None
    assert [(t["n"], t["state"], t["rounds"], t["verdict"]) for t in r["tasks"]] == [
        (1, "done", 0, "approve"), (2, "done", 0, "approve")]
    assert r["tasks"][0]["commits"] == ["bbbbbbb feat: task"]
    assert r["tasks"][0]["counts"] == {"critical": 0, "high": 0, "medium": 0, "low": 0}
    assert r["final"]["verdict"] == "approve"
    run_done = prompt(out, "Run · record")
    assert "--run --state run_done" in run_done


def test_implementer_prompt_names_every_path(tmp_path):
    out = simulate(tmp_path)
    p = prompt(out, "Task 2 · implement")
    assert "/skills/plan_execute/prompts/implementer.md" in p
    assert RUN + "/briefs/task-2.md" in p
    assert RUN + "/reports/task-2.md" in p
    assert "`python -m pytest tests -q`" in p
    assert ("python3 '/skills/plan_execute/scripts/progress.py' '%s' add --task 2 --state running"
            " --base-from '/r'" % RUN) in p
    assert "task's base" in p
    assert CONTEXT in p and "its Goal, Global Constraints and task list" in p
    assert "the other tasks deliver the rest of the Goal" in p
    assert "- Task 1: " + RUN + "/reports/task-1.md" in p
    assert "Do not start subagents" in p
    assert "never `git add -A`" in p and "Never merge, push" in p
    call = next(c for c in out["calls"] if c["label"] == "Task 2 · implement")
    assert call["schema"] == ["status", "base", "head", "commits", "tests", "deviations", "concerns",
                              "questions"]


def test_agents_return_questions(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1)})
    impl = next(c for c in out["calls"] if c["label"] == "Task 1 · implement")
    fix = next(c for c in out["calls"] if c["label"] == "Task 1 · fix 1")
    assert impl["schema"] == ["status", "base", "head", "commits", "tests", "deviations", "concerns",
                              "questions"]
    assert fix["schema"] == ["head", "commits", "fixed", "declined", "tests", "questions"]
    for call in (impl, fix):
        full = call["schema_full"]
        assert full["properties"]["questions"]["items"]["required"] == [
            "title", "task_text", "gap", "options", "recommend"]
        assert full["required"][-1] == "questions"
        questions = full["properties"]["questions"]
        assert questions["type"] == "array"
        item = questions["items"]
        assert item["type"] == "object"
        assert list(item["properties"]) == ["title", "task_text", "gap", "options", "recommend"]
        assert {k: v["type"] for k, v in item["properties"].items()} == {
            "title": "string", "task_text": "string", "gap": "string", "options": "array",
            "recommend": "string"}
        assert item["properties"]["options"]["items"] == {"type": "string"}


def test_question_titles_may_not_be_blank(tmp_path):
    # Two blank titles would share the 'untitled question' fallback and the second would be
    # dropped as a duplicate, so the schema refuses them and the agent must name its gap.
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1)})
    for label in ("Task 1 · implement", "Task 1 · fix 1"):
        call = next(c for c in out["calls"] if c["label"] == label)
        title = call["schema_full"]["properties"]["questions"]["items"]["properties"]["title"]
        assert title["minLength"] == 1
        assert title["pattern"] == "\\S"
        assert [bool(re.search(title["pattern"], s)) for s in ("", " ", "\t\n", "a gap")] == [
            False, False, False, True]


def test_prompts_ask_for_questions(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1)})
    assert prompt(out, "Task 1 · implement").endswith(
        "concerns, questions (as in your report; questions = [] when none).")
    fix = prompt(out, "Task 1 · fix 1")
    assert fix.endswith("tests, questions ([] when none).")


def test_codex_review_prompt_and_effort(tmp_path):
    out = simulate(tmp_path)
    call = next(c for c in out["calls"] if c["label"] == "Task 1 · review 1")
    assert call["effort"] == "low"
    assert call["schema"] == ["codex_ok", "verdict", "counts", "path", "recorded", "summary"]
    p = call["prompt"]
    assert ("python3 '/skills/plan_execute/scripts/codex_review.py' --repo '/r' --base '%s' --out '%s/reviews/task-1-r1.json' --brief '%s/briefs/task-1.md' --context '%s' --declined '%s/reviews/task-1-declined.md' --timeout 480"
            % ("a" * 40, RUN, RUN, CONTEXT, RUN)) in p
    assert "timeout 600000 ms" in p
    assert "Exit 3" in p and "codex_ok = false" in p
    assert "Do not review the code yourself" in p and "reviewer.md" not in p
    assert ("--task 1 --state review --findings-json '%s/reviews/task-1-r1.json' --round 0 --commit bbbbbbb" % RUN) in p


def test_efforts_reach_every_role(tmp_path):
    args = run_args(executor_effort="medium", review_effort="high", final_review_effort="max")
    out = simulate(tmp_path, args, responses={"Task 1 · review 1": review(m=1),
                                              "Final review 1": review(m=1)})
    by = {c["label"]: c for c in out["calls"]}
    assert by["Task 1 · implement"]["effort"] == "medium"
    assert by["Task 1 · fix 1"]["effort"] == "medium"
    assert by["Final fix"]["effort"] == "medium"
    assert by["Task 1 · review 1"]["effort"] == "low"
    assert " --effort 'high' --timeout 480" in by["Task 1 · review 1"]["prompt"]
    assert " --effort 'xhigh' --timeout 480" in by["Final review 1"]["prompt"]


def test_claude_fallback_reviews_run_at_the_review_efforts(tmp_path):
    args = run_args(review_effort="high", final_review_effort="max")
    out = simulate(tmp_path, args, responses={"Task 1 · review 1": {"codex_ok": False},
                                              "Final review 1": {"codex_ok": False}})
    by = {c["label"]: c for c in out["calls"]}
    assert by["Task 1 · review 1 (claude)"]["effort"] == "high"
    assert by["Final review 1 (claude)"]["effort"] == "max"
    assert by["Task 2 · implement"]["effort"] == "medium"


def test_default_models_are_families_and_efforts_follow_the_roles(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1), "Final review 1": {"codex_ok": False}})
    by = {c["label"]: c for c in out["calls"]}
    for label in ("Task 1 · implement", "Task 1 · fix 1"):
        assert (by[label]["model"], by[label]["effort"]) == ("opus", "medium")
    assert (by["Final review 1 (claude)"]["model"], by["Final review 1 (claude)"]["effort"]) == ("opus", "max")
    relay = by["Task 1 · review 1"]            # Codex: its own configured model, no pinned version
    assert relay["model"] is None and relay["effort"] == "low" and "--model" not in relay["prompt"]
    assert all(c["model"] is None for c in out["calls"] if c["effort"] == "low")


def test_model_settings_reach_their_roles(tmp_path):
    args = run_args(executor_model="session", reviewer_model="claude-x", claude_review_effort="xhigh",
                    review_effort="high")
    out = simulate(tmp_path, args, responses={"Task 1 · review 1": {"codex_ok": False}})
    by = {c["label"]: c for c in out["calls"]}
    assert by["Task 1 · implement"]["model"] is None
    assert (by["Task 1 · review 1 (claude)"]["model"], by["Task 1 · review 1 (claude)"]["effort"]) == ("claude-x", "xhigh")
    assert " --effort 'high' --timeout 480" in by["Task 1 · review 1"]["prompt"]


def test_empty_model_is_refused(tmp_path):
    out = simulate(tmp_path, run_args(executor_model=" "))
    assert "args.executor_model must be a model family" in out["error"]
    assert out["calls"] == []


def test_unknown_effort_is_refused(tmp_path):
    out = simulate(tmp_path, run_args(review_effort="extreme"))
    assert "args.review_effort must be one of" in out["error"]
    assert out["calls"] == []


def test_claude_reviewer_skips_codex(tmp_path):
    out = simulate(tmp_path, run_args(reviewer="claude"))
    call = next(c for c in out["calls"] if c["label"] == "Task 1 · review 1")
    assert call["effort"] == "max" and call["model"] == "opus"
    assert call["schema"] == ["verdict", "counts", "path", "recorded", "summary"]
    p = call["prompt"]
    assert "codex_review.py" not in p
    assert "/skills/plan_execute/prompts/reviewer.md" in p
    assert "`python -m pytest tests -q`" in p
    assert CONTEXT in p and RUN + "/briefs/task-1.md" in p
    assert "--findings-json '%s/reviews/task-1-r1.json'" % RUN in p


def test_codex_failure_falls_back_to_a_max_effort_claude_review(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": {"codex_ok": False}})
    assert labels(out)[:3] == ["Task 1 · implement", "Task 1 · review 1", "Task 1 · review 1 (claude)"]
    claude = next(c for c in out["calls"] if c["label"] == "Task 1 · review 1 (claude)")
    assert claude["effort"] == "max" and claude["model"] == "opus"
    assert "/skills/plan_execute/prompts/reviewer.md" in claude["prompt"]
    assert "`python -m pytest tests -q`" in claude["prompt"]
    assert out["result"]["tasks"][0]["state"] == "done"
    assert any("Claude reviewer takes over" in m for m in out["logs"])


def test_codex_relay_without_result_also_falls_back(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": None})
    assert "Task 1 · review 1 (claude)" in labels(out)
    assert out["result"]["tasks"][0]["state"] == "done"


def test_fix_loop_until_max_then_failed_stops_run(tmp_path):
    high = review(h=1, path="h.json")
    out = simulate(tmp_path, responses={
        "Task 1 · review 1": high, "Task 1 · review 2": high, "Task 1 · review 3": high})
    assert labels(out) == ["Task 1 · implement", "Task 1 · review 1", "Task 1 · fix 1",
                           "Task 1 · fix 1 · record", "Task 1 · review 2", "Task 1 · fix 2",
                           "Task 1 · fix 2 · record", "Task 1 · review 3", "Task 1 · record"]
    r = out["result"]
    assert r["stopped_at"] == 1 and r["final"] is None
    t1 = r["tasks"][0]
    assert t1["state"] == "failed" and t1["rounds"] == 2
    assert t1["commits"] == ["bbbbbbb feat: task", "ccccccc fix: finding", "ccccccc fix: finding"]
    rec = prompt(out, "Task 1 · record")
    assert ("--task 1 --state failed --commit ccccccc --findings-json '%s' --round 2"
            % rv_path("task-1-r3.json")) in rec
    assert "--run --state run_stopped" in rec
    fix = prompt(out, "Task 1 · fix 2")
    assert "--task 1 --state fixing --round 2" in fix
    assert "/skills/plan_execute/prompts/fixer.md" in fix and rv_path("task-1-r2.json") in fix
    assert CONTEXT in fix
    rec2 = prompt(out, "Task 1 · fix 2 · record")
    assert "record_fix.py" in rec2
    assert "--declined '%s/reviews/task-1-declined.md'" % RUN in rec2
    rv2 = prompt(out, "Task 1 · review 2")
    assert "--out '%s/reviews/task-1-r2.json'" % RUN in rv2
    assert "--declined '%s/reviews/task-1-declined.md'" % RUN in rv2
    assert "--base '%s'" % ("a" * 40) in rv2


def test_medium_left_is_done_with_note(tmp_path):
    med = review(m=1)
    out = simulate(tmp_path, responses={"Task 1 · review 1": med, "Task 1 · review 2": med,
                                        "Task 1 · review 3": med})
    t1 = out["result"]["tasks"][0]
    assert t1["state"] == "done" and t1["rounds"] == 2
    assert "--note 'open: 1 medium'" in prompt(out, "Task 1 · record")
    assert "Task 2 · implement" in labels(out)


def test_fix_then_approve(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(c=1),
                                        "Task 1 · review 2": review("approve")})
    t1 = out["result"]["tasks"][0]
    assert t1["state"] == "done" and t1["rounds"] == 1 and t1["verdict"] == "approve"


def test_only_low_findings_skip_the_fix_loop(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(low=2)})
    assert "Task 1 · fix 1" not in labels(out)
    assert out["result"]["tasks"][0]["state"] == "done"
    assert "--note 'open: 2 low'" in prompt(out, "Task 1 · record")


def test_max_fix_rounds_zero(tmp_path):
    out = simulate(tmp_path, run_args(max_fix_rounds=0), responses={"Task 1 · review 1": review(h=1)})
    assert "Task 1 · fix 1" not in labels(out)
    assert out["result"]["stopped_at"] == 1


def test_blocked_stops_the_run(tmp_path):
    blocked = {"status": "BLOCKED", "base": "a" * 40, "head": "a" * 40, "commits": [],
               "tests": "not run", "deviations": [], "concerns": ["the brief names a missing table"]}
    out = simulate(tmp_path, responses={"Task 1 · implement": blocked})
    assert labels(out) == ["Task 1 · implement", "Task 1 · record"]
    rec = prompt(out, "Task 1 · record")
    assert "--task 1 --state blocked --note 'the brief names a missing table'" in rec
    assert "--run --state run_stopped" in rec
    assert out["result"]["stopped_at"] == 1
    assert out["result"]["tasks"][0]["state"] == "blocked"


def test_implementer_without_result_is_blocked(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · implement": None})
    assert out["result"]["tasks"][0]["state"] == "blocked"
    assert "implementer returned no result" in prompt(out, "Task 1 · record")


def test_review_without_result_is_retried_then_failed(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": None,
                                        "Task 1 · review 1 (claude)": None,
                                        "Task 1 · review 1 (claude) (retry)": None})
    assert "Task 1 · review 1 (claude) (retry)" in labels(out)
    t1 = out["result"]["tasks"][0]
    assert t1["state"] == "failed" and out["result"]["stopped_at"] == 1
    rec = prompt(out, "Task 1 · record")
    assert "--note 'no review result'" in rec and "--findings-json" not in rec


def test_claude_mode_review_is_retried_once(tmp_path):
    out = simulate(tmp_path, run_args(reviewer="claude"),
                   responses={"Task 1 · review 1": None})
    assert "Task 1 · review 1 (retry)" in labels(out)
    assert out["result"]["tasks"][0]["state"] == "done"


def test_rereview_without_result_fails_the_task(tmp_path):
    out = simulate(tmp_path, responses={
        "Task 1 · review 1": review(m=2),
        "Task 1 · review 2": None, "Task 1 · review 2 (claude)": None,
        "Task 1 · review 2 (claude) (retry)": None})
    r = out["result"]
    assert r["stopped_at"] == 1 and r["tasks"][0]["state"] == "failed"
    assert r["tasks"][0]["verdict"] is None
    rec = prompt(out, "Task 1 · record")
    assert "--task 1 --state failed" in rec
    assert "--note 'no review result after fix round 1'" in rec
    assert "--findings-json" not in rec
    assert "--run --state run_stopped" in rec
    assert "Task 2 · implement" not in labels(out)


def test_fixer_without_result_fails_the_task(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=2),
                                        "Task 1 · fix 1": None})
    r = out["result"]
    assert r["stopped_at"] == 1 and r["tasks"][0]["state"] == "failed"
    rec = prompt(out, "Task 1 · record")
    assert "--task 1 --state failed --commit bbbbbbb" in rec
    assert "--note 'fixer gave no result in round 1'" in rec
    assert "--run --state run_stopped" in rec


def test_attempt_numbers_review_files(tmp_path):
    out = simulate(tmp_path, run_args(attempt=3), responses={
        "Task 1 · review 1": review(m=1), "Task 1 · review 2": review("approve")})
    assert "--out '%s'" % rv_path("task-1-a3-r1.json") in prompt(out, "Task 1 · review 1")
    assert "--out '%s'" % rv_path("task-1-a3-r2.json") in prompt(out, "Task 1 · review 2")
    assert rv_path("task-1-a3-r1.json") in prompt(out, "Task 1 · fix 1")
    assert "--out '%s'" % rv_path("final-a3-r1.json") in prompt(out, "Final review 1")
    assert "--declined '%s'" % rv_path("task-1-declined.md") in prompt(out, "Task 1 · review 1")


def test_record_without_result_is_retried(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · record": None})
    assert "Task 1 · record (retry)" in labels(out)
    assert prompt(out, "Task 1 · record (retry)") == prompt(out, "Task 1 · record")


def test_done_tasks_are_skipped(tmp_path):
    out = simulate(tmp_path, run_args(done=[1]))
    assert "Task 1 · implement" not in labels(out)
    assert out["result"]["tasks"][0] == {"n": 1, "state": "done", "commits": [], "verdict": None,
                                         "counts": None, "rounds": 0, "earlier": True}


def test_all_done_goes_straight_to_final_review(tmp_path):
    out = simulate(tmp_path, run_args(done=[1, 2]))
    assert labels(out) == ["Final review 1", "Run · record"]
    p = prompt(out, "Final review 1")
    assert "--base '%s'" % ("d" * 40) in p and "--plan '/r/docs/plans/p.md'" in p
    assert "--out '%s/reviews/final-r1.json'" % RUN in p
    assert "--run --state final_review" in p


def test_final_review_gets_one_fix_round(tmp_path):
    out = simulate(tmp_path, responses={"Final review 1": review(m=2, path="f1.json"),
                                        "Final review 2": review(m=1, path="f2.json")})
    assert labels(out)[-5:] == ["Final review 1", "Final fix", "Final fix · record", "Final review 2",
                                "Run · record"]
    fix = prompt(out, "Final fix")
    assert rv_path("final-r1.json") in fix
    frec = prompt(out, "Final fix · record")
    assert "--declined '%s/reviews/final-declined.md'" % RUN in frec
    assert "--report '%s/reports/final.md'" % RUN in frec
    assert "--state fixing" not in fix
    assert "--declined '%s/reviews/final-declined.md'" % RUN in prompt(out, "Final review 2")
    final = out["result"]["final"]
    assert final == {"verdict": "needs-attention", "counts": {"critical": 0, "high": 0, "medium": 1, "low": 0},
                     "rounds": 1}
    assert "final: needs-attention · open 0/0/1/0" in prompt(out, "Run · record")


def test_final_rereview_without_result_says_counts_are_stale(tmp_path):
    out = simulate(tmp_path, responses={"Final review 1": review(m=2),
                                        "Final review 2": None, "Final review 2 (claude)": None,
                                        "Final review 2 (claude) (retry)": None})
    final = out["result"]["final"]
    assert final["counts"]["medium"] == 2 and "before the fix" in final["note"]
    assert "before the fix" in prompt(out, "Run · record")


def test_codex_model_is_passed(tmp_path):
    out = simulate(tmp_path, run_args(codex_model="gpt-x"))
    assert "--model 'gpt-x'" in prompt(out, "Task 1 · review 1")


@pytest.mark.parametrize("key, drop", [("skill_dir", True), ("test_command", True),
                                       ("test_command", False)])
def test_missing_args_raise(tmp_path, key, drop):
    a = run_args()
    if drop:
        del a[key]
    else:
        a[key] = None
    out = simulate(tmp_path, a)
    assert "args.%s is missing" % key in out["error"]
    assert out["calls"] == []


def test_prompt_commands_run_against_the_real_scripts(tmp_path, repo, plan):
    """Every progress.py / codex_review.py command the prompts name runs cleanly, in order."""
    # plans live in a git-ignored folder (plan_artifact); else codex_review.py would add an
    # "uncommitted changes at review" finding for the plan files
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with open(exclude, "a", encoding="utf-8") as fh:
        fh.write("\ndocs/plans/\n")
    prep = subprocess.run([sys.executable, str(SKILL / "scripts" / "prepare_run.py"), str(plan),
                           "--repo", str(repo), "--json"], capture_output=True, text=True,
                          env=base_env())
    assert prep.returncode == 0, prep.stderr
    rj = json.loads(prep.stdout)
    run_dir = rj["run_dir"]
    # run_tests.py reads the test command from run.json; the fixture repo has no tests to run
    rj["test_command"] = "echo suite ok"
    with open(run_dir + "/run.json", "w", encoding="utf-8") as fh:
        json.dump(rj, fh)
    head = git(repo, "rev-parse", "HEAD")
    a = dict(rj, skill_dir=str(SKILL), max_fix_rounds=2, done=[], python=sys.executable)
    rv = run_dir + "/reviews/"
    impl = {"status": "DONE", "base": head, "head": head, "commits": [], "tests": "ok",
            "deviations": [], "concerns": []}
    out = simulate(tmp_path, a, responses={
        "Task 1 · implement": impl, "Task 2 · implement": impl,
        "Task 1 · review 1": review(m=1, low=2, path=rv + "task-1-r1.json"),
        "Task 1 · fix 1": {"head": head, "commits": [], "fixed": [], "declined": [], "tests": "ok"},
        "Task 2 · review 1": review("approve", path=rv + "task-2-r1.json"),
        "Final review 1": review("approve", path=rv + "final-r1.json"),
    })
    assert out["error"] is None
    cmds = [c for call in out["calls"] for c in re.findall(r"`([^`\n]+)`", call["prompt"])
            if c.startswith(sys.executable + " ")]
    # a fix round that commits nothing ends the loop: no review 2; the suite gate runs before the record
    assert labels(out)[:6] == ["Task 1 · implement", "Task 1 · review 1", "Task 1 · fix 1",
                               "Task 1 · fix 1 · record", "Task 1 · suite", "Task 1 · record"]
    # running x2, fixing, 3 reviews x2 (codex + record), 1 fix record, 3 records,
    # start + wait x3 (2 implement, 1 suite)
    assert len(cmds) == 19
    printed = []
    for c in cmds:
        res = subprocess.run(["bash", "-c", c], capture_output=True, text=True, env=base_env())
        assert res.returncode == 0, (c, res.stdout, res.stderr)
        printed.append(res.stdout)
    assert printed[0].strip().endswith("base " + head)   # the running event names the task base
    waits = [p for c, p in zip(cmds, printed) if "/run_tests.py" in c and " wait " in c]
    assert len(waits) == 3 and all(p.rstrip().endswith("suite ok\n\nrun_tests exit 0") for p in waits)
    assert not os.path.exists(rv + "task-1-r2.json")
    for name in ("task-1-r1.json", "task-2-r1.json", "final-r1.json"):
        assert json.loads(open(rv + name).read())["verdict"] == "needs-attention"
    show = subprocess.run([sys.executable, str(SKILL / "scripts" / "progress.py"), run_dir,
                           "summary", "--json"], capture_output=True, text=True)
    summ = json.loads(show.stdout)
    assert summ["done"] == [1, 2]
    assert summ["run"]["state"] == "run_done"
    assert summ["tasks"][0]["round"] == 1
    # findings come from the fake companion's review file; the relay's stubbed counts (1 medium)
    # only steer the workflow into one fix round
    assert summ["tasks"][0]["findings"] == {"critical": 0, "high": 1, "medium": 0, "low": 2}
    assert summ["tasks"][0]["tests"] == "2 passed"


def test_quotes_in_paths_are_shell_safe(tmp_path):
    out = simulate(tmp_path, run_args(skill_dir="/it's/plan_execute"))
    p = prompt(out, "Task 1 · implement")
    assert "python3 '/it'\\''s/plan_execute/scripts/progress.py'" in p


def test_every_agent_runs_the_tests_detached_into_its_own_log(tmp_path):
    out = simulate(tmp_path, run_args(attempt=2), responses={
        "Task 1 · review 1": {"codex_ok": False}, "Task 1 · review 1 (claude)": review(m=1),
        "Task 1 · review 2": review("approve"), "Final review 1": review(m=1)})
    run_tests = "python3 '/skills/plan_execute/scripts/run_tests.py' '%s'" % RUN
    for label, log in (("Task 1 · implement", "task-1-a2-implement"),
                       ("Task 1 · review 1 (claude)", "task-1-a2-review-1"),
                       ("Task 1 · suite", "task-1-a2-suite"),
                       ("Final fix", "final-a2-fix-1")):
        p = prompt(out, label)
        path = "'%s/logs/%s.log'" % (RUN, log)
        assert "`%s start %s`" % (run_tests, path) in p, label
        assert "`%s wait %s`" % (run_tests, path) in p, label
        assert "`python -m pytest tests -q`" in p and "Never wait by ending your turn" in p, label
    assert "run_tests.py" not in prompt(out, "Task 1 · fix 1")
    assert labels(out).count("Task 1 · suite") == 1 and "Task 2 · suite" not in labels(out)
    suites = [c["prompt"] for c in out["calls"] if c["label"].endswith("suite")]
    assert [p.count("/logs/task-1-a2-suite.log") for p in suites] == [2]


Q = {"title": "plan: empty input has no rule", "task_text": "parse(s) returns a unit",
     "gap": "the text names no rule for an empty string",
     "options": ["leave out: empty input stays unhandled", "add: raise ValueError"],
     "recommend": "leave out: no caller passes one"}


def impl(**over):
    r = {"status": "DONE", "base": "a" * 40, "head": "b" * 40, "commits": ["bbbbbbb feat: task"],
         "tests": "2 passed", "deviations": [], "concerns": [], "questions": []}
    r.update(over)
    return r


def fix(**over):
    r = {"head": "c" * 40, "commits": ["ccccccc fix: finding"], "fixed": ["t"], "declined": [],
         "tests": "2 passed", "questions": []}
    r.update(over)
    return r


DEFECT = {"title": "plan: needs a lock", "reason": "plan defect: needs a lock; left for the user"}


def test_implementer_question_stops_the_run_after_review(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · implement": impl(questions=[Q])})
    assert labels(out) == ["Task 1 · implement", "Task 1 · review 1", "Task 1 · record"]
    rec = prompt(out, "Task 1 · record")
    assert "--task 1 --state question" in rec
    assert "--run --state run_stopped --note 'Task 1 questions'" in rec
    r = out["result"]
    assert r["stopped_at"] == 1
    assert r["tasks"][0]["state"] == "question"
    assert r["tasks"][0]["note"] == "1 question · approve"
    assert r["questions"] == [dict(Q, task=1, **{"from": "implementer"})]
    assert "Run stopped at Task 1" in out["logs"]


def test_fixer_plan_defect_decline_becomes_a_question(tmp_path):
    decline_only = fix(declined=[DEFECT])
    del decline_only["questions"]
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1),
                                        "Task 1 · fix 1": decline_only,
                                        "Task 1 · review 2": review("approve")})
    r = out["result"]
    assert r["questions"] == [{"task": 1, "from": "fixer", "title": "plan: needs a lock",
                               "task_text": "", "gap": "plan defect: needs a lock; left for the user",
                               "options": [], "recommend": ""}]
    assert r["tasks"][0]["state"] == "question"
    # the fix record carries it, so record_fix.py writes the `### Question:` block resume_run.py rule needs
    assert '"questions":[{"task":1,"from":"fixer","title":"plan: needs a lock"' in prompt(out, "Task 1 · fix 1 · record")


def test_fixer_question_is_not_duplicated_by_its_decline(tmp_path):
    fq = {"title": "plan: needs a lock", "task_text": "t", "gap": "g",
          "options": ["leave out: no lock"], "recommend": "r"}
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1),
                                        "Task 1 · fix 1": fix(declined=[DEFECT], questions=[fq]),
                                        "Task 1 · review 2": review("approve")})
    qs = out["result"]["questions"]
    assert len(qs) == 1
    assert qs[0]["options"] == ["leave out: no lock"]


def test_other_findings_are_fixed_before_the_stop(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=2),
                                        "Task 1 · fix 1": fix(declined=[DEFECT]),
                                        "Task 1 · review 2": review(m=1),
                                        "Task 1 · review 3": review("approve")})
    assert labels(out)[-5:] == ["Task 1 · fix 2", "Task 1 · fix 2 · record", "Task 1 · review 3",
                                "Task 1 · suite", "Task 1 · record"]
    assert out["result"]["tasks"][0]["state"] == "question"
    assert "Task 2 · implement" not in labels(out)


def test_failed_task_keeps_failed_and_returns_its_questions(tmp_path):
    high = review(h=1)
    out = simulate(tmp_path, responses={"Task 1 · implement": impl(questions=[Q]),
                                        "Task 1 · review 1": high, "Task 1 · review 2": high,
                                        "Task 1 · review 3": high})
    r = out["result"]
    assert r["tasks"][0]["state"] == "failed"
    rec = prompt(out, "Task 1 · record")
    assert "--state failed" in rec and "'Task 1 failed review'" in rec
    assert "--state question" not in rec
    assert len(r["questions"]) == 1


def test_blocked_implementer_questions_are_returned(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · implement": impl(status="BLOCKED", questions=[Q])})
    r = out["result"]
    assert r["tasks"][0]["state"] == "blocked"
    assert labels(out) == ["Task 1 · implement", "Task 1 · record"]
    assert r["questions"][0]["from"] == "implementer"


def test_final_fixer_questions_come_back_with_run_done(tmp_path):
    out = simulate(tmp_path, responses={"Final review 1": review(m=2),
                                        "Final fix": fix(questions=[Q])})
    r = out["result"]
    assert r["stopped_at"] is None
    assert r["questions"] == [dict(Q, task=None, **{"from": "fixer"})]
    assert "--run --state run_done" in prompt(out, "Run · record")
    assert set(r["final"]) == {"verdict", "counts", "rounds"}


def test_final_fixer_plan_defect_decline_becomes_a_question(tmp_path):
    out = simulate(tmp_path, responses={"Final review 1": review(m=2),
                                        "Final fix": fix(declined=[DEFECT])})
    r = out["result"]
    assert r["stopped_at"] is None
    assert r["questions"] == [{"task": None, "from": "fixer", "title": "plan: needs a lock",
                               "task_text": "", "gap": "plan defect: needs a lock; left for the user",
                               "options": [], "recommend": ""}]
    assert '"questions":[{"task":null,"from":"fixer","title":"plan: needs a lock"' in prompt(out, "Final fix · record")


def test_a_run_without_questions_records_as_before(tmp_path):
    out = simulate(tmp_path)
    r = out["result"]
    assert set(r) == {"tasks", "final", "stopped_at", "questions"}
    assert r["questions"] == []
    assert labels(out) == ["Task 1 · implement", "Task 1 · review 1", "Task 1 · record",
                           "Task 2 · implement", "Task 2 · review 1", "Task 2 · record",
                           "Final review 1", "Run · record"]
    assert sum("--state question" in c["prompt"] for c in out["calls"]) == 0
    assert progress_cmds(out) == _baseline(0)


def progress_cmds(out):
    return [(c["label"], cmd) for c in out["calls"]
            for cmd in re.findall(r"`([^`\n]*progress\.py[^`\n]*)`", c["prompt"])]


PG = "python3 '/skills/plan_execute/scripts/progress.py' '%s' add " % RUN


def _baseline(t1_rounds):
    """Every progress command of a question-free run, as the script at a5580e8 generates them."""
    rows = [("Task 1 · implement", PG + "--task 1 --state running --base-from '/r' --note 'implementing'"),
            ("Task 1 · review 1", PG + "--task 1 --state review --findings-json '%s' --round 0"
             " --commit bbbbbbb --note 'review 1'" % rv_path("task-1-r1.json"))]
    head = "bbbbbbb"
    if t1_rounds:
        head = "ccccccc"
        rows += [("Task 1 · fix 1", PG + "--task 1 --state fixing --round 1 --note 'fix round 1'"),
                 ("Task 1 · review 2", PG + "--task 1 --state review --findings-json '%s' --round 1"
                  " --commit ccccccc --note 'review 2'" % rv_path("task-1-r2.json"))]
    rows += [
        ("Task 1 · record", PG + "--task 1 --state done --commit %s --findings-json '%s' --round %d"
         " --tests '2 passed' --note 'approve'" % (head, rv_path("task-1-r%d.json" % (t1_rounds + 1)),
                                                   t1_rounds)),
        ("Task 2 · implement", PG + "--task 2 --state running --base-from '/r' --note 'implementing'"),
        ("Task 2 · review 1", PG + "--task 2 --state review --findings-json '%s' --round 0"
         " --commit bbbbbbb --note 'review 1'" % rv_path("task-2-r1.json")),
        ("Task 2 · record", PG + "--task 2 --state done --commit bbbbbbb --findings-json '%s'"
         " --round 0 --tests '2 passed' --note 'approve'" % rv_path("task-2-r1.json")),
        ("Final review 1", PG + "--run --state final_review --findings-json '%s'"
         " --note 'final review 1'" % rv_path("final-r1.json")),
        ("Run · record", PG + "--run --state run_done --note 'final: approve · open 0/0/0/0'"),
    ]
    return rows


def test_a_fixed_run_without_questions_records_as_before(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1), "Task 1 · fix 1": fix(),
                                        "Task 1 · review 2": review("approve")})
    r = out["result"]
    assert r["questions"] == [] and r["stopped_at"] is None
    assert [(t["n"], t["state"], t["rounds"], t["note"]) for t in r["tasks"]] == [
        (1, "done", 1, "approve"), (2, "done", 0, "approve")]
    assert progress_cmds(out) == _baseline(1)


def test_question_record_commands_run_against_progress_py(tmp_path):
    run_dir = tmp_path / "run"
    (run_dir / "reviews").mkdir(parents=True)
    (run_dir / "run.json").write_text(json.dumps({"tasks": [{"n": 1}, {"n": 2}]}))
    rv_file = run_dir / "reviews" / "task-1-r1.json"
    rv_file.write_text(json.dumps({"verdict": "approve", "findings": []}))
    a = run_args(skill_dir=str(SKILL), python=sys.executable, run_dir=str(run_dir))
    out = simulate(tmp_path, a, responses={"Task 1 · implement": impl(questions=[Q]),
                                           "Task 1 · review 1": review("approve", path=str(rv_file))})
    assert out["error"] is None
    cmds = re.findall(r"`([^`\n]+)`", prompt(out, "Task 1 · record"))
    assert len(cmds) == 2
    for c in cmds:
        res = subprocess.run(["bash", "-c", c], capture_output=True, text=True, env=base_env())
        assert res.returncode == 0, (c, res.stdout, res.stderr)
    show = subprocess.run([sys.executable, str(SKILL / "scripts" / "progress.py"), str(run_dir),
                           "summary", "--json"], capture_output=True, text=True)
    assert show.returncode == 0, show.stderr
    summ = json.loads(show.stdout)
    assert summ["tasks"][0]["state"] == "question"
    assert summ["run"]["state"] == "run_stopped"
    assert summ["question"] == [1]


def test_malformed_questions_are_kept(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · implement": impl(
        questions=["plain text", {"gap": "g", "options": "add: x"}])})
    r = out["result"]
    assert r["questions"] == [
        {"task": 1, "from": "implementer", "title": "plain text", "task_text": "", "gap": "",
         "options": [], "recommend": ""},
        {"task": 1, "from": "implementer", "title": "untitled question", "task_text": "", "gap": "g",
         "options": ["add: x"], "recommend": ""}]
    assert r["tasks"][0]["state"] == "question"


def test_question_fields_are_coerced_with_string(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · implement": impl(questions=[
        {"title": "t", "task_text": ["a", "b"], "gap": "g", "question": "extra field"}])})
    qs = out["result"]["questions"]
    assert qs == [{"task": 1, "from": "implementer", "title": "t", "task_text": "a,b", "gap": "g",
                   "options": [], "recommend": ""}]


def test_same_title_across_implementer_and_fixer_is_one_question(tmp_path):
    same = {"title": "untitled question", "gap": "g"}
    out = simulate(tmp_path, responses={"Task 1 · implement": impl(questions=[same]),
                                        "Task 1 · review 1": review(m=1),
                                        "Task 1 · fix 1": fix(questions=[same]),
                                        "Task 1 · review 2": review("approve")})
    qs = out["result"]["questions"]
    assert [(q["from"], q["title"]) for q in qs] == [("implementer", "untitled question")]
    assert out["result"]["tasks"][0]["note"] == "1 question · approve"


def test_unrecorded_review_does_not_count(tmp_path):
    out = simulate(tmp_path, responses={
        "Task 1 · review 1": review("approve", recorded=False),
        "Task 1 · review 1 (claude)": review("approve", recorded=False),
        "Task 1 · review 1 (claude) (retry)": review("approve", recorded=False)})
    assert labels(out)[:4] == ["Task 1 · implement", "Task 1 · review 1", "Task 1 · review 1 (claude)",
                               "Task 1 · review 1 (claude) (retry)"]
    t1 = out["result"]["tasks"][0]
    assert t1["state"] == "failed" and t1["note"] == "no review result"
    assert out["result"]["stopped_at"] == 1


def test_empty_fix_round_ends_the_loop(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1),
                                        "Task 1 · fix 1": fix(commits=[])})
    assert "Task 1 · review 2" not in labels(out)
    t1 = out["result"]["tasks"][0]
    assert t1["state"] == "done" and t1["note"] == "open: 1 medium" and t1["rounds"] == 1
    assert [m for m in out["logs"] if "made no commits" in m] == [
        "Task 1 · fix 1 made no commits; review 1 stands"]
    assert "--findings-json '%s'" % rv_path("task-1-r1.json") in prompt(out, "Task 1 · record")


def test_suite_gate_runs_once_after_fix_rounds(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1),
                                        "Task 1 · review 2": review("approve")})
    names = labels(out)
    assert names.count("Task 1 · suite") == 1
    assert names.index("Task 1 · review 2") < names.index("Task 1 · suite") < names.index("Task 1 · record")
    call = next(c for c in out["calls"] if c["label"] == "Task 1 · suite")
    assert call["effort"] == "low" and call["phase"] == "Tasks"
    assert call["schema"] == ["exit", "line"]
    assert call["schema_full"]["properties"] == {"exit": {"type": "integer"}, "line": {"type": "string"}}
    assert "run_tests exit N" in call["prompt"] and "Change no file." in call["prompt"]
    plain = simulate(tmp_path)
    assert not any(n.endswith("suite") for n in labels(plain))


def test_suite_gate_failure_fails_the_task(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1),
                                        "Task 1 · review 2": review("approve"),
                                        "Task 1 · suite": {"exit": 1, "line": "1 failed, 2 passed"}})
    r = out["result"]
    assert r["tasks"][0]["state"] == "failed" and r["stopped_at"] == 1
    assert r["tasks"][0]["note"] == "suite failed after fix rounds: 1 failed, 2 passed"
    rec = prompt(out, "Task 1 · record")
    assert "--task 1 --state failed" in rec and "--run --state run_stopped" in rec
    assert "--tests '1 failed, 2 passed'" in rec
    assert "Task 2 · implement" not in labels(out)


def test_fixer_prompt_asks_for_targeted_tests(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1)})
    p = prompt(out, "Task 1 · fix 1")
    assert "Run only the tests that cover your fixes" in p
    assert "run_tests.py" not in p
    assert "The full test command runs once after the fix rounds." in p


def test_record_carries_the_tests_line(tmp_path):
    out = simulate(tmp_path)
    assert "--state done --commit bbbbbbb" in prompt(out, "Task 1 · record")
    assert "--tests '2 passed'" in prompt(out, "Task 1 · record")
    noisy = simulate(tmp_path, responses={"Task 1 · implement": impl(
        tests="python -m pytest tests -q -> 14 passed, 1 skipped in 0.52s\nmore")})
    assert "--tests '14 passed, 1 skipped in 0.52s'" in prompt(noisy, "Task 1 · record")
    empty = simulate(tmp_path, responses={"Task 1 · implement": impl(tests="")})
    assert "--tests" not in prompt(empty, "Task 1 · record")


def test_summary_reaches_the_log(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": dict(review("approve"), summary="Ship it.")})
    line = next(m for m in out["logs"] if m.startswith("Task 1 done"))
    assert line.endswith("· Ship it.")


PAGE_CMD = "python3 /s/render_plan.py /r/docs/plans/p.md"
PAGE_FILE = "/r/docs/plans/p.html"
PAGE_URL = "https://claude.ai/artifact/abc"


def page(**over):
    p = {"cmd": PAGE_CMD, "file": PAGE_FILE, "url": PAGE_URL, "publish": False}
    p.update(over)
    return p


def refreshes(out):
    return [c for c in out["calls"] if c["label"] == "Page · refresh"]


def test_no_page_arg_no_refresh(tmp_path):
    out = simulate(tmp_path)
    assert out["error"] is None
    assert refreshes(out) == []


def test_refreshes_follow_steps(tmp_path):
    out = simulate(tmp_path, run_args(page=page()))
    assert out["error"] is None
    names = labels(out)
    rec = names.index("Task 1 · record")
    assert "Page · refresh" in names[rec + 1:]
    calls = refreshes(out)
    assert calls
    for c in calls:
        assert PAGE_CMD in c["prompt"] and "Do not publish." in c["prompt"]
        assert c["effort"] == "low"
        assert c["schema"] == ["rendered", "published", "attempted", "error"]


def test_run_refreshes_before_the_first_task(tmp_path):
    out = simulate(tmp_path, run_args(page=page(publish=False)))
    assert out["error"] is None
    assert labels(out)[0] == "Page · refresh"


def test_publish_prompt_reads_then_publishes(tmp_path):
    out = simulate(tmp_path, run_args(page=page(publish=True)))
    assert out["error"] is None
    p = refreshes(out)[0]["prompt"]
    assert "`read`" in p and PAGE_URL in p and PAGE_FILE in p
    assert p.index("`read`") < p.index("publish `file_path`")
    assert "Do not publish." not in p


def test_refused_publish_turns_publishing_off(tmp_path):
    out = simulate(tmp_path, run_args(page=page(publish=True)), responses={"Page · refresh": [
        {"rendered": True, "published": False, "attempted": True, "error": "denied"},
        {"rendered": True, "published": True, "attempted": True, "error": ""}]})
    assert out["error"] is None
    calls = refreshes(out)
    assert len(calls) > 1
    assert "Do not publish." not in calls[0]["prompt"]
    assert all("Do not publish." in c["prompt"] for c in calls[1:])
    assert [m for m in out["logs"] if m.startswith("Page · publishing off")] == [
        "Page · publishing off: denied"]


def test_run_awaits_the_last_refresh(tmp_path):
    out = simulate(tmp_path, run_args(page=page()))
    assert out["error"] is None
    names = labels(out)
    assert names[-1] == "Page · refresh"
    assert names.index("Run · record") < len(names) - 1
    stopped = simulate(tmp_path, run_args(page=page()), responses={"Task 1 · implement": None})
    assert labels(stopped)[-1] == "Page · refresh"


@pytest.mark.parametrize("bad", [{"cmd": "x", "publish": True},
                                 {"cmd": "x", "file": "f", "publish": "false"}])
def test_page_args_are_checked(tmp_path, bad):
    out = simulate(tmp_path, run_args(page=bad))
    assert "args.page needs" in out["error"]
    assert out["calls"] == []


def test_failed_render_skips_publish_keeps_it_on(tmp_path):
    out = simulate(tmp_path, run_args(page=page(publish=True)), responses={"Page · refresh": [
        {"rendered": False, "published": False, "attempted": False, "error": "x"},
        {"rendered": True, "published": True, "attempted": True, "error": ""}]})
    assert out["error"] is None
    assert "Page · refresh: render failed (x)" in out["logs"]
    calls = refreshes(out)
    assert len(calls) > 1
    assert "Do not publish." not in calls[1]["prompt"] and PAGE_URL in calls[1]["prompt"]
    assert not any(m.startswith("Page · publishing off") for m in out["logs"])


def test_fix_records_follow_each_fix(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1, path=rv_path("task-1-r1.json")),
                                        "Task 1 · fix 1": fix(fixed=["A finding"]),
                                        "Task 1 · review 2": review("approve")})
    names = labels(out)
    i = names.index("Task 1 · fix 1")
    assert names[i:i + 3] == ["Task 1 · fix 1", "Task 1 · fix 1 · record", "Task 1 · review 2"]
    rec = prompt(out, "Task 1 · fix 1 · record")
    assert "--round 1" in rec
    assert "--review '%s'" % rv_path("task-1-r1.json") in rec
    assert '"fixed":["A finding"]' in rec
    assert "--report '%s/reports/task-1.md'" % RUN in rec


def test_unwritten_fix_records_fail_the_task(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1),
                                        "Task 1 · fix 1 · record": {"ok": False, "output": "x"}})
    t1 = out["result"]["tasks"][0]
    assert t1["state"] == "failed" and t1["note"] == "fix round 1 records not written"
    assert "Task 1 · review 2" not in labels(out)
    assert out["result"]["stopped_at"] == 1


def test_fixer_prompt_writes_no_records(tmp_path):
    out = simulate(tmp_path, responses={"Task 1 · review 1": review(m=1)})
    p = prompt(out, "Task 1 · fix 1")
    assert "-declined.md" not in p
    assert "## Fix round" not in p
