import json

from conftest import SKILL, run


def finding(title, severity, file=None, line_start=None):
    return {"severity": severity, "title": title, "body": "b", "file": file,
            "line_start": line_start, "line_end": line_start, "confidence": 0.5,
            "recommendation": "r"}


def run_dir_with(tmp_path, tasks=(1,)):
    d = tmp_path / "run"
    (d / "reviews").mkdir(parents=True)
    (d / "reports").mkdir()
    data = {"plan": "/p.md", "base": "d" * 40, "run_dir": str(d), "attempt": 1,
            "tasks": [{"n": n, "title": "T%d" % n, "depends": []} for n in tasks],
            "workflow_run_id": None, "workflow_script": None}
    (d / "run.json").write_text(json.dumps(data, indent=1) + "\n")
    return d


def write_review(d, name, findings):
    (d / "reviews" / name).write_text(json.dumps({"verdict": "needs-attention", "summary": "s",
                                                  "findings": findings}))


def events(d):
    p = d / "progress.jsonl"
    return [json.loads(ln) for ln in p.read_text().splitlines() if ln] if p.is_file() else []


def resume(d, *args):
    return run("resume_run.py", d, *args)


def test_overrule_records_both_files_then_done(tmp_path):
    d = run_dir_with(tmp_path)
    write_review(d, "task-1-r1.json", [finding("H", "high", "h.py", 4), finding("M", "medium", "m.py", 1)])
    res = resume(d, "overrule", "--task", 1, "--title", "H")
    assert res.returncode == 0, res.stderr
    line = "- H (high, h.py:4) · reason: overruled by user\n"
    assert (d / "reviews" / "task-1-declined.md").read_text().endswith(line)
    assert (d / "reviews" / "final-declined.md").read_text().endswith(line)
    last = events(d)[-1]
    assert last["state"] == "done" and last["ruled"] is True
    assert last["note"] == "overruled by user · open: 1 medium"
    assert "Task 1 done" in res.stdout


def test_overrule_leaves_a_task_with_another_high(tmp_path):
    d = run_dir_with(tmp_path)
    # The overruled title extends the open one, so a prefix match would count both.
    write_review(d, "task-1-r1.json", [finding("H", "high", "a.py", 1),
                                       finding("H (retry path)", "high", "a.py", 9)])
    res = resume(d, "overrule", "--task", 1, "--title", "H (retry path)")
    assert res.returncode == 0, res.stderr
    assert not [e for e in events(d) if e["state"] == "done"]
    assert "Task 1 runs again · open: H" in res.stdout


def test_overrule_refuses_an_unknown_title(tmp_path):
    d = run_dir_with(tmp_path)
    write_review(d, "task-1-r1.json", [finding("H", "high", "h.py", 4)])
    res = resume(d, "overrule", "--task", 1, "--title", "Nope")
    assert res.returncode == 1
    assert "Nope" in res.stderr
    assert not (d / "reviews" / "task-1-declined.md").exists()
    assert not (d / "reviews" / "final-declined.md").exists()
    assert events(d) == []


def test_overrule_reads_the_latest_attempt(tmp_path):
    d = run_dir_with(tmp_path)
    write_review(d, "task-1-r2.json", [finding("Old", "high", "o.py", 9)])
    write_review(d, "task-1-a2-r1.json", [finding("New", "high", "n.py", 7)])
    res = resume(d, "overrule", "--task", 1, "--title", "New")
    assert res.returncode == 0, res.stderr
    assert (d / "reviews" / "task-1-declined.md").read_text() == \
        "- New (high, n.py:7) · reason: overruled by user\n"
    assert events(d)[-1]["state"] == "done"


def question_task(tmp_path, state):
    d = run_dir_with(tmp_path)
    (d / "reports" / "task-1.md").write_text("# Task 1 · T1\n\n## Questions\n### Question: Q\n- gap: g\n")
    assert run("progress.py", d, "add", "--task", 1, "--state", state).returncode == 0
    return d


def test_rule_stands_marks_done(tmp_path):
    d = question_task(tmp_path, "question")
    res = resume(d, "rule", "--task", 1, "--title", "Q", "--by", "user", "--ruling", "as built",
                 "--stands")
    assert res.returncode == 0, res.stderr
    line = "- Q (question, Task 1) · reason: ruled by user: as built\n"
    assert (d / "reviews" / "task-1-declined.md").read_text() == line
    assert (d / "reviews" / "final-declined.md").read_text() == line
    last = events(d)[-1]
    assert last["state"] == "done" and last["ruled"] is True and last["note"] == "ruled: as built"


def test_rule_refuses_stands_on_a_failed_task(tmp_path):
    d = question_task(tmp_path, "failed")
    before = events(d)
    res = resume(d, "rule", "--task", 1, "--title", "Q", "--by", "user", "--ruling", "as built",
                 "--stands")
    assert res.returncode == 1
    assert len(res.stderr.strip().splitlines()) == 1
    assert not (d / "reviews" / "task-1-declined.md").exists()
    assert not (d / "reviews" / "final-declined.md").exists()
    assert events(d) == before


def test_args_saves_then_reuses_settings(tmp_path):
    d = run_dir_with(tmp_path, tasks=(1, 2))
    run("progress.py", d, "add", "--task", 1, "--state", "done", "--ruled")
    first = resume(d, "args", "--settings", '{"max_fix_rounds": 2, "executor_effort": "medium"}')
    assert first.returncode == 0, first.stderr
    again = resume(d, "args")
    assert again.returncode == 0, again.stderr
    a, b = json.loads(first.stdout), json.loads(again.stdout)
    assert a == b
    assert [t["n"] for t in a["tasks"]] == [1, 2]
    assert a["skill_dir"] == str(SKILL)
    assert a["done"] == [1]
    assert a["max_fix_rounds"] == 2 and a["executor_effort"] == "medium"
    assert "settings" not in a
    assert json.loads((d / "run.json").read_text())["settings"] == {
        "max_fix_rounds": 2, "executor_effort": "medium"}


def test_args_refuses_unknown_or_missing_settings(tmp_path):
    d = run_dir_with(tmp_path)
    before = (d / "run.json").read_text()
    res = resume(d, "args", "--settings", '{"foo": 1}')
    assert res.returncode == 1
    assert (d / "run.json").read_text() == before
    res = resume(d, "args")
    assert res.returncode == 1
    assert "no settings saved" in res.stderr


def test_launched_sets_run_id_and_script(tmp_path):
    d = run_dir_with(tmp_path)
    before = json.loads((d / "run.json").read_text())
    res = resume(d, "launched", "--run-id", "wf_x", "--script", "/s.js")
    assert res.returncode == 0, res.stderr
    after = json.loads((d / "run.json").read_text())
    assert after["workflow_run_id"] == "wf_x" and after["workflow_script"] == "/s.js"
    assert {k: v for k, v in after.items() if k not in ("workflow_run_id", "workflow_script")} == \
        {k: v for k, v in before.items() if k not in ("workflow_run_id", "workflow_script")}
    assert sorted(p.name for p in d.iterdir()) == ["reports", "reviews", "run.json"]
