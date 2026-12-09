"""The plan checks itself and its decisions file: test command, placeholders, interfaces, test
expectations, done commands, pinned Review Focus lines, the decisions file (Asked line, ids, Open
items), the `Only … change.` scope; decisions with no real choice and the id tags on the page.
Symbol pointers and the Architecture heading: test_facts_terms_keys.py.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest <this dir> -q -p no:cacheprovider
"""
import pytest

from test_render_plan import ASKED_TEXT, GOOD_DEC, T1_DONE, build, build_in, good_text, mutate, rp

DEC = GOOD_DEC.read_text(encoding="utf-8")


def errs(m, rule):
    return [e for e in m.errors if e.rule == rule]


def line_of(text: str, needle: str) -> int:
    """1-based line of the only line holding ``needle``."""
    hits = [k for k, ln in enumerate(text.split("\n"), 1) if needle in ln]
    assert len(hits) == 1, (needle, hits)
    return hits[0]


# --------------------------------------------------------------------------- test command

def test_test_command_is_required_in_global_constraints():
    m = build(mutate("- Test command: `python -m pytest tests -q`\n", ""))
    e = errs(m, "test-command-missing")
    assert len(e) == 1 and e[0].line == line_of(good_text(), "## Global Constraints")
    # the bold form plan_execute also reads
    bold = mutate("- Test command: `python -m pytest tests -q`", "- **Test command:** `python -m pytest tests -q`")
    assert build(bold).errors == []
    # a Test command line outside Global Constraints does not count
    moved = mutate("- Test command: `python -m pytest tests -q`\n", "")
    moved = mutate("## Review Focus\n", "## Review Focus\n\n- Test command: `pytest -q`\n", moved)
    assert errs(build(moved), "test-command-missing")


# --------------------------------------------------------------------------- placeholders

PLACE = "1. Write `docs/cache.md`:"


@pytest.mark.parametrize("word,hit", [
    ("TBD", "TBD"), ("TODO", "TODO"), ("FIXME", "FIXME"), ("similar to Task 1", "similar to Task"),
    ("Same as Task 2", "Same as Task"), ("as in Task 1", "as in Task"), ("Handle edge cases", "Handle edge cases"),
    ("retry as needed", "as needed"), ("a, b, etc.", "etc."), ("<FILE NAME>", "<FILE NAME>"),
    ("<ID>", "<ID>"), ("<KEY_V2>", "<KEY_V2>"), ("`root / <KEY_V2>`", "<KEY_V2>"),
    ("same as Tasks 1 and 3", "same as Tasks"), ("similar to Tasks 2 and 3", "similar to Tasks"),
    ("As in Tasks 1", "As in Tasks"),
    ("run `ls ~/.cache/<SPEC_KEY>`", "<SPEC_KEY>"),                  # a span with no comment marker
])
def test_placeholders_are_errors_not_flags(word, hit):
    txt = mutate(PLACE, "1. " + word + "; write `docs/cache.md`:")
    m = build(txt)
    e = errs(m, "placeholder")
    assert [(x.line, x.text) for x in e] == [(line_of(txt, "; write `docs/cache.md`:"), hit)]
    assert m.flags == [] and "placeholder" not in rp.RULE_TEXT


@pytest.mark.parametrize("new", [
    "1. Keep the `TODO` markers; write `docs/cache.md`:",          # in a code span
    "1. A todo list and a fixme note; write `docs/cache.md`:",     # TBD / TODO / FIXME are case-sensitive
    "1. Tasks etcetera; write `docs/cache.md`:",                   # `etc.` needs its dot
    "1. As in the store; write `docs/cache.md`:",                  # `as in Task` needs `Task`
    "1. Keep <N> copies; write `docs/cache.md`:",                   # one capital letter is no stand-in
    "1. Show `ls ~/.cache/widgets  # one file per <SPEC_KEY>`; write `docs/cache.md`:",   # comment in a span
    "1. Show `x = 1  // per <SPEC_KEY>`; write `docs/cache.md`:",
])
def test_placeholder_words_stay_quiet(new):
    assert build(mutate(PLACE, new)).errors == []


def test_placeholder_inside_a_fence_is_quiet():
    fenced = "```python\n# TODO: similar to Task 1, etc.\nx = 1\n```\n\n**Tests:**"
    m = build(mutate("**Tests:**\n- `test_put_get`", fenced + "\n- `test_put_get`"))
    assert errs(m, "placeholder") == []


# --------------------------------------------------------------------------- interfaces

def test_interfaces_parse_and_consumes_equal_a_produces_line():
    m = build(good_text())
    t1, t2, t3, _ = m.plan.tasks
    assert [(k, s) for k, s, _, _ in t1.interfaces] == [
        ("produces", "`Store(root: Path)`"), ("produces", "`Store.put(key: str, data: bytes) -> None`"),
        ("produces", "`Store.get(key: str) -> bytes | None`")]
    assert [(k, s, n) for k, s, n, _ in t3.interfaces] == [
        ("consumes", "`Store.get(key: str) -> bytes | None`", 1), ("consumes", "`spec_key(spec: dict) -> str`", 2)]
    assert m.errors == []
    txt = mutate("- Consumes: `Store.get(key: str) -> bytes | None` (Task 1)",
                 "- Consumes: `Store.get(key: str) -> Optional[bytes]` (Task 1)")
    e = errs(build(txt), "interface-mismatch")
    assert len(e) == 1 and e[0].line == line_of(txt, "Optional[bytes]") and "Task 1" in e[0].message
    assert e[0].text == "`Store.get(key: str) -> Optional[bytes]`"
    # a space more is a different line: character for character
    txt = mutate("`spec_key(spec: dict) -> str` (Task 2)", "`spec_key(spec: dict)  -> str` (Task 2)")
    assert len(errs(build(txt), "interface-mismatch")) == 1
    e = errs(build(mutate("`spec_key(spec: dict) -> str` (Task 2)", "`spec_key(spec: dict) -> str`")),
             "interface-mismatch")
    assert len(e) == 1 and "(Task N)" in e[0].message


# --------------------------------------------------------------------------- tests and done when

SECOND_RENDER = "- `test_second_render_hits`: render one spec twice → `engine.draw` runs once"


def test_every_tests_item_states_its_expectation():
    txt = mutate(SECOND_RENDER, "- `test_second_render_hits`: render one spec twice")
    e = errs(build(txt), "tests-expectation")
    assert [(x.line, x.text) for x in e] == [(line_of(txt, "render one spec twice"),
                                              "`test_second_render_hits`: render one spec twice")]
    assert "no `→`" in e[0].message
    # the arrow may sit on a continuation line of the item
    txt = mutate(SECOND_RENDER, "- `test_second_render_hits`: render one spec twice\n  → `engine.draw` runs once")
    assert build(txt).errors == []


@pytest.mark.parametrize("expected,ok", [
    ("`engine.draw` runs once", True),                    # a code span
    ("the engine runs 1 time", True),                     # a number
    ("returns `None`", True),
    ("sleeps `[0.5, 1.0]`; 3 calls", True),
    ("works", False),
    ("the engine runs once", False),
    ("equal keys", False),
    ("", False),
])
def test_tests_expectation_names_a_value(expected, ok):
    txt = mutate(SECOND_RENDER, "- `test_second_render_hits`: `render(spec)` twice → " + expected)
    e = errs(build(txt), "tests-expectation")
    assert (e == []) == ok, [x.format() for x in e]
    if not ok:
        assert len(e) == 1 and "after `→`" in e[0].message and e[0].line == line_of(txt, "`render(spec)` twice")
    # the value may sit on a continuation line; a code span before the arrow does not count
    txt = mutate(SECOND_RENDER, "- `test_second_render_hits`: render one spec twice →\n  `engine.draw` runs once")
    assert build(txt).errors == []
    txt = mutate(SECOND_RENDER, "- `test_second_render_hits`: `render(spec)` twice → it works")
    assert len(errs(build(txt), "tests-expectation")) == 1


GOOD_SECOND = "`python -c 'print(1)'` prints `1`"


@pytest.mark.parametrize("done,fault", [
    # a command that must pass, then one more runnable check with its expected output
    ("`python -m pytest tests -q` passes; " + GOOD_SECOND, None),
    ("the test command passes; " + GOOD_SECOND, None),
    ("The test command passes and `make check` prints `ok`", None),
    ("`make test` passes; " + GOOD_SECOND, None),                               # any command may be the first
    ("`grep -q widgets docs/cache.md` succeeds; `grep -c spec docs/cache.md` prints `2`", None),
    ("the test command passes; `FETCH_RETRIES=1 python cli.py http://127.0.0.1:9/ name` exits `1`", None),
    ("the test command passes; `python cli.py x 2>&1 | grep -c Traceback` prints `0`", None),
    # no command at all
    ("the store works", "names no command"),
    ("`spec_key({})` is 64 hex characters", "names no command"),
    ("`docs/cache.md` names `~/.cache/widgets`", "names no command"),
    ("`x == 1` holds", "names no command"),
    # nothing runnable follows the command
    ("`python -m pytest tests -q` passes", "second check"),
    ("the test command passes", "second check"),
    ("`make test` passes", "second check"),
    ("the test command passes; `load_settings({})` equals `Settings(retries=3)`", "second check"),
    ("the test command passes; `docs/cache.md` names `~/.cache/widgets`", "second check"),
    ("the test command passes; `python -m pytest tests -q` prints `5 passed`", "second check"),
    ("the test command passes; with `FETCH_RETRIES=1`, the CLI prints one line", "second check"),
    # the second command states no expected output
    ("the test command passes; `python cli.py http://127.0.0.1:9/ name`", "expected output"),
    ("the test command passes; `python cli.py x`; `python cli.py y`", "expected output"),
    # a grep over source files checks code shape, not behaviour
    ('the test command passes; `grep -n "except urllib.error.URLError" fetch.py` prints nothing', "code shape"),
    ("the test command passes; `rg -q retry src/fetch.py` fails", "code shape"),
    ("the test command passes; `grep -rn TODO --include=*.py .` prints nothing", "code shape"),
    ("the test command passes; `git grep -n spec_key -- widgets/keys.py` prints one line", "code shape"),
    ("the test command passes; `grep -e spec_key -c widgets/keys.py` prints `1`", "code shape"),
    ("`grep -q Store widgets/cache.py` succeeds; " + GOOD_SECOND, "code shape"),
    # the second command is followed by an output clause: prints / outputs / returns / shows / exits
    # and a code span or a number, or `no output` / `prints nothing`
    ("the test command passes; `python cli.py x` outputs `y`", None),
    ("the test command passes; `python -c 'print(1)'` returns `1`", None),
    ("the test command passes; `python cli.py x` shows 2 lines", None),
    ("the test command passes; `python -c 'print(64)'` prints 64", None),
    ("the test command passes; `python cli.py x` prints nothing", None),
    ("the test command passes; `python cli.py x` gives no output", None),
    ("the test command passes; `python -m textstats a.toml --min-length 50`, run from the repo root, exits `0` "
     "with no output", None),
    ("the test command passes; `python cli.py x` prints `True 1`", None),     # a value span that reads as a command
    ("the test command passes; also run `python -c 'print(1)'` afterwards", "expected output"),
    ("the test command passes; `max_entries default` is `500`", "expected output"),
    ("the test command passes; `python cli.py x` succeeds", "expected output"),
    ("the test command passes; `python cli.py x` prints the result", "expected output"),
    # a recursive search over a folder, or a source file piped into grep, is a code-shape grep too
    ("the test command passes; `grep -rl /srv/data/widgets/tmp widgets/` prints nothing", "code shape"),
    ("the test command passes; `grep -Rn retry src` prints nothing", "code shape"),
    ("the test command passes; `grep --recursive -c retry .` prints `0`", "code shape"),
    ("the test command passes; `rg -c retry src/` prints `0`", "code shape"),
    ("the test command passes; `git grep -n spec_key widgets/` prints `0`", "code shape"),
    ("the test command passes; `ag retry lib` prints nothing", "code shape"),
    ("the test command passes; `cat widgets/render.py | grep -c /srv/data/widgets/tmp` prints `0`", "code shape"),
    ("the test command passes; `head -n 40 fetch.py | grep -q retry` exits `1`", "code shape"),
    ("the test command passes; `sed -n 1,9p fetch.py | rg retry` prints nothing", "code shape"),
    ("the test command passes; `grep -rc cache --include=*.md docs/` prints `3`", None),
    ("the test command passes; `rg -c cache -t md docs/` prints `3`", None),
    ("the test command passes; `rg -c cache -g '*.md' docs/ 2>/dev/null` prints `3`", None),
    ("the test command passes; `rg -m 1 -c cache docs/cache.md` prints `1`", None),
    ("the test command passes; `cat docs/cache.md | grep -c cache` prints `1`", None),
])
def test_done_when_needs_a_command_and_a_runnable_second_check(done, fault):
    txt = mutate(T1_DONE, "**Done when:** %s\n\n---\n\n### Task 2" % done)
    m = build(txt)
    e = errs(m, "done-command")
    if fault is None:
        assert e == [], [x.format() for x in e]
    else:
        assert len(e) == 1 and fault in e[0].message, [x.format() for x in m.errors]
        assert e[0].line == line_of(txt, "### Task 2: Spec keys") - 4 and e[0].text == done
    assert [x.rule for x in m.errors if x.rule != "done-command"] == []


@pytest.mark.parametrize("cmd,hit", [
    ("grep --regexp retry docs/", False),            # `--regexp` is not `-r`
    ("grep -rneretry src", True),                    # -r -n -e, the pattern attached
    ("rg -g '!*.md' retry docs/", True),             # an excluding glob limits nothing
    ("rg -c cache docs/cache.md 2>/dev/null", False),   # a redirect is no folder operand
    ("rg -c cache docs/cache.md > out", False),
    ("tail -n 5 run.log | grep -c error", False),    # a log piped into grep checks behaviour
])
def test_code_shape_grep_edges(cmd, hit):
    assert rp.code_shape_grep(cmd) is hit


# --------------------------------------------------------------------------- Review Focus pins

def test_review_focus_lines_are_pinned_by_a_named_test():
    m = build(good_text())
    assert m.errors == []
    old = "Pinned by `test_key_changes_with_spec` in Task 2."
    for new, why in (("Pinned in Task 2.", "must end"), ("Pinned by `test_nope` in Task 2.", "`test_nope`"),
                     ("Pinned by `test_put_get` in Task 2.", "Task 2"),
                     ("Pinned by `test_key_changes_with_spec` in Task 9.", "Task 9")):
        txt = mutate(old, new)
        e = errs(build(txt), "focus-unpinned")
        assert len(e) == 1 and e[0].line == line_of(txt, new) and why in e[0].message, (new, e)
    e = errs(build(mutate("A spec edited after caching → the next render misses.",
                          "A spec edited after caching misses.")), "focus-unpinned")
    assert len(e) == 1 and "→" in e[0].message


# --------------------------------------------------------------------------- the decisions file

def test_decisions_file_resolves_from_the_repo_root_then_the_plan_folder(tmp_path):
    repo = tmp_path / "repo"
    (repo / "docs" / "plans").mkdir(parents=True)
    (repo / "docs" / "plans" / "x.decisions.md").write_text(DEC, encoding="utf-8")
    (repo / "widgets").mkdir()
    (repo / "widgets" / "engine.py").write_text("")            # the plan's `%% file` pointers resolve
    (repo / "widgets" / "render.py").write_text("")            # the file the plan modifies
    txt = mutate("`good.decisions.md`", "`docs/plans/x.decisions.md`")
    plan = repo / "docs" / "plans" / "x.md"
    m = rp.build(txt, str(plan), "x.md", str(repo))                 # relative to the repository root
    assert m.decisions.path == str(repo / "docs" / "plans" / "x.decisions.md") and m.errors == []
    e = errs(rp.build(txt, str(plan), "x.md", None), "decisions-missing")   # no root: the plan folder only
    assert [x.text for x in e] == ["docs/plans/x.decisions.md"]
    # the bare name next to the plan resolves with or without a repository root
    bare = mutate("`docs/plans/x.decisions.md`", "`x.decisions.md`", txt)
    for root in (str(repo), None):
        m = rp.build(bare, str(plan), "x.md", root)
        assert m.decisions.path == str(repo / "docs" / "plans" / "x.decisions.md") and m.errors == []


def test_decisions_file_resolves_from_the_plans_own_repo_when_rendered_against_a_worktree(tmp_path):
    # a run renders with --repo-root <worktree>; the plan and its decisions file stay in the main
    # checkout's git-ignored plans folder, named from that checkout's root
    main, wt = tmp_path / "main", tmp_path / "wt"
    (main / ".git").mkdir(parents=True)
    (main / "docs" / "plans").mkdir(parents=True)
    (main / "docs" / "plans" / "x.decisions.md").write_text(DEC, encoding="utf-8")
    (wt / "widgets").mkdir(parents=True)
    (wt / "widgets" / "engine.py").write_text("")
    (wt / "widgets" / "render.py").write_text("")
    txt = mutate("`good.decisions.md`", "`docs/plans/x.decisions.md`")
    m = rp.build(txt, str(main / "docs" / "plans" / "x.md"), "x.md", str(wt))
    assert m.decisions.path == str(main / "docs" / "plans" / "x.decisions.md") and m.errors == []


def test_decisions_missing_names_the_fault():
    e = errs(build(mutate("**Decisions:** `good.decisions.md`\n", "")), "decisions-missing")
    assert len(e) == 1 and "no `**Decisions:**` line" in e[0].message and e[0].line == 1
    txt = mutate("`good.decisions.md`", "`no-such.decisions.md`")
    e = errs(build(txt), "decisions-missing")
    assert len(e) == 1 and e[0].text == "no-such.decisions.md" and e[0].line == line_of(txt, "**Decisions:**")


def test_asked_line_equals_the_decisions_file(tmp_path):
    e = errs(build(mutate(ASKED_TEXT, "Cache rendered widgets on disk")), "asked-mismatch")
    assert len(e) == 1 and e[0].line == line_of(good_text(), ASKED_TEXT) and ASKED_TEXT in e[0].message
    m = build_in(tmp_path, decisions=DEC.replace("**Asked:** " + ASKED_TEXT + "\n", ""))
    assert [x.rule for x in m.errors] == ["asked-mismatch"] and "no `**Asked:**`" in m.errors[0].message


def test_ids_match_the_decisions_file(tmp_path):
    m = build(good_text())
    assert [it.label for it in m.view.decisions][0] == "cache lives under `~/.cache/widgets`"
    # an id the decisions file lacks, and the file's id the Plan View lacks: one error each
    e = errs(build(mutate("- D1 cache lives", "- D3 cache lives")), "id-mismatch")
    assert sorted(x.text for x in e) == ["D1", "D3"]
    # the wrong letter for the section
    e = errs(build(mutate("- D1 cache lives", "- A1 cache lives")), "id-mismatch")
    assert any("A1" == x.text and "Decisions" in x.message for x in e)
    # twice in the Plan View
    e = errs(build(mutate("- D1 cache lives", "- D2 cache lives")), "id-mismatch")
    assert sorted(x.text for x in e) == ["D1", "D2"]
    # no id at all
    e = errs(build(mutate("- D1 cache lives", "- cache lives")), "id-mismatch")
    assert {x.text for x in e} == {"cache lives under `~/.cache/widgets`", "D1"}
    # an id in the decisions file that the Plan View lacks
    m = build_in(tmp_path, decisions=DEC.replace(
        "## Not in this plan\n", "## Not in this plan\n- N2 a second cache per user · not asked for\n"))
    e = errs(m, "id-mismatch")
    assert [x.text for x in e] == ["N2"] and "not in the Plan View" in e[0].message


def test_open_items_must_be_settled_or_deferred(tmp_path):
    m = build_in(tmp_path, decisions=DEC.replace("## Open\n", "## Open\n- evict by size or by count?\n"))
    e = errs(m, "open-items")
    assert [(x.line, x.text) for x in e] == [(line_of(good_text(), "**Decisions:**"), "evict by size or by count?")]
    m = build_in(tmp_path, decisions=DEC.replace(
        "## Open\n", "## Open\n- evict by size or by count? · deferred: user said after launch\n"))
    assert m.errors == []
    # `· deferred:` needs at least one word after it
    for tail in (" · deferred:", " · deferred:   ", " · deferred: —"):
        m = build_in(tmp_path, decisions=DEC.replace("## Open\n", "## Open\n- evict by size or by count?%s\n" % tail))
        e = errs(m, "open-items")
        assert [x.text for x in e] == ["evict by size or by count?" + tail.rstrip()], tail
        assert "word" in e[0].message


def test_files_stay_inside_the_only_constraint():
    txt = mutate("- Create: `docs/cache.md`", "- Create: `notes/cache.md`")
    e = errs(build(txt), "outside-scope")
    assert [(x.line, x.text) for x in e] == [(line_of(txt, "- Create: `notes/cache.md`"), "notes/cache.md")]
    # a file named in the constraint covers only itself
    txt = mutate("- Only `widgets/`, `tests/` and `docs/` change.",
                 "- Only `widgets/cache.py`, `widgets/keys.py`, `widgets/render.py`, `tests/` and `docs/cache.md` change.")
    assert build(txt).errors == []
    txt2 = mutate("- Create: `docs/cache.md`", "- Create: `docs/cache.md`\n- Create: `docs/cache2.md`", txt)
    assert [x.text for x in errs(build(txt2), "outside-scope")] == ["docs/cache2.md"]
    # no `Only … change.` line: no scope to check
    txt = mutate("- Only `widgets/`, `tests/` and `docs/` change.", "- Keep the diff small.")
    assert build(mutate("- Create: `docs/cache.md`", "- Create: `notes/cache.md`", txt)).errors == []


def _repo_with(tmp_path, paths):
    """good.md's decisions file and the given repo files under tmp_path (the repo root)."""
    (tmp_path / "good.decisions.md").write_text(DEC, encoding="utf-8")
    for p in paths:
        (tmp_path / p).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / p).write_text("", encoding="utf-8")


def test_modify_needs_a_file_in_the_repo_or_an_earlier_create(tmp_path):
    txt = good_text()
    # widgets/cache.py is created by an earlier task; widgets/render.py and engine.py already exist
    _repo_with(tmp_path, ["widgets/__init__.py", "widgets/render.py", "widgets/engine.py"])
    m = rp.build(txt, str(tmp_path / "good.md"), "good.md", str(tmp_path))
    assert errs(m, "modify-missing") == []
    (tmp_path / "widgets" / "render.py").unlink()
    m = rp.build(txt, str(tmp_path / "good.md"), "good.md", str(tmp_path))
    e = errs(m, "modify-missing")
    assert [(x.line, x.text) for x in e] == [(line_of(txt, "- Modify: `widgets/render.py`"), "widgets/render.py")]
    # no repository behind the plan: nothing to check against
    assert errs(build(txt), "modify-missing") == []


def test_modify_of_a_file_a_later_task_creates_is_an_error(tmp_path):
    txt = mutate("- Modify: `widgets/cache.py`", "- Modify: `widgets/later.py`")
    txt = mutate("- Create: `docs/cache.md`", "- Create: `docs/cache.md`\n- Create: `widgets/later.py`", txt)
    _repo_with(tmp_path, ["widgets/__init__.py", "widgets/render.py", "widgets/engine.py"])
    m = rp.build(txt, str(tmp_path / "good.md"), "good.md", str(tmp_path))
    assert [x.text for x in errs(m, "modify-missing")] == ["widgets/later.py"]


def test_test_command_files_are_in_the_repo_or_guarded(tmp_path):
    cmd = "- Test command: `python -m pytest tests -q`"
    repo_files = ["widgets/__init__.py", "widgets/render.py", "widgets/engine.py"]
    _repo_with(tmp_path, repo_files)

    def rule(command):
        txt = mutate(cmd, "- Test command: `%s`" % command)
        m = rp.build(txt, str(tmp_path / "good.md"), "good.md", str(tmp_path))
        return [(x.line, x.text, x.message) for x in errs(m, "test-command-file")], txt

    # folders, flags and absolute, home or variable paths are not checked
    assert rule("/opt/env/bin/python3.9 -m pytest tests -q && ~/bin/x.sh && $HOME/a/b.py")[0] == []
    # a file in the repository
    assert rule("python -m pytest widgets/render.py -q")[0] == []
    # a file no task creates
    got, txt = rule("python -m pytest tests -q && python ./tools/check.py")
    assert [(ln, p) for ln, p, _ in got] == [(line_of(txt, "- Test command:"), "tools/check.py")]
    assert "no task creates" in got[0][2]
    # a file the first task creates: the suite never runs before it
    assert rule("python tests/test_cache.py::test_a")[0] == []
    # a file a later task creates: an error until the command guards it
    got, txt = rule("python tests/test_keys.py::test_a")
    assert [p for _, p, _ in got] == ["tests/test_keys.py"] and "Task 2" in got[0][2] and "guard it" in got[0][2]
    assert rule("{ [ ! -e tests/test_keys.py ] || python tests/test_keys.py; }")[0] == []
    assert rule("{ [ ! -e tests/test_keys.pyc ] || python tests/test_keys.py; }")[0] != []
    # no repository behind the plan: nothing to check against
    assert errs(build(mutate(cmd, "- Test command: `python tools/check.py`")), "test-command-file") == []


# --------------------------------------------------------------------------- decisions with no real choice

def test_no_choice_decisions_are_quiet_and_not_counted(tmp_path):
    dec = DEC.replace("· rejected: `id(spec)` (a mutated spec keeps its id)", "· rejected: none (no real choice)")
    m = build_in(tmp_path, decisions=dec)
    assert m.errors == [] and (m.counts["decisions"], m.counts["choices"]) == (2, 1)
    page = rp.render_html(m)
    assert '<h2 data-m="title">3 need you · 1 to check</h2>' in page      # 1 choice + 1 step + 1 assumption
    strip = page[page.index('data-m="needs"'):page.index("</div>", page.index('data-m="needs"'))]
    assert '<span data-m="label">1 decision</span>' in strip
    blk = page[page.index('id="decisions"'):page.index("</ul>", page.index('id="decisions"'))]
    assert blk.count('<li class="row">') == 1 and blk.count('<li class="row quiet">') == 1
    quiet = blk.split('<li class="row quiet">')[1]
    assert '<span data-m="label">key is sha256 of the canonical spec</span>' in quiet and "no real choice" in quiet
    side = rp.sidecar(m)
    assert [(d["id"], d["choice"]) for d in side["decisions"]] == [("D1", True), ("D2", False)]
    # the good fixture: both are real choices
    m = build(good_text())
    assert (m.counts["decisions"], m.counts["choices"]) == (2, 2)


def test_ids_show_as_tags_outside_the_label():
    page = rp.render_html(build(good_text()))
    assert ('<span class="rid">D1</span><span class="rl"><span data-m="label">cache lives under '
            '<code>~/.cache/widgets</code></span>') in page
    assert '<span class="rid">A1</span><span class="rl"><span data-m="label">renderer output' in page
    assert '<span class="rid">N1</span><span class="rl"><span data-m="label">size-based eviction</span>' in page


# --------------------------------------------------------------------------- overruled, added and default decisions

MARKS = [("overruled", "overruled by user", "overrule-hidden"),
         ("added", "added by user", "added-hidden"),
         ("default", "default on proceed", "default-hidden"),
         ("inherited", "inherited from repo", "inherited-hidden")]
D2_VIEW = "- D2 key is sha256 of the canonical spec · Task 2"
D2_FILE = "- D2 key is sha256 of the canonical spec · a changed spec"


def marked_dec(phrase: str) -> str:
    assert DEC.count(D2_FILE) == 1
    return DEC.replace(D2_FILE, "- D2 key is sha256 of the canonical spec · %s · a changed spec" % phrase)


@pytest.mark.parametrize("mark,phrase,rule", MARKS)
def test_decision_markers_show_as_chips(tmp_path, mark, phrase, rule):
    # the marker sits before or after the task chips and is no part of the label
    for top in ("- D2 key is sha256 of the canonical spec · %s · Task 2" % mark,
                "- D2 key is sha256 of the canonical spec · Task 2 · %s" % mark):
        m = build_in(tmp_path, mutate(D2_VIEW, top), marked_dec(phrase))
        assert m.errors == [], [e.format() for e in m.errors]
        d1, d2 = m.view.decisions
        assert (d2.label, d2.tasks, d2.markers) == ("key is sha256 of the canonical spec", [2], [mark])
        assert d1.markers == [] and (m.counts["decisions"], m.counts["choices"]) == (2, 2)
    page = rp.render_html(m)
    blk = page[page.index('id="decisions"'):page.index("</ul>", page.index('id="decisions"'))]
    row1, row2 = blk.split('<li class="row">')[1:]
    assert 'class="tag mk"' not in row1
    assert ('<span data-m="label">key is sha256 of the canonical spec</span></span>'
            '<span class="tag mk">%s</span>' % phrase) in row2
    side = rp.sidecar(m)
    assert [(d["id"], d["markers"]) for d in side["decisions"]] == [("D1", []), ("D2", [mark])]
    assert [side["counts"][k] for k in ("overruled", "added", "defaults", "inherited")] == [int(mark == x) for x in
                                                                              ("overruled", "added", "default",
                                                                               "inherited")]


@pytest.mark.parametrize("mark,phrase,rule", MARKS)
def test_a_marker_the_plan_view_hides_is_an_error(tmp_path, mark, phrase, rule):
    m = build_in(tmp_path, decisions=marked_dec(phrase))
    e = errs(m, rule)
    assert [(x.line, x.text) for x in e] == [(line_of(good_text(), D2_VIEW), "D2")]
    assert "` · %s`" % mark in e[0].message and [x.rule for x in m.errors] == [rule]
    # the phrase only in the ⓘ sub-bullet is still hidden
    txt = mutate(D2_VIEW, D2_VIEW + "\n  - %s" % phrase.capitalize())
    assert [x.rule for x in build_in(tmp_path, txt, marked_dec(phrase)).errors] == [rule]


def test_a_marker_the_decisions_file_does_not_state_is_an_error(tmp_path):
    txt = mutate(D2_VIEW, "- D2 key is sha256 of the canonical spec · overruled · Task 2")
    e = errs(build_in(tmp_path, txt), "marker-unfounded")
    assert [(x.line, x.text) for x in e] == [(line_of(txt, "· overruled ·"), "D2 · overruled")]
    assert "overruled by user" in e[0].message


def test_markers_count_zero_words(tmp_path):
    ten = "key is the sha256 hex digest of the canonical spec"
    assert rp.count_words(ten) == 10
    dec = marked_dec("added by user")
    assert build_in(tmp_path, mutate(D2_VIEW, "- D2 %s · added · Task 2" % ten), dec).errors == []
    got = [e.rule for e in build_in(tmp_path, mutate(D2_VIEW, "- D2 %s now · added · Task 2" % ten), dec).errors]
    assert got == ["item-label-length"]


def test_added_decisions_show_on_the_asked_line(tmp_path):
    page = rp.render_html(build(good_text()))
    assert 'data-m="asked-added"' not in page
    m = build_in(tmp_path, mutate(D2_VIEW, "- D2 key is sha256 of the canonical spec · added · Task 2"),
                 marked_dec("added by user"))
    page = rp.render_html(m)
    hd = page[page.index('data-m="asked"'):page.index('data-m="tiles"')]
    assert '<a class="ax" data-m="asked-added" href="#decisions">+ 1 added</a>' in hd


# --------------------------------------------------------------------------- workflow spanning tasks

def test_workflow_caption_may_name_several_tasks():
    txt = mutate("A miss renders once, then caches · Task 3", "A miss renders once, then caches · Task 2, Task 3")
    m = build(txt)
    assert m.errors == []
    (wf,) = [d for d in m.view.diagrams if d.block == "workflow"]
    assert wf.tasks == [2, 3]
    page = rp.render_html(m)
    sec = page[page.index('id="workflow"'):page.index("</section>", page.index('id="workflow"'))]
    cap = sec[sec.index("<figcaption"):sec.index("</figcaption>")]
    assert cap.index(rp.task_chip(m, 2)) < cap.index(rp.task_chip(m, 3))
    bad = mutate("A miss renders once, then caches · Task 3", "A miss renders once, then caches · Task 3, Task 9")
    assert [e.rule for e in build(bad).errors] == ["caption-unknown-task"]
