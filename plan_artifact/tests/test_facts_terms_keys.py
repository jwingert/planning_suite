"""File facts and --base, behavior changes, term underline, the term-unused and file-undrawn lints,
per-figure keys, the tint class, task meta, the phase accent, the path identity, the flags tile, Files rows.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest <this dir> -q -p no:cacheprovider
"""
import re
import subprocess
from pathlib import Path

import pytest

from test_render_plan import GOOD, REGRESSION_DIR, build, good_text, mutate, needs_regression_dir, popovers, rp


def git_repo(root: Path, files):
    for f in files:
        p = root / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(files[f] if isinstance(files, dict) else "")
    g = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "base"]):
        subprocess.run(g + args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return subprocess.run(g + ["rev-parse", "HEAD"], check=True, stdout=subprocess.PIPE).stdout.decode().strip()


def area(m, path):
    return [a for a in m.areas if a["path"] == path][0]


def with_git_steps():
    """The good plan plus git steps (plans may still carry them): Task 3 commits its files and
    Task 4 also commits `docs/extra.md`, which no Files list names."""
    txt = mutate("\n---\n\n### Task 4: Operator notes",
                 "\n```bash\ngit add widgets/render.py widgets/cache.py tests/test_render.py\n```\n"
                 "\n---\n\n### Task 4: Operator notes")
    return txt + "\n```bash\ngit add docs/cache.md docs/extra.md\n```\n"


def section(page, sid, end="</section>"):
    a = page.index('id="%s"' % sid)
    return page[a:page.index(end, a)]


# --------------------------------------------------------------------------- file facts and --base

def test_base_sorts_git_add_only_files_into_created_and_modified(tmp_path):
    txt = with_git_steps()
    no_base = rp.build(txt, "plan.md", "plan.md", None)
    assert (area(no_base, "docs/")["created"], area(no_base, "docs/")["modified"]) == (1, 1)
    # tests/test_render.py is only a Test: row, but Task 3 commits it: modified, never "run only"
    assert area(no_base, "tests/")["run_only"] == 0
    rev = git_repo(tmp_path, ["widgets/render.py", "widgets/engine.py", "tests/test_render.py"])
    m = rp.build(txt, "plan.md", "plan.md", str(tmp_path), base=rev)
    assert m.base is not None and "widgets/render.py" in m.base
    d, w, t = area(m, "docs/"), area(m, "widgets/"), area(m, "tests/")
    assert (d["created"], d["modified"]) == (2, 0)       # docs/extra.md is absent at --base
    assert (w["created"], w["modified"]) == (2, 1)       # render.py exists at --base
    assert (t["created"], t["modified"], t["run_only"]) == (2, 1, 0)
    assert rp.sidecar(m)["base"] is True and rp.sidecar(no_base)["base"] is False


def test_base_rev_that_git_cannot_read_stops(tmp_path):
    git_repo(tmp_path, ["widgets/render.py"])
    with pytest.raises(SystemExit):
        rp.build(good_text(), "plan.md", "plan.md", str(tmp_path), base="no-such-rev")


def test_git_add_only_popup_wording():
    m = build(with_git_steps())
    row = [r for r in m.plan.rows if r.path == "docs/extra.md"][0]
    assert rp.computed_info("docs/extra.md", row) == "<code>docs/extra.md</code> · committed #4 (git add only)"
    assert rp.computed_info("docs/extra.md", row, set()) == "<code>docs/extra.md</code> · created #4 (git add only)"
    assert rp.computed_info("docs/extra.md", row, {"docs/extra.md"}) == \
        "<code>docs/extra.md</code> · modified #4 (git add only)"


def test_row_fact_rules():
    rows = {r.path: r for r in build(with_git_steps()).plan.rows}
    assert rp.row_fact("widgets/cache.py", rows["widgets/cache.py"], None) == "new"
    assert rp.row_fact("widgets/render.py", rows["widgets/render.py"], None) == "changed"
    assert rp.row_fact("widgets/render.py", rows["widgets/render.py"], set()) == "new"
    assert rp.row_fact("widgets/engine.py", None, None) is None
    assert rp.row_fact("docs/extra.md", rows["docs/extra.md"], None) == "changed"     # committed only


def test_changed_nodes_get_the_tint_class():
    after = [d for d in build(good_text()).view.diagrams if d.side == "after"][0]
    assert after.changed == ["a_render"]
    src = rp.mermaid_page_source(after)
    assert "classDef pvmod fill:%s" % rp.LIGHT_ACCENT_SOFT in src and "class a_render pvmod" in src
    assert "LS='%s'" % rp.LIGHT_ACCENT_SOFT in rp.render_html(build(good_text()))


# --------------------------------------------------------------------------- behavior changes

def test_breaking_marker_and_merged_rows():
    line = "**Behavior changes:** cache key: spec object id → sha256 of the spec"
    txt = mutate(line, line.replace(":** ", ":** !"))
    txt = mutate("**Label:** Read-through render\n",
                 "**Label:** Read-through render\n" + line.replace(":** ", ":** !") + "\n", txt)
    m = build(txt)
    assert [e.format() for e in m.errors] == []
    assert m.counts["behavior_changes"] == 1 and m.counts["behavior_change_lines"] == 2
    side = rp.sidecar(m)
    assert [(b["tasks"], b["breaking"], b["subject"]) for b in side["behavior_changes"]] == [([2, 3], True, "cache key")]
    page = rp.render_html(m)
    table = section(page, "changes", "</table>")
    assert table.count("<tr") == 2 and '<tr class="brk">' in table and 'class="brk-m"' in table
    assert 'href="#task-2">#2</a>' in table and 'href="#task-3">#3</a>' in table
    assert "red = breaks existing callers" in page and "1 to check" in page
    assert "breaks existing callers" not in rp.render_html(build(good_text()))


# --------------------------------------------------------------------------- terms

def with_cache_term():
    return mutate("- read-through · a lookup that renders and stores on a miss\n",
                  "- read-through · a lookup that renders and stores on a miss\n"
                  "- cache · the on-disk store of rendered widgets\n")


def test_term_underline_first_visible_use_only():
    page = rp.render_html(build(with_cache_term()))
    h1 = page[page.index("<h1"):page.index("</h1>")]
    assert "cache" in h1 and 'class="tm"' not in h1 and 'class="tm"' not in section(page, "phases")
    marks = re.findall(r'<button type="button" class="tm" popovertarget="([^"]+)">([^<]*)</button>', page)
    assert [t for _, t in marks] == ["cache", "Spec keys", "Read-through"]   # After caption, then task labels
    assert len({p for p, _ in marks}) == len(marks)
    pops = popovers(page)
    assert all('class="tm"' not in body for body in pops.values())         # never nested in a popup
    assert "the on-disk store of rendered widgets" in pops[marks[0][0]]


def test_term_underline_skips_code():
    pg = rp.Page(build(good_text()))
    out = pg.terms_in("<code>spec key</code> then a spec key")
    assert out.startswith("<code>spec key</code> then a ") and 'class="tm"' in out
    assert pg.terms_in("another spec key") == "another spec key"            # first use already shown


def test_term_unused_is_an_error():
    txt = mutate("- read-through · a lookup that renders and stores on a miss\n",
                 "- read-through · a lookup that renders and stores on a miss\n- frobnicator · a thing nobody names\n")
    errs = build(txt).errors
    assert [e.rule for e in errs] == ["term-unused"] and "frobnicator" in errs[0].format()


# --------------------------------------------------------------------------- file-undrawn

def test_file_undrawn_exemptions_and_info_mentions():
    files = ("- Create: `widgets/cache.py`\n- Create: `widgets/__init__.py`\n- Create: `tests/helpers.py`\n"
             "- Create: `widgets/test_extra.py`\n- Create: `widgets/notes.md`\n")
    assert build(mutate("- Create: `widgets/cache.py`\n", files)).errors == []
    txt2 = mutate("- Create: `widgets/cache.py`\n", "- Create: `widgets/cache.py`\n- Create: `widgets/extra.py`\n")
    errs = build(txt2).errors
    assert [e.rule for e in errs] == ["file-undrawn"] and errs[0].format().endswith(" · widgets/extra.py")
    # a path named in a node's ⓘ counts as drawn
    txt3 = mutate("  %% ⓘ a_caller: any code that renders a widget: `app.py`, `cli.py`.",
                  "  %% ⓘ a_caller: any code that renders a widget: `app.py`, `cli.py`, `widgets/extra.py`.", txt2)
    assert build(txt3).errors == []


# --------------------------------------------------------------------------- figures, tasks, phases

def figures_by_label(page):
    return {re.search(r'data-label="([^"]*)"', f).group(1): f
            for f in re.findall(r"<figure .*?</figure>", page, re.S)}


def test_figure_keys_name_only_the_marks_drawn():
    figs = figures_by_label(rp.render_html(build(good_text())))
    before, after = figs["Every render calls the slow renderer"], figs["Render reads through one cache"]
    work = figs["A miss renders once, then caches"]
    assert "dashed box = gone" in before and "accent = new" not in before
    assert "accent = new" in after and "tinted = changed" in after and "gone" not in after
    assert "dashed arrow = failure or optional path" in work
    solid = build(mutate("w_store -.->|miss calls| w_engine", "w_store -->|miss calls| w_engine"))
    work2 = [f for f in figures_by_label(rp.render_html(solid)).values() if 'data-kind="workflow"' in f][0]
    assert 'class="key"' not in work2


def test_task_meta_lists_direct_predecessors_only():
    metas = re.findall(r'<span class="meta">([^<]*)</span></summary>', rp.render_html(build(good_text())))
    assert metas == ["", "needs #1", "needs #2", "needs #3"]      # Task 3 depends on 1 and 2; 1 is implied


def test_phase_accent_only_when_chain_is_at_most_half():
    phases = section(rp.render_html(build(good_text())), "phases")   # chain spans all 3 phases: no accent
    assert "step chain" not in phases and "longest chain" not in phases
    txt = mutate("- Store and keys · Task 1, Task 2\n", "- Store · Task 1\n- Keys · Task 2\n")
    txt = mutate("**Depends on:** Task 1\n**Behavior changes", "**Depends on:** none\n**Behavior changes", txt)
    txt = mutate("**Depends on:** Task 1, Task 2\n", "**Depends on:** Task 1\n", txt)
    txt = mutate("**Depends on:** Task 3\n", "**Depends on:** none\n", txt)
    m = build(txt)
    assert [e.format() for e in m.errors] == []
    assert [p.on_chain for p in m.view.phases] == [True, False, True, False]
    phases = section(rp.render_html(m), "phases")
    assert phases.count('class="step chain"') == 2 and "accent = longest chain" in phases


# --------------------------------------------------------------------------- header, footer, files

def test_one_path_identity_in_code_font():
    shown = "docs/plans/2026-09-01-widget-cache.md"
    dec = "**Decisions:** `good.decisions.md`\n"
    m = rp.build(mutate(dec, dec + "**Spec:** `docs/specs/2026-09-01-widget-cache.md`\n"), "plan.md", shown, None)
    page = rp.render_html(m)
    body = page[:page.index("<script src=")]
    assert body.count(shown) == 1 and "rendered from <code>%s</code>" % shown in body
    assert '<div class="eyebrow">plan · Widget cache · <code>%s</code></div>' % m.plan.sha8 in page
    assert "p-paths" not in page
    assert (" · spec <code>docs/specs/2026-09-01-widget-cache.md</code> · sha <code>%s</code></footer>"
            % m.plan.sha8) in page


def test_flags_tile_links_only_when_there_are_flags():
    m = build(with_git_steps())             # Task 4 commits docs/extra.md, which no Files list names
    assert m.counts["flags"] == 1
    assert '<a class="tile warn" data-m="tile" data-k="flags" href="#flags">' in rp.render_html(m)
    clean = build(mutate("git add docs/cache.md docs/extra.md", "git add docs/cache.md", with_git_steps()))
    assert clean.counts["flags"] == 0
    assert '<div class="tile" data-m="tile" data-k="flags">' in rp.render_html(clean)


def test_files_rows_show_only_nonzero_counts():
    rows = section(rp.render_html(build(good_text())), "files", "<details")
    assert ('<code data-m="label">widgets/</code></span><span class="cnt"><span class="">+2</span> '
            '<span class="">~1</span></span>') in rows
    assert not re.search(r"[+~−]0<|>0 run only", rows)


@needs_regression_dir
def test_files_rows_fold_many_task_chips():
    found = 0
    for p in sorted(Path(REGRESSION_DIR).glob("*.md")):
        m = rp.load(str(p))
        page = rp.render_html(m)
        for a in m.areas:
            if len(a["tasks"]) > 6:
                found += 1
                assert '<span class="meta">%d tasks</span>' % len(a["tasks"]) in page, (p.name, a["path"])
    if not found:
        pytest.skip("no Files row with more than 6 tasks in PLAN_REGRESSION_DIR")


# --------------------------------------------------------------------------- build-graph accent, popup verbs

def test_build_graph_accent_follows_the_phase_rule():
    from types import SimpleNamespace as NS
    chain = [1, 2, 3, 4]
    few = NS(plan=NS(chain=chain), view=NS(phases=[1] * 6), phase_chain=[0, 1, 2])
    most = NS(plan=NS(chain=chain), view=NS(phases=[1] * 6), phase_chain=[0, 1, 2, 3])
    none = NS(plan=NS(chain=chain), view=NS(phases=[]), phase_chain=[])
    short = NS(plan=NS(chain=[1]), view=NS(phases=[]), phase_chain=[])
    assert rp.chain_accent(few) and not rp.chain_accent(most)
    assert rp.chain_accent(none) and not rp.chain_accent(short)
    m = build(good_text())
    page = rp.render_html(m)
    assert ("pvchain" in page) == rp.chain_accent(m)
    assert ("accent = longest chain" in page) == rp.chain_accent(m)


def test_computed_popup_lists_verbs_in_task_order():
    from types import SimpleNamespace as NS
    row = NS(task_kinds={8: ["M", "R"], 4: ["git add"]})
    text = rp.computed_info("pkg/legacy_fresh.py", row, base={"pkg/legacy_fresh.py"})
    assert text.split(" · ")[1:] == ["modified #4 (git add only)", "modified #8", "moved #8"]


# --------------------------------------------------------------------------- symbol pointers, the Architecture heading

SYMBOLS = ('  a_render -->|calls| a_fn["render()"]\n  a_render -->|calls| a_hit["read_through()"]\n'
           "  %% file a_fn: widgets/render.py::render\n  %% file a_hit: widgets/render.py::read_through\n")


def with_symbols(txt=None):
    return mutate("  %% file a_engine: widgets/engine.py\n", "  %% file a_engine: widgets/engine.py\n" + SYMBOLS, txt)


def test_symbol_pointers_are_new_or_changed_by_the_symbol_at_base(tmp_path):
    rev = git_repo(tmp_path, {"widgets/render.py": "import os\n\n\ndef render(spec):\n    return spec\n",
                              "widgets/engine.py": "", "tests/test_render.py": ""})
    m = rp.build(with_symbols(), str(GOOD), "plan.md", str(tmp_path), base=rev)
    assert [e.format() for e in m.errors] == []
    after = [d for d in m.view.diagrams if d.side == "after"][0]
    assert after.symbols == {"a_fn": "render", "a_hit": "read_through"}
    assert after.files["a_fn"] == after.files["a_hit"] == "widgets/render.py"
    assert sorted(after.new) == ["a_cache", "a_hit", "a_keys"] and sorted(after.changed) == ["a_fn", "a_render"]
    page = rp.render_html(m)
    # the heading counts the parts drawn: two symbols of one file are two parts
    assert '<h2 data-m="title">3 new parts · 2 changed · 1 gone</h2>' in page
    pops = popovers(page)
    assert any(t.startswith(" `c`  · new symbol") for t in pops.values())
    assert rp.sidecar(m)["diagrams"][1]["symbols"] == {"a_fn": "render", "a_hit": "read_through"}
    # `name =` and `name:` at the start of a line define it too; an indented def does not
    for body, fact in (("read_through = None\n", "changed"), ("read_through: int = 1\n", "changed"),
                       ("class read_through:\n    pass\n", "changed"), ("    def read_through(self):\n", "new"),
                       ("def read_through_all():\n", "new")):
        assert rp.symbol_fact("read_through", body, "changed") == fact, body
    # no source to read: the file's own mark; a deleted file takes its symbols with it
    assert rp.symbol_fact("x", None, "new") == "new" and rp.symbol_fact("x", "def x():\n", "gone") == "gone"


def test_symbol_pointer_without_base_reads_the_working_tree_else_takes_the_file_mark(tmp_path):
    (tmp_path / "widgets").mkdir()
    (tmp_path / "widgets" / "render.py").write_text("def render(spec):\n    return spec\n")
    (tmp_path / "widgets" / "engine.py").write_text("")
    m = rp.build(with_symbols(), str(GOOD), "plan.md", str(tmp_path))
    after = [d for d in m.view.diagrams if d.side == "after"][0]
    assert "a_hit" in after.new and "a_fn" in after.changed
    m = build(with_symbols())                                   # no repository: the file's own mark
    after = [d for d in m.view.diagrams if d.side == "after"][0]
    assert "a_hit" in after.changed and "a_fn" in after.changed


def test_symbol_pointer_file_must_be_in_the_plan_files():
    txt = mutate("widgets/render.py::read_through", "widgets/other.py::read_through", with_symbols())
    e = [e for e in build(txt).errors]
    assert [x.rule for x in e] == ["file-unknown"] and "Files" in e[0].message and e[0].text == "read_through()"


def test_architecture_heading_noun_follows_the_first_count():
    page = rp.render_html(build(mutate("- Create: `widgets/keys.py`\n", "- Modify: `widgets/keys.py`\n")))
    assert '<h2 data-m="title">1 new part · 2 changed · 1 gone</h2>' in page


def test_node_unresolved_message_and_info_nodes_key():
    txt = mutate("  %% ⓘ b_tmp: scratch files under `/tmp`, never cleaned.\n", "")
    e = [x for x in build(txt).errors if x.rule == "node-unresolved"]
    assert len(e) == 1 and "not exactly one repo file" in e[0].message and "%% ⓘ b_tmp: <what it is>" in e[0].message
    side = rp.sidecar(build(good_text()))
    assert [d["info_nodes"] for d in side["diagrams"]] == [["b_caller", "b_tmp"], ["a_caller"], []]
    assert all("multi_file" not in d for d in side["diagrams"])
