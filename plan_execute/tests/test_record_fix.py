import json

from conftest import run


def finding(title, severity, file=None, line_start=None):
    return {"severity": severity, "title": title, "body": "b", "file": file,
            "line_start": line_start, "line_end": line_start, "confidence": 0.5,
            "recommendation": "r"}


def review_file(tmp_path, findings):
    p = tmp_path / "task-1-r1.json"
    p.write_text(json.dumps({"verdict": "needs-attention", "summary": "s", "next_steps": [],
                             "findings": findings}))
    return p


Q = {"title": "Q", "task_text": "parse(s) returns a unit", "gap": "no rule for empty input",
     "options": ["leave out: empty stays unhandled", "add: raise ValueError"],
     "recommend": "leave out: no caller passes one"}


def record(tmp_path, review, fix, k=1):
    return run("record_fix.py", "--report", tmp_path / "report.md", "--declined",
               tmp_path / "declined.md", "--review", review, "--round", k,
               "--fix", fix if isinstance(fix, str) else json.dumps(fix))


def abc_review(tmp_path):
    return review_file(tmp_path, [finding("A", "high", "a.py", 3), finding("B", "medium", "b.py"),
                                  finding("C", "low")])


FIX = {"head": "c" * 40, "commits": ["ccccccc fix: A"], "fixed": ["A"],
       "declined": [{"title": "B", "reason": "task says so"}], "tests": "2 passed",
       "questions": [Q]}


def test_record_fix_writes_section_and_declined_lines(tmp_path):
    (tmp_path / "report.md").write_text("# Task 1 · One\n")
    res = record(tmp_path, abc_review(tmp_path), FIX)
    assert res.returncode == 0, res.stderr
    section = "\n".join([
        "",
        "## Fix round 1",
        "**Head:** " + "c" * 40,
        "- commit: ccccccc fix: A",
        "- fixed: A",
        "- declined: B · task says so",
        "- question: Q",
        "- left: C (low)",
        "- tests: 2 passed",
        "",
        "### Question: Q",
        '- task text: "parse(s) returns a unit"',
        "- gap: no rule for empty input",
        "- options: leave out: empty stays unhandled | add: raise ValueError",
        "- recommend: leave out: no caller passes one",
    ]) + "\n"
    assert (tmp_path / "report.md").read_text() == "# Task 1 · One\n" + section
    assert (tmp_path / "declined.md").read_text() == "- B (medium, b.py) · reason: task says so\n"


def test_record_fix_rerun_writes_nothing(tmp_path):
    review = abc_review(tmp_path)
    first = record(tmp_path, review, FIX)
    assert first.returncode == 0, first.stderr
    report = (tmp_path / "report.md").read_text()
    declined = (tmp_path / "declined.md").read_text()
    again = record(tmp_path, review, FIX)
    assert again.returncode == 0, again.stderr
    assert again.stdout.strip() == "already recorded"
    assert (tmp_path / "report.md").read_text() == report
    assert (tmp_path / "declined.md").read_text() == declined


def test_record_fix_refuses_bad_input(tmp_path):
    bad_json = record(tmp_path, abc_review(tmp_path), "{")
    assert bad_json.returncode == 1 and bad_json.stderr.strip()
    no_review = record(tmp_path, tmp_path / "missing.json", FIX)
    assert no_review.returncode == 1 and no_review.stderr.strip()
    assert not (tmp_path / "report.md").exists()
    assert not (tmp_path / "declined.md").exists()


def test_declined_title_not_in_review_is_kept(tmp_path):
    fix = {"head": "c" * 40, "commits": [], "fixed": [],
           "declined": [{"title": "Z", "reason": "out of scope"}], "tests": "2 passed"}
    res = record(tmp_path, abc_review(tmp_path), fix)
    assert res.returncode == 0, res.stderr
    assert (tmp_path / "declined.md").read_text() == "- Z (not in review) · reason: out of scope\n"
    assert "Z" in res.stderr
    report = (tmp_path / "report.md").read_text()
    assert "- declined: Z · out of scope\n" in report
    assert "- left: A (high)\n- left: B (medium)\n- left: C (low)\n" in report
