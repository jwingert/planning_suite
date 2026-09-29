#!/usr/bin/env python3
"""Render every plan in a folder with render_plan.py and print one line per plan.

Usage:
    render_all.py PLANS_DIR [OUT_DIR] [--rules]

Each plan X.md (not X.decisions.md, X.retro.md or X.roadmap.md) is written to OUT_DIR/X.html and OUT_DIR/X.json
(default OUT_DIR: a new temporary folder, printed first). Output lines: ``name · ok|crash · <n> tasks · <n> flags · <n> errors``
(a crash line carries the exception instead of the counts; its traceback is written to
OUT_DIR/X.crash.txt). ``--rules`` adds each plan's lint errors by rule, and a total by rule at
the end. Exit code: 1 when any plan crashed, else 0 (lint errors do not fail the run: a plan
without a Plan View carries ``no-plan-view``).
"""
import collections
import json
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True     # keep the skill folder free of __pycache__
sys.path.insert(0, HERE)
import render_plan  # noqa: E402

USAGE = "usage: render_all.py PLANS_DIR [OUT_DIR] [--rules]"
COMPANIONS = (".decisions.md", ".retro.md", ".roadmap.md")      # files beside a plan that are not plans


def render_one(md_path: str, out_dir: str):
    """Return (model, None) on success or (None, error string) on a crash."""
    stem = os.path.splitext(os.path.basename(md_path))[0]
    crash_path = os.path.join(out_dir, stem + ".crash.txt")
    try:
        m = render_plan.load(md_path)
        page = render_plan.render_html(m)
        data = render_plan.sidecar(m)
        with open(os.path.join(out_dir, stem + ".html"), "wb") as fh:
            fh.write(page.encode("utf-8", "replace"))
        with open(os.path.join(out_dir, stem + ".json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, ensure_ascii=True)
            fh.write("\n")
    except Exception as exc:  # report every crash, keep going
        with open(crash_path, "w", encoding="utf-8") as fh:
            fh.write(traceback.format_exc())
        return None, "%s: %s" % (type(exc).__name__, exc)
    if os.path.exists(crash_path):
        os.remove(crash_path)
    return m, None


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    show_rules = "--rules" in args
    args = [a for a in args if a != "--rules"]
    if not args or len(args) > 2 or any(a.startswith("-") for a in args):
        print(USAGE, file=sys.stderr)
        return 2
    plans_dir = args[0]
    if len(args) > 1:
        out_dir = args[1]
        os.makedirs(out_dir, exist_ok=True)
    else:
        out_dir = tempfile.mkdtemp(prefix="render_all_")
        print("out: %s" % out_dir)
    names = sorted(f for f in os.listdir(plans_dir) if f.endswith(".md") and not f.endswith(COMPANIONS))
    crashes = 0
    with_view = 0
    total = collections.Counter()
    for name in names:
        m, err = render_one(os.path.join(plans_dir, name), out_dir)
        if m is None:
            crashes += 1
            print("%s · crash · %s" % (name, err))
            continue
        with_view += bool(m.view.present)
        by_rule = collections.Counter(e.rule for e in m.errors)
        total.update(by_rule)
        line = "%s · ok · %d tasks · %d flags · %d errors" % (
            name, m.counts["tasks"], len(m.flags), len(m.errors))
        if show_rules and by_rule:
            line += " · " + ", ".join("%s %d" % (r, c) for r, c in sorted(by_rule.items()))
        print(line)
    print("%d plans · %d ok · %d crash · %d with a Plan View"
          % (len(names), len(names) - crashes, crashes, with_view))
    if show_rules:
        print("errors by rule: " + ", ".join("%s %d" % (r, c) for r, c in total.most_common()))
    return 1 if crashes else 0


if __name__ == "__main__":
    sys.exit(main())
