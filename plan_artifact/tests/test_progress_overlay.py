"""Tests for the progress overlay: render_plan.py --progress FILE.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest <this dir> -q -p no:cacheprovider
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
from html.parser import HTMLParser
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SCRIPTS = ROOT / "scripts"
sys.dont_write_bytecode = True     # keep the skill folder free of __pycache__
sys.path.insert(0, str(SCRIPTS))
import render_plan as rp  # noqa: E402

SCRIPT = SCRIPTS / "render_plan.py"
EXAMPLE = ROOT / "examples" / "widget_cache.md"
EXAMPLE_PROGRESS = ROOT / "examples" / "widget_cache.progress.jsonl"
GOOD = HERE / "fixtures" / "good.md"
PY = sys.executable

NEUTRAL = {"ground", "surface", "sunken", "ink", "muted", "rule"}
FAMILIES = {"accent": {"accent", "accent-soft"}, "warn": {"warn", "warn-soft"}, "danger": {"danger", "danger-soft"}}
ALLOWED_TOKENS = NEUTRAL.union(*FAMILIES.values())


def model(path: Path = EXAMPLE) -> "rp.Model":
    text = path.read_bytes().decode("utf-8", "surrogateescape")
    return rp.build(text, str(path), path.name, None)


def ev(task, state, t="2026-09-24T10:00:00Z", **kw) -> str:
    d = {"t": t, "task": task, "state": state}
    d.update(kw)
    return json.dumps(d)


def progress(lines, m=None):
    """(Progress, warnings) for JSONL lines over the example plan's tasks."""
    m = m or model()
    events, warns = rp.parse_progress("\n".join(lines) + "\n")
    pr, more = rp.summarize_progress(events, [t.n for t in m.plan.tasks])
    return pr, warns + more


def example_progress(m=None):
    m = m or model()
    pr, warns = rp.load_progress(str(EXAMPLE_PROGRESS), m)
    assert warns == []
    return pr


class Hooks(HTMLParser):
    """Text of every data-m hook, in document order."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.open = []
        self.hooks = []

    def handle_starttag(self, tag, attrs):
        if tag in ("path", "circle", "line", "ellipse", "rect", "link", "meta", "br"):
            return
        self.depth += 1
        a = dict(attrs)
        if a.get("data-m"):
            self.open.append([a["data-m"], [], self.depth])

    def handle_endtag(self, tag):
        if tag in ("path", "circle", "line", "ellipse", "rect", "link", "meta", "br"):
            return
        for h in [h for h in self.open if h[2] == self.depth]:
            self.hooks.append((h[0], re.sub(r"\s+", " ", " ".join(h[1])).strip()))
            self.open.remove(h)
        self.depth -= 1

    def handle_data(self, data):
        for h in self.open:
            h[1].append(data)


def hook(page: str, name: str) -> str:
    p = Hooks()
    p.feed(page)
    p.close()
    found = [text for k, text in p.hooks if k == name]
    assert len(found) == 1, (name, found)
    return found[0]


class Marked(HTMLParser):
    """Source ranges of the elements marked data-pg (each with its subtree). Marked subtrees hold no
    void elements besides self-closed SVG shapes, so start and end tags pair up."""

    def __init__(self, text: str):
        super().__init__(convert_charrefs=False)
        self.starts = [0] + [i + 1 for i, ch in enumerate(text) if ch == "\n"]
        self.depth = 0
        self.start = 0
        self.ranges = []

    def off(self) -> int:
        line, col = self.getpos()
        return self.starts[line - 1] + col

    def handle_starttag(self, tag, attrs):
        if self.depth:
            self.depth += 1
        elif any(k == "data-pg" for k, _ in attrs):
            self.start, self.depth = self.off(), 1

    def handle_endtag(self, tag):
        if self.depth:
            self.depth -= 1
            if not self.depth:
                self.ranges.append((self.start, self.off() + len("</%s>" % tag)))


def strip_overlay(page: str) -> str:
    """The page with every data-pg element removed (with its line break when it fills a line)."""
    p = Marked(page)
    p.feed(page)
    p.close()
    out, at = [], 0
    for a, b in p.ranges:
        out.append(page[at:a])
        if (a == 0 or page[a - 1] == "\n") and page[b:b + 1] == "\n":
            b += 1
        at = b
    out.append(page[at:])
    return "".join(out)


def css_rules(css: str):
    return [(sel.strip(), body) for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", css)]


# --------------------------------------------------------------------------- without --progress

def run_cli(*args):
    return subprocess.run([PY, "-B", str(SCRIPT)] + [str(a) for a in args], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)


@pytest.mark.parametrize("plan", [EXAMPLE, GOOD], ids=lambda p: p.name)
def test_without_progress_page_and_sidecar_unchanged(plan, tmp_path):
    page, side = tmp_path / "p.html", tmp_path / "p.json"
    r = run_cli(plan, "--out", page, "--json", side)
    assert r.returncode == 0, r.stderr
    m = rp.load(str(plan))
    assert page.read_bytes() == rp.render_html(m).encode("utf-8", "replace")
    assert rp.render_html(m, None) == rp.render_html(m)
    data = json.loads(side.read_text(encoding="utf-8"))
    assert data == json.loads(json.dumps(rp.sidecar(m)))
    assert "progress" not in data and "run" not in data
    text = page.read_text(encoding="utf-8")
    assert "data-pg" not in text and 'data-m="progress"' not in text and ".pg-" not in text
    assert r.stdout.decode("utf-8").rstrip().endswith("lint errors")


PROGRESS_CASES = {
    "example": None,
    "empty": [],
    "every_state": [ev(None, "run_started", base="abc1234"), ev(1, "done", commit="a" * 40, verdict="approve"),
                    ev(2, "failed", verdict="needs-attention",
                       findings={"critical": 1, "high": 0, "medium": 0, "low": 0}, round=2, note="critical left"),
                    ev(3, "blocked", note="needs a schema decision"), ev(4, "fixing", round=1), ev(5, "skipped")],
    "stopped": [ev(None, "run_started"), ev(1, "running"), ev(1, "blocked"), ev(None, "run_stopped")],
}


@pytest.mark.parametrize("plan", [EXAMPLE, GOOD], ids=lambda p: p.name)
@pytest.mark.parametrize("case", sorted(PROGRESS_CASES))
def test_overlay_only_inserts(plan, case):
    """Removing the data-pg elements from a page rendered with progress gives the page without it."""
    m = model(plan)
    lines = PROGRESS_CASES[case]
    pr = rp.load_progress(str(EXAMPLE_PROGRESS), m)[0] if lines is None else progress(lines, m)[0]
    with_pg = rp.render_html(m, pr)
    plain = rp.render_html(m)
    assert with_pg != plain
    assert strip_overlay(with_pg) == plain


# --------------------------------------------------------------------------- parsing

def test_example_progress_file_is_valid():
    allowed = {"t", "task", "state", "commit", "verdict", "findings", "round", "note", "base"}
    raw = [json.loads(line) for line in EXAMPLE_PROGRESS.read_text(encoding="utf-8").splitlines()]
    assert raw and all({"t", "task", "state"} <= set(d) <= allowed for d in raw)
    assert raw[0]["task"] is None and raw[0]["state"] == "run_started"
    for d in raw:
        assert d["state"] in (rp.RUN_STATES if d["task"] is None else rp.TASK_STATES)
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", d["t"])
        if "note" in d:
            assert rp.count_words(d["note"]) <= 12
        if "findings" in d:
            assert set(d["findings"]) == set(rp.SEVERITIES)
    assert [d["t"] for d in raw] == sorted(d["t"] for d in raw)
    events, warns = rp.parse_progress(EXAMPLE_PROGRESS.read_text(encoding="utf-8"))
    assert warns == [] and len(events) == len(raw)
    pr = example_progress()
    assert sorted(pr.tasks) == [1, 2, 3]
    assert [pr.tasks[n]["state"] for n in (1, 2, 3)] == ["done", "done", "fixing"]
    assert pr.tasks[2]["note"] == "open: 1 medium"
    assert pr.tasks[3]["round"] == 1 and pr.tasks[3]["verdict"] == "needs-attention"
    assert (pr.current, pr.state, pr.counts["done"], pr.total) == (3, "run_started", 2, 5)


def test_latest_event_wins_per_key():
    """The latest event sets the state and every key it carries; a key it leaves out keeps its value."""
    pr, warns = progress([
        ev(2, "review", commit="1111111", verdict="needs-attention",
           findings={"critical": 0, "high": 1, "medium": 0, "low": 0}, round=1, note="first"),
        ev(1, "done", commit="2222222"),
        ev(2, "done", t="2026-09-24T09:00:00Z", commit="3333333", note="open: 1 medium"),   # the line order decides
        ev(1, "running"),
    ])
    assert warns == []
    assert pr.tasks[2] == {"state": "done", "commit": "3333333", "verdict": "needs-attention",
                           "findings": {"critical": 0, "high": 1, "medium": 0, "low": 0}, "round": 1,
                           "note": "open: 1 medium", "summary": None, "tests": None}
    assert pr.tasks[1] == {"state": "running", "commit": "2222222", "verdict": None, "findings": None,
                           "round": None, "note": None, "summary": None, "tests": None}
    assert pr.counts["done"] == 1 and pr.current == 1
    assert pr.updated == "2026-09-24T10:00:00Z"


def test_malformed_lines_skipped_with_one_warning_each():
    lines = [
        ev(1, "running"),                                  # 1 ok
        "{not json",                                       # 2
        "[1, 2]",                                          # 3
        json.dumps({"task": 1, "state": "done"}),          # 4 no t
        json.dumps({"t": "x", "state": "done"}),           # 5 no task
        ev("1", "done"),                                   # 6 task is a string
        ev(0, "done"),                                     # 7
        ev(True, "done"),                                  # 8
        ev(1.5, "done"),                                   # 9
        ev(1, "reviewing"),                                # 10 unknown state
        ev(1, "run_done"),                                 # 11 run state on a task
        ev(None, "done"),                                  # 12 task state on the run
        "",                                                # 13 blank: no warning
        "   ",                                             # 14 blank: no warning
        ev(2, "done", commit="abc1234"),                   # 15 ok
    ]
    events, warns = rp.parse_progress("\n".join(lines))
    assert [(e["task"], e["state"]) for e in events] == [(1, "running"), (2, "done")]
    assert len(warns) == 11
    assert [int(re.match(r"progress: line (\d+): ", w).group(1)) for w in warns] == list(range(2, 13))
    assert all(w.endswith(", skipped") for w in warns)
    assert "not JSON" in warns[0] and "not a JSON object" in warns[1] and "reviewing" in warns[8]


def test_crlf_and_line_separators_inside_strings():
    raw = json.dumps({"t": "2026-09-24T10:00:00Z", "task": 1, "state": "done", "note": "a b\nc"},
                     ensure_ascii=False)
    assert " " in raw
    events, warns = rp.parse_progress(raw + "\r\n" + ev(2, "running") + "\r\n")
    assert warns == [] and [e["task"] for e in events] == [1, 2]
    assert events[0]["note"] == "a b c"


def test_unknown_keys_ignored():
    events, warns = rp.parse_progress(ev(1, "review", commit="abc1234", reviewer="codex", extra={"a": [1]},
                                         findings={"critical": 0, "high": 0, "medium": 2, "low": 0, "info": 5}))
    assert warns == []
    assert events == [{"t": "2026-09-24T10:00:00Z", "task": 1, "state": "review", "commit": "abc1234",
                       "findings": {"critical": 0, "high": 0, "medium": 2, "low": 0}}]


def test_bad_optional_values_dropped_with_one_warning():
    events, warns = rp.parse_progress(ev(1, "fixing", round="1", commit=1234567, note="",
                                         findings={"high": "x"}, verdict="approve"))
    assert [e["state"] for e in events] == ["fixing"]
    assert events[0] == {"t": "2026-09-24T10:00:00Z", "task": 1, "state": "fixing", "verdict": "approve"}
    assert len(warns) == 1 and warns[0].startswith("progress: line 1: invalid ")
    for key in ("`commit`", "`note`", "`round`", "`findings`"):
        assert key in warns[0]


def test_missing_severities_count_zero_and_nulls_are_absent():
    events, warns = rp.parse_progress(ev(1, "review", findings={"high": 2}, commit=None, round=None))
    assert warns == []
    assert events[0]["findings"] == {"critical": 0, "high": 2, "medium": 0, "low": 0}
    assert "commit" not in events[0] and "round" not in events[0]


def test_unknown_task_numbers_ignored_with_one_warning_each():
    pr, warns = progress([ev(9, "running"), ev(9, "done"), ev(1, "done"), ev(12, "failed")])
    assert sorted(pr.tasks) == [1]
    assert warns == ["progress: task 9 is not in the plan, ignored", "progress: task 12 is not in the plan, ignored"]
    assert pr.counts["failed"] == 0 and pr.events == 4


# --------------------------------------------------------------------------- run level

def test_run_level_counts():
    pr, _ = progress([ev(None, "run_started", t="2026-09-24T09:00:00Z", base="abc1234"),
                      ev(3, "failed"), ev(1, "done"), ev(2, "done"), ev(4, "blocked"),
                      ev(None, "run_started", t="2026-09-24T10:30:00Z", base="fff0000"),
                      ev(5, "running", t="2026-09-24T11:00:00Z")])
    assert pr.counts["done"] == 2 and pr.counts["failed"] == 1 and pr.counts["blocked"] == 1
    assert (pr.total, pr.current, pr.state, pr.started, pr.base) == (5, 5, "run_started", "2026-09-24T09:00:00Z",
                                                                     "abc1234")
    assert pr.updated == "2026-09-24T11:00:00Z"
    data = rp.sidecar(model(), pr)
    assert data["run"] == {"started": "2026-09-24T09:00:00Z", "done": [1, 2], "failed": [3], "current": 5,
                           "blocked": [4], "question": [], "skipped": [], "total": 5, "state": "run_started", "base": "abc1234",
                           "updated": "2026-09-24T11:00:00Z"}


def test_current_is_the_latest_active_task():
    pr, _ = progress([ev(1, "running"), ev(2, "review"), ev(3, "queued")])
    assert pr.current == 2
    pr, _ = progress([ev(1, "done"), ev(2, "done")])
    assert pr.current is None


@pytest.mark.parametrize("end,label", [("run_done", "run done"), ("run_stopped", "run stopped"),
                                       ("final_review", "final review")])
def test_run_end_states(end, label):
    lines = [ev(None, "run_started"), ev(1, "done"), ev(2, "running"), ev(None, end)]
    pr, _ = progress(lines)
    assert pr.state == end
    assert pr.current == (2 if end == "final_review" else None)
    text = hook(rp.render_html(model(), pr), "progress")
    assert label in text


def test_task_events_after_a_stop_reopen_the_run():
    pr, _ = progress([ev(None, "run_started"), ev(1, "failed"), ev(None, "run_stopped"), ev(1, "running")])
    assert pr.state == "run_started" and pr.current == 1
    assert "run stopped" not in hook(rp.render_html(model(), pr), "progress")


# --------------------------------------------------------------------------- page

@pytest.fixture
def machine_zone(monkeypatch):
    """Sets this machine's zone for the test by name; the zone is restored after it."""
    def set_zone(name):
        monkeypatch.setenv("TZ", name)
        time.tzset()
    yield set_zone
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def pacific(machine_zone):
    machine_zone("America/Los_Angeles")


def test_progress_line_on_example(pacific):
    m = model()
    page = rp.render_html(m, example_progress(m))
    text = hook(page, "progress")
    assert text == "progress 2 of 5 done · Task 3 fixing, round 1 updated Sep 24, 9:40 AM PDT"
    assert page.index('data-m="tiles"') < page.index('data-m="progress"') < page.index("</header>")
    # each part stays on one line; lines break only at the separators
    assert '<span class="pg-p">2 of 5 done</span> · <span class="pg-p">Task 3 fixing, round 1</span>' in page
    assert ".pg-p{white-space:nowrap}" in rp.PROGRESS_CSS
    assert '<time datetime="2026-09-24T16:40:55Z">' in page
    segs = re.findall(r'<span class="pg-seg (\w+)"></span>', page)
    assert segs == ["done", "done", "fixing", "none", "none"]
    assert re.search(r'<div class="pg-bar" aria-hidden="true">', page)


# (written time, renderer text on a Los Angeles machine, page-script text for a Los Angeles viewer)
TIMES = [
    ("2026-09-24T16:40:55Z", "Sep 24, 9:40 AM PDT", "Sep 24, 9:40 AM PDT"),
    ("2026-09-24T19:05:00Z", "Sep 24, 12:05 PM PDT", "Sep 24, 12:05 PM PDT"),
    ("2026-09-25T07:30:00Z", "Sep 25, 12:30 AM PDT", "Sep 25, 12:30 AM PDT"),
    ("2026-12-01T20:00:00Z", "Dec 1, 12:00 PM PST", "Dec 1, 12:00 PM PST"),
    ("2026-09-24T18:40:00+02:00", "Sep 24, 9:40 AM PDT", "Sep 24, 9:40 AM PDT"),
    ("2026-09-24 11:15-05:30", "Sep 24, 9:45 AM PDT", "Sep 24, 9:45 AM PDT"),
    ("2026-09-24T18:40+0200", "Sep 24, 9:40 AM PDT", "Sep 24, 9:40 AM PDT"),
    ("2026-11-01T08:30:00Z", "Nov 1, 1:30 AM PDT", "Nov 1, 1:30 AM PDT"),
    ("2026-11-01T09:30:00Z", "Nov 1, 1:30 AM PST", "Nov 1, 1:30 AM PST"),
    ("2026-09-24T16:40:55", "2026-09-24 16:40", None),
    ("2026-13-40T16:40Z", "2026-13-40T16:40Z", None),
    ("2026-02-30T10:00:00Z", "2026-02-30T10:00:00Z", None),
    ("2026-09-24T24:00:00Z", "2026-09-24T24:00:00Z", None),
    ("2026-09-24T16:60Z", "2026-09-24T16:60Z", None),
    ("2026-09-24T16:40+05:99", "2026-09-24T16:40+05:99", None),
    ("2026-09-24T16:40+24:00", "2026-09-24T16:40+24:00", None),
    ("yesterday", "yesterday", None),
]


@pytest.mark.parametrize("t,shown,_", TIMES)
def test_progress_time_is_local_on_a_12_hour_clock(pacific, t, shown, _):
    assert rp._when(t) == shown


def test_progress_time_follows_this_machines_zone(machine_zone):
    machine_zone("Asia/Kolkata")
    assert rp._when("2026-09-24T16:40:55Z") == "Sep 24, 10:10 PM IST"


def test_progress_time_in_a_named_zone():
    assert rp._when("2026-09-24T16:40:55Z", datetime.timezone.utc) == "Sep 24, 4:40 PM UTC"
    assert rp._when("2026-09-24T00:05:00+00:00", datetime.timezone.utc) == "Sep 24, 12:05 AM UTC"


def test_page_script_rewrites_every_progress_time():
    assert rp.TIME_JS in rp.JS
    assert "d.querySelectorAll('time[datetime]')" in rp.JS and "el.textContent=s" in rp.JS


@pytest.mark.skipif(not shutil.which("node"), reason="node not on PATH")
def test_page_script_prints_the_viewers_zone_as_the_renderer_does():
    script = rp.TIME_JS + "\nconsole.log(JSON.stringify(%s.map(localTime)));" % json.dumps([t for t, _, _ in TIMES])
    out = subprocess.run(["node", "-e", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         env=dict(os.environ, TZ="America/Los_Angeles"), check=True)
    assert json.loads(out.stdout) == [js for _, _, js in TIMES]


def test_progress_line_counts_failures_and_empty_file():
    pr, _ = progress(PROGRESS_CASES["every_state"])
    page = rp.render_html(model(), pr)
    text = hook(page, "progress")
    assert text.startswith("progress 1 of 5 done · Task 4 fixing, round 1 · 1 failed · 1 blocked · 1 skipped")
    assert '<span class="pg-p pg-bad">1 failed</span> · <span class="pg-p pg-bad">1 blocked</span>' in page
    pr, _ = progress([])
    page = rp.render_html(model(), pr)
    assert hook(page, "progress") == "progress 0 of 5 done · not started"
    assert 'class="pg-row"' not in page and 'class="key pg-key"' not in page


def test_phase_k_of_n_and_check_icon():
    m = model()
    page = rp.render_html(m, example_progress(m))
    ks = re.findall(r'<div class="pg-k" data-pg>(.*?)</div>', page)
    check = rp.icon("check")
    assert ks == [check + "2/2 done", "0/1 done", "0/2 done"]
    assert ".pg-k .ic{color:var(--accent)}" in rp.PROGRESS_CSS


STATE_ICON = {"done": "check", "failed": "x", "blocked": "x"}


@pytest.mark.parametrize("state", rp.TASK_STATES)
def test_state_chip(state):
    pr, _ = progress([ev(3, state)])
    page = rp.render_html(model(), pr)
    chip = re.search(r'<span class="pg-st %s">(.*?)</span>' % state, page)
    assert chip, state
    word = "in review" if state == "review" else state
    ic = STATE_ICON.get(state)
    assert chip.group(1) == (rp.icon(ic) if ic else "") + word
    assert page.count('class="pg-row"') == 1


def test_task_row_fields():
    long_note = " ".join("w%d" % k for k in range(1, 16))
    pr, _ = progress([ev(2, "fixing", commit="0123456789abcdef", verdict="needs-attention",
                         findings={"critical": 1, "high": 2, "medium": 3, "low": 4}, round=2, note=long_note)])
    page = rp.render_html(model(), pr)
    row = re.search(r'<span class="pg-row" data-pg>(.*?)</span></span><span class="meta">', page).group(1)
    assert "<code>0123456</code>" in row and "89abcdef" not in row
    assert '<span class="pg-v">needs-attention</span>' in row
    assert '<span class="pg-f" title="critical/high/medium/low">1/2/3/4</span>' in row
    assert "<span>round 2</span>" in row
    assert '<span class="pg-n">%s…</span>' % " ".join("w%d" % k for k in range(1, 13)) in row
    assert rp.count_words(re.sub(r"<[^>]+>", " ", row)) <= 25
    pr, _ = progress([ev(2, "review", round=0)])
    row = re.search(r'<span class="pg-row" data-pg>(.*?)</span></span><span class="meta">',
                    rp.render_html(model(), pr)).group(1)
    assert "round" not in row


def task_row(page: str) -> str:
    return re.search(r'<span class="pg-row" data-pg>(.*?)</span></span><span class="meta">', page).group(1)


def test_task_row_shows_tests_tag_and_summary_hover():
    pr, _ = progress([ev(2, "done", verdict="approve", tests="718 passed, 6 skipped in 1355.48s (0:22:35)",
                         summary="Ship: all exact values match.")])
    row = task_row(rp.render_html(model(), pr))
    assert ('<span class="pg-t" title="718 passed, 6 skipped in 1355.48s (0:22:35)">718 passed, 6 skipped</span>'
            in row)
    assert '<span class="pg-v" title="Ship: all exact values match.">approve</span>' in row


def test_tests_tag_without_counts_shows_three_words():
    pr, _ = progress([ev(2, "done", tests="not run: no test command given")])
    row = task_row(rp.render_html(model(), pr))
    assert '<span class="pg-t" title="not run: no test command given">not run: no</span>' in row


def test_summary_and_tests_are_escaped():
    pr, _ = progress([ev(2, "done", verdict="approve", tests="<b> 3 passed", summary="a <b> summary")])
    row = task_row(rp.render_html(model(), pr))
    assert "<b>" not in row
    assert 'title="&lt;b&gt; 3 passed"' in row and 'title="a &lt;b&gt; summary"' in row


def test_worst_case_task_row_within_25_words():
    note = " ".join("w%d" % k for k in range(1, 16))
    pr, _ = progress([ev(2, "fixing", commit="0123456789abcdef", verdict="needs-attention",
                         findings={"critical": 1, "high": 2, "medium": 3, "low": 4}, round=12, note=note,
                         summary="Do not ship: several findings remain open in the review.",
                         tests="1 failed, 718 passed, 6 skipped, 2 errors in 1355.48s (0:22:35)")])
    row = task_row(rp.render_html(model(), pr))
    assert ">1 failed, 718 passed</span>" in row
    assert rp.count_words(re.sub(r"<[^>]+>", " ", row)) <= 25


def test_task_key_and_rows_on_example():
    m = model()
    page = rp.render_html(m, example_progress(m))
    assert page.count('class="pg-row"') == 3
    assert '<div class="key pg-key" data-pg>%s</div>' % rp.esc(rp.TASK_KEY) in page
    assert page.index('id="tasks"') < page.index('class="key pg-key"') < page.index('<div class="tasks">')
    for sha in ("9b3e1d7", "e08a6c3", "7a2c9f4"):
        assert "<code>%s</code>" % sha in page
    assert '<span class="pg-n">open: 1 medium</span>' in page


def test_progress_text_is_escaped():
    pr, _ = progress([ev(1, "done", commit="<b>", verdict="<i>x</i>", note="a <script> & b")])
    page = rp.render_html(model(), pr)
    assert "<script> &" not in page and "&lt;script&gt; &amp; b" in page and "<code>&lt;b&gt;</code>" in page


def test_worst_case_progress_line_within_block_limit():
    """Every part at once: the current task with its round, each counter and a run label."""
    lines = [ev(None, "run_started")] + [ev(n, s) for n, s in ((1, "failed"), (2, "blocked"), (3, "skipped"))]
    lines += [ev(4, "fixing", round=12), ev(None, "final_review")]
    text = hook(rp.render_html(model(), progress(lines)[0]), "progress")
    for part in ("Task 4 fixing, round 12", "1 failed", "1 blocked", "1 skipped", "final review", "updated"):
        assert part in text
    assert rp.count_words(text) <= 25


def test_progress_line_counts_questions_in_amber():
    lines = [ev(None, "run_started"), ev(1, "done"), ev(2, "question"), ev(None, "run_stopped")]
    page = rp.render_html(model(), progress(lines)[0])
    assert hook(page, "progress").startswith("progress 1 of 5 done · 1 question · run stopped")
    assert page.count('<span class="pg-p pg-warn">1 question</span>') == 1
    warn = [body for sel, body in css_rules(rp.PROGRESS_CSS)
            if any(s.strip() == ".pg-warn" for s in sel.split(","))]
    assert warn and all(set(re.findall(r"var\(--([\w-]+)\)", b)) == {"warn"} for b in warn)
    assert all("color:var(--warn)" in b.replace(" ", "") for b in warn)


def test_question_count_yields_to_the_active_task():
    pr, _ = progress([ev(2, "question"), ev(3, "running")])
    text = hook(rp.render_html(model(), pr), "progress")
    assert "Task 3 running" in text
    assert text.count("question") == 0


def test_worst_case_progress_line_with_questions_within_block_limit():
    lines = [ev(None, "run_started")] + [ev(n, s) for n, s in ((1, "failed"), (2, "blocked"), (3, "skipped"),
                                                              (4, "question"))]
    text = hook(rp.render_html(model(), progress(lines + [ev(None, "final_review")])[0]), "progress")
    assert "1 question" in text
    assert rp.count_words(text) <= 25
    lines += [ev(5, "fixing", round=12), ev(None, "final_review")]
    text = hook(rp.render_html(model(), progress(lines)[0]), "progress")
    assert "Task 5 fixing, round 12" in text
    assert "question" not in text
    assert rp.count_words(text) <= 25


def test_a_question_stop_reads_as_stopped_on_the_roadmap():
    pr, _ = progress([ev(None, "run_started"), ev(1, "question"), ev(None, "run_stopped")])
    assert rp.state_of(pr) == "stopped"


# --------------------------------------------------------------------------- colours, sizes, motion

COLOUR_PROPS = {"color", "background", "background-color", "border", "border-color", "border-top",
                "border-top-color", "fill", "stroke", "outline", "outline-color"}


def test_colours_limited_to_four_families():
    css = rp.PROGRESS_CSS
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|\boklch\(|\bcolor-mix\(", css)
    for sel, body in css_rules(css):
        for decl in filter(None, (d.strip() for d in body.split(";"))):
            prop, _, val = decl.partition(":")
            if prop.strip() not in COLOUR_PROPS:
                continue
            for tok in re.findall(r"var\(--([\w-]+)\)", val):
                assert tok in ALLOWED_TOKENS, (sel, decl)
            rest = re.sub(r"var\(--[\w-]+\)|\d+(?:\.\d+)?(?:px)?|\b(?:solid|none|transparent|currentColor)\b", "", val)
            assert not rest.strip(), (sel, decl)
    m = model()
    page = rp.render_html(m, progress(PROGRESS_CASES["every_state"], m)[0])
    p = Marked(page)
    p.feed(page)
    p.close()
    assert len(p.ranges) >= 10
    for a, b in p.ranges:
        assert "style=" not in page[a:b]


def test_state_colours_by_family():
    rules = dict(css_rules(rp.PROGRESS_CSS))

    def colours(state):
        found = set()
        for sel, body in rules.items():
            if any(re.fullmatch(r"\.pg-st\.%s" % state, s.strip()) for s in sel.split(",")):
                found |= set(re.findall(r"var\(--([\w-]+)\)", body))
        return found

    assert colours("done") == {"accent"}
    assert colours("fixing") == {"warn"}
    assert colours("failed") == colours("blocked") == {"danger"}
    for state in ("queued", "running", "review", "skipped"):
        assert colours(state) == set()
    assert set(re.findall(r"var\(--([\w-]+)\)", rules[".pg-st"])) <= NEUTRAL


def test_question_chip_and_segments_are_amber():
    def decls(css, sel_re):
        found = {}
        for sel, body in css_rules(css):
            if any(re.fullmatch(sel_re, s.strip()) for s in sel.split(",")):
                for prop, val in re.findall(r"([\w-]+)\s*:\s*([^;]+)", body):
                    found[prop.strip()] = val.strip()
        return found

    chip = decls(rp.PROGRESS_CSS, r"\.pg-st\.question")
    assert chip.get("color") == chip.get("border-color") == "var(--warn)"
    for css, sel_re in ((rp.PROGRESS_CSS, r"\.pg-seg\.question"), (rp.ROADMAP_CSS, r"\.rm-seg\.question")):
        seg = decls(css, sel_re)
        assert "var(--warn)" in (seg.get("background"), seg.get("background-color")), (sel_re, seg)
        assert set(re.findall(r"var\(--([\w-]+)\)", " ".join(seg.values()))) == {"warn"}
    page = rp.render_html(model(), progress([ev(3, "question")])[0])
    chip = re.search(r'<span class="pg-st question">(.*?)</span>', page)
    assert chip and chip.group(1) == "question"
    assert chip.group(1).count("<svg") == 0


def test_sizes_and_motion():
    css = rp.PROGRESS_CSS
    assert set(re.findall(r"font-size:\s*([^;}\s]+)", css)) <= {"12.5px", "15px"}
    assert "transition" not in css and "animation" not in css and "@keyframes" not in css


# --------------------------------------------------------------------------- sidecar and CLI

def test_sidecar_progress_shape():
    m = model()
    data = rp.sidecar(m, example_progress(m))
    assert list(data["progress"]) == ["1", "2", "3"]
    for entry in data["progress"].values():
        assert set(entry) == {"state", "commit", "verdict", "findings", "round", "note", "summary", "tests"}
    assert {"started", "done", "failed", "current"} <= set(data["run"])
    assert data["run"]["current"] == 3 and data["run"]["done"] == [1, 2] and data["run"]["failed"] == []
    assert data["progress"]["2"]["findings"] == {"critical": 0, "high": 0, "medium": 1, "low": 0}
    without = rp.sidecar(m)
    assert {k: v for k, v in data.items() if k not in ("progress", "run")} == without


def test_sidecar_run_lists_question_tasks():
    m = model()
    pr, _ = progress([ev(2, "question"), ev(4, "question")], m)
    assert rp.sidecar(m, pr)["run"]["question"] == [2, 4]


def test_cli_progress(tmp_path):
    page, side = tmp_path / "p.html", tmp_path / "p.json"
    r = run_cli(EXAMPLE, "--progress", EXAMPLE_PROGRESS, "--out", page, "--json", side)
    assert r.returncode == 0 and r.stderr == b""
    assert r.stdout.decode("utf-8").rstrip().endswith("· 2 of 5 done")
    m = rp.load(str(EXAMPLE))
    pr = rp.load_progress(str(EXAMPLE_PROGRESS), m)[0]
    assert page.read_bytes() == rp.render_html(m, pr).encode("utf-8", "replace")
    assert json.loads(side.read_text(encoding="utf-8"))["run"]["current"] == 3


def test_cli_warns_once_per_malformed_line(tmp_path):
    f = tmp_path / "progress.jsonl"
    f.write_text("\n".join([ev(1, "done"), "oops", ev(1, "nope"), ev(2, "running", round="x")]) + "\n",
                 encoding="utf-8")
    r = run_cli(EXAMPLE, "--progress", f, "--out", tmp_path / "p.html")
    assert r.returncode == 0
    err = r.stderr.decode("utf-8").splitlines()
    assert err == ["progress: line 2: not JSON, skipped", 'progress: line 3: task state "nope" unknown, skipped',
                   "progress: line 4: invalid `round` ignored"]


def test_cli_missing_progress_file(tmp_path):
    r = run_cli(EXAMPLE, "--progress", tmp_path / "none.jsonl", "--out", tmp_path / "p.html")
    assert r.returncode == 2 and b"progress file not found" in r.stderr
    assert not (tmp_path / "p.html").exists()


def test_reads_progress_with_the_standard_library_only():
    src = SCRIPT.read_text(encoding="utf-8")
    mods = set(re.findall(r"^\s*(?:import|from)\s+([\w.]+)", src, re.M))
    assert not {m for m in mods if "progress" in m or "plan_execute" in m or "codex" in m or "prepare" in m}
