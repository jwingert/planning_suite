#!/usr/bin/env python3
"""Test double for plan_artifact's task_brief.py.

  task_brief.py PLAN N [--out FILE]     task N's text; exit 2 if no task N
  task_brief.py PLAN --list [--json]    one line per task, or a JSON array
"""
import argparse
import json
import re
import sys

RE_TASK = re.compile(r"^#+[ \t]+Task[ \t]+(\d+)\b[:.]?[ \t]*(.*)$")
RE_FILE = re.compile(r"^- (Create|Modify|Delete|Test): `([^`]+)`")


def tasks_of(text):
    lines = text.split("\n")
    fence, cur, out = False, None, []
    for line in lines:
        if line.startswith("```"):
            fence = not fence
        if not fence:
            m = RE_TASK.match(line)
            if m:
                cur = {"n": int(m.group(1)), "title": m.group(2).strip(), "lines": []}
                out.append(cur)
            elif line.startswith("## "):
                cur = None
        if cur is not None:
            cur["lines"].append(line)
    for t in out:
        dep = next((ln for ln in t["lines"] if ln.startswith("**Depends on:**")), "")
        t["depends"] = [int(d) for d in re.findall(r"Task (\d+)", dep)]
        t["files"] = [{"kind": m.group(1).lower(), "path": m.group(2)}
                      for m in (RE_FILE.match(ln) for ln in t["lines"]) if m]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    ap.add_argument("n", nargs="?", type=int)
    ap.add_argument("--out")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    tasks = tasks_of(open(a.plan, encoding="utf-8").read())
    if a.list:
        if a.json:
            print(json.dumps([{k: t[k] for k in ("n", "title", "depends", "files")} for t in tasks]))
        else:
            for t in tasks:
                print("%d\t%s\t%s" % (t["n"], t["title"], ",".join(map(str, t["depends"])) or "-"))
        return 0
    hit = [t for t in tasks if t["n"] == a.n]
    if not hit:
        sys.stderr.write("no Task %s\n" % a.n)
        return 2
    lines = hit[0]["lines"]
    while lines and lines[-1] == "":
        lines = lines[:-1]
    text = "\n".join(lines) + "\n"
    if a.out:
        open(a.out, "w", encoding="utf-8").write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
