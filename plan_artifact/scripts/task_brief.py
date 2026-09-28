#!/usr/bin/env python3
"""One task's text from an implementation plan, or the plan's task list.

Usage:
    task_brief.py PLAN N [--out FILE]      task N's text, byte for byte, to stdout or FILE
    task_brief.py PLAN --list [--json]     one line per task: N<TAB>title<TAB>depends ('-' when none);
                                           --json: [{"n", "title", "depends", "files": [{"kind", "path"}]}]

File kinds: create, modify, delete, test; also move (a ``Move:`` / ``Rename:`` line) and other (an
entry with no kind). Exit 0 on success; 2 when the plan has no task N or the arguments are wrong
(stderr says which).

A task's text runs from its column-0 ``#... Task N`` heading up to (not including) the next task
heading; lines starting with three backticks toggle a fence flag that hides headings inside it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True     # keep the skill folder free of __pycache__
sys.path.insert(0, HERE)
import plan_core as core  # noqa: E402

KIND_NAMES = {"C": "create", "M": "modify", "D": "delete", "T": "test", "R": "move"}


def _write(data: str, out: Optional[str]) -> None:
    raw = data.encode("utf-8", "surrogateescape")
    if out:
        with open(out, "wb") as fh:
            fh.write(raw)
    else:
        sys.stdout.buffer.write(raw)
        sys.stdout.flush()


def task_list(text: str, path: str, repo_root: Optional[str]) -> List[dict]:
    plan = core.parse_plan(text, path, None, repo_root)
    out = []
    for t in plan.tasks:
        files, seen = [], set()
        for f in t.files:
            item = (KIND_NAMES.get(f.kind, "other"), f.final or f.path)
            if item not in seen:
                seen.add(item)
                files.append({"kind": item[0], "path": item[1]})
        out.append({"n": t.n, "title": t.name, "depends": list(t.depends_on), "files": files})
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Print one task's text from a plan, or list the plan's tasks.")
    ap.add_argument("plan", help="the plan .md")
    ap.add_argument("n", nargs="?", help="task number")
    ap.add_argument("--out", help="write the task text here instead of stdout")
    ap.add_argument("--list", action="store_true", help="one line per task: N, title, depends")
    ap.add_argument("--json", action="store_true", help="with --list: a JSON array with each task's files")
    ap.add_argument("--repo-root", help="repository the plan changes, for file paths "
                                        "(default: the git root above PLAN)")
    args = ap.parse_args(argv)
    if args.list == (args.n is not None):
        ap.error("pass a task number N or --list")
    if args.json and not args.list:
        ap.error("--json goes with --list")
    if args.out and args.list:
        ap.error("--out goes with a task number")
    if args.n is not None and not re.fullmatch(r"[0-9]+", args.n):
        ap.error("task number must be digits: %r" % args.n)
    with open(args.plan, "rb") as fh:
        text = fh.read().decode("utf-8", "surrogateescape")

    if args.n is not None:
        brief = core.task_brief(text, args.n)
        if not brief:
            sys.stderr.write("no task %s in %s\n" % (args.n, args.plan))
            return 2
        _write(brief, args.out)
        return 0

    tasks = task_list(text, args.plan, args.repo_root or core.git_root(args.plan))
    if args.json:
        _write(json.dumps(tasks, ensure_ascii=False) + "\n", None)
    else:
        lines = ["%d\t%s\t%s\n" % (t["n"], t["title"].replace("\t", " "),
                                    ",".join(str(d) for d in t["depends"]) or "-") for t in tasks]
        _write("".join(lines), None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
