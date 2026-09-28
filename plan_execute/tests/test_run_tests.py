"""run_tests.py: the run's test command started detached, and bounded waits on it."""
import json
import subprocess
import sys

from conftest import SCRIPTS

RUN_TESTS = SCRIPTS / "run_tests.py"


def make_run(tmp_path, command):
    run = tmp_path / "run"
    repo = tmp_path / "repo"
    run.mkdir()
    repo.mkdir()
    (run / "run.json").write_text(json.dumps({"repo": str(repo), "test_command": command}))
    return run


def call(*args):
    return subprocess.run([sys.executable, str(RUN_TESTS), *map(str, args)], capture_output=True,
                          text=True, timeout=60)


def test_wait_prints_the_result_and_exits_with_its_code(tmp_path):
    run = make_run(tmp_path, "pwd; echo 'suite output'; exit 3")
    log = run / "logs" / "task-1-implement.log"
    started = call(run, "start", log)
    assert started.returncode == 0 and str(log) in started.stdout
    done = call(run, "wait", log, "--seconds", "30")
    # the command runs in run.json's repo; an `exit` in it still reaches the result line
    assert done.returncode == 3
    assert str(tmp_path / "repo") in done.stdout and "suite output" in done.stdout
    assert done.stdout.rstrip().endswith("run_tests exit 3")


def test_wait_says_still_running_until_the_command_ends(tmp_path):
    run = make_run(tmp_path, "sleep 3; echo late")
    log = run / "t.log"
    assert call(run, "start", log).returncode == 0
    early = call(run, "wait", log, "--seconds", "0")
    assert early.returncode == 124 and "still running" in early.stdout and "late" not in early.stdout
    done = call(run, "wait", log, "--seconds", "30")
    assert done.returncode == 0 and "late" in done.stdout


def test_start_begins_a_fresh_log(tmp_path):
    run = make_run(tmp_path, "sleep 2; echo second")
    log = run / "t.log"
    log.write_text("first\nrun_tests exit 0\n")
    assert call(run, "start", log).returncode == 0
    early = call(run, "wait", log, "--seconds", "0")
    assert early.returncode == 124 and "first" not in log.read_text()
    done = call(run, "wait", log, "--seconds", "30")
    assert done.returncode == 0 and "second" in done.stdout and "first" not in done.stdout


def test_wait_without_a_log_refuses(tmp_path):
    res = call(tmp_path, "wait", tmp_path / "none.log", "--seconds", "0")
    assert res.returncode == 2 and "run start first" in res.stderr
