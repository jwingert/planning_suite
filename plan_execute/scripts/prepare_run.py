#!/usr/bin/env python3
"""Prepare (or resume) a run of an approved plan.

  prepare_run.py PLAN [--repo REPO] [--base SHA] [--carry-over] [--questions-to orchestrator|user]
                 [--json]

Lints the plan, creates the run folder under the repository's git common dir
(<git-common-dir>/plan_runs/<plan-stem>/), writes one brief per task, the plan context
(briefs/context.md: title, Goal, Global Constraints, the task list), run.json, and the first
progress event.

Resume (run.json exists, plan unchanged): keeps run.json, re-checks the reviewer, sets
`attempt` to 1 + the run's stops so far, and reports the done tasks.

Exit 0 ready · 1 lint errors, no ``- Test command: `…` `` line, or bad input · 2 the run
folder does not match: the plan changed since the run started, or the run belongs to another
worktree, branch or base.

--carry-over (plan changed): moves the old run folder to <stem>.<old sha8>, starts a new
run from the old base, and carries over each done task whose brief is unchanged, whose
commit is still on the branch and whose dependencies are carried over too. The first task
that runs again keeps its recorded base when it had not finished. run.json `settings` and
reviews/final-declined.md carry over too.

`**Needs:**` lines of the tasks still to run are printed under `needs (…):`, one per line.

--questions-to names who rules on the questions a run returns; the mode is stored as run.json
`questions_to` (default `orchestrator`). A resume without the flag keeps the stored mode; a
carry-over inherits it.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True   # no __pycache__ inside the skill folder
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import codex_review  # noqa: E402
import progress  # noqa: E402

EXIT_MISMATCH = 2
RE_TEST_CMD = re.compile(r"\bTest command\b\s*:?\s*(?:\*\*)?\s*:?\s*`([^`\n]+)`", re.I)
CONTEXT_SECTIONS = ("Global Constraints",)
TASKS_HEAD = "## Tasks in this plan"
GOAL_RULE = ("The Goal is delivered by all tasks together. Review this task against its brief; "
             "a `plan:` finding must name a gap that no listed task covers.")
QUESTIONS_TO = ("orchestrator", "user")
RE_NEEDS = re.compile(r"^\*\*Needs:\*\*[ \t]*(\S.*)$", re.M)
NEEDS_HEAD = "needs (ask the user to allow each before the launch):"


class RunError(Exception):
    pass


def plan_sha8(text: str) -> str:
    """sha256 of the plan after dropping `**View:**` lines and unticking checkboxes; 8 hex."""
    t = re.sub(r"(?m)^\*\*View:\*\*.*(?:\n|$)", "", text)
    t = re.sub(r"- \[[xX]\]", "- [ ]", t)
    return hashlib.sha256(t.encode("utf-8", "surrogateescape")).hexdigest()[:8]


def plan_artifact_scripts() -> Path:
    env = os.environ.get("PLAN_ARTIFACT_DIR")
    if env:
        cands = [Path(env).expanduser() / "scripts", Path(env).expanduser()]
    else:
        cands = [Path(__file__).resolve().parents[2] / "plan_artifact" / "scripts",
                 Path(os.path.abspath(__file__)).parents[2] / "plan_artifact" / "scripts"]
    for c in cands:
        if (c / "render_plan.py").is_file() and (c / "task_brief.py").is_file():
            return c
    raise RunError("plan_artifact scripts not found (looked in %s); install the plan_artifact "
                   "skill next to plan_execute or set PLAN_ARTIFACT_DIR"
                   % ", ".join(str(c) for c in cands))


def git(repo, *args, check=True) -> str:
    proc = subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise RunError("git %s failed: %s" % (" ".join(args), proc.stderr.strip() or proc.stdout.strip()))
    return proc.stdout.strip() if proc.returncode == 0 else ""


def repo_root(repo_arg) -> Path:
    start = Path(repo_arg).expanduser() if repo_arg else Path.cwd()
    if not start.is_dir():
        raise RunError("repo not found: %s" % start)
    top = git(start, "rev-parse", "--show-toplevel", check=False)
    if not top:
        raise RunError("not a git repository: %s" % start.resolve())
    return Path(top).resolve()


def common_dir(repo: Path) -> Path:
    out = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    if out:
        return Path(out)
    out = git(repo, "rev-parse", "--git-common-dir")
    p = Path(out)
    return p if p.is_absolute() else (repo / p).resolve()


def test_command(text: str):
    """The `Test command: `...`` line of the Global Constraints section, or None."""
    fence = in_sec = False
    for line in text.split("\n"):
        if line.startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        if line.startswith("## ") or line.startswith("# "):
            in_sec = line[3:].strip().lower() == "global constraints" if line.startswith("## ") else False
            continue
        if in_sec:
            m = RE_TEST_CMD.search(line)
            if m:
                return m.group(1).strip()
    return None


def run_script(script: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script)] + [str(a) for a in args],
                          capture_output=True, text=True)


def lint(scripts: Path, plan: Path, repo: Path, base: str) -> None:
    """The plan's lint against REPO at the run's base: a resumed run's tasks may already have
    deleted the paths its Modify / Delete lines name."""
    proc = run_script(scripts / "render_plan.py", plan, "--lint", "--repo-root", repo, "--base", base)
    if proc.returncode != 0:
        report = (proc.stdout + proc.stderr).rstrip()
        raise RunError("plan lint failed (render_plan.py --lint exit %d); fix the plan first:\n%s"
                       % (proc.returncode, report))


def list_tasks(scripts: Path, plan: Path) -> list:
    proc = run_script(scripts / "task_brief.py", plan, "--list", "--json")
    if proc.returncode != 0:
        raise RunError("task_brief.py --list failed: %s" % (proc.stderr.strip() or proc.stdout.strip()))
    try:
        tasks = json.loads(proc.stdout)
    except ValueError:
        raise RunError("task_brief.py --list --json printed no JSON")
    if not isinstance(tasks, list) or not tasks:
        raise RunError("the plan has no tasks")
    for t in tasks:
        if not isinstance(t, dict) or not isinstance(t.get("n"), int):
            raise RunError("task_brief.py --list --json gave a task without a number: %r" % (t,))
    return tasks


def write_briefs(scripts: Path, plan: Path, run_dir: Path, tasks: list) -> None:
    (run_dir / "briefs").mkdir(parents=True, exist_ok=True)
    for t in tasks:
        dest = run_dir / "briefs" / ("task-%d.md" % t["n"])
        proc = run_script(scripts / "task_brief.py", plan, t["n"], "--out", dest)
        if proc.returncode != 0 or not dest.is_file():
            raise RunError("task_brief.py could not extract Task %d: %s"
                           % (t["n"], proc.stderr.strip() or proc.stdout.strip()))


def needs_lines(run_dir: Path, tasks: list) -> list:
    """One `  Task N: <text>` line per `**Needs:**` line of the task briefs (fenced lines too:
    a brief is short, and a false line costs one question), under NEEDS_HEAD; [] when none."""
    rows = []
    for t in tasks:
        brief = run_dir / "briefs" / ("task-%d.md" % t["n"])
        text = brief.read_text(encoding="utf-8", errors="replace") if brief.is_file() else ""
        rows += ["  Task %d: %s" % (t["n"], m.strip()) for m in RE_NEEDS.findall(text)]
    return [NEEDS_HEAD] + rows if rows else []


def write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def now_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_ancestor(repo, rev, head="HEAD") -> bool:
    return subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", rev, head],
                          capture_output=True).returncode == 0


def current_branch(repo) -> str:
    return git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False) or "HEAD"


def dirty_paths(repo) -> list:
    """Repository-relative paths `git status --porcelain` lists (renames: the new path). Read
    with -z, so paths come unquoted; bytes that are not UTF-8 become replacement characters."""
    proc = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "-z",
                           "--untracked-files=all"], capture_output=True)
    paths = []
    entries = proc.stdout.split(b"\0") if proc.returncode == 0 else []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) > 3:
            paths.append(entry[3:].decode("utf-8", "replace"))
            if b"R" in entry[:2] or b"C" in entry[:2]:
                i += 1            # a rename or copy: `XY new\0old\0`; skip the old path
    return paths


def dirty_task_files(dirty: list, tasks: list) -> list:
    """The task Files paths that have uncommitted changes, in plan order."""
    dirty = set(dirty)
    hits = []
    for t in tasks:
        for f in t.get("files") or []:
            p = f.get("path") if isinstance(f, dict) else None
            if p and p in dirty and p not in hits:
                hits.append(p)
    return hits


DIRTY_SHOWN = 20              # uncommitted paths named in the refusal


def refuse_dirty(repo, tasks) -> None:
    """Refuse to start or resume on an uncommitted tree: every review would report it as a high
    finding (codex_review.py, prompts/reviewer.md step 1) and fail each task."""
    dirty = dirty_paths(repo)
    if not dirty:
        return
    shown = dirty[:DIRTY_SHOWN]
    more = len(dirty) - len(shown)
    hits = dirty_task_files(dirty, tasks)
    raise RunError(
        "%d uncommitted paths in %s; every review would report them as a high finding and fail "
        "each task. Commit them or set them aside, or run in a worktree.%s\n  %s%s"
        % (len(dirty), repo,
           " Task files among them: %s." % ", ".join(hits) if hits else "",
           "\n  ".join(shown), "\n  ... and %d more" % more if more else ""))


def reviewer_now():
    """(reviewer, companion or None, why)."""
    ok, why, comp = codex_review.check()
    return ("codex" if ok else "claude"), (str(comp) if ok else None), why


def attempt_of(run_dir) -> int:
    """1 + the number of times this run stopped."""
    return 1 + sum(1 for e in progress.read_events(run_dir)
                   if e.get("task") is None and e.get("state") == "run_stopped")


def int_depends(t: dict) -> list:
    return [d for d in (t.get("depends") or []) if isinstance(d, int)]


def tasks_section(tasks: list) -> str:
    """`## Tasks in this plan`: one line per task, then the rule that the tasks share the Goal."""
    rows = ["- Task %d · %s · depends on: %s" % (
        t["n"], t.get("title", ""), ", ".join("Task %d" % d for d in int_depends(t)) or "none")
        for t in tasks]
    return "\n".join([TASKS_HEAD] + rows + ["", GOAL_RULE]) + "\n"


def write_context(run_dir: Path, text: str, tasks: list) -> None:
    dest = run_dir / "briefs" / "context.md"
    dest.write_text(codex_review.plan_context(text, CONTEXT_SECTIONS) + "\n" + tasks_section(tasks),
                    encoding="utf-8")


def mismatch(message: str, run_dir: Path):
    sys.stderr.write("prepare_run.py: %s\nRun folder: %s\n" % (message, run_dir))
    raise SystemExit(EXIT_MISMATCH)


def check_place(old: dict, repo: Path, branch: str, run_dir: Path) -> None:
    """Exit 2 when the stored run belongs to another worktree or branch."""
    want_repo, want_branch = old.get("repo"), old.get("branch")
    if want_repo == str(repo) and want_branch == branch:
        return
    gone = "" if want_repo and Path(want_repo).is_dir() else " (that folder no longer exists)"
    mismatch("this run belongs to %s%s on branch %s; this is %s on branch %s.\nRun from the run's "
             "worktree (--repo %s), or rename the run folder to start a fresh run."
             % (want_repo, gone, want_branch, repo, branch, want_repo), run_dir)


def move_aside(run_dir: Path, sha8) -> Path:
    tag = sha8 or "old"
    dest = run_dir.with_name("%s.%s" % (run_dir.name, tag))
    k = 2
    while dest.exists():
        dest = run_dir.with_name("%s.%s-%d" % (run_dir.name, tag, k))
        k += 1
    run_dir.rename(dest)
    return dest


def copy_task_files(prev_dir: Path, run_dir: Path, n: int, reviews: bool) -> None:
    """Copy task n's report, declined file and (with reviews) its review files."""
    report = prev_dir / "reports" / ("task-%d.md" % n)
    if report.is_file():
        shutil.copy2(report, run_dir / "reports" / report.name)
    pattern = ("task-%d-*" % n) if reviews else ("task-%d-declined.md" % n)
    for f in sorted((prev_dir / "reviews").glob(pattern)):
        if f.is_file():
            shutil.copy2(f, run_dir / "reviews" / f.name)


def carry_over(prev_dir: Path, run_dir: Path, run: dict, repo: Path) -> list:
    """Record the earlier run's done tasks that stay valid as done in the new run."""
    rows = {r["n"]: r for r in progress.summarize(prev_dir)["tasks"]}
    events = progress.read_events(prev_dir)
    carried, again = [], []
    for t in run["tasks"]:
        n = t["n"]
        row = rows.get(n) or {}
        old_brief = prev_dir / "briefs" / ("task-%d.md" % n)
        same = old_brief.is_file() and old_brief.read_bytes() == Path(t["brief"]).read_bytes()
        commit = row.get("commit")
        if (row.get("state") == "done" and same and all(d in carried for d in t["depends"])
                and (not commit or is_ancestor(repo, commit))):
            copy_task_files(prev_dir, run_dir, n, reviews=True)
            progress.append_event(run_dir, {
                "task": n, "state": "done", "commit": commit, "verdict": row.get("verdict"),
                "findings": row.get("findings"), "round": row.get("round"),
                "summary": row.get("summary"), "tests": row.get("tests"),
                "note": "carried over" + (" · " + row["note"] if row.get("note") else "")})
            carried.append(n)
            continue
        if not again and row.get("state") not in (None, "queued", "done"):
            b = progress.task_base(events, n)
            if b and is_ancestor(repo, b):
                copy_task_files(prev_dir, run_dir, n, reviews=False)
                progress.append_event(run_dir, {"task": n, "state": "queued", "base": b,
                                                "note": "task base kept from the earlier run"})
        again.append(n)
    final_declined = prev_dir / "reviews" / "final-declined.md"
    if final_declined.is_file():
        shutil.copy2(final_declined, run_dir / "reviews" / final_declined.name)
    fmt = lambda ns: " ".join(str(n) for n in ns) or "none"  # noqa: E731
    return ["carried over: %s" % fmt(carried), "runs again: %s" % fmt(again),
            "earlier run: %s" % prev_dir]


def new_run(plan: Path, sha8: str, text: str, repo: Path, branch: str, base: str,
            run_dir: Path, tasks: list, reviewer: tuple, questions_to: str) -> dict:
    return {
        "plan": str(plan),
        "plan_sha8": sha8,
        "repo": str(repo),
        "branch": branch,
        "base": base,
        "run_dir": str(run_dir),
        "test_command": test_command(text),
        "reviewer": reviewer[0],
        "companion": reviewer[1],
        "questions_to": questions_to,
        "tasks": [{
            "n": t["n"],
            "title": t.get("title", ""),
            "depends": int_depends(t),
            "brief": str(run_dir / "briefs" / ("task-%d.md" % t["n"])),
            "report": str(run_dir / "reports" / ("task-%d.md" % t["n"])),
            "reviews": str(run_dir / "reviews") + os.sep,
        } for t in tasks],
        "attempt": 1,
        "created": now_utc(),
        "workflow_run_id": None,
        "workflow_script": None,
    }


def prepare(plan_arg, repo_arg=None, base_arg=None, carry=False, questions_to=None):
    """Returns (run_json, info_lines). Raises RunError, or SystemExit(2) on a mismatch."""
    if questions_to is not None and questions_to not in QUESTIONS_TO:
        raise RunError("questions_to must be orchestrator or user, got %r" % questions_to)
    plan = Path(plan_arg).expanduser().resolve()
    if not plan.is_file():
        raise RunError("plan not found: %s" % plan)
    text = plan.read_text(encoding="utf-8", errors="surrogateescape")
    sha8 = plan_sha8(text)
    repo = repo_root(repo_arg)
    base = git(repo, "rev-parse", "--verify", "--quiet", (base_arg or "HEAD") + "^{commit}", check=False)
    if not base:
        raise RunError("base %r is not a commit in %s" % (base_arg or "HEAD", repo))
    scripts = plan_artifact_scripts()
    branch = current_branch(repo)
    run_dir = common_dir(repo) / "plan_runs" / plan.stem
    run_file = run_dir / "run.json"

    old = None
    if run_file.is_file():
        try:
            old = json.loads(run_file.read_text(encoding="utf-8"))
        except ValueError:
            raise RunError("run.json is not valid JSON: %s" % run_file)
        check_place(old, repo, branch, run_dir)
        if old.get("plan_sha8") != sha8 and not carry:
            mismatch("the plan changed since this run started (run %s, plan now %s).\nAsk the "
                     "user: restore the plan, or continue with --carry-over (done tasks whose "
                     "brief is unchanged carry over; the rest run again from the old base)."
                     % (old.get("plan_sha8"), sha8), run_dir)
        if old.get("plan_sha8") == sha8 and base_arg and base != old.get("base"):
            mismatch("this run started from base %s; --base resolves to %s. Leave out --base to "
                     "resume, or rename the run folder to start a fresh run."
                     % (old.get("base"), base), run_dir)
    # a resumed or carried-over run keeps its base unless --base is given
    lint(scripts, plan, repo, (old or {}).get("base") if old is not None and not base_arg else base)
    if test_command(text) is None:
        raise RunError("the plan has no ``- Test command: `…` `` line in its Global Constraints; "
                       "add one with plan_artifact (its lint requires it), then retry")
    tasks = list_tasks(scripts, plan)
    refuse_dirty(repo, tasks)

    info = []
    stored = (old or {}).get("questions_to")
    stored = stored if stored in QUESTIONS_TO else None
    mode = questions_to or stored or "orchestrator"
    if old is not None and old.get("plan_sha8") == sha8:
        run = old
        for sub in ("briefs", "reports", "reviews"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)
        write_briefs(scripts, plan, run_dir, [{"n": t["n"]} for t in run.get("tasks", [])])
        write_context(run_dir, text, tasks)
        changed = False
        reviewer, companion, why = reviewer_now()
        if (reviewer, companion) != (run.get("reviewer"), run.get("companion")):
            info.append("reviewer: %s (was %s)" % (reviewer, run.get("reviewer")))
            run["reviewer"], run["companion"] = reviewer, companion
            changed = True
        if reviewer == "claude":
            info.append("reviewer: claude (Codex %s)" % why)
        if "questions_to" not in run or run["questions_to"] != mode:
            info.append("questions to: %s (was %s)"
                        % (mode, run["questions_to"] if "questions_to" in run else "unset"))
            run["questions_to"] = mode
            changed = True
        attempt = attempt_of(run_dir)
        if run.get("attempt") != attempt:
            run["attempt"] = attempt
            changed = True
        if changed:
            write_json(run_file, run)
        info.append("resumed run · plan unchanged (%s) · attempt %d" % (sha8, attempt))
    else:
        prev = None
        if old is not None:
            if not base_arg:
                base = old.get("base") or ""
            if not base or not is_ancestor(repo, base):
                raise RunError("the earlier run's base %s is not an ancestor of HEAD; rename %s "
                               "and start a fresh run" % (base or "?", run_dir))
            prev = move_aside(run_dir, old.get("plan_sha8"))
        for sub in ("briefs", "reports", "reviews"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)
        write_briefs(scripts, plan, run_dir, tasks)
        write_context(run_dir, text, tasks)
        reviewer = reviewer_now()
        run = new_run(plan, sha8, text, repo, branch, base, run_dir, tasks, reviewer, mode)
        if prev and isinstance(old.get("settings"), dict):
            run["settings"] = old["settings"]
        write_json(run_file, run)
        progress.append_event(run_dir, {
            "task": None, "state": "run_started", "base": run["base"],
            "note": "%d tasks · reviewer %s%s" % (
                len(run["tasks"]), run["reviewer"],
                " · continues run %s" % old.get("plan_sha8") if prev else "")})
        if prev:
            info += carry_over(prev, run_dir, run, repo)
        if reviewer[0] == "claude":
            info.append("reviewer: claude (Codex %s)" % reviewer[2])

    events = progress.read_events(run_dir)
    if not any(e.get("task") is None and e.get("state") == "run_started" for e in events):
        progress.append_event(run_dir, {
            "task": None, "state": "run_started", "base": run["base"],
            "note": "%d tasks · reviewer %s" % (len(run["tasks"]), run["reviewer"])})
    else:
        progress.progress_path(run_dir).touch()
    summ = progress.summarize(run_dir)
    if summ["done"]:
        info.append("done: %s" % " ".join(str(n) for n in summ["done"]))
    if summ["failed"] or summ["blocked"]:
        info.append("failed/blocked: %s" % " ".join(str(n) for n in summ["failed"] + summ["blocked"]))
    if summ["question"]:
        info.append("question: %s" % " ".join(str(n) for n in summ["question"]))

    if branch in ("main", "master"):
        info.append("warning: on %s; run here only with the user's consent" % branch)
    info += needs_lines(run_dir, [t for t in run["tasks"] if t["n"] not in summ["done"]])

    summary = "%d tasks · %d done · reviewer %s · branch %s · base %s · questions to %s · test: %s" % (
        len(run["tasks"]), len(summ["done"]), run["reviewer"], run["branch"], run["base"][:7],
        run["questions_to"], run["test_command"] or "none")
    return run, [str(run_dir), summary] + info


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        sys.stderr.write("prepare_run.py: error: %s\n" % message)
        sys.exit(1)


def main(argv=None) -> int:
    ap = Parser(description="Prepare or resume a run of an approved plan.")
    ap.add_argument("plan", help="the plan .md")
    ap.add_argument("--repo", help="repository to change (default: git root of the cwd)")
    ap.add_argument("--base", help="commit the run starts from (default: HEAD)")
    ap.add_argument("--carry-over", action="store_true",
                    help="the plan changed: start a new run from the old base, keeping done tasks "
                         "whose brief is unchanged")
    ap.add_argument("--questions-to", choices=QUESTIONS_TO,
                    help="who rules on the run's questions (default: the run's mode, else orchestrator)")
    ap.add_argument("--json", action="store_true", help="print run.json (other lines go to stderr)")
    args = ap.parse_args(argv)
    try:
        run, lines = prepare(args.plan, args.repo, args.base, args.carry_over,
                            args.questions_to)
    except RunError as exc:
        sys.stderr.write("prepare_run.py: error: %s\n" % exc)
        return 1
    except (progress.ProgressError, OSError) as exc:
        sys.stderr.write("prepare_run.py: error: %s\n" % exc)
        return 1
    except SystemExit as exc:
        return int(exc.code or 0)
    if args.json:
        sys.stderr.write("\n".join(lines) + "\n")
        print(json.dumps(run, indent=1, ensure_ascii=False))
    else:
        print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
