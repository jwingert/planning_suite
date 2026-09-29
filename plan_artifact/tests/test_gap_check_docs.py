"""Planning runs the gap check before the first publish: SKILL.md step 4 names it, and
discussion.md turns its `decision` findings into Open items.

Run: PYTHONDONTWRITEBYTECODE=1 python3 -m pytest <this dir> -q -p no:cacheprovider
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "SKILL.md"
DISCUSSION = ROOT / "references" / "discussion.md"

GAP_BULLET = (
    "- Before the first publish: the gap check (`references/gap_review.md`), Codex else a Claude "
    "agent. A `reading` finding → fix the plan text; a `decision` → an Open item (step 1)."
)
MEASURE_BULLETS = (
    "- measure_page → last line `PASS n/N` with n = N; failures listed in `OUTDIR/measure.md`. "
    "Over a limit → cut or split, never raise. Run one measure_page at a time (shared browser "
    "profile).",
    "- measure_page cannot run (exit 1 or 2, no `PASS` line) → fix the setup if you can; else "
    "write `measure not run: <why>` in the handoff and take the desktop 1280×900 and phone "
    "390×844 first-screen shots with the same Chromium (`scripts/measure/README.md`, "
    "\"Fallback\"). No Chromium → `first screen not checked: <why>` in the handoff. Never claim "
    "it passed.",
)
DECISION_LINE = (
    "- A gap-check `decision` finding (`references/gap_review.md`) → an Open item "
    "`- O<n> <title> · blocks: Task N`, asked like any other."
)


def collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def test_skill_md_runs_the_gap_check_before_the_first_publish():
    raw = SKILL.read_text(encoding="utf-8")
    text = collapse(raw)
    bullet = collapse(GAP_BULLET)
    assert text.count(bullet) == 1
    publish = text.index("5. **Publish**")
    assert text.index(bullet) < publish
    assert text.index("4. Lint, render, measure:") < text.index(bullet)
    assert len(raw.splitlines()) <= 200


def test_measure_bullets_keep_their_words():
    text = collapse(SKILL.read_text(encoding="utf-8"))
    found = sum(1 for b in MEASURE_BULLETS if collapse(b) in text)
    assert found == 2


def test_discussion_turns_decision_findings_into_open_items():
    text = collapse(DISCUSSION.read_text(encoding="utf-8"))
    line = collapse(DECISION_LINE)
    assert text.count(line) == 1
    assert text.index("An Open item settled") < text.index(line)
