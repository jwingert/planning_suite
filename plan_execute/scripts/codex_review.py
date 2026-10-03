#!/usr/bin/env python3
"""Run a Codex adversarial review of a task (or the whole branch) and save its JSON.

  codex_review.py --check
      prints `ready` or `unavailable: <why>`; exit 0 / 1
  codex_review.py --repo REPO --base SHA --out OUT.json (--brief BRIEF | --plan PLAN)
                  [--context FILE] [--declined FILE] [--model M] [--effort E] [--timeout SECONDS]
      exit 0 with a verdict (OUT.json written, and the companion's whole payload beside it as
      <OUT stem>.codex.json); exit 3 when Codex returned no parseable result or timed out (the
      caller falls back to the Claude reviewer; the raw output goes to OUT.json.raw.txt)
  codex_review.py --gaps --repo REPO --plan PLAN --checklist FILE --out OUT.json [--decisions FILE] [--model M] [--timeout SECONDS]
      a read-only check of a plan before anyone implements it: exit 0 with the gaps in OUT.json,
      3 when Codex gave no parseable answer or timed out, 1 for a missing file, 2 for bad flags.

Companion: env CODEX_COMPANION, else the newest
<config>/plugins/cache/openai-codex/codex/*/scripts/codex-companion.mjs, where <config> is
$CLAUDE_CONFIG_DIR when set and holds one, else ~/.claude.
Model and reasoning effort come from ~/.codex/config.toml unless --model / --effort is given.
--effort goes to a companion whose review command declares it. Upstream 1.0.6 does not (it would
pass the flag on as focus text): there the review runs without the flag when the top-level
`model_reasoning_effort` of $CODEX_HOME/config.toml (default ~/.codex) is that effort and no
top-level `profile` is set; otherwise exit 3 before Codex runs.
--context FILE: plan text that binds every task (Goal, Global Constraints, the task list), put
before the task text. Timeout: --timeout, else env CODEX_REVIEW_TIMEOUT, else 20 min; on a timeout or a
signal the companion's whole process group is killed.
Private broker: each review and gap check runs the companion with CLAUDE_PLUGIN_DATA set to a new
plan-codex-* folder in the temp dir and PLAN_SUITE_CODEX_OWNER=pid:start:folder, so the plugin
starts a broker only that run uses. Afterwards (result, no result, timeout or signal) every
process carrying that marker, and every descendant, gets SIGTERM, then SIGKILL after 5 s (a
survivor is reported), and the folder goes. Every review, gap check and check() first stops the
trees of runs whose codex_review.py has exited. Without /proc the review runs as before, with a
warning.
MCP servers off: the folder's bin/codex, first on the companion's PATH, runs the real codex with
-c features.plugins=false and -c mcp_servers.<name>.enabled=false for every server
`codex mcp list --json` names (10 s limit each listing); a name with characters other than
letters, digits, _ and - gets no flag. A failed listing, a server still enabled afterwards, or no
codex on PATH only warns; the review runs either way.
The focus asks Codex for a numbered checklist with severities: spec, listed tests and whether
they assert what their items state, callers, named inputs, scope, written conventions,
quality and docs with a concrete cost (plus Review Focus and task interfaces for --plan, whose
focus carries the plan's Goal, Global Constraints, Review Focus and every task section). It
tells Codex not to run the test command (its read-only sandbox cannot; the implementer and
fixer run it).
Uncommitted changes: `git status --porcelain` in REPO runs before Codex (15 s limit). When it
prints lines, the focus tells Codex to ignore them, and a parsed result gains one high finding
"uncommitted changes at review" with verdict needs-attention; the finding is added whatever
the declined file says. A failed git status only warns; with no parseable result the exit is 3
as always.
"""
import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import List, NamedTuple, Optional

SEVERITIES = ("critical", "high", "medium", "low")
VERDICTS = ("approve", "needs-attention")
FINDING_KEYS = ("severity", "title", "body", "file", "line_start", "line_end", "confidence",
                "recommendation")
TEXT_LIMIT = 60000            # characters of task / plan text in the focus
FOCUS_BYTES = 120000          # one argv string must stay under the kernel's 128 KiB limit
REVIEW_TIMEOUT = 20 * 60      # seconds; env CODEX_REVIEW_TIMEOUT overrides
CODEX_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")
SETUP_TIMEOUT = 120
EXIT_NO_RESULT = 3
OWNER_ENV = "PLAN_SUITE_CODEX_OWNER"   # pid:start:folder of the run that owns a process
PRIVATE_PREFIX = "plan-codex-"         # a run's private CLAUDE_PLUGIN_DATA folder in the temp dir
SESSION_PREFIX = "cxc-"                # a broker's session folder in the temp dir
STOP_WAIT = 5.0               # seconds between SIGTERM and SIGKILL
KILL_WAIT = 1.0               # seconds to wait after SIGKILL
PROC = Path("/proc")          # read at call time (tests replace it)
MCP_LIST_TIMEOUT = 10         # seconds for one `codex mcp list --json`
SAFE_SERVER = re.compile(r"[A-Za-z0-9_-]+\Z")   # server names codex accepts in a -c key

def _frame(what: str, extra: str = "", tail: str = "") -> str:
    """The review focus head for a task or the plan; `{base}` is filled in by build_focus."""
    return (
        "Review the commits since {base} as the implementation of the %(w)s below. "
        "The plan's design is settled. This review checks conformance as well as risk: every "
        "checklist item below is a material finding here, even where it is not a production "
        "risk. Taste stays out: a point with no concrete cost is not a finding, apart from the "
        "lows in items 8 and 9; every quality or docs finding names its concrete cost. Also "
        "report failure in real use (data loss, partial failure, races, timeouts), simple "
        "first: critical when data is lost or corrupted or a result is silently wrong; low "
        "when the failure is loud (it raises or refuses and leaves nothing wrong recorded) "
        "and needs no repair, a rerun succeeding once the cause is gone, unless the %(w)s "
        "names it; otherwise medium. Prefer a design that avoids a hazard over machinery "
        "that handles it. Severity follows consequence: a wrong state that the next render, "
        "refresh or rerun replaces by itself, with nothing lost or recorded wrong, is low.\n"
        "Checklist (severity when it fails):\n"
        "1. Spec: every Do step, exact value (names, numbers, strings, paths, messages, "
        "signatures), Interface and Done-when check is present and exact. high; critical when "
        "the core requirement is unmet.\n"
        "2. Tests exist under their listed names. high when missing.\n"
        "3. Tests assert what their listed items state. Weak: asserts only that nothing raises, "
        "asserts on mocks or on the code's own output, skipped or xfail, a fixture that makes it "
        "pass trivially. The listed tests are the approved gate: do not construct wrong "
        "implementations to attack a test, and do not ask for tests the %(w)s does not list. "
        "high when a listed test does not assert what its item states; medium when weaker than "
        "specified. Title these `test: ...`.\n"
        "4. Callers outside the diff: search the repo (read-only git grep / rg) for callers of "
        "every changed signature, return value or behaviour. high when a caller breaks.\n"
        "5. Inputs the %(w)s names (edge cases, errors, empty input): trace each through the "
        "code. medium when mishandled.\n"
        "6. Scope: a change the %(w)s does not ask for (a file outside its Files list, behaviour "
        "it does not require, a lock, retry, rollback or fallback it does not name). "
        "medium.\n"
        "7. Conventions: a broken written rule of the repository (AGENTS.md / CLAUDE.md, e.g. "
        "agent-edit comment tags, snake_case) or of the plan's Global Constraints. medium.\n"
        "8. Quality, only with a concrete cost: re-implements a helper the repository already "
        "has, swallows or silences an error. medium; no cost beyond that (dead code, needless "
        "complexity) = low.\n"
        "9. Comments and docs: a wrong or stale comment, docstring or doc. medium; a missing "
        "docstring or wording = low. A docs change is checked against the code it documents.\n"
        "10. Performance only where the %(w)s text or Review Focus names a size or time.\n"
        "%(extra)s"
        "Report a defect in the %(w)s text itself as a finding whose title starts `plan:`.%(tail)s"
    ) % {"w": what, "extra": extra, "tail": tail}


TASK_FRAME = _frame("task", tail=(
    " The Goal is delivered by all tasks together. Review this task against its brief; a `plan:` "
    "finding must name a gap that no listed task covers."))
PLAN_FRAME = _frame("plan", extra=(
    "11. Review Focus: each line's input is handled (medium when not, as a named input "
    "mishandled) and pinned by a test (high when no test pins it, as a listed test missing).\n"
    "12. Interfaces between tasks match: what one task provides (names, signatures, return "
    "shapes, files) is what a later task uses. high when they differ, as a caller broken.\n"))
DIRTY_RULE = ("The working tree has uncommitted changes: review only the committed code since "
              "{base} and ignore them; they are reported separately.")
DIRTY_TITLE = "uncommitted changes at review"
DIRTY_LINES = 20              # porcelain lines quoted in the uncommitted-changes finding
DIRTY_ADVICE = ("commit by path what the task needs; never delete a file this run did not "
                "create; the review covers committed code only")
GIT_STATUS_TIMEOUT = 15       # seconds; with --timeout 480 the script stays under 600 s
SANDBOX_RULE = ("Your sandbox is read-only: a test that fails only because it cannot write "
                "(caches, capture temp files) is not a finding.")
TEST_RULE = ("Do not run the test command: the implementer runs it, the workflow runs it once "
             "after fix rounds, and your sandbox cannot write its temp or cache files. Judge "
             "tests by reading; a small read-only probe that confirms a suspected bug is fine.")
DECLINED_HEAD = ("Findings the implementer declined, with reasons. Raise one again only if its "
                 "reason is wrong, and say why:")
CONTEXT_HEAD = ("Plan context. Its Goal and Global Constraints bind every task; a failure they "
                "list as pre-existing is not a finding:")
CONTEXT_LIMIT = 20000         # characters of plan context in the focus
GAP_KINDS = ("reading", "decision")
GAP_KEYS = ("kind", "title", "task", "task_text", "gap", "options", "recommend")
GAPS_FRAME = ("Check the plan below before anyone implements it. Read the code it names in this "
              "repository; change nothing and do not run the test command. A gap is a place where "
              "an implementer following one task's text would have to guess, or would need "
              "behavior the plan does not state. Use the checklist, report each gap once in the "
              "output format, and answer with nothing else.")


class ReviewError(Exception):
    pass


def _version_key(name: str):
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"[.\-+]", name))


def find_companion():
    """Path of codex-companion.mjs, or None."""
    env = os.environ.get("CODEX_COMPANION")
    if env:
        return Path(env).expanduser()
    tail = Path("plugins/cache/openai-codex/codex")
    homes = [os.environ.get("CLAUDE_CONFIG_DIR"), "~/.claude"]
    for home in filter(None, homes):
        root = Path(home).expanduser() / tail
        if not root.is_dir():
            continue
        found = [d / "scripts" / "codex-companion.mjs" for d in root.iterdir() if d.is_dir()]
        found = [p for p in found if p.is_file()]
        if found:
            return max(found, key=lambda p: _version_key(p.parent.parent.name))
    return None


def companion_takes_effort(comp) -> bool:
    """True when the companion's review command declares `effort` among its value options."""
    text = Path(comp).read_text(encoding="utf-8", errors="replace")
    start = text.find("async function handleReviewCommand")
    if start < 0:
        return False
    at = text.find("valueOptions:", start)
    if at < 0:
        return False
    return '"effort"' in text[at:text.find("\n", at)]


def configured_effort():
    """The top-level `model_reasoning_effort` of $CODEX_HOME/config.toml (default ~/.codex); None when
    unset or unreadable, or when a top-level `profile` may override it."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        text = (home / "config.toml").read_text(encoding="utf-8")
    except OSError:
        return None
    effort = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            break
        if re.match(r"profile\s*=", line):
            return None
        m = re.match(r'model_reasoning_effort\s*=\s*"([a-z]+)"\s*(#.*)?$', line)
        if m:
            effort = m.group(1)
    return effort


def node_bin():
    return shutil.which("node")


def check():
    """(ok, message, companion_path_or_None). Stops the trees of exited earlier runs first.
    Setup runs on a private broker (with /proc; without it, on the inherited environment, as
    reviews do), so a busy shared broker does not make Codex unavailable."""
    sweep_stale()
    comp = find_companion()
    if comp is None:
        return False, "unavailable: Codex plugin not installed (no codex-companion.mjs)", None
    if not comp.is_file():
        return False, "unavailable: companion not found at %s" % comp, None
    node = node_bin()
    if not node:
        return False, "unavailable: node not found on PATH", comp
    iso = None
    try:
        iso = isolate(os.getcwd())
        rc, out, err = run_companion([node, str(comp), "setup", "--json"], SETUP_TIMEOUT, iso)
    except OSError as exc:
        release(iso)   # Popen failed before run_companion could remove the private folder
        return False, "unavailable: %s" % exc, comp
    if rc is None:
        return False, "unavailable: companion setup timed out", comp
    try:
        report = json.loads(out)
    except ValueError:
        tail = (err or out or "").strip().splitlines()[-1:] or ["no output"]
        return False, "unavailable: companion setup gave no JSON (%s)" % tail[0], comp
    if not isinstance(report, dict) or report.get("ready") is not True:
        steps = report.get("nextSteps") if isinstance(report, dict) else None
        why = "; ".join(s for s in (steps or []) if isinstance(s, str)) or "setup reports not ready"
        return False, "unavailable: %s" % why, comp
    return True, "ready", comp


RE_TASK_HEADING = re.compile(r"^#+[ \t]+Task[ \t]+\d+")


def md_sections(text: str, names) -> list:
    """The `## <name>` sections (heading included), fence-aware, in file order. A section ends
    at the next `#` / `##` heading or task heading."""
    sections, cur, fence = [], None, False
    want = {n.lower() for n in names}
    for line in text.split("\n"):
        if not fence and line.startswith("## "):
            cur = [] if line[3:].strip().lower() in want else None
            if cur is not None:
                sections.append(cur)
        elif not fence and (line.startswith("# ") or RE_TASK_HEADING.match(line)):
            cur = None
        if line.startswith("```"):
            fence = not fence
        if cur is not None:
            cur.append(line)
    out = []
    for sec in sections:
        while sec and sec[-1].strip() in ("", "---"):
            sec.pop()
        if out:
            out.append("")
        out.extend(sec)
    return out


def plan_context(text: str, sections=("Global Constraints", "Review Focus")) -> str:
    """The plan's title, **Goal:** line and the named `## ` sections."""
    lines = text.split("\n")
    parts = []
    title = next((ln for ln in lines if ln.startswith("# ")), "")
    if title:
        parts.append(title)
    fence = False
    for ln in lines:
        if ln.startswith("```"):
            fence = not fence
        if fence:
            continue
        if ln.startswith("## "):
            break
        if ln.startswith("**Goal:**"):
            parts.append(ln)
    sections = md_sections(text, sections)
    if sections:
        parts.append("")
        parts.extend(sections)
    return "\n".join(parts).strip() + "\n"


def task_sections(text: str) -> str:
    """Every task section (its heading through Files, Interfaces, Do, Tests, Done when),
    fence-aware, in file order. A section ends at the next task heading or `#` / `##` heading,
    so the Plan View stays out."""
    sections, cur, fence = [], None, False
    for line in text.split("\n"):
        if not fence:
            if RE_TASK_HEADING.match(line):
                cur = []
                sections.append(cur)
            elif line.startswith("# ") or line.startswith("## "):
                cur = None
        if line.startswith("```"):
            fence = not fence
        if cur is not None:
            cur.append(line)
    out = []
    for sec in sections:
        while sec and sec[-1].strip() in ("", "---"):
            sec.pop()
        if out:
            out.append("")
        out.extend(sec)
    return "\n".join(out) + "\n" if out else ""


def plan_body(text: str) -> str:
    """The --plan focus body: title, Goal, Global Constraints, Review Focus, then the tasks."""
    tasks = task_sections(text)
    return plan_context(text) + ("\n" + tasks if tasks else "")


def _cap_chars(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n[truncated at %d characters]\n" % limit


def build_focus(base: str, frame: str, body_label: str, body: str, declined: str = "",
                context: str = "", dirty: bool = False) -> str:
    head = frame.format(base=base) + " " + SANDBOX_RULE + " " + TEST_RULE
    if dirty:
        head += "\n" + DIRTY_RULE.format(base=base)
    if declined.strip():
        head += "\n\n" + DECLINED_HEAD + "\n" + declined.strip()
    if context.strip():
        head += "\n\n" + CONTEXT_HEAD + "\n" + _cap_chars(context.strip(), CONTEXT_LIMIT).rstrip()
    body = _cap_chars(body, TEXT_LIMIT)
    focus = "%s\n\n%s\n%s" % (head, body_label, body)
    raw = focus.encode("utf-8")
    if len(raw) > FOCUS_BYTES:
        focus = raw[:FOCUS_BYTES].decode("utf-8", "ignore") + "\n[truncated]\n"
    return focus


def parse_result(stdout: str):
    """The companion's result object, or None when there is none."""
    try:
        payload = json.loads(stdout)
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    result = payload.get("result")
    if not isinstance(result, dict):
        return None
    verdict = result.get("verdict")
    findings = result.get("findings")
    if verdict not in VERDICTS or not isinstance(findings, list):
        return None
    clean = []
    for f in findings:
        if not isinstance(f, dict):
            return None
        item = {k: f.get(k) for k in FINDING_KEYS}
        sev = str(item["severity"] or "").lower()
        if sev not in SEVERITIES:
            return None
        item["severity"] = sev
        clean.append(item)
    return {"verdict": verdict, "summary": result.get("summary") or "", "findings": clean,
            "next_steps": [s for s in (result.get("next_steps") or []) if isinstance(s, str)]}


def _gap_text(value) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def parse_gaps(stdout: str):
    """{"findings": [...]} from the companion's task payload: the first JSON object in its
    rawOutput that holds a `findings` list. None when there is none or a finding is malformed."""
    try:
        payload = json.loads(stdout)
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("rawOutput"), str):
        return None
    raw = payload["rawOutput"]
    decoder = json.JSONDecoder()
    answer = None
    at = raw.find("{")
    while at >= 0:
        try:
            obj, _ = decoder.raw_decode(raw, at)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("findings"), list):
            answer = obj["findings"]
            break
        at = raw.find("{", at + 1)
    if answer is None:
        return None
    clean = []
    for f in answer:
        if not isinstance(f, dict) or f.get("kind") not in GAP_KINDS:
            return None
        title = f.get("title")
        if not isinstance(title, str) or not title.strip():
            return None
        task = f.get("task")
        if task is not None and (isinstance(task, bool) or not isinstance(task, int) or task < 1):
            return None
        title = title.strip()
        if not title.startswith("plan: "):
            title = "plan: " + title
        options = f.get("options")
        clean.append({
            "kind": f["kind"], "title": title, "task": task,
            "task_text": _gap_text(f.get("task_text")), "gap": _gap_text(f.get("gap")),
            "options": [o for o in options if isinstance(o, str)] if isinstance(options, list) else [],
            "recommend": _gap_text(f.get("recommend")),
        })
    return {"findings": clean}


def payload_path(out: Path) -> Path:
    """task-1-r1.json -> task-1-r1.codex.json: the companion's whole payload."""
    return out.with_name(out.stem + ".codex.json")


def keep_payload(out: Path, stdout: str) -> None:
    """Save everything the companion returned (reasoning summary, thread id, stderr): Codex
    runs review threads as ephemeral, so this file is the only copy. A failed save only warns."""
    path = payload_path(out)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(json.loads(stdout), indent=1, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        sys.stderr.write("codex_review.py: payload not kept: %s\n" % exc)


def counts_of(result: dict) -> dict:
    counts = {s: 0 for s in SEVERITIES}
    for f in result["findings"]:
        counts[f["severity"]] += 1
    return counts


def _kill_group(proc, sig) -> None:
    try:
        os.killpg(proc.pid, sig)
    except OSError:
        pass


def _read_stat(pid):
    """(state, ppid, starttime) from PROC/<pid>/stat, or None when it cannot be read. The
    fields after the last `)` are, by index (proc(5)): 0 state, 1 ppid, 19 starttime."""
    try:
        text = (PROC / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    fields = text[text.rindex(")") + 1:].split()
    return fields[0], int(fields[1]), fields[19]


def owner_token(pid: int) -> Optional[str]:
    """"<pid>:<starttime>" of a process, or None when its stat cannot be read."""
    st = _read_stat(pid)
    return None if st is None else "%d:%s" % (pid, st[2])


class Isolation(NamedTuple):
    env: dict       # the companion's environment: private CLAUDE_PLUGIN_DATA and the marker
    root: Path      # the private plan-codex-* folder
    owner: str      # owner_token of this process


def isolate(repo: str) -> Optional[Isolation]:
    """A private CLAUDE_PLUGIN_DATA folder and owner marker for one companion run (the plugin
    keys its broker by that folder), or None without /proc. os.environ is left unchanged.
    `repo` is the repository the companion reviews. With codex on PATH, the folder's bin/codex
    shim (first on the companion's PATH) adds mcp_off_flags to every codex call, and a second
    listing through it warns about servers still enabled."""
    if not (PROC / "self" / "stat").is_file():
        sys.stderr.write("codex_review.py: no /proc; the Codex review runs without a private "
                         "broker and may leave MCP servers running\n")
        return None
    root = Path(tempfile.mkdtemp(prefix=PRIVATE_PREFIX))
    owner = owner_token(os.getpid())
    # written first: a signal before run_companion's handlers leaves a folder the next sweep removes
    (root / "owner").write_text(owner + "\n", encoding="utf-8")
    env = dict(os.environ)
    env["CLAUDE_PLUGIN_DATA"] = str(root)
    env[OWNER_ENV] = owner + ":" + str(root)
    real = shutil.which("codex")
    if real is None:
        sys.stderr.write("codex_review.py: codex not found on PATH; MCP servers not switched off\n")
        return Isolation(env, root, owner)
    # listed with the marker in env: the sweep finds a listing cut off by a signal
    flags = mcp_off_flags(real, repo, env)
    shim = root / "bin" / "codex"
    shim.parent.mkdir()
    shim.write_text("#!/bin/sh\nexec " + " ".join(shlex.quote(a) for a in [real] + flags)
                    + ' "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    env["PATH"] = str(root / "bin") + os.pathsep + env.get("PATH", os.defpath)
    servers, why = _list_mcp([str(shim)], repo, env)
    if servers is None:
        _warn_no_listing(why)
    else:
        on = [s["name"] for s in servers if s.get("enabled") is not False]
        if on:
            sys.stderr.write("codex_review.py: MCP servers still enabled: %s; the review stops "
                             "them when it ends\n" % ", ".join(on))
    return Isolation(env, root, owner)


def _list_mcp(codex_cmd, repo, env):
    """(servers, None) from `<codex_cmd> mcp list --json`, each a dict with a string "name", or
    (None, why) when the listing fails, times out or prints anything else."""
    try:
        proc = subprocess.run(list(codex_cmd) + ["mcp", "list", "--json"], cwd=repo, env=env,
                              capture_output=True, text=True, timeout=MCP_LIST_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, "timed out after %d s" % MCP_LIST_TIMEOUT
    except OSError as e:
        return None, str(e)
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()
        return None, "exit %d%s" % (proc.returncode, (": " + tail[-1]) if tail else "")
    try:
        servers = json.loads(proc.stdout)
    except ValueError:
        servers = None
    if not (isinstance(servers, list) and all(
            isinstance(s, dict) and isinstance(s.get("name"), str) for s in servers)):
        return None, "unexpected output"
    return servers, None


def _warn_no_listing(why: str) -> None:
    sys.stderr.write("codex_review.py: could not list MCP servers (%s); they may start in the "
                     "review\n" % why)


def mcp_off_flags(codex: str, repo: str, env: Optional[dict] = None) -> List[str]:
    """The `-c` flags that start Codex with plugins off and every configured MCP server disabled.
    The listing runs with plugins off, so plugin servers are not listed (codex refuses a flag for
    them); a name codex would refuse in a `-c` key (dotted, quoted) gets no flag. A failed
    listing warns on stderr and leaves only the plugins flag."""
    flags = ["-c", "features.plugins=false"]
    servers, why = _list_mcp([codex] + flags, repo, env)
    if servers is None:
        _warn_no_listing(why)
        return flags
    for s in servers:
        if SAFE_SERVER.match(s["name"]):
            flags += ["-c", "mcp_servers.%s.enabled=false" % s["name"]]
    return flags


def _proc_pids() -> list:
    return [int(e.name) for e in PROC.iterdir() if e.name.isdigit()]


def _owner_values(environ: bytes) -> list:
    key = OWNER_ENV.encode() + b"="
    return [item[len(key):].decode("utf-8", "replace") for item in environ.split(b"\0")
            if item.startswith(key)]


def _alive(pid: int, start: str) -> bool:
    st = _read_stat(pid)
    return st is not None and st[2] == start and st[0] != "Z"


def _signal_alive(pids, starts, sig) -> None:
    for pid in pids:
        if _alive(pid, starts[pid]):
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass


def _wait_gone(pids, starts, seconds: float) -> list:
    """The pids still alive after polling every 0.1 s for up to `seconds`."""
    end = time.monotonic() + seconds
    while True:
        left = [p for p in pids if _alive(p, starts[p])]
        if not left or time.monotonic() >= end:
            return left
        time.sleep(0.1)


def stop_owned(owners: List[str]) -> int:
    """SIGTERM, then SIGKILL, every process whose OWNER_ENV names one of `owners` ("pid:start")
    and every descendant of one, collected before any signal; never this process. Returns how
    many processes the set held; a survivor of SIGKILL is reported on stderr."""
    if not owners:
        return 0
    prefixes = tuple(o + ":" for o in owners)
    stats, marked = {}, set()
    for pid in _proc_pids():
        try:
            environ = (PROC / str(pid) / "environ").read_bytes()
        except OSError:
            continue
        st = _read_stat(pid)
        if st is None:
            continue
        stats[pid] = st
        if any(v.startswith(prefixes) for v in _owner_values(environ)):
            marked.add(pid)
    children = {}
    for pid, st in stats.items():
        children.setdefault(st[1], []).append(pid)
    todo, found = list(marked), set()
    while todo:
        pid = todo.pop()
        if pid in found:
            continue
        found.add(pid)
        todo.extend(children.get(pid, []))
    found.discard(os.getpid())
    pids = sorted(found)
    starts = {p: stats[p][2] for p in pids}
    _signal_alive(pids, starts, signal.SIGTERM)
    left = _wait_gone(pids, starts, STOP_WAIT)
    if left:
        _signal_alive(left, starts, signal.SIGKILL)
        left = _wait_gone(left, starts, KILL_WAIT)
    if left:
        sys.stderr.write("codex_review.py: %d process(es) still running after SIGKILL: %s\n"
                         % (len(left), " ".join(str(p) for p in left)))
    return len(pids)


def _remove_private(root: Path) -> None:
    """Remove a private folder and the cxc-* session folders in the temp dir its broker.json
    files name."""
    tmp = Path(tempfile.gettempdir())
    for record in root.glob("state/*/broker.json"):
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        session = data.get("sessionDir") if isinstance(data, dict) else None
        if isinstance(session, str):
            sd = Path(session)
            if sd.parent == tmp and sd.name.startswith(SESSION_PREFIX):
                shutil.rmtree(sd, ignore_errors=True)
    shutil.rmtree(root, ignore_errors=True)


def release(iso: Optional[Isolation]) -> None:
    """Stop every process of this run's private broker and remove its folder. Safe to repeat."""
    if iso is None:
        return
    n = stop_owned([iso.owner])
    if n == 0 and next(iso.root.glob("state/*/broker.json"), None) is not None:
        sys.stderr.write("codex_review.py: a Codex broker ran but no process carries "
                         "PLAN_SUITE_CODEX_OWNER; it may still be running\n")
    _remove_private(iso.root)


def _stale(owner: str) -> bool:
    """An owner "pid:start" is stale when that pid is gone or now has another start time; an
    unreadable stat of an existing pid is not stale."""
    pid = owner.split(":", 1)[0]
    if not (PROC / pid).exists():
        return True
    token = owner_token(int(pid))
    return token is not None and token != owner


def sweep_stale() -> int:
    """Stop the process trees of earlier runs whose codex_review.py has exited, and remove
    their private folders. Returns how many processes were stopped."""
    if not (PROC / "self" / "stat").is_file():
        return 0
    tmp = Path(tempfile.gettempdir())
    roots = {}
    for pid in _proc_pids():
        try:
            environ = (PROC / str(pid) / "environ").read_bytes()
        except OSError:
            continue
        for value in _owner_values(environ):
            parts = value.split(":", 2)
            if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
                continue
            roots.setdefault(parts[0] + ":" + parts[1], set()).add(parts[2])
    stale = sorted(o for o in roots if _stale(o))
    total = stop_owned(stale)
    for owner in stale:
        for root in sorted(roots[owner]):
            path = Path(root)
            if path.parent == tmp and path.name.startswith(PRIVATE_PREFIX):
                _remove_private(path)
    for folder in sorted(tmp.glob(PRIVATE_PREFIX + "*")):
        try:
            owner = (folder / "owner").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if re.fullmatch(r"\d+:\d+", owner) and _stale(owner):
            _remove_private(folder)
    if total > 0:
        sys.stderr.write("codex_review.py: stopped %d process(es) left by earlier Codex reviews\n"
                         % total)
    return total


def run_companion(cmd, timeout, iso=None):
    """(returncode, stdout, stderr); returncode None on timeout. The companion runs in its own
    process group; a timeout, SIGTERM, SIGHUP or SIGINT kills that whole group. With `iso` the
    companion gets iso.env, and afterwards (or on a signal) release(iso) stops its private
    broker and removes the folder."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True, env=iso.env if iso else None)

    def on_signal(signum, _frame):
        _kill_group(proc, signal.SIGKILL)
        release(iso)
        sys.stderr.write("codex_review.py: stopped by signal %d; companion killed\n" % signum)
        os._exit(128 + signum)

    caught = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
    previous = {s: signal.signal(s, on_signal) for s in caught}
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err
    except subprocess.TimeoutExpired:
        _kill_group(proc, signal.SIGTERM)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            _kill_group(proc, signal.SIGKILL)
            out, err = proc.communicate()
        return None, out or "", err or ""
    finally:
        release(iso)
        for s, handler in previous.items():
            signal.signal(s, handler)


def uncommitted(repo: str):
    """The lines `git status --porcelain` prints in repo ([] when clean), or None when git status
    fails or takes over GIT_STATUS_TIMEOUT (warned on stderr; the check is then skipped). Output
    that is not UTF-8 (core.quotePath=false) is decoded with replacement characters."""
    try:
        proc = subprocess.run(["git", "-C", repo, "status", "--porcelain"], capture_output=True,
                              encoding="utf-8", errors="replace", timeout=GIT_STATUS_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        sys.stderr.write("codex_review.py: git status failed (%s); uncommitted check skipped\n" % exc)
        return None
    if proc.returncode != 0:
        why = (proc.stderr or "").strip().splitlines()[-1:] or ["exit %d" % proc.returncode]
        sys.stderr.write("codex_review.py: git status failed (%s); uncommitted check skipped\n"
                         % why[0])
        return None
    return [ln for ln in proc.stdout.splitlines() if ln.strip()]


_C_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def _c_unquote(text: str) -> str:
    """Undo git's C quoting (the text between the quotes): `\\303\\251` octal bytes, `\\"`,
    `\\\\`, `\\t` and the like; bytes that are not UTF-8 become replacement characters."""
    out, i = bytearray(), 0
    while i < len(text):
        esc = text[i + 1:i + 2] if text[i] == "\\" else ""
        octal = text[i + 1:i + 4]
        if esc and len(octal) == 3 and all(c in "01234567" for c in octal):
            out.append(int(octal, 8) & 0xFF)
            i += 4
        elif esc in _C_ESCAPES:
            out.append(_C_ESCAPES[esc])
            i += 2
        else:
            out.extend(text[i].encode("utf-8", "replace"))
            i += 1
    return out.decode("utf-8", "replace")


def _porcelain_path(line: str) -> str:
    """The path of one `git status --porcelain` line (the new path of a rename), with git's C
    quoting undone."""
    rest, path = line[3:], ""
    while rest:
        if rest.startswith('"'):
            end = 1
            while end < len(rest) and rest[end] != '"':
                end += 2 if rest[end] == "\\" else 1
            path, rest = _c_unquote(rest[1:end]), rest[end + 1:]
            if not rest.startswith(" -> "):
                break
            rest = rest[4:]
        else:
            path, _, rest = rest.partition(" -> ")
    return path


def dirty_finding(lines: list) -> dict:
    """The high finding for uncommitted changes, in FINDING_KEYS shape."""
    body = lines[:DIRTY_LINES]
    if len(lines) > DIRTY_LINES:
        body.append("... and %d more" % (len(lines) - DIRTY_LINES))
    return {"severity": "high", "title": DIRTY_TITLE, "body": "\n".join(body),
            "file": _porcelain_path(lines[0]), "line_start": None, "line_end": None,
            "confidence": 1, "recommendation": DIRTY_ADVICE}


def git_ok(repo: str, base: str) -> None:
    probe = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", base + "^{commit}"],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        raise ReviewError("base %r is not a commit in %s" % (base, repo))


def review(args) -> int:
    repo = str(Path(args.repo).expanduser().resolve())
    if not Path(repo).is_dir():
        raise ReviewError("repo not found: %s" % repo)
    git_ok(repo, args.base)
    if args.brief:
        src = Path(args.brief)
        if not src.is_file():
            raise ReviewError("brief not found: %s" % src)
        frame, label, body = TASK_FRAME, "Task:", src.read_text(encoding="utf-8", errors="replace")
    else:
        src = Path(args.plan)
        if not src.is_file():
            raise ReviewError("plan not found: %s" % src)
        frame, label = PLAN_FRAME, "Plan:"
        body = plan_body(src.read_text(encoding="utf-8", errors="replace"))
    declined = ""
    if args.declined:
        dp = Path(args.declined)
        if dp.is_file():
            declined = dp.read_text(encoding="utf-8", errors="replace")
        else:
            sys.stderr.write("codex_review.py: no declined file at %s; reviewing without it\n" % dp)
    context = ""
    if args.context:
        cp = Path(args.context)
        if not cp.is_file():
            raise ReviewError("context file not found: %s" % cp)
        context = cp.read_text(encoding="utf-8", errors="replace")
    dirty = uncommitted(repo)
    focus = build_focus(args.base, frame, label, body, declined, context, dirty=bool(dirty))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    raw_path = out.with_name(out.name + ".raw.txt")
    comp = find_companion()
    node = node_bin()
    if comp is None or not comp.is_file() or not node:
        why = "node not found" if not node else "companion not found"
        sys.stderr.write("codex_review.py: no result: %s\n" % why)
        return EXIT_NO_RESULT
    cmd = [node, str(comp), "adversarial-review", "--wait", "--json", "--cwd", repo,
           "--base", args.base]
    if args.model:
        cmd += ["--model", args.model]
    if args.effort:
        if companion_takes_effort(comp):
            cmd += ["--effort", args.effort]
        elif configured_effort() != args.effort:
            sys.stderr.write("codex_review.py: no result: the companion's review command does not accept "
                             "--effort (%s), and the Codex config does not set %s\n" % (comp, args.effort))
            return EXIT_NO_RESULT
    cmd.append(focus)
    timeout = args.timeout or float(os.environ.get("CODEX_REVIEW_TIMEOUT") or REVIEW_TIMEOUT)
    sweep_stale()
    iso = isolate(repo)
    code, stdout, stderr = run_companion(cmd, timeout, iso)
    result = parse_result(stdout) if code is not None else None
    if result is None:
        raw_path.write_text("exit: %s\n--- stdout\n%s\n--- stderr\n%s\n" % (
            "timeout" if code is None else code, stdout, stderr), encoding="utf-8")
        why = ("timed out after %d s" % timeout) if code is None else "no parseable result"
        sys.stderr.write("codex_review.py: %s; companion output saved to %s\n" % (why, raw_path))
        return EXIT_NO_RESULT
    if dirty:
        result["findings"].append(dirty_finding(dirty))
        result["verdict"] = "needs-attention"
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, out)
    keep_payload(out, stdout)
    c = counts_of(result)
    print("%s · %d findings (%s)" % (result["verdict"], len(result["findings"]),
                                      "/".join(str(c[s]) for s in SEVERITIES)))
    return 0


def gaps(args) -> int:
    """The --gaps mode: a read-only Codex task that checks a plan against a checklist."""
    repo = str(Path(args.repo).expanduser().resolve())
    if not Path(repo).is_dir():
        raise ReviewError("repo not found: %s" % repo)
    plan = Path(args.plan)
    if not plan.is_file():
        raise ReviewError("plan not found: %s" % plan)
    checklist = Path(args.checklist)
    if not checklist.is_file():
        raise ReviewError("checklist not found: %s" % checklist)
    decisions = "none"
    if args.decisions is not None:
        dp = Path(args.decisions)
        if not dp.is_file():
            raise ReviewError("decisions file not found: %s" % dp)
        decisions = dp.read_text(encoding="utf-8", errors="replace")
    text = checklist.read_text(encoding="utf-8", errors="replace")
    items = md_sections(text, ("Checklist",))
    output = md_sections(text, ("Output",))
    if not items or not output:
        raise ReviewError("checklist %s needs a ## Checklist and a ## Output section" % checklist)
    prompt = "%s\n\n%s\n\n%s\n\nDecisions file:\n%s\n\nPlan:\n%s" % (
        GAPS_FRAME, "\n".join(items), "\n".join(output), decisions,
        plan_body(plan.read_text(encoding="utf-8", errors="replace")))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    prompt_path = out.with_name(out.stem + ".prompt.md")
    prompt_path.write_text(prompt, encoding="utf-8")
    raw_path = out.with_name(out.name + ".raw.txt")
    comp = find_companion()
    node = node_bin()
    if comp is None or not comp.is_file() or not node:
        why = "node not found" if not node else "companion not found"
        sys.stderr.write("codex_review.py: no result: %s\n" % why)
        return EXIT_NO_RESULT
    cmd = [node, str(comp), "task", "--json", "--cwd", repo, "--prompt-file", str(prompt_path)]
    if args.model:
        cmd += ["--model", args.model]
    timeout = args.timeout or float(os.environ.get("CODEX_REVIEW_TIMEOUT") or REVIEW_TIMEOUT)
    sweep_stale()
    iso = isolate(repo)
    code, stdout, stderr = run_companion(cmd, timeout, iso)
    result = parse_gaps(stdout) if code is not None else None
    if result is None:
        raw_path.write_text("exit: %s\n--- stdout\n%s\n--- stderr\n%s\n" % (
            "timeout" if code is None else code, stdout, stderr), encoding="utf-8")
        why = ("timed out after %d s" % timeout) if code is None else "no parseable answer"
        sys.stderr.write("codex_review.py: %s; companion output saved to %s\n" % (why, raw_path))
        return EXIT_NO_RESULT
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, out)
    keep_payload(out, stdout)
    kinds = [f["kind"] for f in result["findings"]]
    print("%d gaps · %d reading · %d decision" % (len(kinds), kinds.count("reading"),
                                                  kinds.count("decision")))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Codex adversarial review of a task or a branch.")
    ap.add_argument("--check", action="store_true", help="is Codex ready? exit 0 / 1")
    ap.add_argument("--repo", help="repository to review")
    ap.add_argument("--base", help="review the commits since this sha")
    ap.add_argument("--out", help="write the review JSON here")
    ap.add_argument("--brief", help="task scope: the task's brief file")
    ap.add_argument("--plan", help="branch scope: the plan .md (with --gaps: the plan to check)")
    ap.add_argument("--gaps", action="store_true", help="check a plan for gaps before it is built")
    ap.add_argument("--checklist", help="--gaps: the file with the ## Checklist and ## Output sections")
    ap.add_argument("--decisions", help="--gaps: the plan's decisions file")
    ap.add_argument("--context", help="plan context (Goal, Global Constraints, task list) put before the task")
    ap.add_argument("--declined", help="findings declined earlier, with reasons")
    ap.add_argument("--model", help="Codex model (default: ~/.codex/config.toml)")
    ap.add_argument("--effort", choices=CODEX_EFFORTS,
                    help="Codex reasoning effort (default: ~/.codex/config.toml)")
    ap.add_argument("--timeout", type=float,
                    help="seconds before the review is given up (default: env CODEX_REVIEW_TIMEOUT, "
                         "else %d)" % REVIEW_TIMEOUT)
    args = ap.parse_args(argv)
    if args.timeout is not None and args.timeout <= 0:
        ap.error("--timeout must be positive")
    # A flag given at all (even as an empty value) belongs to one mode; refuse it in the other
    # before --check can answer.
    if args.gaps:
        taken = [f for f, v in (("--base", args.base), ("--brief", args.brief),
                                ("--context", args.context), ("--declined", args.declined),
                                ("--effort", args.effort)) if v is not None]
        if taken:
            ap.error("--gaps does not take " + ", ".join(taken))
    else:
        stray = [f for f, v in (("--checklist", args.checklist), ("--decisions", args.decisions))
                 if v is not None]
        if stray:
            ap.error("%s needs --gaps" % ", ".join(stray))
    # --gaps validates and runs its check even when --check is also given.
    if args.gaps:
        missing = [f for f, v in (("--repo", args.repo), ("--plan", args.plan),
                                  ("--checklist", args.checklist), ("--out", args.out)) if not v]
        if missing:
            ap.error("missing %s" % ", ".join(missing))
        try:
            return gaps(args)
        except ReviewError as exc:
            sys.stderr.write("codex_review.py: error: %s\n" % exc)
            return 1
    if args.check:
        ok, msg, _ = check()
        print(msg)
        return 0 if ok else 1
    if args.brief and args.plan:
        ap.error("argument --plan: not allowed with argument --brief")
    missing = [f for f, v in (("--repo", args.repo), ("--base", args.base), ("--out", args.out))
               if not v]
    if not (args.brief or args.plan):
        missing.append("--brief or --plan")
    if missing:
        ap.error("missing %s" % ", ".join(missing))
    try:
        return review(args)
    except ReviewError as exc:
        sys.stderr.write("codex_review.py: error: %s\n" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
