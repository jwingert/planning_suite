"""Tests for render_plan.py: lint, page, sidecar.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest <this dir> -q -p no:cacheprovider
PLAN_REGRESSION_DIR=<folder of plans> also renders every plan in that folder.
"""
import html
import json
import os
import re
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.dont_write_bytecode = True     # keep the skill folder free of __pycache__
sys.path.insert(0, str(SCRIPTS))
import plan_core as core  # noqa: E402
import render_plan as rp  # noqa: E402

FIX = HERE / "fixtures"
GOOD = FIX / "good.md"
GOOD_DEC = FIX / "good.decisions.md"
SCRIPT = SCRIPTS / "render_plan.py"
RENDER_ALL = SCRIPTS / "render_all.py"
PY = sys.executable
REGRESSION_DIR = os.environ.get("PLAN_REGRESSION_DIR", "")

needs_regression_dir = pytest.mark.skipif(not REGRESSION_DIR, reason="PLAN_REGRESSION_DIR not set")


def good_text() -> str:
    return GOOD.read_text(encoding="utf-8")


def build(text: str, name: str = "plan.md") -> "rp.Model":
    """A plan read as if it sat in the fixtures folder, next to `good.decisions.md`."""
    return rp.build(text, str(FIX / name), name, None)


def build_in(tmp_path: Path, text: str = None, decisions: str = None) -> "rp.Model":
    """The plan (good.md unless given) and its decisions file (good.decisions.md unless given) in tmp_path."""
    text = good_text() if text is None else text
    dec = GOOD_DEC.read_text(encoding="utf-8") if decisions is None else decisions
    (tmp_path / "good.decisions.md").write_text(dec, encoding="utf-8")
    return rp.build(text, str(tmp_path / "good.md"), "good.md", None)


def load(path: Path) -> "rp.Model":
    """A fixture's model with no repository behind it, wherever the tests live."""
    text = path.read_bytes().decode("utf-8", "surrogateescape")
    return rp.build(text, str(path), path.name, None)


def rules(text: str):
    return [e.rule for e in build(text).errors]


def mutate(old: str, new: str, text: str = None) -> str:
    text = good_text() if text is None else text
    assert text.count(old) == 1, "fixture text not unique: %r" % old
    return text.replace(old, new)


# --------------------------------------------------------------------------- counting

@pytest.mark.parametrize("s,n", [
    ("one two three", 3),
    ("`registry.py` · Task 5", 3),
    ("`a b c` → `d`", 2),
    ("#3 #12 chips | pipes", 2),
    ("dash — and = signs", 3),
    ("`x`, `y`.", 2),
    ("", 0),
])
def test_count_words(s, n):
    assert rp.count_words(s) == n


@pytest.mark.parametrize("s,n", [
    ("One. Two. Three.", 3),
    ("One. Two. Three. Four.", 4),
    ("lowercase after. stop does not split", 1),
    ("Ends with code. `x` starts the next", 2),
    ("Numbers split. 3 files follow.", 2),
    ("Decimals 3.5 and paths a/b.py stay whole.", 1),
])
def test_count_sentences(s, n):
    assert rp.count_sentences(s) == n


# --------------------------------------------------------------------------- lint: the clean fixture

def test_good_fixture_lints_clean():
    m = build(good_text())
    assert m.view.present
    assert [e.format() for e in m.errors] == []
    assert [f.rule for f in m.flags] == []


def test_good_fixture_parse():
    m = build(good_text())
    v = m.view
    assert v.headline == "Repeat renders read one on-disk cache"
    assert v.asked == ASKED_TEXT and v.asked_lines == 1
    assert [(it.label, it.tasks, it.detail) for it in v.assumptions] == [
        ("renderer output is identical for one spec", [3],
         "fails if the renderer embeds a timestamp · check: rendered one spec twice, bytes equal")]
    assert [(it.label, it.tasks, it.detail) for it in v.out_of_scope] == [
        ("size-based eviction", [], "entry-count eviction covers current use; revisit if disk use grows")]
    t1, t2, t3, t4 = m.plan.tasks
    assert t1.test_names == ["test_put_get"] and t1.done_when == T1_DONE_TEXT
    assert t2.test_names == ["test_key_ignores_dict_order", "test_key_changes_with_spec"]
    assert t4.test_names == [] and t4.done_when.startswith("`grep -q /srv/data/widgets/tmp docs/cache.md`")
    assert ([it.id for it in v.decisions], [it.id for it in v.assumptions], [it.id for it in v.out_of_scope]) \
        == (["D1", "D2"], ["A1"], ["N1"])
    assert [(p.name, p.tasks) for p in v.phases] == [
        ("Store and keys", [1, 2]), ("Read-through render", [3]), ("Operator notes", [4])]
    assert [d.side for d in v.diagrams] == ["before", "after", ""]
    assert [it.label for it in v.decisions] == ["cache lives under `~/.cache/widgets`",
                                               "key is sha256 of the canonical spec"]
    assert v.decisions[0].subs[0][0] == "Keeps generated files out of the repository."
    assert [it.tasks for it in v.risks] == [[2], [3]]
    assert [t.term for t in v.terms] == ["spec key", "read-through"]
    assert m.labels[3] == ("Read-through render", True, m.labels[3][2])
    bc = m.bchanges[0]
    assert (bc.task, bc.subject, bc.old, bc.new, bc.ok) == (2, "cache key", "spec object id", "sha256 of the spec", True)


# --------------------------------------------------------------------------- lint: one failing fixture per hard limit

HEADLINE = "**Headline:** Repeat renders read one on-disk cache"
ASKED_TEXT = "Cache rendered widgets on disk so repeat renders of the same spec are fast"
ASKED = "### Asked\n" + ASKED_TEXT + "\n"
ASSUME = "- A1 renderer output is identical for one spec · Task 3"
ASSUME_SUB = "  - fails if the renderer embeds a timestamp · check: rendered one spec twice, bytes equal"
SCOPE = "- N1 size-based eviction\n"
SCOPE_SUB = "  - entry-count eviction covers current use; revisit if disk use grows"
T1_TESTS = "**Tests:**\n- `test_put_get`: `put(\"k\", b\"v\")` → `get(\"k\") == b\"v\"`\n\n"
T1_DONE_TEXT = "`python -m pytest tests -q` passes; `python -m pytest tests/test_cache.py -q` prints `1 passed`"
T1_DONE = "**Done when:** " + T1_DONE_TEXT + "\n\n---\n\n### Task 2"
MUTATIONS = [
    # (rule expected, old, new)
    ("headline-length", HEADLINE, "**Headline:** Repeat renders now read from one shared on-disk cache"),
    ("headline-missing", HEADLINE + "\n", ""),
    ("caption-length", "Before · Every render calls the slow renderer",
     "Before · Every single render calls the very slow old renderer"),
    ("caption-side", "Before · Every render calls the slow renderer", "Every render calls the slow renderer"),
    ("caption-missing", "A miss renders once, then caches · Task 3\n", ""),
    ("caption-task", "A miss renders once, then caches · Task 3", "A miss renders once, then caches"),
    ("caption-unknown-task", "A miss renders once, then caches · Task 3", "A miss renders once, then caches · Task 9"),
    ("caption-length", "A miss renders once, then caches · Task 3",
     "A cache miss renders the widget once and then caches it · Task 3"),
    ("phase-name-length", "- Store and keys · Task 1, Task 2", "- Store and the key helpers · Task 1, Task 2"),
    ("phase-format", "- Operator notes · Task 4", "- Operator notes"),
    ("phases-count", "- Store and keys · Task 1, Task 2\n- Read-through render · Task 3\n- Operator notes · Task 4",
     "- Everything · Task 1, Task 2, Task 3, Task 4"),
    ("phase-coverage", "- Operator notes · Task 4", "- Operator notes · Task 3"),
    ("phase-duplicate", "- Operator notes · Task 4", "- Operator notes · Task 3, Task 4"),
    ("phase-order", "- Store and keys · Task 1, Task 2\n- Read-through render · Task 3",
     "- Store and keys · Task 1, Task 3\n- Read-through render · Task 2"),
    ("phase-unknown-task", "- Operator notes · Task 4", "- Operator notes · Task 4, Task 9"),
    ("node-label-length", 'b_tmp["temp files"]', 'b_tmp["many temp files on disk"]'),
    ("node-label-quote", 'b_tmp["temp files"]', "b_tmp[temp files]"),
    ("edge-label-length", "-->|looks up| a_cache", "-->|looks it up in| a_cache"),
    ("edge-label-missing", "a_cache -->|hashes with| a_keys", "a_cache --> a_keys"),
    # node trace: written ⓘ = several files; otherwise exactly one file (label or `%% file`)
    ("node-unresolved", "  %% ⓘ b_tmp: scratch files under `/tmp`, never cleaned.\n", ""),
    ("node-unresolved", "  %% file b_engine: widgets/engine.py\n", ""),
    ("node-unresolved", 'a_keys["keys.py"]', 'a_keys["hashes.py"]'),
    ("file-ambiguous", "- Create: `docs/cache.md`", "- Create: `docs/cache.md`\n- Create: `tools/render.py`"),
    ("info-and-file", "  %% file b_engine: widgets/engine.py\n",
     "  %% file b_engine: widgets/engine.py\n  %% file b_tmp: widgets/cache.py\n"),
    ("file-unknown-id", "  %% file b_engine: widgets/engine.py\n",
     "  %% file b_engine: widgets/engine.py\n  %% file b_nope: widgets/cache.py\n"),
    ("file-duplicate", "  %% file b_engine: widgets/engine.py\n",
     "  %% file b_engine: widgets/engine.py\n  %% file b_engine: widgets/render.py\n"),
    ("file-format", "  %% file b_engine: widgets/engine.py\n", "  %% file b_engine widgets/engine.py\n"),
    ("info-on-workflow", "  w_engine -->|stored in| w_store\n",
     "  w_engine -->|stored in| w_store\n  %% ⓘ w_out: the widget bytes.\n"),
    ("file-on-workflow", "  w_engine -->|stored in| w_store\n",
     "  w_engine -->|stored in| w_store\n  %% file w_out: widgets/render.py\n"),
    ("info-length", "%% ⓘ b_tmp: scratch files under `/tmp`, never cleaned.",
     "%% ⓘ b_tmp: " + " ".join(["word"] * 41)),
    ("info-sentences", "%% ⓘ b_tmp: scratch files under `/tmp`, never cleaned.",
     "%% ⓘ b_tmp: One. Two. Three. Four."),
    ("info-unknown", "  %% ⓘ b_tmp: scratch", "  %% ⓘ b_nope: nothing here\n  %% ⓘ b_tmp: scratch"),
    ("info-duplicate", "  %% ⓘ b_tmp: scratch", "  %% ⓘ b_tmp: twice\n  %% ⓘ b_tmp: scratch"),
    ("subgraph-nesting", '    a_cache -->|hashes with| a_keys["keys.py"]\n',
     '    subgraph a_inner["inner"]\n    a_cache -->|hashes with| a_keys["keys.py"]\n    end\n'),
    ("subgraph-label-length", 'subgraph a_pkg["widgets/"]', 'subgraph a_pkg["the whole widgets package folder"]'),
    ("flowchart-header", "flowchart TB\n  w_spec", "graph TB\n  w_spec"),
    ("flowchart-header", "flowchart TB\n  w_spec", "flowchart RL\n  w_spec"),
    ("id-prefix", 'w_out["rendered widget"]', 'x_out["rendered widget"]'),
    ("diagram-missing", "### Workflow\nA miss renders once, then caches · Task 3\n```mermaid\nflowchart TB\n",
     "### Workflow\n```text\n"),
    ("item-label-length", "- D2 key is sha256 of the canonical spec · Task 2",
     "- D2 key is the sha256 digest of the canonical json form of the spec · Task 2"),
    ("item-detail-length", "  - Keeps generated files out of the repository.",
     "  - " + " ".join(["word"] * 41)),
    ("item-detail-sentences", "  - Keeps generated files out of the repository.",
     "  - One. Two.\n  - Three. Four."),
    ("item-label-length", "- clear the old folder `/srv/data/widgets/tmp` by hand · Task 4",
     "- clear the old scratch folder `/srv/data/widgets/tmp` by hand before the first run · Task 4"),
    ("item-unknown-task", "- eviction deletes an entry being read · Task 3", "- eviction deletes an entry being read · Task 9"),
    ("risks-count", "- eviction deletes an entry being read · Task 3\n", ""),
    ("term-length", "- spec key · sha256 of the canonical widget spec",
     "- spec key · " + " ".join(["word"] * 21)),
    ("term-format", "- spec key · sha256 of the canonical widget spec", "- spec key is sha256 of the spec"),
    ("why-missing", "**Why:** one store for rendered widgets\n", ""),
    ("why-length", "**Why:** one store for rendered widgets",
     "**Why:** one single store on disk for all of the rendered widgets"),
    ("depends-missing", "**Why:** one store for rendered widgets\n**Depends on:** none\n",
     "**Why:** one store for rendered widgets\n"),
    ("depends-unknown", "**Depends on:** Task 3\n", "**Depends on:** Task 7\n"),
    ("depends-order", "**Depends on:** Task 1\n**Behavior", "**Depends on:** Task 3\n**Behavior"),
    ("patches-order", "**Patches:** Task 1 ·", "**Patches:** Task 4 ·"),
    ("patches-unknown", "**Patches:** Task 1 ·", "**Patches:** Task 8 ·"),
    ("bc-format", "cache key: spec object id → sha256 of the spec", "cache key now sha256 of the spec"),
    ("bc-length", "cache key: spec object id → sha256 of the spec",
     "cache key: spec object id → sha256 of the canonical json of the spec"),
    ("task-label-length", "**Label:** Read-through render",
     "**Label:** Read-through render that stores every miss in the cache folder on disk"),
    ("task-label-length", "**Label:** Read-through render\n", ""),
    ("label-empty", "**Label:** Read-through render", "**Label:**"),
    ("unknown-section", "### Terms\n", "### Extras\n- nothing\n\n### Terms\n"),
    ("stray-text", "### Decisions\n", "### Decisions\nsome loose text\n"),
    ("fence-unclosed", "  w_engine -->|stored in| w_store\n```\n", "  w_engine -->|stored in| w_store\n"),
    # asked: one line, ≤ 25 words
    ("asked-missing", ASKED + "\n", ""),
    ("asked-missing", ASKED, "### Asked\n"),
    ("asked-length", ASKED_TEXT, ASKED_TEXT + " and small enough to keep under the home folder of each user"),
    ("asked-length", ASKED, ASKED + "and keep the folder small\n"),
    # assumptions and not in this plan: label ≤ 10 words, the ⓘ sub-bullet ≤ 40 words and 3 sentences
    ("assumption-label", ASSUME, "- A1 renderer output is byte for byte identical for one and the same spec · Task 3"),
    ("item-unknown-task", ASSUME, ASSUME.replace("Task 3", "Task 9")),
    ("info-length", ASSUME_SUB, "  - " + " ".join(["word"] * 41)),
    ("info-length", ASSUME_SUB, "  - One. Two. Three. Four."),
    ("scope-label", SCOPE, "- N1 size-based eviction by total bytes on disk across every single user\n"),
    ("info-length", SCOPE_SUB, "  - " + " ".join(["word"] * 41)),
    ("stray-text", "### Assumptions\n", "### Assumptions\nsome loose text\n"),
    ("stray-text", "### Not in this plan\n", "### Not in this plan\nsome loose text\n"),
    # tasks: Done when always; a Tests list whenever Files has a Test: entry
    ("done-missing", T1_DONE, "\n---\n\n### Task 2"),
    ("tests-missing", T1_TESTS, ""),
    ("tests-missing", T1_TESTS, "**Tests:**\n\n"),
    # the plan checks itself: test command, placeholders, interfaces, expectations, done commands, pins
    ("test-command-missing", "- Test command: `python -m pytest tests -q`\n", ""),
    ("test-command-missing", "## Global Constraints\n", "## Constraints\n"),
    ("placeholder", "1. Write `docs/cache.md`:", "1. TODO: write `docs/cache.md`:"),
    ("interface-mismatch", "- Consumes: `Store.get(key: str) -> bytes | None` (Task 1)",
     "- Consumes: `Store.get(key: str) -> Optional[bytes]` (Task 1)"),
    ("interface-mismatch", "`spec_key(spec: dict) -> str` (Task 2)", "`spec_key(spec: dict) -> str` (Task 1)"),
    ("interface-mismatch", "`spec_key(spec: dict) -> str` (Task 2)", "`spec_key(spec: dict) -> str`"),
    ("interface-mismatch", "`spec_key(spec: dict) -> str` (Task 2)", "`spec_key(spec: dict) -> str` (Task 9)"),
    ("tests-expectation", "- `test_second_render_hits`: render one spec twice → `engine.draw` runs once",
     "- `test_second_render_hits`: render one spec twice"),
    ("tests-expectation", "→ `engine.draw` runs once", "→ it works"),
    ("done-command", T1_DONE, "**Done when:** the store works\n\n---\n\n### Task 2"),
    ("done-command", T1_DONE, "**Done when:** the test command passes\n\n---\n\n### Task 2"),
    ("done-command", "`python -m pytest tests/test_cache.py -q` prints `1 passed`",
     "`grep -n Store widgets/cache.py` prints one line"),
    ("focus-unpinned", "Pinned by `test_key_changes_with_spec` in Task 2.", "Pinned in Task 2."),
    ("focus-unpinned", "Pinned by `test_key_changes_with_spec` in Task 2.",
     "Pinned by `test_key_changes_with_spec` in Task 3."),
    ("focus-unpinned", "Pinned by `test_key_changes_with_spec` in Task 2.", "Pinned by `test_nope` in Task 2."),
    ("focus-unpinned", "Pinned by `test_key_changes_with_spec` in Task 2.",
     "Pinned by `test_key_changes_with_spec` in Task 9."),
    ("focus-unpinned", "A spec edited after caching → the next render misses.",
     "A spec edited after caching makes the next render miss."),
    # the plan agrees with its decisions file
    ("decisions-missing", "**Decisions:** `good.decisions.md`\n", ""),
    ("decisions-missing", "`good.decisions.md`", "`no-such.decisions.md`"),
    ("asked-mismatch", ASKED_TEXT, "Cache rendered widgets on disk"),
    ("id-mismatch", "- D1 cache lives", "- cache lives"),
    ("id-mismatch", "- D1 cache lives", "- D3 cache lives"),
    ("id-mismatch", "- D1 cache lives", "- A1 cache lives"),
    ("id-mismatch", "- D1 cache lives", "- D2 cache lives"),
    ("id-mismatch", SCOPE + SCOPE_SUB + "\n", ""),
    ("outside-scope", "- Create: `docs/cache.md`", "- Create: `notes/cache.md`"),
]


@pytest.mark.parametrize("rule,old,new", MUTATIONS, ids=["%s-%d" % (r[0], k) for k, r in enumerate(MUTATIONS)])
def test_lint_mutation_fails(rule, old, new):
    got = rules(mutate(old, new))
    assert rule in got, got


def test_caption_prefix_not_counted():
    # 8 words after "After · " is at the limit, not over it
    txt = mutate("After · Render reads through one cache", "After · Render reads through one cache on every call")
    assert rp.count_words("Render reads through one cache on every call") == 8
    assert "caption-length" not in rules(txt)


def test_phases_over_seven():
    phases = "\n".join("- P%d · Task %d" % (k, k) for k in range(1, 9))
    tasks = "".join("\n---\n\n### Task %d: T%d\n**Why:** w\n**Depends on:** none\n" % (k, k) for k in range(1, 9))
    txt = ("# X Plan\n\n## Review Focus\n\n## Plan View\n\n**Headline:** h\n\n### Phases\n%s\n%s" % (phases, tasks))
    assert "phases-count" in rules(txt)


@pytest.mark.parametrize("n_tasks,n_phases,ok", [(1, 1, True), (2, 1, False), (2, 2, True), (1, 0, False)])
def test_phase_count_floor_is_one_for_a_one_task_plan(n_tasks, n_phases, ok):
    # phase k holds task k; the last phase also holds every task after it
    phases = "\n".join("- P%d · %s" % (k, ", ".join("Task %d" % t for t in
                                                    ([k] if k < n_phases else range(k, n_tasks + 1))))
                       for k in range(1, n_phases + 1))
    tasks ="".join("\n---\n\n### Task %d: T%d\n**Why:** w\n**Depends on:** none\n" % (k, k)
                    for k in range(1, n_tasks + 1))
    txt = ("# X Plan\n\n## Review Focus\n\n## Plan View\n\n**Headline:** h\n\n### Phases\n%s\n%s" % (phases, tasks))
    assert ("phases-count" not in rules(txt)) == ok


def test_lint_report_flag_lines_name_the_rule():
    m = build(good_text() + "\n## Notes\n\nloose text\n")
    flag_lines = rp.lint_report(m).split("BODY FLAGS", 1)[1].splitlines()[1:]
    assert [f.rule for f in m.flags] == ["leaked-heading"]
    assert len(flag_lines) == 1 and re.match(r"L\d+ · leaked-heading · Task 4: ", flag_lines[0]), flag_lines


def test_error_format_has_line_text_and_words():
    txt = mutate(HEADLINE, "**Headline:** Repeat renders now read from one shared on-disk cache")
    e = [e for e in build(txt).errors if e.rule == "headline-length"][0]
    assert e.line == 19 and e.words == 9
    assert e.format() == ("L19 · headline-length · headline over 8 words (9 words) · "
                          "Repeat renders now read from one shared on-disk cache")


# --------------------------------------------------------------------------- lint: the lean-format rules

def words(n: int) -> str:
    return " ".join("w%d" % k for k in range(n))


def test_asked_limits_pass_at_the_limit_and_name_the_fault():
    at_limit = " ".join(["word"] * 25)
    assert [e.rule for e in build(mutate(ASKED_TEXT, at_limit)).errors] == ["asked-mismatch"]
    long = [e for e in build(mutate(ASKED_TEXT, at_limit + " more")).errors if e.rule == "asked-length"]
    assert len(long) == 1 and long[0].words == 26 and "over 25 words" in long[0].message
    two = [e for e in build(mutate(ASKED, ASKED + "second line\n")).errors if e.rule == "asked-length"]
    assert len(two) == 1 and "2 lines, not 1" in two[0].message and two[0].line == 22
    both = [e for e in build(mutate(ASKED, ASKED + at_limit + "\n")).errors if e.rule == "asked-length"]
    assert len(both) == 1 and "over 25 words and 2 lines, not 1" in both[0].message
    gone = [e for e in build(mutate(ASKED + "\n", "")).errors if e.rule == "asked-missing"]
    assert len(gone) == 1 and gone[0].line == 17           # points at the Plan View heading


def test_assumption_and_scope_limits_pass_at_the_limit():
    ten = "one two three four five six seven eight nine ten"                # the id is not counted
    forty = "  - " + " ".join(["word"] * 38) + " · check: unchecked"     # 40 words: `·` is not a word
    assert rp.count_words(forty[4:]) == 40
    three = "  - One thing. Two things. Three things."
    txt = mutate(ASSUME, "- A1 " + ten + " · Task 3")
    txt = mutate(ASSUME_SUB, forty, txt)
    txt = mutate(SCOPE + SCOPE_SUB, "- N1 " + ten + "\n" + three, txt)
    m = build(txt)
    assert [e.format() for e in m.errors] == []
    assert m.view.out_of_scope[0].tasks == []
    # a task tail on a not-in-plan line stays part of its label: no chips there
    m = build(mutate(SCOPE, "- N1 size-based eviction · Task 3\n"))
    assert m.view.out_of_scope[0].label == "size-based eviction · Task 3" and m.errors == []


def test_scope_and_assumption_errors_are_one_per_fault():
    txt = mutate(ASSUME_SUB, "  - One. Two. Three. Four. " + " ".join(["word"] * 40))
    errs = [e for e in build(txt).errors if e.rule == "info-length"]
    assert len(errs) == 2 and {("words" in e.message) for e in errs} == {True, False}
    assert all(e.line == 71 for e in errs)                   # the sub-bullet's line
    lab = [e for e in build(mutate(SCOPE, "- N1 " + words(11) + "\n")).errors]
    assert [(e.rule, e.words) for e in lab] == [("scope-label", 11)]


def test_done_and_tests_rules():
    # no Test: entry → no Tests list needed; Tests list with names → fine
    assert build(good_text()).errors == []
    t4_done = ("**Done when:** `grep -q /srv/data/widgets/tmp docs/cache.md` succeeds; "
               "`grep -c \"~/.cache/widgets\" docs/cache.md` prints `1`\n")
    errs = build(mutate(t4_done, "")).errors
    assert [(e.rule, e.text) for e in errs] == [("done-missing", "### Task 4: Operator notes")]
    errs = build(mutate(t4_done, "**Done when:**\n")).errors
    assert [e.rule for e in errs] == ["done-missing"]
    errs = build(mutate(T1_TESTS, "")).errors
    assert [(e.rule, e.text) for e in errs] == [("tests-missing", "tests/test_cache.py")]
    # a Tests list whose items name no test still counts as a list (the tile just does not grow);
    # an item with no `→` states no expectation
    m = build(mutate(T1_TESTS, "**Tests:**\n- put then get returns the bytes\n\n"))
    assert [e.rule for e in m.errors] == ["tests-expectation"] and m.counts["tests"] == 4
    m = build(mutate(T1_TESTS, "**Tests:**\n- put then get → `get` returns the same bytes\n\n"))
    assert m.errors == [] and m.counts["tests"] == 4
    # the list may start on the field line itself
    m = build(mutate(T1_TESTS, "**Tests:** `test_put_get`: put then get → `get` returns the same bytes\n\n"))
    assert m.errors == [] and m.plan.tasks[0].test_names == ["test_put_get"]
    # an arrow with no value after it states no expectation either
    m = build(mutate(T1_TESTS, "**Tests:**\n- `test_put_get`: put then get → the same bytes\n\n"))
    assert [e.rule for e in m.errors] == ["tests-expectation"]


def test_tests_tile_counts_distinct_names_per_task():
    m = build(good_text())
    assert m.counts["tests"] == 5 == m.plan.counts["tests"]
    # a def in a code block and the same name in the Tests list count once
    code = "```python\ndef test_put_get(tmp_path):\n    pass\n\n\ndef test_missing_key():\n    pass\n```\n\n"
    m = build(mutate(T1_TESTS, code + T1_TESTS))
    assert m.plan.tasks[0].distinct_tests == ["test_put_get", "test_missing_key"] and m.counts["tests"] == 6
    # names written with a path, a parameter id, or bold: the test name alone
    items = ("**Tests:**\n- `tests/test_cache.py::test_put_get`: a → b\n- `test_put_get[empty]`: c → d\n"
             "- **`test_get_absent`**: e → f\n- `helper_x`: not a test\n- no name here\n  - `test_nested`: a sub-bullet\n\n")
    t1 = build(mutate(T1_TESTS, items)).plan.tasks[0]
    assert t1.test_names == ["test_put_get", "test_get_absent"]
    # the same name in two tasks counts in each
    m = build(mutate("- `test_second_render_hits`:", "- `test_put_get`:"))
    assert m.counts["tests"] == 5


def test_lean_test_rows_are_written_not_run_only():
    m = build(good_text())
    t = [a for a in m.areas if a["path"] == "tests/"][0]
    assert (t["modified"], t["run_only"], t["tests"]) == (3, 0, 3)
    m = build(mutate(T1_TESTS, ""))                          # no Tests list: the file is only run
    t = [a for a in m.areas if a["path"] == "tests/"][0]
    assert (t["modified"], t["run_only"]) == (2, 1)


def test_subgraph_edges_and_titles():
    # an edge may start at a subgraph id; subgraph titles need no ⓘ and are not diffed
    old = "  w_engine -->|stored in| w_store\n"
    new = ('  subgraph w_grp["slow path"]\n    w_engine\n  end\n  w_engine -->|stored in| w_store\n'
           "  w_grp -.->|on error| w_out\n")
    m = build(mutate(old, new))
    assert m.errors == []
    after = [d for d in m.view.diagrams if d.side == "after"][0]
    assert "a_pkg" not in after.new and "a_pkg" in after.subgraphs


def test_no_node_cap():
    extra = "".join('  a_x%d["extra %d"] -->|feeds| a_render\n  %%%% ⓘ a_x%d: extra node %d.\n' % (k, k, k, k)
                    for k in range(40))
    m = build(mutate("  a_caller[\"caller\"] -->|calls| a_render\n",
                     "  a_caller[\"caller\"] -->|calls| a_render\n" + extra))
    assert m.errors == []


def test_no_plan_view_single_error():
    txt = good_text()
    a, b = txt.index("## Plan View"), txt.index("---\n\n### Task 1")
    m = build(txt[:a] + txt[b:])
    assert [e.rule for e in m.errors] == ["no-plan-view"]
    assert m.errors[0].line == 1


@pytest.mark.parametrize("name", ["leaky.md", "old_forms.md"])
def test_fixtures_without_plan_view_degrade(name):
    m = load(FIX / name)
    assert [e.rule for e in m.errors] == ["no-plan-view"]
    page = rp.render_html(m)
    assert 'data-m="headline"' in page and "figure" not in page.split("<main>")[0]
    assert m.headline == m.plan.heading


def test_single_file_nodes_resolve_and_get_computed_popups():
    m = build(good_text())
    before, after, wf = m.view.diagrams
    assert after.files == {"a_render": "widgets/render.py", "a_cache": "widgets/cache.py",
                           "a_keys": "widgets/keys.py", "a_engine": "widgets/engine.py"}
    assert before.files == {"b_render": "widgets/render.py", "b_engine": "widgets/engine.py"}
    assert wf.files == {} and wf.tasks == [3] and wf.claim == "A miss renders once, then caches"
    c = collect(rp.render_html(m))
    arch = [f for f in c.figs if f["kind"] == "architecture"]
    assert [f["side"] for f in arch] == ["before", "after"]
    info = arch[1]["infomap"]
    assert c.pops[info["a_cache"]] == " `c`  · created #1 · modified #3"
    assert c.pops[info["a_keys"]] == " `c`  · created #2"
    assert c.pops[info["a_engine"]] == " `c`  · not changed by this plan"
    assert "any code that renders a widget" in c.pops[info["a_caller"]]       # written ⓘ, verbatim
    wfig = [f for f in c.figs if f["kind"] == "workflow"][0]
    assert wfig["infomap"] == {}                                                # workflow steps: no popups
    assert {f["kind"] for f in c.figs} == {"architecture", "workflow", "build"}
    page = rp.render_html(m)
    assert "<code>widgets/cache.py</code> · created #1 · modified #3" in page
    assert '<a class="tc" href="#task-3">#3</a></span></figcaption>' in page    # workflow task chip


def test_folder_subgraph_breaks_ties():
    txt = mutate("- Create: `docs/cache.md`", "- Create: `docs/cache.md`\n- Create: `docs/render.py`")
    m = build(txt)
    before, after, _ = m.view.diagrams
    assert after.files["a_render"] == "widgets/render.py"                      # inside `widgets/`
    assert "b_render" in before.unresolved                                     # no folder: ambiguous
    errs = [e for e in m.errors if e.rule == "file-ambiguous"]
    assert len(errs) == 1 and "docs/render.py" in errs[0].message and "widgets/render.py" in errs[0].message
    # an explicit pointer settles it
    txt2 = mutate("  %% file b_engine: widgets/engine.py\n",
                  "  %% file b_engine: widgets/engine.py\n  %% file b_render: widgets/render.py\n", txt)
    errs2 = build(txt2).errors
    assert [e.rule for e in errs2] == ["file-undrawn"] and errs2[0].format().endswith(" · docs/render.py")


def test_pointer_checked_against_repo(tmp_path):
    txt = good_text()
    (tmp_path / "widgets").mkdir()
    (tmp_path / "widgets" / "render.py").write_text("")                       # the file the plan modifies
    m = rp.build(txt, str(GOOD), "plan.md", str(tmp_path))                    # engine.py unknown
    assert [e.rule for e in m.errors] == ["file-unknown", "file-unknown"]
    (tmp_path / "widgets" / "engine.py").write_text("")
    assert rp.build(txt, str(GOOD), "plan.md", str(tmp_path)).errors == []
    # a label no Files list names resolves through the repository
    (tmp_path / "widgets" / "style.py").write_text("")
    txt2 = mutate('b_engine["renderer"]', 'b_engine["style.py"]').replace("  %% file b_engine: widgets/engine.py\n", "", 1)
    m2 = rp.build(txt2, str(GOOD), "plan.md", str(tmp_path))
    assert m2.view.diagrams[0].files["b_engine"] == "widgets/style.py"
    assert [e.rule for e in m2.errors] == []


# --------------------------------------------------------------------------- CLI

def run_cli(*args):
    return subprocess.run([PY, str(SCRIPT)] + [str(a) for a in args], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


def copy_fixture(name: str, tmp_path: Path) -> Path:
    """The fixture and its decisions file copied outside any repository (the CLI resolves files against
    the git root above PLAN)."""
    p = tmp_path / name
    shutil.copyfile(str(FIX / name), str(p))
    dec = FIX / (p.stem + ".decisions.md")
    if dec.is_file():
        shutil.copyfile(str(dec), str(tmp_path / dec.name))
    return p


def test_cli_lint_exit_codes(tmp_path):
    r = run_cli(copy_fixture("good.md", tmp_path), "--lint")
    out = r.stdout.decode("utf-8")
    assert r.returncode == 0
    assert out.startswith("ERRORS (0)") and "BODY FLAGS (0, informational)" in out
    bad = tmp_path / "bad.md"
    bad.write_text(mutate(HEADLINE, "**Headline:** Repeat renders now read from one shared on-disk cache"),
                   encoding="utf-8")
    r = run_cli(bad, "--lint")
    out = r.stdout.decode("utf-8")
    assert r.returncode == 1
    assert "L19 · headline-length" in out and "(9 words)" in out


def test_cli_writes_page_and_sidecar(tmp_path):
    page, side = tmp_path / "p.html", tmp_path / "p.json"
    r = run_cli(copy_fixture("good.md", tmp_path), "--out", page, "--json", side)
    assert r.returncode == 0, r.stderr
    assert page.read_text(encoding="utf-8").startswith("<title>")
    data = json.loads(side.read_text(encoding="utf-8"))
    assert data["version"] == 2 and data["counts"]["tasks"] == 4


def test_cli_needs_an_action(tmp_path):
    r = run_cli(copy_fixture("good.md", tmp_path))
    assert r.returncode == 2 and b"nothing to do" in r.stderr


def test_render_all(tmp_path):
    plans = tmp_path / "plans"
    plans.mkdir()
    for name in ("good.md", "good.decisions.md", "leaky.md"):
        shutil.copyfile(str(FIX / name), str(plans / name))
    (plans / "good.retro.md").write_text("# retro\n", encoding="utf-8")     # not a plan: skipped
    out = tmp_path / "out"
    r = subprocess.run([PY, str(RENDER_ALL), str(plans), str(out), "--rules"], stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.decode("utf-8").splitlines()
    assert lines[0] == "good.md · ok · 4 tasks · 0 flags · 0 errors"
    assert lines[1].startswith("leaky.md · ok · 6 tasks · ") and lines[1].endswith("· no-plan-view 1")
    assert lines[2] == "2 plans · 2 ok · 0 crash · 1 with a Plan View"
    assert lines[3] == "errors by rule: no-plan-view 1"
    assert sorted(p.name for p in out.iterdir()) == ["good.html", "good.json", "leaky.html", "leaky.json"]
    r = subprocess.run([PY, str(RENDER_ALL)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert r.returncode == 2 and b"usage: render_all.py PLANS_DIR" in r.stderr


# --------------------------------------------------------------------------- page helpers

class Collect(HTMLParser):
    """Text per data-m hook, per task row's .vt blocks, popovers, figures, tiles."""
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr",
            "path", "circle", "line", "ellipse", "rect", "polyline"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []            # (tag, attrs)
        self.hooks = []            # (data-m, text)
        self.open_hooks = []       # [data-m, text parts, depth]
        self.tasks = {}            # details id -> text of its .vt blocks
        self.task_order = []
        self.cur_task = None
        self.in_vt = 0
        self.pops = {}
        self.cur_pop = None
        self.figs = []
        self.tiles = {}
        self.cur_tile = None
        self.code_depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.VOID:
            return
        self.stack.append(tag)
        d = len(self.stack)
        cls = (a.get("class") or "").split()
        if tag == "details" and "task" in cls:
            self.cur_task = (a["id"], d)
            self.tasks[a["id"]] = ""
            self.task_order.append(a["id"])
        if tag == "div" and "vt" in cls and self.cur_task:
            self.in_vt = d
        if "popover" in a:
            self.cur_pop = (a["id"], d)
            self.pops[a["id"]] = ""
        if tag == "figure":
            self.figs.append({"kind": a.get("data-kind"), "side": a.get("data-side"),
                              "infomap": json.loads(a.get("data-infomap") or "{}"),
                              "linkmap": json.loads(a.get("data-linkmap") or "{}"), "src": ""})
        if tag == "pre" and "mm-src" in cls:
            self.in_pre = d
        if a.get("data-m") == "tile":
            self.cur_tile = [a.get("data-k"), "", d]
        if tag == "code":
            self.code_depth += 1
            for h in self.open_hooks:
                h[1].append(" `c` ")
            if self.cur_pop:
                self.pops[self.cur_pop[0]] += " `c` "
        if a.get("data-m"):
            self.open_hooks.append([a["data-m"], [], d])

    def handle_endtag(self, tag):
        if tag in self.VOID or not self.stack:
            return
        d = len(self.stack)
        self.stack.pop()
        if tag == "code":
            self.code_depth -= 1
        for h in [h for h in self.open_hooks if h[2] == d]:
            self.hooks.append((h[0], "".join(h[1])))
            self.open_hooks.remove(h)
        if self.cur_task and self.cur_task[1] == d:
            self.cur_task = None
        if self.in_vt == d:
            self.in_vt = 0
        if self.cur_pop and self.cur_pop[1] == d:
            self.cur_pop = None
        if getattr(self, "in_pre", 0) == d:
            self.in_pre = 0
        if self.cur_tile and self.cur_tile[2] == d:
            self.tiles[self.cur_tile[0]] = self.cur_tile[1]
            self.cur_tile = None

    def handle_data(self, data):
        if self.in_vt:
            self.tasks[self.cur_task[0]] += data
        if self.code_depth:
            return
        for h in self.open_hooks:
            h[1].append(data)
        if self.cur_pop:
            self.pops[self.cur_pop[0]] += data
        if getattr(self, "in_pre", 0) and self.figs:
            self.figs[-1]["src"] += data
        if self.cur_tile:
            self.cur_tile[1] += data


def collect(page: str) -> Collect:
    c = Collect()
    c.feed(page)
    c.close()
    return c


def popovers(page: str):
    return collect(page).pops


def figures(page: str):
    return collect(page).figs


def page_of(path: Path) -> str:
    return rp.render_html(load(path))


PAGES = [GOOD]


# --------------------------------------------------------------------------- page contract

@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_page_contract_order_and_hosts(path):
    page = page_of(path)
    assert not re.search(r"<!doctype|<html\b|<head\b|<body\b|</body>|</html>", page, re.I)
    assert page.startswith("<title>")
    i_link = page.index('<link rel="stylesheet"')
    i_style = page.index("<style>")
    i_content = page.index('<div class="pv"')
    i_mm = page.index('<script src="%s"></script>' % rp.MERMAID_SRC)
    i_js = page.index("<script>")
    assert page.index("</title>") < i_link < i_style < i_content < i_mm < i_js
    assert page.count("<script") == 2 and page.count("<link") == 1
    for m in re.finditer(r'<(?:script|link|img|iframe|source)\b[^>]*?\b(?:src|href)="([^"]+)"', page):
        assert html.unescape(m.group(1)) in rp.ALLOWED_EXTERNAL, m.group(1)
    assert "highlight" not in page.lower()


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_exactly_three_font_sizes(path):
    page = page_of(path)
    css = page[page.index("<style>"):page.index("</style>")]
    sizes = set(re.findall(r"font-size:\s*([^;}\s]+)", css))
    assert sizes == {"24px", "15px", "12.5px"}
    js = page[page.rindex("<script>"):]
    assert re.findall(r"fontSize:'([^']+)'", js) == ["12.5px"]
    assert "button{font:inherit" in css


def test_css_tokens_light_dark():
    css = rp.CSS
    assert ':root:not([data-theme="light"])' in css and ':root[data-theme="dark"]' in css
    assert css.count("color-scheme:dark") == 2
    assert re.search(r"body\{[^}]*background:var\(--ground\)", css)
    assert "padding-inline:16px" in css and "top:env(safe-area-inset-top,0px)" in css
    for t in re.findall(r"transition:([^;}]+)", css):
        assert "none" in t or all(float(x) <= 0.12 for x in re.findall(r"\.(\d+)s", t) and
                                  [("0." + x) for x in re.findall(r"\.(\d+)s", t)])
    assert "prefers-reduced-motion: reduce" in css
    assert "Lucide" in css and "ISC" in css


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_popovers_match_triggers(path):
    page = page_of(path)
    c = collect(page)
    ids = re.findall(r'<div class="pop" id="([^"]+)" popover>', page)
    assert len(ids) == len(set(ids)) == len(c.pops)
    for t in re.findall(r'popovertarget="([^"]+)"', page):
        assert t in c.pops
    for f in c.figs:
        for pid in f["infomap"].values():
            assert pid in c.pops
    for pid, text in c.pops.items():
        assert rp.count_words(text) <= 40, (pid, text)
        assert rp.count_sentences(text) <= 3, (pid, text)


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_no_mermaid_class_and_no_info_lines(path):
    page = page_of(path)
    assert not re.search(r'class="[^"]*\bmermaid\b', page)
    assert "pre.mermaid" not in page
    assert "%% ⓘ" not in page and "%%&nbsp;ⓘ" not in page
    assert re.search(r'<pre class="mm-src" data-m="verbatim">', page)
    for bad in ("label", "node", "edgeLabel", "cluster", "nodeLabel", "edgePath"):
        assert not re.search(r'class="(?:[^"]*\s)?%s(?:\s[^"]*)?"' % bad, page.split('<script src=')[0]), bad


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_every_architecture_node_has_a_popover(path):
    m = load(path)
    c = collect(rp.render_html(m))
    figs = [f for f in c.figs if f["kind"] in ("architecture", "workflow")]
    assert len(figs) == len(m.view.diagrams)
    for md, f in zip(m.view.diagrams, figs):
        assert f["kind"] == md.block
        if md.block == "architecture":
            for nid in md.node_ids:
                assert nid in f["infomap"] and f["infomap"][nid] in c.pops, nid
        else:
            assert f["infomap"] == {}
    for f in c.figs:
        if f["kind"] == "build":      # build-order nodes link to their task rows; no popups
            assert f["infomap"] == {} and f["linkmap"]
            assert set(f["linkmap"].values()) <= set(c.task_order)


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_hook_text_limits(path):
    c = collect(page_of(path))
    got = {}
    for hook, text in c.hooks:
        got.setdefault(hook, []).append(text)
        lim = {"headline": 8, "title": 8, "label": 10, "bc-old": 6, "bc-new": 6}.get(hook)
        if lim:
            assert rp.count_words(text) <= lim, (hook, text)
    for hook in ("headline", "asked", "tiles", "tile", "needs", "phases", "title", "label", "verbatim", "diagram"):
        assert hook in got, hook
    assert len(got["tile"]) == 4 and len(got["headline"]) == 1 and len(got["asked"]) == 1


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.name)
def test_tiles_equal_sidecar_counts(path):
    m = load(path)
    side = rp.sidecar(m)
    c = collect(rp.render_html(m))
    for k in ("tasks", "files", "tests", "flags"):
        assert int(re.match(r"\s*(\d+)", c.tiles[k]).group(1)) == side["counts"][k]
    page = rp.render_html(m)
    strip = page[page.index('data-m="needs"'):page.index("</div>", page.index('data-m="needs"'))]
    nums = [int(x) for x in re.findall(r'data-m="label">(\d+) ', strip)]
    assert nums == [side["counts"][k] for k in ("choices", "manual_steps", "assumptions", "behavior_changes")]
    assert side["counts"]["tasks"] == len(m.plan.tasks) == len(side["tasks"])
    assert side["counts"]["errors"] == len(side["lint"]["errors"])


def test_diff_classes():
    m = build(good_text())
    after = [d for d in m.view.diagrams if d.side == "after"][0]
    before = [d for d in m.view.diagrams if d.side == "before"][0]
    assert sorted(after.new) == ["a_cache", "a_keys"]
    assert before.gone == ["b_tmp"]
    src_after, src_before = rp.mermaid_page_source(after), rp.mermaid_page_source(before)
    assert "class a_cache,a_keys pvnew" in src_after and "classDef pvnew" in src_after
    assert "class b_tmp pvgone" in src_before and "stroke-dasharray" in src_before
    assert "pvgone" not in src_after and "pvnew" not in src_before
    page = rp.render_html(m)
    assert "accent = new · " in page and "dashed box = gone" in page and "tinted = changed" in page
    side = rp.sidecar(m)
    assert [d["new"] for d in side["diagrams"] if d["side"] == "after"] == [["cache.py", "keys.py"]]


def test_label_only_in_after_is_new():
    # a node with no plan file behind it falls back to comparing labels across Before and After
    m = build(mutate('a_caller["caller"]', 'a_caller["any caller"]'))
    after = [d for d in m.view.diagrams if d.side == "after"][0]
    before = [d for d in m.view.diagrams if d.side == "before"][0]
    assert "a_caller" in after.new and "b_caller" in before.gone
    # a node with a file behind it takes the file's fact: a relabel alone is not new
    m = build(mutate('a_engine["renderer"]', 'a_engine["fast renderer"]'))
    after = [d for d in m.view.diagrams if d.side == "after"][0]
    before = [d for d in m.view.diagrams if d.side == "before"][0]
    assert "a_engine" not in after.new and "b_engine" not in before.gone


def test_info_node_absent_from_before_is_new():
    # an ⓘ node whose label no Before figure has is new, whatever files its ⓘ names (here a changed one)
    edge = '  a_render -.->|on miss| a_engine["renderer"]\n'
    txt = mutate(edge, edge + '  a_render -->|logs to| a_log["hit log"]\n'
                 "  %% ⓘ a_log: one line per cache hit, written by `render.py`.\n")
    m = build(txt)
    assert [e.format() for e in m.errors] == []
    after = [d for d in m.view.diagrams if d.side == "after"][0]
    assert "a_log" in after.new and "a_log" not in after.changed
    # a label a Before figure has still takes the facts of the files its ⓘ names
    txt = mutate("  %% ⓘ a_caller: any code that renders a widget: `app.py`, `cli.py`.",
                 "  %% ⓘ a_caller: any code that calls `render.py`.")
    after = [d for d in build(txt).view.diagrams if d.side == "after"][0]
    assert "a_caller" in after.changed and "a_caller" not in after.new


def test_decisions_steps_and_outside_repo_icon():
    page = rp.render_html(build(good_text()))
    steps = page[page.index('id="steps"'):page.index("</div>", page.index('id="steps"'))]
    assert "outside repo" in steps and rp.ICONS["database"] in steps
    dec = page[page.index('id="decisions"'):page.index("</div>", page.index('id="decisions"'))]
    assert dec.count('<li class="row">') == 2


def test_behavior_change_table():
    page = rp.render_html(build(good_text()))
    assert '<span data-m="bc-old">spec object id</span>' in page
    assert '<span data-m="bc-new">sha256 of the spec</span>' in page
    assert '<a class="tc" href="#task-2">#2</a>' in page


def test_asked_line_sits_under_the_headline():
    page = rp.render_html(build(good_text()))
    a, h, t = page.index('data-m="asked"'), page.index("</h1>"), page.index('data-m="tiles"')
    assert h < a < t                                                    # headline, asked, tiles
    assert ('<div class="asked" data-m="asked"><span class="al">asked</span><span class="at">%s</span></div>'
            % ASKED_TEXT) in page                                      # label and text: two blocks
    css = rp.CSS                                                        # caption size, muted, label uppercase
    assert ".fold>summary,.asked{font-size:12.5px;line-height:1.35}" in css
    assert ".meta,.asked{color:var(--muted)}" in css
    assert ".bc th,.al{font-size:12.5px" in css and ".asked{display:flex" in css
    # a term in the Asked text is never underlined (header)
    term = mutate("- read-through · a lookup that renders and stores on a miss\n",
                  "- read-through · a lookup that renders and stores on a miss\n- cache · the on-disk store\n")
    page = rp.render_html(build(term))
    line = page[page.index('data-m="asked"'):page.index("</div>", page.index('data-m="asked"'))]
    assert 'class="tm"' not in line and "Cache rendered" in line
    # no Asked section: no line, no hook
    page = rp.render_html(build(mutate(ASKED + "\n", "")))
    assert 'data-m="asked"' not in page


def test_needs_strip_and_blocks_for_assumptions_and_scope():
    m = build(good_text())
    page = rp.render_html(m)
    strip = page[page.index('data-m="needs"'):page.index("</div>", page.index('data-m="needs"'))]
    chip = '<a class="need" href="#assumptions">%s<span data-m="label">1 assumption</span></a>' % rp.icon("circle-help")
    assert chip in strip
    assert strip.index("manual step") < strip.index("1 assumption") < strip.index("check")
    assert '<h2 data-m="title">4 need you · 1 to check</h2>' in page     # 2 decisions + 1 step + 1 assumption
    blk = page[page.index('id="assumptions"'):page.index("</div>", page.index('id="assumptions"'))]
    assert ('<h3 data-m="title">%sAssumptions</h3>' % rp.icon("circle-help")) in blk
    assert '<span data-m="label">renderer output is identical for one spec</span>' in blk
    assert '<a class="tc" href="#task-3">#3</a>' in blk and 'class="info"' in blk
    oos = page[page.index('id="out-of-scope"'):page.index("</div>", page.index('id="out-of-scope"'))]
    assert ('<h3 data-m="title">%sNot in this plan</h3>' % rp.icon("ban")) in oos
    assert '<span data-m="label">size-based eviction</span>' in oos
    assert 'class="tc"' not in oos and 'class="info"' in oos
    # order inside Needs you: decisions, manual steps, assumptions, not in this plan, behavior changes
    order = [page.index('id="%s"' % k) for k in ("decisions", "steps", "assumptions", "out-of-scope", "changes")]
    assert order == sorted(order)
    pops = popovers(page)
    texts = sorted(pops.values())
    assert "fails if the renderer embeds a timestamp · check: rendered one spec twice, bytes equal" in texts
    assert "entry-count eviction covers current use; revisit if disk use grows" in texts
    # the Lucide paths, inlined like the others
    assert rp.ICONS["circle-help"].startswith('<circle cx="12" cy="12" r="10"/>')
    assert rp.ICONS["ban"] == '<circle cx="12" cy="12" r="10"/><path d="m4.9 4.9 14.2 14.2"/>'


def test_zero_assumptions_chip_and_no_blocks(tmp_path):
    txt = mutate(ASSUME + "\n" + ASSUME_SUB + "\n", "")
    txt = mutate(SCOPE + SCOPE_SUB + "\n", "", txt)
    dec = GOOD_DEC.read_text(encoding="utf-8")
    dec = "\n".join(ln for ln in dec.split("\n") if not ln.startswith(("- A1 ", "- N1 ")))
    m = build_in(tmp_path, txt, dec)
    assert m.errors == [] and m.counts["assumptions"] == 0 and m.counts["out_of_scope"] == 0
    page = rp.render_html(m)
    assert ('<span class="need zero">%s<span data-m="label">0 assumptions</span></span>'
            % rp.icon("circle-help")) in page
    assert 'id="assumptions"' not in page and 'id="out-of-scope"' not in page
    assert '<h2 data-m="title">3 need you · 1 to check</h2>' in page


def test_sidecar_new_fields():
    side = rp.sidecar(build(good_text()))
    assert side["asked"] == ASKED_TEXT
    assert side["assumptions"] == [{"id": "A1", "label": "renderer output is identical for one spec", "tasks": [3],
                                    "detail": "fails if the renderer embeds a timestamp · check: rendered one spec "
                                              "twice, bytes equal"}]
    assert side["out_of_scope"] == [{"id": "N1", "label": "size-based eviction",
                                     "detail": "entry-count eviction covers current use; revisit if disk use grows"}]
    assert (side["counts"]["assumptions"], side["counts"]["out_of_scope"], side["counts"]["tests"]) == (1, 1, 5)
    empty = rp.sidecar(build(mutate(ASKED + "\n", "")))
    assert empty["asked"] is None
    json.dumps(side)


def test_example_plan_lints_clean():
    ex = HERE.parent / "examples" / "widget_cache.md"
    m = load(ex)
    assert [e.format() for e in m.errors] == [] and [f.message() for f in m.flags] == []
    assert m.view.asked and m.view.assumptions and m.view.out_of_scope
    assert 4 <= len(m.plan.tasks) <= 6
    assert all(t.done_when and (t.test_names or not any(f.kind == "T" for f in t.files)) for t in m.plan.tasks)
    assert any(it.subs and "rejected" in it.detail for it in m.view.decisions)
    assert_tasks_verbatim(m, ex.name)


def test_example_decisions_file_matches_the_plan():
    m = load(HERE.parent / "examples" / "widget_cache.md")
    lines = (HERE.parent / "examples" / "widget_cache.decisions.md").read_text(encoding="utf-8").splitlines()
    asked = [ln.split("**Asked:**", 1)[1].strip() for ln in lines if ln.startswith("**Asked:**")]
    assert asked == [m.view.asked]

    def ids(prefix):
        return [ln[2:].split(" ", 1)[0] for ln in lines if ln.startswith("- " + prefix)]

    assert ids("D") == ["D%d" % i for i in range(1, len(m.view.decisions) + 1)]
    assert ids("A") == ["A%d" % i for i in range(1, len(m.view.assumptions) + 1)]
    assert ids("N") == ["N%d" % i for i in range(1, len(m.view.out_of_scope) + 1)]
    assert ids("O") == []
    assert [it.id for it in m.view.decisions] == ids("D") and [it.id for it in m.view.out_of_scope] == ids("N")
    for prefix, items in (("D", m.view.decisions), ("A", m.view.assumptions), ("N", m.view.out_of_scope)):
        for n, it in enumerate(items, 1):
            line = next(ln for ln in lines if ln.startswith("- %s%d " % (prefix, n)))
            assert line[len("- %s%d " % (prefix, n)):].startswith(it.label)
    assert all(" · rejected: " in ln for ln in lines if ln.startswith("- D"))
    # each decision's markers are the ones its decisions-file line states; the example shows `added`
    phrases = {"overruled": "overruled by user", "added": "added by user", "default": "default on proceed",
               "inherited": "inherited from repo"}
    for it in m.view.decisions:
        line = next(ln for ln in lines if ln.startswith("- %s " % it.id))
        assert sorted(it.markers) == sorted(k for k, p in phrases.items() if p in line), it.id
    assert [(it.id, it.markers) for it in m.view.decisions if it.markers] == [("D4", ["added"])]


def test_expand_collapse_and_folds_closed():
    page = rp.render_html(build(good_text()))
    assert 'id="expand-all"' in page and 'id="collapse-all"' in page
    assert "<details open" not in page and " open>" not in page


# --------------------------------------------------------------------------- verbatim task text == task_brief()

def assert_tasks_verbatim(m: "rp.Model", name: str) -> "rp.Model":
    c = collect(rp.render_html(m))
    assert len(c.task_order) == len(m.plan.tasks)
    for t, rid in zip(m.plan.tasks, c.task_order):
        assert c.tasks[rid] == core.task_brief(m.plan.text, t.key), "task %s (%s)" % (t.key, name)
    return m


@pytest.mark.parametrize("path", sorted(p for p in FIX.glob("*.md") if not p.name.endswith(".decisions.md")),
                         ids=lambda p: p.name)
def test_task_text_is_task_brief(path):
    assert_tasks_verbatim(load(path), path.name)


@needs_regression_dir
def test_every_regression_plan_renders_and_task_text_is_task_brief():
    plans = sorted(Path(REGRESSION_DIR).glob("*.md"))
    assert plans, "no .md files in %s" % REGRESSION_DIR
    for p in plans:
        m = assert_tasks_verbatim(rp.load(str(p)), p.name)
        json.dumps(rp.sidecar(m))
        rp.lint_report(m)


def test_verbatim_html_roundtrip_edge_cases():
    lines = ["", "  leading blank above", "a <b> & c\r", "```python", "x = 1", "```", "tail", "````", "open fence"]
    c = Collect()
    c.cur_task = ("t", 0)
    c.tasks["t"] = ""
    c.feed('<details class="task" id="t">' + rp.verbatim_html(lines) + "</details>")
    assert c.tasks["t"] == "".join(l + "\n" for l in lines)


# --------------------------------------------------------------------------- layout and term placement

def test_elk_layout_pinned_with_dagre_fallback():
    page = rp.render_html(build(good_text()))
    assert rp.ELK_SRC in rp.ALLOWED_EXTERNAL and "@0.2.0/" in rp.ELK_SRC
    js = page[page.index("<script>"):]
    assert "import('%s')" % rp.ELK_SRC in js and "__ELK_SRC__" not in js
    assert "layout:useElk?'elk':'dagre'" in js and "padding:8" in js
    assert "layout: dagre" in js            # per-diagram retry when ELK fails
    assert "d.fonts.load" in js             # faces loaded before labels are measured


def test_split_after_counts_each_label_once():
    extra = ('After · Keys hash each cached spec\n```mermaid\nflowchart LR\n'
             '  a_cache2["cache.py"] -->|hashes with| a_keys2["keys.py"]\n```\n')
    text = mutate("\n### Workflow\n", "\n" + extra + "\n### Workflow\n")
    m = build(text)
    assert [e.format() for e in m.errors] == []
    afters = [d for d in m.view.diagrams if d.side == "after"]
    assert len(afters) == 2 and sorted(afters[1].new) == ["a_cache2", "a_keys2"]
    page = rp.render_html(m)
    assert '<h2 data-m="title">2 new parts · 1 changed · 1 gone</h2>' in page


def test_duplicate_id_across_split_figures_is_an_error():
    extra = ('After · Keys hash each cached spec\n```mermaid\nflowchart LR\n'
             '  a_cache["cache.py"] -->|hashes with| a_keys2["keys.py"]\n```\n')
    m = build(mutate("\n### Workflow\n", "\n" + extra + "\n### Workflow\n"))
    assert "id-duplicate" in {e.rule for e in m.errors}


def test_term_marks_skip_first_screen_and_rows_with_their_own_info():
    text = mutate("- read-through · a lookup that renders and stores on a miss\n",
                  "- read-through · a lookup that renders and stores on a miss\n"
                  "- cache · the on-disk store of rendered widgets\n")
    page = rp.render_html(build(text))
    h1 = page[page.index("<h1"):page.index("</h1>")]
    phases = page[page.index('id="phases"'):page.index("</section>", page.index('id="phases"'))]
    assert 'class="info"' not in h1 and 'class="info"' not in phases
    dec = page[page.index('id="decisions"'):page.index("</ul>", page.index('id="decisions"'))]
    rows = dec.split('<li class="row">')[1:]
    assert rows and all(r.count('class="info"') <= 1 for r in rows)
    assert "about cache lives under" in rows[0]      # the row's own ⓘ, not the term's


def test_two_figures_can_sit_side_by_side():
    page = rp.render_html(build(good_text()))
    js = page[page.index("<script>"):]
    assert "querySelectorAll('.pair,.figs')" in js
    css = page[page.index("<style>"):page.index("</style>")]
    assert ".pair,.figs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px}" in css
    assert ".pair>.dg.half,.figs>.dg.half{grid-column:auto}" in css
    assert "classList.add('half')" in js and "w+24<=half" in js
    assert "function bleed()" in js and "vw-48" in js
