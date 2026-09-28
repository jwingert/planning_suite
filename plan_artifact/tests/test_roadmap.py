"""Tests for roadmap files: found beside a plan, parsed and linted.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest <this dir> -q -p no:cacheprovider
"""
import os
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
