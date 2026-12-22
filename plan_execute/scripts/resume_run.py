#!/usr/bin/env python3
"""Restart a stopped plan run: record overrules and rulings, build the Workflow args.

  resume_run.py RUN_DIR overrule --task N --title T [--title T ...]
  resume_run.py RUN_DIR rule (--task N | --final) --title T --by orchestrator|user --ruling TEXT
                [--stands]
  resume_run.py RUN_DIR args [--settings JSON]
  resume_run.py RUN_DIR launched --run-id ID --script PATH

overrule: declines each titled finding of the task's latest review as `overruled by user` in
reviews/task-N-declined.md and reviews/final-declined.md; once no critical or high finding of
that review is left, records the task `done` (`--ruled`).
rule: records a ruling on a `### Question: T` of reports/task-N.md (or reports/final.md);
`--stands` also records a `question` task `done`.
args: prints the Workflow args as one JSON line (run.json without `settings`, plus the
settings, `skill_dir` and `done`); `--settings` stores the settings in run.json first.
launched: stores the Workflow run id and script path in run.json.

Exit 0 written · 1 refused: one line on stderr, nothing written.
"""
import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True   # no __pycache__ inside the skill folder
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import progress  # noqa: E402
import record_fix  # noqa: E402

OVERRULED = "overruled by user"
SETTING_KEYS = ("max_fix_rounds", "executor_effort", "review_effort", "final_review_effort",
                "claude_review_effort", "executor_model", "reviewer_model", "codex_model", "python", "page")
RE_REVIEW = re.compile(r"^task-(\d+)(?:-a(\d+))?-r(\d+)\.json$")


class Refused(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write("resume_run.py: error: %s\n" % message)
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    ap = Parser(prog="resume_run.py", description="Restart a stopped plan run.")
    ap.add_argument("run_dir", help="the run folder (holds run.json and progress.jsonl)")
    sub = ap.add_subparsers(dest="cmd", parser_class=Parser)
    sub.required = True
    o = sub.add_parser("overrule", help="overrule findings of a task's latest review")
    o.add_argument("--task", type=int, required=True)
    o.add_argument("--title", action="append", required=True)
    r = sub.add_parser("rule", help="record a ruling on a question")
    who = r.add_mutually_exclusive_group(required=True)
    who.add_argument("--task", type=int)
    who.add_argument("--final", action="store_true")
    r.add_argument("--title", required=True)
    r.add_argument("--by", required=True, choices=("orchestrator", "user"))
    r.add_argument("--ruling", required=True)
    r.add_argument("--stands", action="store_true",
                   help="a question task that stands as built: record it done")
    a = sub.add_parser("args", help="print the Workflow args")
    a.add_argument("--settings", help="JSON object of run settings to store")
    la = sub.add_parser("launched", help="store the Workflow run id and script")
    la.add_argument("--run-id", required=True)
    la.add_argument("--script", required=True)
    return ap


def read_run(run_dir: Path) -> dict:
    p = run_dir / "run.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        raise Refused("run.json not found: %s" % p)
    except ValueError:
        raise Refused("run.json is not valid JSON: %s" % p)
    if not isinstance(data, dict):
        raise Refused("run.json is not a JSON object: %s" % p)
    return data


def write_run(run_dir: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".run.json.", dir=str(run_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
        os.replace(tmp, run_dir / "run.json")
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def append_lines(path: Path, lines: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    sep = "\n" if old and not old.endswith("\n") else ""
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(sep + "".join(line + "\n" for line in lines))


def add_event(run_dir: Path, task: int, note: str) -> int:
    return progress.main([str(run_dir), "add", "--task", str(task), "--state", "done",
                          "--ruled", "--note", note])


def latest_review(run_dir: Path, n: int) -> Path:
    """The task's latest review file: the highest attempt, then the highest round."""
    best = None
    for f in (run_dir / "reviews").glob("task-%d-*.json" % n):
        m = RE_REVIEW.match(f.name)
        if not m or int(m.group(1)) != n or not f.is_file():
            continue
        key = (int(m.group(2) or 1), int(m.group(3)))
        if best is None or key > best[0]:
            best = (key, f)
    if best is None:
        raise Refused("no review of Task %d in %s" % (n, run_dir / "reviews"))
    return best[1]


def overruled_titles(path: Path, titles) -> set:
    """The titles that have a `· reason: overruled by user` line in the declined file."""
    if not path.is_file():
        return set()
    tail = " · reason: " + OVERRULED
    found = set()
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.rstrip()
        if ln.startswith("- ") and ln.endswith(tail):
            # The (severity, loc) group is always last; a title may itself hold " (".
            found.add(ln[2:-len(tail)].rpartition(" (")[0])
    return {t for t in titles if t in found}


def overrule(run_dir: Path, n: int, titles: list) -> int:
    try:
        review = progress.read_review(latest_review(run_dir, n))
    except progress.ProgressError as exc:
        raise Refused(str(exc))
    findings = [f for f in review.get("findings") or [] if isinstance(f, dict)]
    picked = []
    for t in titles:
        f = next((f for f in findings if f.get("title") == t), None)
        if f is None:
            raise Refused("no finding titled %r in the latest review of Task %d" % (t, n))
        picked.append((t, f))
    lines = [record_fix.declined_line(t, f, OVERRULED) for t, f in picked]
    reviews = run_dir / "reviews"
    task_declined = reviews / ("task-%d-declined.md" % n)
    append_lines(task_declined, lines)
    append_lines(reviews / "final-declined.md", lines)
    sev = lambda f: str(f.get("severity", "")).lower()  # noqa: E731
    blocking = [str(f.get("title")) for f in findings if sev(f) in ("critical", "high")]
    mediums = [str(f.get("title")) for f in findings if sev(f) == "medium"]
    done = overruled_titles(task_declined, blocking + mediums)
    left = [t for t in blocking if t not in done]
    if left:
        print("Task %d runs again · open: %s" % (n, ", ".join(left)))
        return 0
    m = len([t for t in mediums if t not in done])
    note = OVERRULED + (" · open: %d medium" % m if m else "")
    code = add_event(run_dir, n, note)
    if code == 0:
        print("Task %d done" % n)
    return code


def has_question(report: Path, title: str) -> bool:
    if not report.is_file():
        return False
    head = "### Question: " + title
    return any(ln.rstrip() == head for ln in report.read_text(encoding="utf-8").splitlines())


def rule(run_dir: Path, a) -> int:
    report = run_dir / "reports" / ("final.md" if a.final else "task-%d.md" % a.task)
    if not has_question(report, a.title):
        raise Refused("no `### Question: %s` in %s" % (a.title, report))
    if a.stands:
        if a.final:
            raise Refused("--stands needs --task")
        rows = {r["n"]: r for r in progress.summarize(run_dir)["tasks"]}
        state = (rows.get(a.task) or {}).get("state")
        if state != "question":
            raise Refused("--stands needs Task %d in state question, not %s" % (a.task, state))
    where = "final" if a.final else "Task %d" % a.task
    line = "- %s (question, %s) · reason: ruled by %s: %s" % (a.title, where, a.by, a.ruling)
    reviews = run_dir / "reviews"
    if not a.final:
        append_lines(reviews / ("task-%d-declined.md" % a.task), [line])
    append_lines(reviews / "final-declined.md", [line])
    if a.stands:
        return add_event(run_dir, a.task, "ruled: " + a.ruling)
    return 0


def check_settings(text: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise Refused("--settings is not valid JSON (%s)" % exc)
    if not isinstance(data, dict):
        raise Refused("--settings must be a JSON object")
    bad = [k for k in data if k not in SETTING_KEYS]
    if bad:
        raise Refused("unknown settings key %s; allowed: %s" % (", ".join(map(repr, bad)),
                                                                ", ".join(SETTING_KEYS)))
    return data


def args_cmd(run_dir: Path, settings_text) -> int:
    run = read_run(run_dir)
    if settings_text is not None:
        settings = check_settings(settings_text)
    else:
        settings = run.get("settings")
        if settings is None:
            raise Refused("no settings saved; pass --settings")
        if not isinstance(settings, dict):
            raise Refused("run.json settings is not a JSON object; pass --settings")
    done = [int(n) for n in progress.summarize(run_dir)["done"]]
    if settings_text is not None:
        run["settings"] = settings
        write_run(run_dir, run)
    out = {k: v for k, v in run.items() if k != "settings"}
    out.update(settings)
    out["skill_dir"] = str(HERE.parent)
    out["done"] = done
    print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    return 0


def launched(run_dir: Path, run_id: str, script: str) -> int:
    run = read_run(run_dir)
    run["workflow_run_id"] = run_id
    run["workflow_script"] = script
    write_run(run_dir, run)
    return 0


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    run_dir = Path(a.run_dir)
    try:
        if not run_dir.is_dir():
            raise Refused("run dir not found: %s" % run_dir)
        if a.cmd == "overrule":
            return overrule(run_dir, a.task, a.title)
        if a.cmd == "rule":
            return rule(run_dir, a)
        if a.cmd == "args":
            return args_cmd(run_dir, a.settings)
        return launched(run_dir, a.run_id, a.script)
    except Refused as exc:
        sys.stderr.write("resume_run.py: error: %s\n" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
