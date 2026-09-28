"""Tests for plan_core.py (task text, body flags, Files entries, paths, the task graph) and the
task_brief.py command line.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest <this dir> -q -p no:cacheprovider
PLAN_REGRESSION_DIR=<folder of plans> also checks every task of every plan in that folder.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.dont_write_bytecode = True     # keep the skill folder free of __pycache__
sys.path.insert(0, str(SCRIPTS))
import plan_core as core  # noqa: E402
import task_brief as tb  # noqa: E402

FIX = HERE / "fixtures"
TASK_BRIEF = SCRIPTS / "task_brief.py"
REGRESSION_DIR = os.environ.get("PLAN_REGRESSION_DIR", "")


def read(path: Path) -> str:
    return path.read_bytes().decode("utf-8", "surrogateescape")


def parse_file(path: Path, repo_root=None) -> "core.Plan":
    return core.parse_plan(read(path), str(path), path.name, repo_root)


# --------------------------------------------------------------------------- task text

def test_task_text_rules():
    plan = ("# p\n\n### Task 1: a\none\n```\n### Task 2: in fence\n```\n## Notes\n### Task 2: b\ntwo\n"
            "#### Task 1 again\nback\n")
    # a fenced heading is not a task heading; '## Notes' stays with task 1; '#### Task 1' re-enters task 1
    assert core.task_brief(plan, "1") == ("### Task 1: a\none\n```\n### Task 2: in fence\n```\n## Notes\n"
                                          "#### Task 1 again\nback\n")
    assert core.task_brief(plan, "2") == "### Task 2: b\ntwo\n"
    assert core.task_brief(plan, "3") == ""
    assert core.task_brief("### Task 1: a\nno final newline", "1") == "### Task 1: a\nno final newline\n"
    # the number must end at a non-digit: task 1 is not task 10
    assert core.task_brief("### Task 10: x\n### Task 1b: y\n", "1") == "### Task 1b: y\n"


def test_leaky_task_set():
    plan = parse_file(FIX / "leaky.md")
    assert [t.key for t in plan.tasks] == ["1", "7", "2", "3", "10", "12"]
    for t in plan.tasks:
        assert t.idxs == core.brief_indices(plan.lines, t.key)
    t1 = core.task_brief(plan.text, "1")
    assert "task 1's brief resumes here." in t1          # '#### Task 1 again' re-enters task 1
    assert "### Task 1b: suffix on the number" in t1     # 'Task 1b' matches 1([^0-9]|$)
    assert "##Task 4" in t1 and "### task 5" in t1
    assert "## Notes between tasks" in core.task_brief(plan.text, "3")   # leaks into the tilde-fence 'task'
    assert core.task_brief(plan.text, "12").endswith("Trailing text after the last task.\n")
    for n in ("4", "5", "9"):                            # not task headings to task_brief
        assert core.brief_indices(plan.lines, n) == [] and core.task_brief(plan.text, n) == ""


@pytest.mark.parametrize("name", ["leaky.md", "clean.md", "good.md"])
def test_crlf_and_missing_final_newline(name, tmp_path):
    lf = read(FIX / name)
    crlf = (FIX / name).read_bytes().replace(b"\n", b"\r\n").rstrip(b"\r\n").decode("utf-8", "surrogateescape")
    a, b = core.parse_plan(lf), core.parse_plan(crlf)
    assert [t.key for t in a.tasks] == [t.key for t in b.tasks]
    assert b.tasks[0].name and not b.tasks[0].name.endswith("\r")
    for t in a.tasks:
        got = core.task_brief(crlf, t.key)
        assert got.replace("\r\n", "\n").rstrip("\n") == core.task_brief(lf, t.key).rstrip("\n")


def test_invalid_utf8_bytes_roundtrip():
    text = b"# t\n\n### Task 1: a\n\nbad \xff\xfe bytes\n### Task 2: b\nx\n".decode("utf-8", "surrogateescape")
    assert core.task_brief(text, "1").encode("utf-8", "surrogateescape") == b"### Task 1: a\n\nbad \xff\xfe bytes\n"
    assert core.task_brief(text, "2").encode("utf-8", "surrogateescape") == b"### Task 2: b\nx\n"


# --------------------------------------------------------------------------- body flags

PV = """## Plan View

### Architecture
After · one store
```mermaid
flowchart LR
  a_x["x"] -->|writes| a_y["y"]
```

---

"""
HEAD = "# mini Implementation Plan\n\n**Goal:** g\n\n"


def task(n, name="Thing", why="why", deps="none", files=("src/a.py",), git=None, body="",
         extra="", files_block=None):
    lines = ["### Task %s: %s" % (n, name), ""]
    if why is not None:
        lines.append("**Why:** " + why)
    if deps is not None:
        lines.append("**Depends on:** " + deps)
    if extra:
        lines.append(extra)
    lines.append("")
    if files_block is not None:
        lines += ["**Files:**", files_block, ""]
    elif files:
        lines += ["**Files:**"] + ["- Create: `%s`" % f for f in files] + [""]
    if body:
        lines += [body, ""]
    g = files if git is None else git
    if g:
        lines += ["```bash", "git add " + " ".join(g), "```", ""]
    return "\n".join(lines) + "\n"


def mini(*tasks, pv=PV):
    return HEAD + (pv if pv else "---\n\n") + "".join(tasks)


def rules(text):
    return sorted({f.rule for f in core.parse_plan(text).flags})


def clean_mini():
    return mini(task(1, files=("src/a.py",)), task(2, deps="Task 1", files=("src/b.py",)))


def test_clean_fixtures_have_no_flags():
    assert rules(clean_mini()) == []
    assert [f.message() for f in parse_file(FIX / "clean.md").flags] == []
    assert [f.message() for f in parse_file(FIX / "good.md").flags] == []


def code(k):
    return "```python\n" + "\n".join("x%d = %d" % (i, i) for i in range(k)) + "\n```"


def prose(k):
    return "\n".join("Step %d is prose." % i for i in range(k))


BAD = {
    "code-heavy/over-40-lines": lambda: mini(task(1, body=prose(60) + "\n" + code(41)),
                                             task(2, deps="Task 1", files=("src/b.py",))),
    "code-heavy/over-half": lambda: mini(task(1, body=code(20)), task(2, deps="Task 1", files=("src/b.py",))),
    "tilde-fence": lambda: mini(task(1, body="~~~python\nx = 1\n~~~"), task(2, deps="Task 1", files=("src/b.py",))),
    "task-number/non-plain": lambda: mini(task(1), task("2.5", deps="Task 1", files=("src/b.py",))),
    "task-number/suffix": lambda: mini(task(1), task("1b", files=("src/b.py",))),
    "task-number/duplicate": lambda: mini(task(1), task(2, deps="Task 1", files=("src/b.py",)),
                                          task(2, name="Again", deps="Task 1", files=("src/c.py",))),
    "task-number/out-of-order": lambda: mini(task(2), task(1, files=("src/b.py",))),
    "task-number/skip": lambda: mini(task(1), task(3, deps="Task 1", files=("src/b.py",))),
    "leaked-heading": lambda: clean_mini() + "## Self-review notes\n\ntext\n",
    "git-path": lambda: mini(task(1, git=("src/a.py", "src/extra.py")), task(2, deps="Task 1", files=("src/b.py",))),
    "unresolved-path": lambda: mini(task(1, files=("src/a.py", "nowhere.py"), git=("src/a.py",)),
                                    task(2, deps="Task 1", files=("src/b.py",))),
    "files-entry": lambda: mini(task(1, files_block="- `src/a.py` somewhere"), task(2, deps="Task 1", files=("src/b.py",))),
    # a heading task_brief never starts a task at
    "hidden-task/indented": lambda: mini(task(1), "   " + task(2, deps="Task 1", files=("src/b.py",))),
    "hidden-task/in-fence": lambda: mini(task(1, body="```python\ns = '''\n```\n'''\n```"),
                                         task(2, deps="Task 1", files=("src/b.py",))),
    "leaked-heading/setext": lambda: clean_mini() + "Self-review notes\n=================\n\ntext\n",
    "git-folder": lambda: mini(task(1, files=("src/a.py", "src/b.py"), git=("src",))),
    "git-folder/dot": lambda: mini(task(1, git=(".",))),
    "patches-missing": lambda: mini(task(1), task(2, deps="Task 1", files=("src/a.py",),
                                                  extra="**Behavior changes:** a")),
}


@pytest.mark.parametrize("case", sorted(BAD))
def test_each_flag_rule_fires_alone(case):
    rule = case.split("/")[0]
    plan = core.parse_plan(BAD[case]())
    assert sorted({f.rule for f in plan.flags}) == [rule], [f.message() for f in plan.flags]
    for f in plan.flags:
        msg = f.message()
        assert "\n" not in msg and f.text in msg
        if f.task is not None:
            assert "Task %d: " % f.task in msg


def test_plan_view_rules_are_left_to_the_renderer():
    # Why / Depends on, task references, dependency order, mermaid ids and labels: render_plan.py lints them
    two_diagrams = PV.replace("After · one store",
                              "Before · old\n```mermaid\nflowchart LR\n  a_x -->|reads| b_z\n```\nAfter · one store")
    cases = [
        mini(task(1, why=None), task(2, deps="Task 1", files=("src/b.py",))),
        mini(task(1, deps=None), task(2, deps="Task 1", files=("src/b.py",))),
        mini(task(1), task(2, deps="Task 9", files=("src/b.py",))),
        mini(task(1, deps="Task 2"), task(2, files=("src/b.py",))),
        mini(task(1, why="one two three four five six seven eight nine ten eleven"),
             task(2, deps="Task 1", files=("src/b.py",))),
        mini(task(1), pv=PV.replace('a_x["x"]', 'a_x["one two three four"]')),
        mini(task(1), pv=PV.replace("-->|writes|", "-->")),
        mini(task(1), pv=PV.replace('a_x["x"]', 'x["x"]')),
        mini(task(1), task(2, deps="Task 1", files=("src/b.py",)), pv=two_diagrams),
    ]
    for text in cases:
        assert rules(text) == [], text


def test_flag_messages_name_task_and_text():
    plan = core.parse_plan(BAD["git-path"]())
    assert [f.message() for f in plan.flags] == [
        "L%d · Task 1: Thing · git add path not in this task's Files · src/extra.py" % plan.flags[0].line]
    plan = core.parse_plan(BAD["tilde-fence"]())
    assert plan.flags[0].text == "~~~python" and plan.flags[0].task == 1
    assert plan.flags[0].to_dict()["message"] == plan.flags[0].message()


def test_rules_that_should_stay_quiet():
    # deeper headings inside a task are the task's own structure
    assert rules(mini(task(1, body="#### Step 1: detail"), task(2, deps="Task 1", files=("src/b.py",)))) == []
    # glob git adds are covered by the Files entries under them; a folder add is its own flag
    # (it stages every file in the folder), never also a git-path flag
    assert rules(mini(task(1, files=("src/a.py", "src/b.py"), git=("src",)))) == ["git-folder"]
    assert rules(mini(task(1, files=("src/a.py", "src/b.py"), git=("src/*.py",)))) == []
    # headings inside a tilde fence are reported once, as the tilde fence
    assert rules(mini(task(1, body="~~~md\n## Example\n~~~"))) == ["tilde-fence"]


def test_unclosed_planview_fence_is_named_and_hides_no_text():
    # the mermaid fence is never closed: task_brief's toggle then hides every task heading
    text = mini(task(1), task(2, deps="Task 1", files=("src/b.py",)), pv=PV.replace("```\n\n---", "\n---"))
    p = core.parse_plan(text)
    assert p.tasks == []
    got = [(f.rule, f.label) for f in p.flags]
    assert got[0] == ("unclosed-fence", "mermaid fence never closed")
    assert {r for r, _ in got[1:]} == {"hidden-task"}
    assert p.diagrams == []                  # the unclosed diagram is dropped, not grown into the tasks


def test_hidden_task_flag_points_at_the_opening_fence():
    p = core.parse_plan(BAD["hidden-task/in-fence"]())
    f = [f for f in p.flags if f.rule == "hidden-task"][0]
    assert f.text.startswith("### Task 2") and "code fence opened at L" in f.label
    p = core.parse_plan(BAD["hidden-task/indented"]())
    f = [f for f in p.flags if f.rule == "hidden-task"][0]
    assert f.label == "indented task heading (task_brief skips it)" and f.text.startswith("### Task 2")


def test_patches_missing_names_the_earlier_task_and_the_file():
    p = core.parse_plan(BAD["patches-missing"]())
    assert [(f.task, f.label, f.text) for f in p.flags] == [
        (2, "Patches does not name Task 1, which also lists this file", "src/a.py")]
    ok = mini(task(1), task(2, deps="Task 1", files=("src/a.py",), extra="**Patches:** Task 1 · `src/a.py` · x"))
    assert rules(ok) == []
    # without a Plan View the per-task lines are not required
    assert "patches-missing" not in rules(mini(task(1), task(2, deps="Task 1", files=("src/a.py",)), pv=None))


def test_patches_missing_asks_only_for_the_latest_earlier_task():
    def three(p3):
        return mini(task(1), task(2, deps="Task 1", files=("src/a.py",), extra="**Patches:** Task 1 · `src/a.py` · x"),
                    task(3, deps="Task 2", files=("src/a.py",), extra="**Patches:** %s · `src/a.py` · y" % p3))
    assert rules(three("Task 2")) == []                      # Task 1 need not be named again
    p = core.parse_plan(three("Task 1"))
    assert [(f.task, f.label, f.text) for f in p.flags] == [
        (3, "Patches does not name Task 2, which also lists this file", "src/a.py")]


@pytest.mark.parametrize("body,hit", [
    ("Decide later: TBD.", "TBD"), ("TODO pick a name.", "TODO"), ("FIXME: flaky.", "FIXME"),
    ("Parse it similar to Task 1.", "similar to Task"), ("Same as task 1.", "Same as task"),
    ("Retry as needed.", "as needed"), ("Handle Edge Cases.", "Handle Edge Cases"), ("a, b, etc. too", "etc."),
])
def test_placeholder_words_collected_outside_code(body, hit):
    p = core.parse_plan(mini(task(1, body=body), task(2, deps="Task 1", files=("src/b.py",))))
    assert [(x.text, x.task) for x in p.placeholders] == [(hit, 1)] and rules(p.text) == []


@pytest.mark.parametrize("body", ["Keep `TODO` and `etc.` in spans.", "A todo, a tbd and a fixme.",
                                  "```python\n# TODO: same as Task 1, etc.\n```"])
def test_placeholder_words_quiet_in_code_and_lowercase(body):
    assert core.parse_plan(mini(task(1, body=body), task(2, deps="Task 1", files=("src/b.py",)))).placeholders == []


def test_interfaces_and_test_item_text():
    body = ("**Interfaces:**\n- Produces: `f(x: int) -> str`\n- Consumes: `g() -> None` (Task 1)\n\n"
            "**Tests:**\n- `test_a`: 1\n  → 2\n- `test_b`: 3 → 4\n")
    t = core.parse_plan(mini(task(1), task(2, deps="Task 1", files=("src/b.py",), body=body))).tasks[1]
    assert [(k, s, n) for k, s, n, _ in t.interfaces] == [("produces", "`f(x: int) -> str`", None),
                                                         ("consumes", "`g() -> None`", 1)]
    assert [x for x, _ in t.test_items] == ["`test_a`: 1", "`test_b`: 3 → 4"]
    assert t.test_full == ["`test_a`: 1 → 2", "`test_b`: 3 → 4"]


def test_code_heavy_counts_code_lines_and_stays_quiet_at_the_limits():
    p = core.parse_plan(BAD["code-heavy/over-40-lines"]())
    t1 = p.tasks[0]
    f = [f for f in p.flags if f.rule == "code-heavy"]
    assert len(f) == 1 and f[0].task == 1 and f[0].line == t1.heading_line + 1
    assert t1.code_lines == 42                             # 41 lines plus the git add line; fences excluded
    assert f[0].text == "42 of %d lines are code" % len(t1.idxs) and 2 * 42 <= len(t1.idxs)
    assert f[0].label == "fenced code over 40 lines or half the task"
    # 40 code lines (39 + git add) in a long task: quiet
    assert "code-heavy" not in rules(mini(task(1, body=prose(60) + "\n" + code(39)),
                                          task(2, deps="Task 1", files=("src/b.py",))))
    # at most half the task is code: quiet; more than half: flagged
    seen = set()
    for k in range(1, 30):
        p = core.parse_plan(mini(task(1, body=code(k)), task(2, deps="Task 1", files=("src/b.py",))))
        t = p.tasks[0]
        heavy = any(f.rule == "code-heavy" and f.task == 1 for f in p.flags)
        assert heavy == (2 * t.code_lines > len(t.idxs)), k
        seen.add(heavy)
    assert seen == {True, False}
    # nested fences count the inner lines once; lines outside every fence are not code
    nested = "````markdown\n```python\nx = 1\n```\n````"
    t = core.parse_plan(mini(task(1, body=nested), task(2, deps="Task 1", files=("src/b.py",)))).tasks[0]
    assert t.code_lines == 4                               # ```python, x = 1, ``` and the git add line


def test_tests_list_and_done_when_parse():
    text = mini(task(1, extra="**Done when:** `make test` passes",
                     body="**Tests:**\n- `test_a`: 1 → 2\n  more about test_a\n\n- `test_b`: x → y\n"
                          "- plain item\n\nAfter the list.\n- `test_c`: not in the list"),
                task(2, deps="Task 1", files=("src/b.py",)))
    t1, t2 = core.parse_plan(text).tasks
    assert t1.done_when == "`make test` passes" and t2.done_when is None
    assert [x for x, _ in t1.test_items] == ["`test_a`: 1 → 2", "`test_b`: x → y", "plain item"]
    assert t1.test_names == ["test_a", "test_b"] and t2.test_names == [] and t2.tests_field is None
    assert core.parse_plan(text).counts["tests"] == 2


def test_git_folder_is_one_flag_per_path():
    p = core.parse_plan(BAD["git-folder"]())
    assert [(f.rule, f.text) for f in p.flags] == [("git-folder", "src")]


def test_comment_lines_in_nested_fences_and_code_comments():
    nested = "````markdown\n```python\n# a comment, not a heading\nx = 1\n```\n````"
    assert rules(mini(task(1, body=nested), task(2, deps="Task 1", files=("src/b.py",)))) == []
    comment = "```bash\n# writes figs/<SITE>/a.png\npython run.py  # for <SITE> too\n```"
    assert rules(mini(task(1, body=comment), task(2, deps="Task 1", files=("src/b.py",)))) == []
    command = "```bash\npython run.py --site <SITE>\n```"
    p = core.parse_plan(mini(task(1, body=command), task(2, deps="Task 1", files=("src/b.py",))))
    assert rules(p.text) == [] and [(x.text, x.task) for x in p.placeholders] == [("<SITE>", 1)]
    for body in (nested, comment):
        assert core.parse_plan(mini(task(1, body=body), task(2, deps="Task 1", files=("src/b.py",)))).placeholders == []


def test_task_number_after_an_out_of_order_task_is_not_a_skip():
    p = core.parse_plan(mini(task(1), task(2, files=("src/b.py",)), task(3, files=("src/c.py",)),
                             task(0, files=("src/d.py",)), task(4, files=("src/e.py",))))
    msgs = [f.message() for f in p.flags]
    assert len(msgs) == 1 and "out of order (after Task 3)" in msgs[0] and "### Task 0" in msgs[0], msgs


# --------------------------------------------------------------------------- titles, names, summary

def test_short_title_is_a_plain_name():
    assert core.short_title("`widgets` Backend Contract Implementation Plan") == "widgets Backend Contract"
    assert core.short_title("Figure refresh — rebuild every panel") == "Figure refresh"
    assert core.short_title("Depth share: the metric (Implementation Plan)") == "Depth share"
    assert core.short_title("Plan") == "Plan"
    p = core.parse_plan("# `x` cache — explainer Implementation Plan\n\n" + PV + task(1))
    assert p.title == "x cache" and p.heading == "`x` cache — explainer"


def test_task_name_moves_a_leading_qualifier_to_the_end():
    p = core.parse_plan(mini(task("0 (controller, pre-done)", name="env setup", files=("src/z.py",)),
                             task("3 (OPTIONAL — KSG)", name="add `ksg_mi`", files=("src/b.py",)),
                             task("4", name="(draft)", files=("src/c.py",)), pv=None))
    assert [(t.n, t.name) for t in p.tasks] == [(0, "env setup (controller, pre-done)"),
                                                (3, "add `ksg_mi` (OPTIONAL — KSG)"), (4, "(draft)")]


def test_plan_description_is_the_goal_first_sentence():
    p = parse_file(FIX / "clean.md")
    assert core.plan_description(p) == ("Cache rendered widgets on disk so a repeat render of the same spec "
                                        "skips the renderer.")


# --------------------------------------------------------------------------- sha8

def test_sha8_ignores_view_lines_and_ticked_boxes():
    base = (FIX / "clean.md").read_text(encoding="utf-8")
    ticked = base.replace("- [ ] **Step 1", "- [x] **Step 1").replace("- [ ] **Step 2", "- [X] **Step 2")
    no_view = re.sub(r"(?m)^\*\*View:\*\*.*\n", "", base)
    new_view = base.replace("**View:** https://claude.ai/code/artifact/0000", "**View:** https://claude.ai/code/artifact/ffff")
    assert ticked != base and no_view != base and new_view != base
    h = core.plan_sha8(base)
    assert h == core.plan_sha8(ticked) == core.plan_sha8(no_view) == core.plan_sha8(new_view)
    assert h == hashlib.sha256(no_view.encode("utf-8")).hexdigest()[:8]
    assert re.fullmatch(r"[0-9a-f]{8}", h)
    assert h != core.plan_sha8(base.replace("size-based eviction", "age-based eviction"))
    # a View line added at the very end without a newline also drops out
    assert core.plan_sha8(no_view + "**View:** x") == h
    assert parse_file(FIX / "clean.md").sha8 == h


# --------------------------------------------------------------------------- graph

def test_transitive_reduction_and_longest_chain():
    nodes = [1, 2, 3, 4, 5, 6]
    edges = {(1, 2), (1, 3), (2, 3), (1, 4), (3, 4), (2, 5), (5, 6)}
    red = core.transitive_reduction(nodes, edges)
    assert set(red) == {(1, 2), (2, 3), (3, 4), (2, 5), (5, 6)}
    # two chains of 4 nodes; the tie goes to the one ending earliest
    assert core.longest_chain(nodes, red) == [1, 2, 3, 4]
    assert core.longest_chain(nodes, edges) == [1, 2, 3, 4]
    assert core.longest_chain([1, 2, 3], set()) == [1]
    with pytest.raises(ValueError):
        core.transitive_reduction([1, 2], {(1, 2), (2, 1)})


def test_task_graph_for_clean_fixture():
    plan = parse_file(FIX / "clean.md")
    assert plan.graph_edges == [(1, 2), (2, 3), (3, 4)]            # 1->3 dropped as implied
    assert plan.chain == [1, 2, 3, 4]


def test_graph_with_no_dependencies():
    p = core.parse_plan(mini(task(1), task(2, files=("src/b.py",)), task(3, files=("src/c.py",))))
    assert p.graph_edges == [] and p.flags == [] and len(p.chain) == 1


# --------------------------------------------------------------------------- paths

def test_path_resolver():
    r = core.PathResolver(
        file_paths=["pkg/sub/contract/registry.py", "contract/registry.py", "gui.py", "tests/test_x.py",
                    "lonely.py", "fixtures/", "a/__init__.py", "b/__init__.py"],
        git_paths=["pkg/sub/gui.py", "tests/test_x.py", "tests/fixtures/a.json", "pkg/a/__init__.py",
                   "pkg/b/__init__.py"])
    assert r.top == {"pkg", "tests"}
    assert r.resolve("contract/registry.py") == ("resolved", "pkg/sub/contract/registry.py")
    assert r.resolve("gui.py") == ("resolved", "pkg/sub/gui.py")
    assert r.resolve("tests/test_x.py") == ("full", "tests/test_x.py")
    assert r.resolve("./tests/test_x.py") == ("full", "tests/test_x.py")
    assert r.resolve("lonely.py") == ("unresolved", "lonely.py")
    assert r.resolve("lonely.py", ["pkg/sub"]) == ("resolved", "pkg/sub/lonely.py")
    assert r.resolve("__init__.py") == ("unresolved", "__init__.py")                 # ambiguous
    assert r.resolve("__init__.py", ["pkg/b"]) == ("resolved", "pkg/b/__init__.py")  # sibling breaks the tie
    assert r.resolve("a/__init__.py") == ("resolved", "pkg/a/__init__.py")
    assert r.resolve("/abs/x.py") == ("outside", "/abs/x.py")
    assert r.resolve("../other/x.py")[0] == "outside"
    assert r.resolve("~/scratch/x.py")[0] == "outside"
    assert r.resolve("fixtures/") == ("resolved", "tests/fixtures/")


def test_files_entries_in_plans():
    plan = parse_file(FIX / "clean.md")
    t2 = plan.task_by_n[2]
    got = [(f.raw, f.kind, f.status, f.final, f.suffix) for f in t2.files]
    assert got == [("widgets/keys.py", "C", "full", "widgets/keys.py", ""),
                   ("cache.py:5-9", "M", "resolved", "widgets/cache.py", "5-9"),
                   ("tests/test_keys.py", "T", "full", "tests/test_keys.py", "")]
    t4 = plan.task_by_n[4]
    assert [(f.final, f.status) for f in t4.files] == [("docs/cache.md", "full"),
                                                       ("/etc/widgets/widgets.conf", "outside")]
    assert [g.path for g in plan.task_by_n[3].git] == ["widgets/render.py", "widgets/cache.py", "tests/test_render.py"]
    assert plan.counts == {"tasks": 4, "files": 8, "tests": 4, "flags": 0}
    t3 = plan.task_by_n[3]
    assert t3.depends_on == [1, 2]
    assert [(p["task"], p["paths"], p["note"]) for p in t3.patches] == [
        (1, ["widgets/cache.py"], "adds size-based eviction"), (2, ["widgets/cache.py"], "evicts by spec key")]
    assert t3.behavior_changes == ["`render()` returns cached bytes on a hit", "`render(cache=None)` keeps the old path"]

    old = parse_file(FIX / "old_forms.md")
    t1, t2 = old.task_by_n[1], old.task_by_n[2]
    assert [(f.final, f.kind, f.suffix) for f in t1.files] == [
        ("pkg/io/reader.py", "C", ""), ("pkg/io/legacy.py", "M", "12-40"), ("pkg/io/__init__.py", "M", "")]
    assert [(f.final, f.kind) for f in t2.files] == [
        ("tests/io/test_reader.py", "C"), ("tests/test_old.py", "R"), ("tests/io/test_old.py", "R"),
        ("pkg/io/reader.py", "M"), ("tests/io/fixtures/", "M")]
    assert t2.tests == ["test_async_read", "test_sync_read"]
    msgs = [f.message() for f in old.flags]
    assert any("git mv path not in this task's Files · pkg/legacy_reader.py" in m for m in msgs)
    assert any("unparsed Files entry · **Files:** see Task 1" in m for m in msgs)
    assert len(msgs) == 2, msgs

    # several paths on one line; bare names beside a full path are its siblings
    text = mini(task(1, files_block="- Create: `tests/fx/v1_a.json`, `v1_b.json`, `v1_c.json` (frozen)",
                     git=("tests/fx/v1_*.json",)))
    p = core.parse_plan(text)
    assert [f.final for f in p.tasks[0].files] == ["tests/fx/v1_a.json", "tests/fx/v1_b.json", "tests/fx/v1_c.json"]
    assert p.flags == []


def test_identifiers_in_parentheses_are_not_paths():
    text = mini(task(1, files_block="- Modify: `src/job.py` (`backend_command` and `run.py`)"))
    p = core.parse_plan(text)
    assert [f.final for f in p.tasks[0].files] == ["src/job.py"]


def one(files_block=None, git=(), body="", files=("src/a.py",), pv=PV, deps="none"):
    return core.parse_plan(mini(task(1, files_block=files_block, git=git, body=body, files=files, deps=deps), pv=pv))


def test_files_that_declare_none_stay_quiet():
    # 'none (…)', 'No code changes.', 'Modify: none', 'covered by `test_x`': no file named, nothing to flag
    for block in ("- No code changes.", "- Modify: none", "- Test: covered by `test_x` (Task 1)",
                  "- none (runtime only)", "- N/A"):
        p = one(files_block=block)
        assert p.flags == [] and p.tasks[0].files == [], (block, [f.message() for f in p.flags])
    p = one(files=(), body="**Files:** none (the run only writes to `/srv/data`)")
    assert p.flags == [] and p.tasks[0].files == []
    # a none-looking entry that names a path is still parsed
    p = one(files_block="- Modify: no-op edit to `src/a.py`", git=("src/a.py",))
    assert [f.final for f in p.tasks[0].files] == ["src/a.py"] and p.flags == []


def test_output_and_read_labels_and_qualified_kinds():
    block = ("- Output: `figs/out.png`\n- **Writes:** `data/table.csv`\n- Reads: `data/raw.csv`\n"
             "- Modify (outputs): `src/a.py`\n- Create (new): `src/b.py`")
    p = one(files_block=block, git=("figs/out.png", "data/table.csv", "src/a.py", "src/b.py"))
    assert [(f.final, f.kind) for f in p.tasks[0].files] == [
        ("figs/out.png", "C"), ("data/table.csv", "C"), ("src/a.py", "M"), ("src/b.py", "C")]
    assert p.flags == [], [f.message() for f in p.flags]


def test_brace_and_angle_template_paths():
    assert core.expand_braces("figs/a.{png,pdf}") == ["figs/a.png", "figs/a.pdf"]
    assert core.expand_braces("{src, lib}/x.py") == ["src/x.py", "lib/x.py"]
    assert core.expand_braces("out/{cellid}.png") == ["out/{cellid}.png"]
    assert core.expand_braces("{a,b}/{c,d}.py") == ["a/c.py", "a/d.py", "b/c.py", "b/d.py"]
    assert len(core.expand_braces("{%s}" % ",".join("x%d.py" % k for k in range(200)))) == 64
    for s in ("out/{cellid}.png", "<figpath>/panel.png", ".claude/skills/<alias>/SKILL.md", "figs/a.{png,pdf}"):
        assert core.looks_like_path(s), s
    assert not core.looks_like_path("<alias>") and not core.looks_like_path("{x}")
    p = one(files_block="- Create: `figs/a.{png,pdf}`\n- Create: `figs/{cellid}.svg`",
            git=("figs/a.png", "figs/a.pdf", "figs/*.svg"))
    assert [f.final for f in p.tasks[0].files] == ["figs/a.png", "figs/a.pdf", "figs/{cellid}.svg"]
    assert p.flags == [], [f.message() for f in p.flags]


def test_template_entry_covers_the_concrete_git_add():
    p = one(files_block="- Create (output): `<figpath>/METHODS.md` (default `pkg/figs/`)\n- Create: `out/{cellid}.png`",
            git=("pkg/figs/METHODS.md", "out/s01.png"))
    assert p.flags == [], [f.message() for f in p.flags]
    p = one(files_block="- Create: `<figpath>/METHODS.md`", git=("pkg/figs/README.md",))
    assert [f.text for f in p.flags] == ["pkg/figs/README.md"]


def test_kind_line_path_inside_parentheses():
    p = one(files_block="- Modify: memory (`~/.claude/memory/x.md`)")
    assert [(f.final, f.kind, f.status) for f in p.tasks[0].files] == [("~/.claude/memory/x.md", "M", "outside")]
    assert p.flags == []


def test_git_add_from_another_folder_is_covered_once():
    body = "```bash\ncd ~/.claude && git add skills/x/SKILL.md\ncd pkg && git add sub/a.py fx/v1_*.json\n```"
    p = one(files_block="- Modify: `~/.claude/skills/x/SKILL.md`\n- Modify: `pkg/sub/a.py`\n"
                        "- Create: `pkg/fx/v1_a.json`", body=body)
    assert p.flags == [], [f.message() for f in p.flags]
    assert sorted(r.path for r in p.rows) == ["pkg/fx/v1_a.json", "pkg/sub/a.py", "~/.claude/skills/x/SKILL.md"]
    # a genuinely missing file is still flagged
    p = one(files_block="- Modify: `pkg/sub/a.py`", body="```bash\ncd pkg && git add sub/a.py sub/b.py\n```")
    assert [f.text for f in p.flags] == ["sub/b.py"]


def test_full_path_in_prose_resolves_a_short_name():
    text = mini(task(1, files_block="- Modify: `mod.py`", git=()))
    assert [f.rule for f in core.parse_plan(text).flags] == ["unresolved-path"]
    text = text.replace("**Goal:** g\n", "**Goal:** g\n\n**Architecture:** `pkg/deep/mod.py` holds the loader.\n")
    p = core.parse_plan(text)
    assert [(f.final, f.status) for f in p.tasks[0].files] == [("pkg/deep/mod.py", "resolved")]
    assert p.flags == []


def test_repo_root_file_resolves_when_it_exists(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "CLAUDE.md").write_text("x\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    plan_md = tmp_path / "docs" / "plan.md"
    assert core.git_root(str(plan_md)) == str(tmp_path)
    # `CLAUDE.md` alone matches neither a full path nor, below, one of two (ambiguous) full paths
    for extra in ("", "\n- Modify: `pkg/CLAUDE.md`\n- Modify: `web/CLAUDE.md`"):
        text = mini(task(1, files_block="- Modify: `CLAUDE.md`\n- Modify: `NOPE.md`" + extra, git=()))
        p = core.parse_plan(text, str(plan_md), None, core.git_root(str(plan_md)))
        assert [(f.final, f.status) for f in p.tasks[0].files][:2] == [("CLAUDE.md", "full"), ("NOPE.md", "unresolved")]
        assert [f.text for f in p.flags] == ["NOPE.md"]
        assert [f.text for f in core.parse_plan(text).flags] == ["CLAUDE.md", "NOPE.md"]   # no repository, no fallback


# --------------------------------------------------------------------------- task references, Patches, inline markdown

def test_task_refs_and_parse_patch():
    assert core.task_refs("copy fixtures · Task 1 fixtures") == [1]
    assert core.task_refs("Tasks 12 and 13") == [12, 13]
    assert core.task_refs("Tasks 5–7, Task 9") == [5, 6, 7, 9]
    assert core.task_refs("Tasks 2 to 4") == [2, 3, 4]
    assert core.task_refs("see `Task 9` in code") == []
    p = core.parse_patch("Task 9 · `backends/alpha.py`, `backends/beta.py` · record `used`")
    assert (p["task"], p["path"], p["paths"], p["note"]) == (
        9, "backends/alpha.py", ["backends/alpha.py", "backends/beta.py"], "record `used`")
    p = core.parse_patch("Task 2 · `src/a.py`")
    assert (p["task"], p["paths"], p["note"]) == (2, ["src/a.py"], "")
    p = core.parse_patch("Task 2 · adds a flag to `run()`")
    assert (p["task"], p["paths"], p["note"]) == (2, [], "adds a flag to `run()`")


def test_patches_line_with_several_paths_and_parts():
    text = mini(task(1, files=("src/a.py", "src/b.py")), task(2, deps="Task 1", files=("src/c.py",)),
                task(3, deps="Task 2", files=("src/d.py",),
                     extra="**Patches:** Task 1 · `src/a.py`, `src/b.py` · adds eviction; Task 1 · `src/b.py` · renames"))
    p = core.parse_plan(text)
    assert p.flags == []
    assert [(x["task"], x["paths"], x["note"]) for x in p.task_by_n[3].patches] == [
        (1, ["src/a.py", "src/b.py"], "adds eviction"), (1, ["src/b.py"], "renames")]


def test_md_inline_escapes_and_links():
    out = core.md_inline("`x<y>` and **b** [d](https://e.org/a?b=1&c=2) [bad](javascript:alert(1)) <i>")
    assert out.startswith("<code>x&lt;y&gt;</code> and <strong>b</strong> ")
    assert '<a href="https://e.org/a?b=1&amp;c=2" target="_blank" rel="noopener">d</a>' in out
    assert 'href="javascript' not in out and "&lt;i&gt;" in out


# --------------------------------------------------------------------------- task_brief.py command line

def run_brief(*args):
    return subprocess.run([sys.executable, str(TASK_BRIEF)] + [str(a) for a in args],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def copy_fixture(name: str, tmp_path: Path) -> Path:
    """The fixture copied outside any repository (--list resolves files against the git root above PLAN)."""
    p = tmp_path / name
    shutil.copyfile(str(FIX / name), str(p))
    return p


@pytest.mark.parametrize("name", ["clean.md", "good.md", "leaky.md", "old_forms.md"])
def test_cli_task_text_byte_for_byte(name):
    text = read(FIX / name)
    plan = core.parse_plan(text)
    assert plan.tasks
    for t in plan.tasks:
        r = run_brief(FIX / name, t.key)
        assert r.returncode == 0 and r.stderr == b""
        assert r.stdout == core.task_brief(text, t.key).encode("utf-8", "surrogateescape")
        assert r.stdout.startswith(b"#")


def test_cli_crlf_and_invalid_bytes_pass_through(tmp_path):
    p = tmp_path / "bytes.md"
    p.write_bytes(b"# t\r\n\r\n### Task 1: a\r\n\r\nbad \xff\xfe bytes\r\n### Task 2: b\r\nx")
    assert run_brief(p, 1).stdout == b"### Task 1: a\r\n\r\nbad \xff\xfe bytes\r\n"
    assert run_brief(p, 2).stdout == b"### Task 2: b\r\nx\n"


def test_cli_out_writes_the_file(tmp_path):
    out = tmp_path / "brief.md"
    r = run_brief(FIX / "clean.md", 3, "--out", out)
    assert r.returncode == 0 and r.stdout == b""
    assert out.read_bytes() == run_brief(FIX / "clean.md", 3).stdout
    assert out.read_bytes().startswith(b"### Task 3: Read-through render\n")


def test_cli_missing_task_exits_2():
    r = run_brief(FIX / "clean.md", 99)
    assert r.returncode == 2 and r.stdout == b"" and b"no task 99 in " in r.stderr
    r = run_brief(FIX / "leaky.md", 4)            # '##Task 4' is no task heading
    assert r.returncode == 2 and r.stdout == b""


def test_cli_list(tmp_path):
    r = run_brief(copy_fixture("clean.md", tmp_path), "--list")
    assert r.returncode == 0
    assert r.stdout.decode("utf-8") == ("1\tOn-disk cache store\t-\n2\tSpec keys\t1\n"
                                        "3\tRead-through render\t1,2\n4\tOperator notes\t3\n")


def test_cli_list_json(tmp_path):
    r = run_brief(copy_fixture("clean.md", tmp_path), "--list", "--json")
    assert r.returncode == 0
    tasks = json.loads(r.stdout.decode("utf-8"))
    assert [(t["n"], t["title"], t["depends"]) for t in tasks] == [
        (1, "On-disk cache store", []), (2, "Spec keys", [1]), (3, "Read-through render", [1, 2]),
        (4, "Operator notes", [3])]
    assert all(set(t) == {"n", "title", "depends", "files"} for t in tasks)
    assert tasks[1]["files"] == [{"kind": "create", "path": "widgets/keys.py"},
                                 {"kind": "modify", "path": "widgets/cache.py"},
                                 {"kind": "test", "path": "tests/test_keys.py"}]
    assert tasks[3]["files"] == [{"kind": "create", "path": "docs/cache.md"},
                                 {"kind": "modify", "path": "/etc/widgets/widgets.conf"}]
    moved = json.loads(run_brief(copy_fixture("old_forms.md", tmp_path), "--list", "--json").stdout.decode("utf-8"))
    assert [f for f in moved[1]["files"] if f["kind"] == "move"] == [
        {"kind": "move", "path": "tests/test_old.py"}, {"kind": "move", "path": "tests/io/test_old.py"}]


@pytest.mark.parametrize("args", [(), ("1", "--list"), ("1", "--json"), ("--list", "--out", "x.md"), ("1b",),
                                  ("--json",)])
def test_cli_usage_errors_exit_2(args):
    r = run_brief(FIX / "clean.md", *args)
    assert r.returncode == 2 and r.stdout == b"" and b"usage:" in r.stderr


@pytest.mark.skipif(not REGRESSION_DIR, reason="PLAN_REGRESSION_DIR not set")
def test_cli_every_regression_plan(tmp_path):
    plans = sorted(Path(REGRESSION_DIR).glob("*.md"))
    assert plans, "no .md files in %s" % REGRESSION_DIR
    out = tmp_path / "brief.md"
    for p in plans:
        text = read(p)
        listed = tb.task_list(text, str(p), core.git_root(str(p)))
        keys = [t.key for t in core.parse_plan(text).tasks]
        assert [t["n"] for t in listed] == [int(k) for k in keys], p.name
        for key in keys:
            assert tb.main([str(p), key, "--out", str(out)]) == 0
            assert out.read_bytes() == core.task_brief(text, key).encode("utf-8", "surrogateescape"), (p.name, key)
