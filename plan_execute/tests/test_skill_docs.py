import re
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SPEC = SKILL.parent / "SPEC.md"


def text(path):
    return re.sub(r"\s+", " ", path.read_text())


def flat(s):
    return re.sub(r"\s+", " ", s)


def found(path, needles):
    body = text(path)
    return sum(1 for n in needles if flat(n) in body)


def test_monitor_wakes_on_every_progress_event():
    # Every progress line carries "state":"..."; a state list would silently skip the ones it
    # leaves out (a question, the final review), so the filter names none.
    body = text(SKILL / "SKILL.md")
    assert body.count("| grep --line-buffered '\"state\":\"'") == 1
    assert "grep -E --line-buffered" not in body


def test_stop_rules_route_questions_by_mode():
    needles = [
        "| task `question` | run stops after the task's fixes | rule it (Rulings) |",
        "## Rulings",
        "rule alone only on a `reading:` the task text supports or a `leave out:`",
        "ruled by <orchestrator|user>: <ruling>",
        "--questions-to user",
        "{tasks, final, stopped_at, questions}",
        "PushNotification",
        "AskUserQuestion",
    ]
    assert found(SKILL / "SKILL.md", needles) == 8


def test_rulings_route_user_mode_and_escalate():
    body = text(SKILL / "SKILL.md")
    rulings = body.split("## Rulings", 1)[1].split("## References", 1)[0]
    clauses = [
        "- `orchestrator`: rule alone only on a `reading:` the task text supports or a"
        " `leave out:`; an `add:`, a changed Decided item or data outside the repository"
        " goes to the user.",
        "- `user`: PushNotification when available, then AskUserQuestion, the recommended"
        " option first.",
    ]
    assert [c for c in clauses if flat(c) not in rulings] == []


def test_review_and_retro_name_the_question_state():
    n = found(SKILL / "references" / "review.md",
              ["| question |", "its questions still come back in the result"])
    n += found(SKILL / "references" / "retro.md", ["<q> question", "## Rulings"])
    assert n == 4


def test_spec_lists_the_question_state():
    needles = [
        "`blocked` `question` `skipped`",
        "questions_to",
        "[--questions-to orchestrator|user]",
        "questions:[{task,from,title,task_text,gap,options,recommend}]",
        "wakes on every progress event (`\"state\":\"`: task start, review, fix round, question, "
        "final review, run end)",
    ]
    assert found(SPEC, needles) == 5


def test_rulings_mark_done_only_a_question_task():
    body = text(SKILL / "SKILL.md")
    rulings = body.split("## Rulings", 1)[1].split("## References", 1)[0]
    clauses = [
        "A `question` task that stands as built → `python3 SKILL/scripts/progress.py",
        "a failed or blocked task keeps its state (Stop rules).",
    ]
    assert [c for c in clauses if flat(c) not in rulings] == []
