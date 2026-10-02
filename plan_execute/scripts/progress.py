#!/usr/bin/env python3
"""Append and read a plan run's progress file (<run_dir>/progress.jsonl).

  progress.py RUN_DIR add --task N|--run --state S [--commit SHA] [--verdict V]
                          [--findings-json REVIEW.json] [--round K] [--note TEXT]
                          [--base-from REPO] [--ruled] [--tests TEXT]
  progress.py RUN_DIR show              one row per task, latest state
  progress.py RUN_DIR done              done task numbers, space-separated
  progress.py RUN_DIR summary --json    run state + per-task latest state as JSON

One JSON object per line, appended, never rewritten. The latest event per task sets its
state; keys an event leaves out keep their earlier value. Unknown keys are ignored.

`add` with an unreadable --findings-json still appends the event (without counts, with a
`review_error` key) and then exits 1, except `--state done` without `--ruled`: that needs a
readable --findings-json, else it writes nothing and exits 1. `--base-from REPO` stores the task's base: the
earliest base recorded for the task while it is still an ancestor of HEAD, else HEAD of
REPO; the printed line ends `base <sha>`.
"""
import argparse
import datetime
import json
import subprocess
import sys
from pathlib import Path

TASK_STATES = ("queued", "running", "review", "fixing", "done", "failed", "blocked", "question", "skipped")
RUN_STATES = ("run_started", "final_review", "run_done", "run_stopped")
SEVERITIES = ("critical", "high", "medium", "low")
VERDICTS = ("approve", "needs-attention")
NOTE_WORDS = 12
SUMMARY_WORDS = 25
TESTS_WORDS = 12
PROGRESS_FILE = "progress.jsonl"


class ProgressError(Exception):
    pass


def now_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def progress_path(run_dir) -> Path:
    return Path(run_dir) / PROGRESS_FILE


def short_text(text: str, n: int) -> str:
    words = " ".join(str(text).split()).split(" ")
    if len(words) <= n:
        return " ".join(words)
    return " ".join(words[:n]) + " …"


def short_note(note: str) -> str:
    return short_text(note, NOTE_WORDS)


def review_counts(review: dict) -> dict:
    counts = {s: 0 for s in SEVERITIES}
    for f in review.get("findings") or []:
        sev = str((f or {}).get("severity", "")).lower() if isinstance(f, dict) else ""
        if sev in counts:
            counts[sev] += 1
    return counts


def read_review(path) -> dict:
    p = Path(path)
    if not p.is_file():
        raise ProgressError("review file not found: %s" % p)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ProgressError("review file is not valid JSON: %s (%s)" % (p, exc))
    if not isinstance(data, dict) or not isinstance(data.get("findings", []), list):
        raise ProgressError("review file has no findings list: %s" % p)
    return data


def append_event(run_dir, event: dict) -> dict:
    """Validate and append one event; returns the event as written."""
    task = event.get("task")
    state = event.get("state")
    if task is None:
        if state not in RUN_STATES:
            raise ProgressError("run state must be one of %s, got %r" % (" ".join(RUN_STATES), state))
    else:
        if not isinstance(task, int) or isinstance(task, bool) or task < 1:
            raise ProgressError("task must be a positive integer, got %r" % (task,))
        if state not in TASK_STATES:
            raise ProgressError("task state must be one of %s, got %r" % (" ".join(TASK_STATES), state))
    out = {"t": event.get("t") or now_utc(), "task": task, "state": state}
    for k, v in event.items():
        if k in out or v is None:
            continue
        out[k] = short_note(v) if k == "note" else v
    run = Path(run_dir)
    if not run.is_dir():
        raise ProgressError("run dir not found: %s" % run)
    line = (json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    with open(progress_path(run), "ab", buffering=0) as fh:
        fh.write(line)
    return out


def read_events(run_dir) -> list:
    p = progress_path(run_dir)
    if not p.is_file():
        return []
    events = []
    with open(p, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if isinstance(ev, dict) and "state" in ev:
                events.append(ev)
    return events


def task_base(events, n):
    """The first `base` recorded on an event of task n, or None."""
    for ev in events:
        b = ev.get("base")
        if ev.get("task") == n and isinstance(b, str) and b.strip():
            return b.strip()
    return None


def _git(repo, *args):
    proc = subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True, text=True)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def resolve_task_base(run_dir, n, repo) -> str:
    """Task n's base: its earliest recorded base while that is an ancestor of HEAD, else HEAD."""
    code, head, err = _git(repo, "rev-parse", "HEAD")
    if code != 0:
        raise ProgressError("cannot read HEAD of %s: %s" % (repo, err or "git failed"))
    old = task_base(read_events(run_dir), n)
    if old and _git(repo, "merge-base", "--is-ancestor", old, head)[0] == 0:
        return old
    return head


def load_run(run_dir) -> dict:
    p = Path(run_dir) / "run.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def summarize(run_dir) -> dict:
    events = read_events(run_dir)
    run_info = load_run(run_dir)
    order = [t.get("n") for t in run_info.get("tasks", []) if isinstance(t, dict)]
    titles = {t.get("n"): t.get("title", "") for t in run_info.get("tasks", []) if isinstance(t, dict)}
    tasks = {}
    run = {"state": None, "started": None, "base": None, "t": None, "note": None}
    for ev in events:
        task = ev.get("task")
        if task is None:
            if ev["state"] not in RUN_STATES:
                continue
            if ev["state"] == "run_started" and run["started"] is None:
                run["started"] = ev.get("t")
                run["base"] = ev.get("base")
            run["state"] = ev["state"]
            run["t"] = ev.get("t")
            run["note"] = ev.get("note")
            continue
        if not isinstance(task, int) or ev["state"] not in TASK_STATES:
            continue
        cur = tasks.setdefault(task, {"state": None, "commit": None, "verdict": None,
                                      "findings": None, "round": None, "note": None, "t": None,
                                      "summary": None, "tests": None})
        for k in cur:
            if k in ev and ev[k] is not None:
                cur[k] = ev[k]
        cur["state"] = ev["state"]
    for n in tasks:
        if n not in order:
            order.append(n)
    rows = []
    for n in order:
        cur = dict(tasks.get(n) or {"state": "queued", "commit": None, "verdict": None,
                                     "findings": None, "round": None, "note": None, "t": None,
                                     "summary": None, "tests": None})
        cur["n"] = n
        cur["title"] = titles.get(n, "")
        rows.append(cur)
    done = [r["n"] for r in rows if r["state"] == "done"]
    failed = [r["n"] for r in rows if r["state"] == "failed"]
    blocked = [r["n"] for r in rows if r["state"] == "blocked"]
    question = [r["n"] for r in rows if r["state"] == "question"]
    current = next((r["n"] for r in rows if r["state"] in ("running", "review", "fixing")), None)
    return {"run": run, "total": len(rows), "done": done, "failed": failed, "blocked": blocked,
            "question": question, "current": current, "tasks": rows}


def fmt_counts(f) -> str:
    if not isinstance(f, dict):
        return "-"
    return "/".join(str(f.get(s, 0)) for s in SEVERITIES)


def show_table(summary: dict) -> str:
    head = ("task", "state", "commit", "verdict", "c/h/m/l", "round", "note")
    rows = [head]
    for r in summary["tasks"]:
        rows.append((str(r["n"]), r["state"] or "-", r["commit"] or "-", r["verdict"] or "-",
                     fmt_counts(r["findings"]), "-" if r["round"] is None else str(r["round"]),
                     r["note"] or ""))
    widths = [max(len(row[i]) for row in rows) for i in range(len(head) - 1)]
    lines = ["  ".join(row[i].ljust(widths[i]) for i in range(len(head) - 1)) + "  " + row[-1]
             for row in rows]
    run = summary["run"]
    lines.append("")
    nq = len(summary["question"])
    lines.append("run: %s · %d of %d done%s%s%s" % (
        run["state"] or "not started", len(summary["done"]), summary["total"],
        " · %d failed" % len(summary["failed"]) if summary["failed"] else "",
        " · %d blocked" % len(summary["blocked"]) if summary["blocked"] else "",
        " · %d question%s" % (nq, "" if nq == 1 else "s") if nq else ""))
    return "\n".join(line.rstrip() for line in lines) + "\n"


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write("progress.py: error: %s\n" % message)
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    ap = Parser(description="Append to or read a plan run's progress.jsonl.")
    ap.add_argument("run_dir", help="the run folder (holds run.json and progress.jsonl)")
    sub = ap.add_subparsers(dest="cmd", parser_class=Parser)
    sub.required = True
    add = sub.add_parser("add", help="append one event")
    who = add.add_mutually_exclusive_group(required=True)
    who.add_argument("--task", type=int, help="task number")
    who.add_argument("--run", action="store_true", help="a run-level event")
    add.add_argument("--state", required=True,
                     help="task: %s; run: %s" % (" ".join(TASK_STATES), " ".join(RUN_STATES)))
    add.add_argument("--commit", help="short commit sha")
    add.add_argument("--verdict", choices=VERDICTS)
    add.add_argument("--findings-json", help="review JSON: stores its severity counts and verdict")
    add.add_argument("--round", type=int, help="fix round")
    add.add_argument("--note", help="at most %d words" % NOTE_WORDS)
    add.add_argument("--base-from", metavar="REPO",
                     help="store the task's base (earliest recorded, else HEAD of REPO) and print it")
    add.add_argument("--ruled", action="store_true", help="done without a new review: a ruling or an overrule")
    add.add_argument("--tests", help="the test result line")
    sub.add_parser("show", help="table of tasks, latest state")
    sub.add_parser("done", help="done task numbers")
    summ = sub.add_parser("summary", help="run summary")
    summ.add_argument("--json", action="store_true", required=True, help="print JSON")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "add":
            if args.state == "done" and not args.ruled:
                if not args.findings_json:
                    raise ProgressError("done needs --findings-json REVIEW.json or --ruled")
                try:
                    read_review(args.findings_json)
                except ProgressError as exc:
                    raise ProgressError("%s (done not recorded)" % exc)
            ev = {"task": None if args.run else args.task, "state": args.state}
            if args.commit:
                ev["commit"] = args.commit.strip()[:12]
            review_error = None
            if args.findings_json:
                try:
                    review = read_review(args.findings_json)
                except ProgressError as exc:
                    review_error = str(exc)
                    ev["review_error"] = short_note(review_error)
                else:
                    ev["findings"] = review_counts(review)
                    if review.get("verdict") in VERDICTS:
                        ev["verdict"] = review["verdict"]
                    if isinstance(review.get("summary"), str) and review["summary"].strip():
                        ev["summary"] = short_text(review["summary"], SUMMARY_WORDS)
            if args.ruled:
                ev["ruled"] = True
            if args.tests:
                ev["tests"] = short_text(args.tests, TESTS_WORDS)
            if args.base_from:
                if args.run:
                    raise ProgressError("--base-from needs --task")
                if not Path(args.run_dir).is_dir():
                    raise ProgressError("run dir not found: %s" % args.run_dir)
                ev["base"] = resolve_task_base(args.run_dir, args.task, args.base_from)
            if args.verdict:
                ev["verdict"] = args.verdict
            if args.round is not None:
                ev["round"] = args.round
            if args.note:
                if len(args.note.split()) > NOTE_WORDS:
                    sys.stderr.write("progress.py: note cut to %d words\n" % NOTE_WORDS)
                ev["note"] = args.note
            out = append_event(args.run_dir, ev)
            who = "run" if out["task"] is None else "task %d" % out["task"]
            bits = [who, out["state"]]
            if out.get("verdict"):
                bits.append(out["verdict"])
            if out.get("findings"):
                bits.append(fmt_counts(out["findings"]) + " (c/h/m/l)")
            if out.get("round") is not None:
                bits.append("round %d" % out["round"])
            if out.get("base"):
                bits.append("base %s" % out["base"])
            print(" · ".join(bits))
            if review_error:
                raise ProgressError("%s (the event was recorded without findings)" % review_error)
            return 0
        if not Path(args.run_dir).is_dir():
            raise ProgressError("run dir not found: %s" % args.run_dir)
        summary = summarize(args.run_dir)
        if args.cmd == "show":
            sys.stdout.write(show_table(summary))
        elif args.cmd == "done":
            print(" ".join(str(n) for n in summary["done"]))
        else:
            print(json.dumps(summary, indent=1, ensure_ascii=False))
        return 0
    except ProgressError as exc:
        sys.stderr.write("progress.py: error: %s\n" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
