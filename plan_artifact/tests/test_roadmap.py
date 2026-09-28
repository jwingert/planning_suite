"""Tests for roadmap files: found beside a plan, parsed and linted, and each stage's state read.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest <this dir> -q -p no:cacheprovider
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPTS = ROOT / "scripts"
sys.dont_write_bytecode = True     # keep the skill folder free of __pycache__
sys.path.insert(0, str(SCRIPTS))
import render_plan as rp  # noqa: E402

FIXTURES = HERE / "fixtures" / "roadmap"
STAGE_TWO = FIXTURES / "2026-01-02-stage-two.md"
GOOD = HERE / "fixtures" / "good.md"
PY = sys.executable


def staged(tmp_path: Path) -> Path:
    """Copy every roadmap fixture into tmp_path/plans; return the stage-two plan there."""
    plans = tmp_path / "plans"
    plans.mkdir()
    for f in FIXTURES.iterdir():
        if f.is_file():
            shutil.copyfile(f, plans / f.name)
    return plans / "2026-01-02-stage-two.md"


def edit_roadmap(plan: Path, old: str, new: str) -> None:
    rm = plan.parent / "demo.roadmap.md"
    text = rm.read_text(encoding="utf-8")
    assert text.count(old) == 1
    rm.write_text(text.replace(old, new), encoding="utf-8")


def test_roadmap_parses_stages():
    rm, errs = rp.find_roadmap(str(STAGE_TWO))
    assert errs == []
    assert rm is not None
    assert rm.project == "demo"
    assert rm.stem == "2026-01-02-stage-two"
    assert rm.path == str(FIXTURES / "demo.roadmap.md")
    st = rm.stages
    assert [s.id for s in st] == ["S1", "S2", "S3", "S4", "S5", "S6"]
    assert st[0].written == "done" and st[0].date == "2026-01-01" and st[0].line == 2
    assert st[0].label == "Contract" and st[0].plan is None
    assert st[1].plan == "2026-01-01-stage-one"
    assert st[2].info == "The plan these tests render."
    assert [s.written for s in st[3:]] == ["next", "later", "deferred"]


def test_roadmap_attaches_only_to_named_plans(tmp_path):
    m = rp.load(str(STAGE_TWO))
    assert m.roadmap is not None and m.roadmap.project == "demo"
    assert rp.load(str(GOOD)).roadmap is None
    plan = staged(tmp_path)
    other = plan.parent / "other.md"
    shutil.copyfile(GOOD, other)
    assert rp.load(str(other)).roadmap is None


def test_two_roadmaps_name_plan_refused(tmp_path):
    plan = staged(tmp_path)
    shutil.copyfile(plan.parent / "demo.roadmap.md", plan.parent / "extra.roadmap.md")
    rm, errs = rp.find_roadmap(str(plan))
    assert rm is None
    assert [e.rule for e in errs] == ["roadmap-ambiguous"]
    assert "demo.roadmap.md" in errs[0].message and "extra.roadmap.md" in errs[0].message


@pytest.mark.parametrize("old,new,rule", [
    ("# demo · roadmap", "# demo roadmap", "roadmap-title"),
    ("- S4 Stage four · next", "- S4 Stage four is too long · next", "roadmap-label-length"),
    ("- S4 Stage four · next", "- S9 Stage four · next", "roadmap-id"),
    ("- S4 Stage four · next", "- S4 Stage four · soon", "roadmap-format"),
    ("- S4 Stage four · next", "- S4 Stage four · plan: no-such-plan", "roadmap-plan-unknown"),
    ("- S4 Stage four · next", "- S4 Stage four · plan: 2026-01-01-stage-one", "roadmap-duplicate"),
    ("  - The plan these tests render.", "  - " + " ".join(["w"] * 41), "roadmap-info-length"),
])
def test_roadmap_lint_rules(tmp_path, old, new, rule):
    plan = staged(tmp_path)
    edit_roadmap(plan, old, new)
    rm, errs = rp.find_roadmap(str(plan))
    assert rm is not None
    assert [e.rule for e in errs] == [rule]


def test_lint_cli_reports_roadmap_errors(tmp_path):
    plan = staged(tmp_path)
    edit_roadmap(plan, "- S4 Stage four · next", "- S4 Stage four is too long · next")
    r = subprocess.run([PY, str(SCRIPTS / "render_plan.py"), str(plan), "--lint"],
                       capture_output=True, text=True)
    assert r.returncode == 1
    assert any("roadmap-label-length" in l and "demo.roadmap.md" in l for l in r.stdout.splitlines())


def test_render_all_skips_roadmap(tmp_path):
    plan = staged(tmp_path)
    out = tmp_path / "out"
    r = subprocess.run([PY, str(SCRIPTS / "render_all.py"), str(plan.parent), str(out)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    names = set(p.name for p in out.iterdir())
    assert {"2026-01-01-stage-one.html", "2026-01-02-stage-two.html"} <= names
    assert len([n for n in names if n.startswith("demo")]) == 0


@pytest.mark.parametrize("ref", ["../good", "./2026-01-01-stage-one"])
def test_roadmap_plan_ref_is_bare_stem(tmp_path, ref):
    plan = staged(tmp_path)
    shutil.copyfile(GOOD, tmp_path / "good.md")      # `../good` exists, but outside the folder
    edit_roadmap(plan, "- S4 Stage four · next", "- S4 Stage four · plan: " + ref)
    rm, errs = rp.find_roadmap(str(plan))
    assert rm is not None
    assert [e.rule for e in errs] == ["roadmap-plan-unknown"]


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads any file")
def test_unreadable_roadmap_raises(tmp_path):
    plan = staged(tmp_path)
    extra = plan.parent / "extra.roadmap.md"
    shutil.copyfile(plan.parent / "demo.roadmap.md", extra)
    extra.chmod(0)
    try:
        with pytest.raises(PermissionError):
            rp.find_roadmap(str(plan))
    finally:
        extra.chmod(0o644)


# --------------------------------------------------------------------------- stage states

GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@t"]


def git_staged(tmp_path: Path) -> Path:
    """Copy every roadmap fixture into tmp_path/repo/docs/plans of a fresh git repository; return
    the stage-two plan there."""
    repo = tmp_path / "repo"
    plans = repo / "docs" / "plans"
    plans.mkdir(parents=True)
    for f in FIXTURES.iterdir():
        if f.is_file():
            shutil.copyfile(f, plans / f.name)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    return plans / "2026-01-02-stage-two.md"


def write_run(runs: Path, stem: str, events, tasks=(1, 2, 3, 4)) -> None:
    d = runs / stem
    d.mkdir(parents=True, exist_ok=True)
    (d / "run.json").write_text(json.dumps({"tasks": [{"n": n} for n in tasks]}), encoding="utf-8")
    (d / "progress.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")


def ev(task, state):
    return {"t": "2026-01-01T00:00:00Z", "task": task, "state": state}


def runs_of(tmp_path: Path) -> Path:
    return (tmp_path / "repo" / ".git").resolve() / "plan_runs"


def by_id(m, progress=None):
    return {s.stage.id: s for s in rp.stage_states(m, progress)}


ALL_DONE = [ev(None, "run_started")] + [ev(n, "done") for n in (1, 2, 3, 4)] + [ev(None, "run_done")]


def test_runs_root_is_git_common_dir(tmp_path):
    plan = git_staged(tmp_path)
    expect = str(runs_of(tmp_path))
    assert rp.runs_root(str(plan.parent)) == expect
    repo = tmp_path / "repo"
    subprocess.run(["git"] + GIT_ID + ["commit", "-q", "--allow-empty", "-m", "x"], cwd=str(repo), check=True)
    subprocess.run(["git", "worktree", "add", "-q", str(tmp_path / "wt")], cwd=str(repo), check=True)
    assert rp.runs_root(str(tmp_path / "wt")) == expect
    alone = tmp_path / "alone"
    alone.mkdir()
    assert rp.runs_root(str(alone)) is None


def test_runs_root_without_git_is_none(tmp_path, monkeypatch):
    plan = git_staged(tmp_path)

    def no_git(*a, **k):
        raise FileNotFoundError("git")
    monkeypatch.setattr(rp.subprocess, "run", no_git)
    assert rp.runs_root(str(plan.parent)) is None


@pytest.mark.parametrize("events,expect,tasks", [
    ([], ("planned", None, None), (1, 2, 3, 4)),
    ([ev(None, "run_started"), ev(1, "running")], ("running", 0, 4), (1, 2, 3, 4)),
    ([ev(None, "run_started"), ev(1, "done")], ("running", 1, 4), (1, 2, 3, 4)),
    ([ev(None, "run_started"), ev(1, "done"), ev(2, "failed"), ev(None, "run_stopped")], ("stopped", 1, 4), (1, 2, 3, 4)),
    (ALL_DONE, ("done", 4, 4), (1, 2, 3, 4)),
    ([ev(None, "run_started"), ev(1, "done"), ev(None, "run_stopped"), ev(2, "running")], ("running", 1, 4), (1, 2, 3, 4)),
    (None, ("planned", None, None), (1, 2, 3, 4)),
    ([ev(None, "run_started"), ev(2, "done"), ev(7, "running")], ("running", 1, 3), (2, 5, 7)),
    ([ev(None, "run_started"), ev(1, "done")], ("running", 1, 2), (-1, 1)),
])
def test_stage_state_from_run_folder(tmp_path, events, expect, tasks):
    plan = git_staged(tmp_path)
    if events is not None:
        write_run(runs_of(tmp_path), "2026-01-01-stage-one", events, tasks)
    s2 = by_id(rp.load(str(plan)))["S2"]
    assert (s2.state, s2.done, s2.total) == expect
    assert s2.active is False


def test_active_stage_reads_progress_arg(tmp_path):
    plan = git_staged(tmp_path)
    write_run(runs_of(tmp_path), "2026-01-02-stage-two", ALL_DONE)
    m = rp.load(str(plan))
    pr, _ = rp.summarize_progress([ev(None, "run_started"), ev(1, "running")], [t.n for t in m.plan.tasks])
    s3 = by_id(m, pr)["S3"]
    assert (s3.state, s3.done, s3.total) == ("running", 0, 4)
    assert s3.active is True and s3.progress is pr
    s2 = by_id(m, pr)["S2"]
    assert (s2.state, s2.done, s2.total, s2.active, s2.progress) == ("planned", None, None, False, None)
    write_run(runs_of(tmp_path), "2026-01-01-stage-one", ALL_DONE, (1, 2, 3, 4, 5))
    s2 = by_id(m, pr)["S2"]
    assert (s2.state, s2.done, s2.total, s2.active) == ("done", 4, 5, False)
    assert s2.progress is not pr
    s3 = by_id(m)["S3"]
    assert (s3.state, s3.done, s3.total) == ("done", 4, 4)
    assert s3.active is True


def test_set_aside_runs_ignored(tmp_path):
    plan = git_staged(tmp_path)
    write_run(runs_of(tmp_path), "2026-01-01-stage-one.abcd1234", ALL_DONE)
    write_run(runs_of(tmp_path), "2026-01-01-stage-one.abcd1234-2", ALL_DONE)
    write_run(runs_of(tmp_path), "2026-01-01-stage-one.old-3", ALL_DONE)
    assert by_id(rp.load(str(plan)))["S2"].state == "planned"


def test_no_git_plan_stages_planned(tmp_path):
    plan = staged(tmp_path)
    st = by_id(rp.load(str(plan)))
    assert st["S2"].state == "planned" and st["S3"].state == "planned"
    assert st["S1"].state == "done" and st["S1"].stage.date == "2026-01-01"
    assert (st["S4"].state, st["S5"].state, st["S6"].state) == ("next", "later", "deferred")
    for sid in ("S1", "S4", "S5", "S6"):
        s = st[sid]
        assert (s.done, s.total, s.active, s.progress) == (None, None, False, None)
    assert st["S3"].active is True and st["S2"].active is False


def test_run_without_run_json_counts_event_tasks(tmp_path):
    plan = git_staged(tmp_path)
    d = runs_of(tmp_path) / "2026-01-01-stage-one"
    d.mkdir(parents=True)
    (d / "progress.jsonl").write_text(json.dumps(ev(3, "running")) + "\n" + json.dumps(ev(1, "done")) + "\n",
                                      encoding="utf-8")
    s2 = by_id(rp.load(str(plan)))["S2"]
    assert (s2.state, s2.done, s2.total) == ("running", 1, 2)
    assert list(s2.progress.tasks) == [3, 1]


def test_unreadable_progress_warns_and_plans(tmp_path, capsys):
    plan = git_staged(tmp_path)
    bad = runs_of(tmp_path) / "2026-01-01-stage-one" / "progress.jsonl"
    bad.mkdir(parents=True)
    m = rp.load(str(plan))
    capsys.readouterr()
    assert by_id(m)["S2"].state == "planned"
    err = capsys.readouterr().err
    lines = [l for l in err.splitlines() if l.startswith("roadmap:")]
    assert len(lines) == 1
    with pytest.raises(OSError) as e:
        with open(str(bad), "rb") as fh:
            fh.read()
    assert lines[0] == "roadmap: %s: %s" % (bad, e.value.strerror)


# --------------------------------------------------------------------------- strip and sidecar

RE_CHIP = re.compile(r'<li class="rm-c ([^"]*)" data-state="([^"]*)"[^>]*>(.*?)</li>', re.S)
RE_RM_PARTS = (re.compile(r'<style data-rm>.*?</style>\n', re.S),
               re.compile(r'<nav class="rm"[^>]*\bdata-rm\b[^>]*>.*?</nav>\n', re.S),
               re.compile(r'<div class="pop" id="[^"]*" popover data-rm>.*?</div>', re.S))
TOKENS = {"ground", "surface", "sunken", "ink", "muted", "rule", "accent", "accent-soft", "warn", "warn-soft",
          "danger", "danger-soft"}


def strip_chips(html: str):
    """(class list, data-state, inner html) of each roadmap chip, in page order."""
    return [(cls.split(), st, inner) for cls, st, inner in RE_CHIP.findall(html)]


def chip_states_folder(tmp_path: Path) -> Path:
    plan = git_staged(tmp_path)
    write_run(runs_of(tmp_path), "2026-01-01-stage-one", ALL_DONE)
    write_run(runs_of(tmp_path), "2026-01-02-stage-two",
              [ev(None, "run_started"), ev(1, "done"), ev(2, "running")])
    return plan


def test_no_roadmap_page_unchanged(tmp_path):
    plan = staged(tmp_path)
    m = rp.load(str(plan))
    with_rm, side_rm = rp.render_html(m), rp.sidecar(m)
    (plan.parent / "demo.roadmap.md").unlink()
    m0 = rp.load(str(plan))
    page0, side0 = rp.render_html(m0), rp.sidecar(m0)
    assert "data-rm" not in page0 and 'data-m="roadmap"' not in page0
    assert "roadmap" not in side0
    assert 'data-m="roadmap"' in with_rm and "roadmap" in side_rm
    bare = with_rm
    for rx in RE_RM_PARTS:
        bare = rx.sub("", bare)
    assert "data-rm" not in bare
    assert (bare == page0) is True
    del side_rm["roadmap"]
    assert (side_rm == side0) is True


def test_strip_chip_states(tmp_path):
    html = rp.render_html(rp.load(str(chip_states_folder(tmp_path))))
    ch = strip_chips(html)
    assert [st for _, st, _ in ch] == ["done", "done", "running", "next", "later", "deferred"]
    assert html.count('aria-current="step"') == 1
    on = [k for k, (cls, _, _) in enumerate(ch) if "on" in cls]
    assert on == [2]
    assert 'aria-current="step"' in re.search(r'<li class="rm-c running on"[^>]*>', html).group(0)
    s3 = ch[2][2]
    assert s3.count('<span class="rm-seg') == 4
    assert re.search(r'<span class="rm-k">([^<]*)</span>', s3).group(1) == "1/4"
    for _, _, inner in ch[:2]:
        # [AGENT EDIT START | agent: claude | user: wingertj | reason: check icon asserted by its own path, not via rp.icon | date: 2026-09-28]
        assert re.search(r'<svg class="ic"[^>]*><path d="M20 6 9 17l-5-5"/></svg>', inner)
        # [AGENT EDIT END]
        assert "rm-w" not in inner
    assert not re.search(r'<path d="M20 6 9 17l-5-5"/>', "".join(inner for _, _, inner in ch[2:]))


def test_strip_stopped_chip(tmp_path):
    plan = git_staged(tmp_path)
    write_run(runs_of(tmp_path), "2026-01-02-stage-two",
              [ev(None, "run_started"), ev(1, "failed"), ev(None, "run_stopped")])
    cls, st, inner = strip_chips(rp.render_html(rp.load(str(plan))))[2]
    assert "stopped" in cls and st == "stopped"
    assert re.search(r'<span class="rm-w">([^<]*)</span>', inner).group(1) == "· stopped"


def test_strip_escapes_text(tmp_path):
    plan = staged(tmp_path)
    edit_roadmap(plan, "- S4 Stage four · next", "- S4 <b>x</b> · next")
    html = rp.render_html(rp.load(str(plan)))
    assert html.count("&lt;b&gt;x&lt;/b&gt;") == 1


def test_strip_info_popover(tmp_path):
    html = rp.render_html(rp.load(str(staged(tmp_path))))
    s3 = strip_chips(html)[2][2]
    pid = re.search(r'popovertarget="([^"]+)"', s3).group(1)
    pops = re.findall(r'<div class="pop" id="%s" popover data-rm>(.*?)</div>' % re.escape(pid), html, re.S)
    assert len([p for p in pops if "The plan these tests render." in p]) == 1


def test_sidecar_roadmap_shape(tmp_path):
    rm = rp.sidecar(rp.load(str(chip_states_folder(tmp_path))))["roadmap"]
    assert rm["stages"][2] == {"id": "S3", "label": "Stage two", "state": "running", "date": None,
                               "plan": "2026-01-02-stage-two", "done": 1, "total": 4, "active": True,
                               "info": "The plan these tests render."}
    assert rm["project"] == "demo"
    assert rm["path"] == "demo.roadmap.md"
    assert len(rm["stages"]) == 6


def test_roadmap_css_tokens():
    names = re.findall(r"var\(--([\w-]+)\)", rp.ROADMAP_CSS)
    assert names and set(names) <= TOKENS
    sizes = re.findall(r"font-size:\s*([^;}]+)", rp.ROADMAP_CSS)
    assert all(s.strip() == "12.5px" for s in sizes)


def test_cli_progress_updates_active_chip(tmp_path):
    plan = staged(tmp_path)
    a = tmp_path / "a.html"
    r = subprocess.run([PY, str(SCRIPTS / "render_plan.py"), str(plan), "--out", str(a)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert strip_chips(a.read_text(encoding="utf-8"))[2][1] == "planned"
    prog = tmp_path / "progress.jsonl"
    prog.write_text(json.dumps(ev(None, "run_started")) + "\n" + json.dumps(ev(1, "running")) + "\n",
                    encoding="utf-8")
    b = tmp_path / "b.html"
    r = subprocess.run([PY, str(SCRIPTS / "render_plan.py"), str(plan), "--out", str(b), "--progress", str(prog)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert strip_chips(b.read_text(encoding="utf-8"))[2][1] == "running"


# [AGENT EDIT START | agent: claude | user: wingertj | reason: one roadmap warning when page and sidecar are both written | date: 2026-09-28]
def test_page_and_sidecar_warn_once(tmp_path, capsys):
    plan = git_staged(tmp_path)
    (runs_of(tmp_path) / "2026-01-01-stage-one" / "progress.jsonl").mkdir(parents=True)
    m = rp.load(str(plan))
    capsys.readouterr()
    html = rp.render_html(m)
    side = rp.sidecar(m)
    lines = [l for l in capsys.readouterr().err.splitlines() if l.startswith("roadmap:")]
    assert len(lines) == 1
    assert strip_chips(html)[1][1] == "planned" and side["roadmap"]["stages"][1]["state"] == "planned"


def test_cli_out_and_json_warn_once(tmp_path):
    plan = git_staged(tmp_path)
    (runs_of(tmp_path) / "2026-01-01-stage-one" / "progress.jsonl").mkdir(parents=True)
    r = subprocess.run([PY, str(SCRIPTS / "render_plan.py"), str(plan), "--out", str(tmp_path / "a.html"),
                        "--json", str(tmp_path / "a.json")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len([l for l in r.stderr.splitlines() if l.startswith("roadmap:")]) == 1
# [AGENT EDIT END]


# --------------------------------------------------------------------------- format doc

# [AGENT EDIT START | agent: claude | user: wingertj | reason: the format doc's roadmap example must lint clean | date: 2026-09-28]
def test_plan_format_roadmap_example_parses(tmp_path):
    doc = (ROOT / "references" / "plan_format.md").read_text(encoding="utf-8")
    assert "\n## 12. Roadmap file\n" in doc
    section = doc.split("\n## 12. Roadmap file\n", 1)[1].split("\n## ", 1)[0]
    block = re.search(r"^```text\n(.*?)^```", section, re.M | re.S)
    assert block is not None
    example = block.group(1)
    (tmp_path / "widgets.roadmap.md").write_text(example, encoding="utf-8")
    stems = re.findall(r"^-[ \t]+S\d+[ \t].*·[ \t]*plan:[ \t]*(\S+)[ \t]*$", example, re.M)
    assert len(stems) == 2
    for stem in stems:
        (tmp_path / (stem + ".md")).write_text("", encoding="utf-8")
    rm, errs = rp.find_roadmap(str(tmp_path / (stems[0] + ".md")))
    assert errs == []
    assert rm is not None and len(rm.stages) >= 4
    assert {s.written for s in rm.stages if s.plan is None} == {"done", "next", "later", "deferred"}
    assert any(s.info for s in rm.stages if s.plan is not None)
# [AGENT EDIT END]
