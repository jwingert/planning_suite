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


PRIVATE_BROKER = [
    "Private broker: each review and gap check runs the companion with `CLAUDE_PLUGIN_DATA` set"
    " to a new `plan-codex-*` folder in the temp dir, so the plugin starts a broker only that run"
    " uses; your own `/codex` broker is never reused or stopped.",
    "MCP servers off: a `codex` shim first on `PATH` adds `-c features.plugins=false` and"
    " `-c mcp_servers.<name>.enabled=false` for each server `codex mcp list --json` names; a"
    " name with characters other than letters, digits, `_` and `-` gets no flag. A server still"
    " enabled, a failed listing or no `codex` on `PATH` → a stderr warning; the review runs.",
    "Teardown: after a result, no result, a timeout, or a SIGTERM, SIGHUP or SIGINT, every"
    " process whose environment carries this run's `PLAN_SUITE_CODEX_OWNER`, and every"
    " descendant, gets SIGTERM, then SIGKILL after 5 s, and a stderr warning names any survivor;"
    " then the private folder goes.",
    "Sweep: every review, gap check and `--check` (and so every prepare) first stops the trees"
    " of runs whose `codex_review.py` has exited, such as one killed by SIGKILL, and removes"
    " their `plan-codex-*` folders; stderr says `stopped N process(es) left by earlier Codex"
    " reviews`.",
    "Without `/proc` (not Linux) the review runs as before, with one warning, and may leave MCP"
    " servers running.",
]


def test_review_doc_describes_the_private_broker():
    assert found(SKILL / "references" / "review.md", PRIVATE_BROKER) == 5


def test_spec_describes_the_private_broker():
    assert found(SPEC, PRIVATE_BROKER) == 5


def test_review_doc_names_the_workflow_timeout():
    body = text(SKILL / "references" / "review.md")
    assert "The Workflow passes 480" in body
    assert "passes 540" not in body


def test_fixer_needs_no_test_for_docs():
    body = text(SKILL / "prompts" / "fixer.md")
    assert "needs no test" in body
    assert "only in the Test files the task text lists" in body


def test_severity_follows_consequence_in_both_rubrics():
    import codex_review
    assert "Severity follows consequence" in text(SKILL / "prompts" / "reviewer.md")
    assert "Severity follows consequence" in flat(codex_review._frame("task"))


def test_plan_format_self_check_names_pinning_tests():
    body = text(SKILL.parent / "plan_artifact" / "references" / "plan_format.md")
    self_check = body.split("## 11. Self-check", 1)[1].split("## 12.", 1)[0]
    assert "test files that pin the old behavior" in self_check


def test_skill_passes_page_args():
    body = text(SKILL / "SKILL.md")
    for needle in ["page: {cmd:", "RUN_DIR/page.html", 'the exact string "Artifact"', "Monitor only when"]:
        assert needle in body, needle


def test_review_doc_states_the_new_loop():
    body = text(SKILL / "references" / "review.md")
    assert "no commits ends the loop" in body
    assert "suite gate" in body
