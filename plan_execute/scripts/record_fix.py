#!/usr/bin/env python3
"""Write a fix round's records from what the fixer returned.

  record_fix.py --report PATH --declined PATH --review REVIEW.json --round K --fix JSON

--fix is the fixer's result as JSON: {head, commits, fixed, declined: [{title, reason}],
tests, questions}; a missing list counts as []. Appends a `## Fix round K` section (with a
`### Question:` block per question) to --report and one line per declined finding to
--declined; each file is created when missing.

Exit 0 written, or already written (--report already ends with this exact section: prints
`already recorded` and touches neither file) · 1 bad --fix JSON or an unreadable review:
nothing written.
"""
import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True   # no __pycache__ inside the skill folder
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import progress  # noqa: E402


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write("record_fix.py: error: %s\n" % message)
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    p = Parser(prog="record_fix.py", description="Write a fix round's records.")
    p.add_argument("--report", required=True)
    p.add_argument("--declined", required=True)
    p.add_argument("--review", required=True)
    p.add_argument("--round", required=True, type=int)
    p.add_argument("--fix", required=True)
    return p


def as_list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def as_obj(x) -> dict:
    return x if isinstance(x, dict) else {"title": str(x)}


def declined_line(title: str, finding, reason: str) -> str:
    if finding is None:
        return "- %s (not in review) · reason: %s" % (title, reason)
    f = finding.get("file")
    line = finding.get("line_start")
    loc = "-" if f is None else (str(f) if line is None else "%s:%s" % (f, line))
    return "- %s (%s, %s) · reason: %s" % (title, finding.get("severity"), loc, reason)


def section_text(k: int, fix: dict, findings: list) -> str:
    declined = [as_obj(d) for d in as_list(fix.get("declined"))]
    questions = [as_obj(q) for q in as_list(fix.get("questions"))]
    fixed = [str(t) for t in as_list(fix.get("fixed"))]
    named = set(fixed) | {str(d.get("title", "")) for d in declined} | \
        {str(q.get("title", "")) for q in questions}
    out = ["", "## Fix round %d" % k, "**Head:** %s" % fix.get("head", "")]
    out += ["- commit: %s" % c for c in as_list(fix.get("commits"))]
    out += ["- fixed: %s" % t for t in fixed]
    out += ["- declined: %s · %s" % (d.get("title", ""), d.get("reason", "")) for d in declined]
    out += ["- question: %s" % q.get("title", "") for q in questions]
    out += ["- left: %s (%s)" % (f.get("title"), f.get("severity")) for f in findings
            if str(f.get("title")) not in named]
    out.append("- tests: %s" % fix.get("tests", ""))
    for q in questions:
        out += ["", "### Question: %s" % q.get("title", ""),
                '- task text: "%s"' % q.get("task_text", ""),
                "- gap: %s" % q.get("gap", ""),
                "- options: %s" % " | ".join(str(o) for o in as_list(q.get("options"))),
                "- recommend: %s" % q.get("recommend", "")]
    return "\n".join(out) + "\n"


def append(path: Path, text: str) -> None:
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    sep = "\n" if old and not old.endswith("\n") else ""
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(sep + text)


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    try:
        try:
            fix = json.loads(a.fix)
        except ValueError as exc:
            raise progress.ProgressError("--fix is not valid JSON (%s)" % exc)
        if not isinstance(fix, dict):
            raise progress.ProgressError("--fix must be a JSON object")
        review = progress.read_review(a.review)
    except progress.ProgressError as exc:
        sys.stderr.write("record_fix.py: error: %s\n" % exc)
        return 1
    findings = [f for f in review.get("findings") or [] if isinstance(f, dict)]
    report = Path(a.report)
    section = section_text(a.round, fix, findings)
    if report.is_file() and report.read_text(encoding="utf-8").endswith(section):
        print("already recorded")
        return 0
    lines = []
    for d in (as_obj(x) for x in as_list(fix.get("declined"))):
        title = str(d.get("title", ""))
        match = next((f for f in findings if f.get("title") == title), None)
        if match is None:
            sys.stderr.write("record_fix.py: declined title not in review: %s\n" % title)
        lines.append(declined_line(title, match, str(d.get("reason", ""))) + "\n")
    if lines:
        append(Path(a.declined), "".join(lines))
    append(report, section)
    print("recorded fix round %d" % a.round)
    return 0


if __name__ == "__main__":
    sys.exit(main())
