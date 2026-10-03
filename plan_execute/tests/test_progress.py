import json
import subprocess
import sys

import pytest

from conftest import SCRIPTS, SKILL, git, run
import progress


@pytest.fixture
def run_dir(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    tasks = [{"n": n, "title": "Task %d title" % n} for n in (1, 2, 3)]
    (d / "run.json").write_text(json.dumps({"tasks": tasks}))
    return d


def add(run_dir, *args):
    return run("progress.py", run_dir, "add", *args)


def lines(run_dir):
    return [json.loads(ln) for ln in (run_dir / "progress.jsonl").read_text().splitlines()]


def review_file(tmp_path, verdict="needs-attention", sev=("high", "low", "low")):
    p = tmp_path / "review.json"
    p.write_text(json.dumps({"verdict": verdict, "summary": "s", "next_steps": [],
                             "findings": [{"severity": s, "title": "t"} for s in sev]}))
    return p


def test_add_task_event_writes_one_json_line(run_dir):
    res = add(run_dir, "--task", "3", "--state", "review", "--commit", "abc1234", "--round", "1",
              "--note", "first review")
    assert res.returncode == 0, res.stderr
    ev = lines(run_dir)
    assert len(ev) == 1
    e = ev[0]
    assert e["task"] == 3 and e["state"] == "review" and e["commit"] == "abc1234"
    assert e["round"] == 1 and e["note"] == "first review"
    assert e["t"].endswith("Z") and len(e["t"]) == 20
    assert list(e)[:3] == ["t", "task", "state"]


def test_add_run_event(run_dir):
    res = add(run_dir, "--run", "--state", "run_done", "--note", "final approve")
    assert res.returncode == 0, res.stderr
    e = lines(run_dir)[0]
    assert e["task"] is None and e["state"] == "run_done"


@pytest.mark.parametrize("args", [
    ("--task", "1", "--state", "finished"),
    ("--task", "1", "--state", "run_done"),
    ("--run", "--state", "done"),
    ("--task", "0", "--state", "done"),
    ("--task", "1", "--run", "--state", "done"),
    ("--state", "done"),
    ("--task", "1", "--state", "done", "--verdict", "maybe"),
    ("--task", "1", "--state", "finished", "--findings-json", "/nonexistent/review.json"),
])
def test_invalid_events_exit_1_and_write_nothing(run_dir, args):
    res = add(run_dir, *args)
    assert res.returncode == 1
    assert not (run_dir / "progress.jsonl").exists()


def test_findings_json_stores_counts_and_verdict(run_dir, tmp_path):
    rv = review_file(tmp_path)
    res = add(run_dir, "--task", "2", "--state", "review", "--findings-json", rv)
    assert res.returncode == 0, res.stderr
    e = lines(run_dir)[0]
    assert e["verdict"] == "needs-attention"
    assert e["findings"] == {"critical": 0, "high": 1, "medium": 0, "low": 2}
    assert "0/1/0/2" in res.stdout


def test_explicit_verdict_overrides_review_file(run_dir, tmp_path):
    rv = review_file(tmp_path)
    assert add(run_dir, "--task", "2", "--state", "done", "--findings-json", rv,
               "--verdict", "approve").returncode == 0
    assert lines(run_dir)[0]["verdict"] == "approve"


def test_bad_review_file_still_records_the_event_then_exits_1(run_dir, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("not json")
    res = add(run_dir, "--task", "1", "--state", "done", "--ruled", "--commit", "abc1234",
              "--findings-json", bad, "--note", "open: 1 medium")
    assert res.returncode == 1
    assert "recorded without findings" in res.stderr
    res = add(run_dir, "--task", "2", "--state", "done", "--findings-json", tmp_path / "missing.json")
    assert res.returncode == 1
    ev = lines(run_dir)
    assert [(e["task"], e["state"]) for e in ev] == [(1, "done")]
    assert "findings" not in ev[0] and ev[0]["commit"] == "abc1234"
    assert ev[0]["note"] == "open: 1 medium"
    assert "not valid JSON" in ev[0]["review_error"]
    assert run("progress.py", run_dir, "done").stdout.strip() == "1"


def test_base_from_records_head_then_keeps_the_earliest_base(run_dir, repo):
    first = git(repo, "rev-parse", "HEAD")
    res = add(run_dir, "--task", "1", "--state", "running", "--base-from", repo)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip().endswith("base " + first)
    git(repo, "commit", "-q", "--allow-empty", "-m", "partial work")
    res = add(run_dir, "--task", "1", "--state", "running", "--base-from", repo)
    assert res.stdout.strip().endswith("base " + first)
    assert [e["base"] for e in lines(run_dir)] == [first, first]
    res = add(run_dir, "--task", "2", "--state", "running", "--base-from", repo)
    assert res.stdout.strip().endswith("base " + git(repo, "rev-parse", "HEAD"))


def test_base_from_drops_a_base_no_longer_on_the_branch(run_dir, repo):
    git(repo, "commit", "-q", "--allow-empty", "-m", "a")
    add(run_dir, "--task", "1", "--state", "running", "--base-from", repo)
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    git(repo, "commit", "-q", "--allow-empty", "-m", "b")
    res = add(run_dir, "--task", "1", "--state", "running", "--base-from", repo)
    assert res.stdout.strip().endswith("base " + git(repo, "rev-parse", "HEAD"))


def test_base_from_needs_a_task_and_a_repository(run_dir, tmp_path):
    assert add(run_dir, "--run", "--state", "run_started", "--base-from", tmp_path).returncode == 1
    assert add(run_dir, "--task", "1", "--state", "running",
               "--base-from", tmp_path / "nope").returncode == 1
    assert not (run_dir / "progress.jsonl").exists()


def test_note_is_cut_to_12_words(run_dir):
    note = " ".join("w%d" % i for i in range(20))
    res = add(run_dir, "--task", "1", "--state", "running", "--note", note)
    assert res.returncode == 0
    assert lines(run_dir)[0]["note"].split()[:12] == ["w%d" % i for i in range(12)]
    assert "w12" not in lines(run_dir)[0]["note"]
    assert "cut" in res.stderr


def test_missing_run_dir_exits_1(tmp_path):
    assert add(tmp_path / "none", "--task", "1", "--state", "done").returncode == 1
    assert run("progress.py", tmp_path / "none", "show").returncode == 1


def test_latest_event_wins_and_keys_carry_forward(run_dir, tmp_path):
    rv = review_file(tmp_path)
    add(run_dir, "--run", "--state", "run_started")
    add(run_dir, "--task", "1", "--state", "running")
    add(run_dir, "--task", "1", "--state", "review", "--commit", "abc1234", "--findings-json", rv)
    add(run_dir, "--task", "1", "--state", "done", "--ruled", "--round", "1", "--note", "open: 1 medium")
    add(run_dir, "--task", "2", "--state", "failed", "--note", "high left")
    add(run_dir, "--task", "3", "--state", "running")
    s = progress.summarize(run_dir)
    t1 = s["tasks"][0]
    assert t1["state"] == "done" and t1["commit"] == "abc1234" and t1["round"] == 1
    assert t1["verdict"] == "needs-attention" and t1["note"] == "open: 1 medium"
    assert s["done"] == [1] and s["failed"] == [2] and s["current"] == 3
    assert s["run"]["state"] == "run_started" and s["total"] == 3


def test_unknown_keys_and_bad_lines_are_ignored(run_dir):
    with open(run_dir / "progress.jsonl", "w") as fh:
        fh.write('{"t":"x","task":1,"state":"done","extra":{"a":1}}\n')
        fh.write("garbage line\n")
        fh.write('{"t":"x","task":2,"state":"nonsense"}\n')
    s = progress.summarize(run_dir)
    assert s["done"] == [1]
    assert s["tasks"][1]["state"] == "queued"


def test_show_lists_every_task_with_latest_state(run_dir):
    add(run_dir, "--task", "1", "--state", "done", "--ruled", "--commit", "abc1234")
    add(run_dir, "--task", "2", "--state", "fixing", "--round", "2")
    res = run("progress.py", run_dir, "show")
    assert res.returncode == 0
    rows = res.stdout.splitlines()
    assert rows[0].split() == ["task", "state", "commit", "verdict", "c/h/m/l", "round", "note"]
    assert rows[1].split()[:3] == ["1", "done", "abc1234"]
    assert rows[2].split()[:2] == ["2", "fixing"] and rows[2].split()[5] == "2"
    assert rows[3].split()[:2] == ["3", "queued"]
    assert "1 of 3 done" in res.stdout


def test_done_prints_done_numbers(run_dir):
    for n, st in ((1, "done"), (2, "failed"), (3, "done")):
        add(run_dir, "--task", str(n), "--state", st, *(("--ruled",) if st == "done" else ()))
    res = run("progress.py", run_dir, "done")
    assert res.returncode == 0
    assert res.stdout.strip() == "1 3"


def test_done_empty_when_nothing_done(run_dir):
    res = run("progress.py", run_dir, "done")
    assert res.returncode == 0 and res.stdout.strip() == ""


def test_summary_json(run_dir):
    add(run_dir, "--run", "--state", "run_started")
    add(run_dir, "--task", "1", "--state", "done", "--ruled")
    res = run("progress.py", run_dir, "summary", "--json")
    assert res.returncode == 0
    data = json.loads(res.stdout)
    assert set(data) == {"run", "total", "done", "failed", "blocked", "question", "current", "tasks"}
    assert data["done"] == [1] and data["total"] == 3
    assert data["tasks"][0]["title"] == "Task 1 title"
    assert run("progress.py", run_dir, "summary").returncode == 1


def test_question_state_is_recorded_and_summarized(run_dir):
    for args in (("--task", "1", "--state", "done", "--ruled"),
                 ("--task", "2", "--state", "question", "--note", "1 question · approve"),
                 ("--run", "--state", "run_stopped")):
        res = add(run_dir, *args)
        assert res.returncode == 0, res.stderr
    data = json.loads(run("progress.py", run_dir, "summary", "--json").stdout)
    assert data["question"] == [2]
    assert data["tasks"][1]["state"] == "question"
    res = run("progress.py", run_dir, "show")
    assert res.returncode == 0
    assert res.stdout.rstrip("\n").splitlines()[-1] == "run: run_stopped · 1 of 3 done · 1 question"


def test_concurrent_appends_stay_whole_lines(run_dir, tmp_path):
    script = tmp_path / "burst.py"
    script.write_text(
        "import sys\n"
        "sys.path.insert(0, %r)\n"
        "import progress\n"
        "for i in range(40):\n"
        "    progress.append_event(sys.argv[1], {'task': int(sys.argv[2]), 'state': 'running',"
        " 'note': 'x' * 300})\n" % str(SCRIPTS))
    procs = [subprocess.Popen([sys.executable, "-B", str(script), str(run_dir), str(k)])
             for k in range(1, 7)]
    for p in procs:
        assert p.wait() == 0
    ev = lines(run_dir)
    assert len(ev) == 240
    assert all(e["state"] == "running" for e in ev)


def test_done_needs_a_review_or_a_ruling(run_dir, tmp_path):
    res = add(run_dir, "--task", "1", "--state", "done")
    assert res.returncode == 1
    assert "done needs --findings-json REVIEW.json or --ruled" in res.stderr
    assert not (run_dir / "progress.jsonl").exists()
    res = add(run_dir, "--task", "1", "--state", "done", "--findings-json", tmp_path / "missing.json")
    assert res.returncode == 1
    assert "(done not recorded)" in res.stderr
    assert not (run_dir / "progress.jsonl").exists()
    res = add(run_dir, "--task", "1", "--state", "done", "--ruled")
    assert res.returncode == 0, res.stderr
    ev = lines(run_dir)
    assert len(ev) == 1 and ev[0]["state"] == "done" and ev[0]["ruled"] is True


def test_other_states_keep_the_review_error_event(run_dir, tmp_path):
    res = add(run_dir, "--task", "1", "--state", "review", "--findings-json", tmp_path / "missing.json")
    assert res.returncode == 1
    ev = lines(run_dir)
    assert len(ev) == 1 and ev[0]["state"] == "review"
    assert "review file not found" in ev[0]["review_error"]


def test_summary_and_tests_are_stored_short(run_dir, tmp_path):
    rv = tmp_path / "review.json"
    summary = " ".join("s%d" % i for i in range(40))
    rv.write_text(json.dumps({"verdict": "approve", "summary": summary, "findings": []}))
    tests = " ".join("t%d" % i for i in range(20))
    res = add(run_dir, "--task", "1", "--state", "done", "--findings-json", rv, "--tests", tests)
    assert res.returncode == 0, res.stderr
    e = lines(run_dir)[0]
    assert e["summary"] == " ".join("s%d" % i for i in range(25)) + " …"
    assert e["tests"] == " ".join("t%d" % i for i in range(12)) + " …"
    data = json.loads(run("progress.py", run_dir, "summary", "--json").stdout)
    row = data["tasks"][0]
    assert row["summary"] == e["summary"] and row["tests"] == e["tests"]
    assert data["tasks"][1]["summary"] is None and data["tasks"][1]["tests"] is None


def test_skill_restarts_use_resume_run():
    body = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    for needle in ("resume_run.py RUN_DIR overrule", "resume_run.py RUN_DIR rule",
                   "resume_run.py RUN_DIR args", "resume_run.py RUN_DIR launched"):
        assert needle in body, needle
    assert "--state done --note" not in body
