#!/usr/bin/env python3
"""Test double for plan_artifact's render_plan.py: only `PLAN --lint [--repo-root R] [--base SHA]`
(the two options are accepted and ignored).

Errors: a Plan View without `### Asked` (asked-missing), a task without `**Done when:**`
(done-missing). Exit 1 when any error.
"""
import re
import sys


def main(argv):
    argv = list(argv)
    for flag in ("--repo-root", "--base"):
        if flag in argv:
            at = argv.index(flag)
            del argv[at:at + 2]
    if len(argv) != 2 or argv[1] != "--lint":
        sys.stderr.write("usage: render_plan.py PLAN --lint [--repo-root R] [--base SHA]\n")
        return 2
    text = open(argv[0], encoding="utf-8").read()
    errors = []
    if "## Plan View" in text and "### Asked" not in text:
        errors.append("asked-missing · Plan View has no ### Asked")
    parts = re.split(r"(?m)^(### Task (\d+)\b.*)$", text)
    for i in range(1, len(parts), 3):
        body = parts[i + 2]
        if "**Done when:**" not in body:
            errors.append("done-missing · Task %s has no **Done when:**" % parts[i + 1])
    print("ERRORS (%d)" % len(errors))
    for e in errors:
        print(e)
    print("")
    print("BODY FLAGS (0, informational)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
