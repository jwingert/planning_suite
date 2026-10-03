import inspect
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import typing
from pathlib import Path

import pytest

from conftest import FAKE_CODEX_BIN, LEAN_PLAN, SKILL, base_env, git, needs_node, run
import codex_review
from codex_review import Isolation

pytestmark = needs_node

GAP_REVIEW = SKILL.parent / "plan_artifact" / "references" / "gap_review.md"
SLEEPER = [sys.executable, "-c", "import time; time.sleep(120)"]
IGNORE_TERM = ("import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
               "open(sys.argv[1], 'w').close(); time.sleep(120)")
STALE = "4999999:1"            # above the kernel's pid_max: never a live pid


@pytest.fixture(autouse=True)
def fake_codex_first(monkeypatch):
    monkeypatch.setenv("PATH", str(FAKE_CODEX_BIN) + os.pathsep + os.environ.get("PATH", ""))
    for k in ("PLAN_SUITE_CODEX_OWNER", "FAKE_CODEX_ENV", "FAKE_CODEX_BROKER",
              "FAKE_CODEX_BROKER_RECORD", "FAKE_CODEX_MCP", "FAKE_CODEX_MCP_FAIL",
              "FAKE_CODEX_MCP_ODD", "FAKE_CODEX_LIST_ENV", "FAKE_CODEX_APPSERVER_ARGV"):
        monkeypatch.delenv(k, raising=False)


def start_of(pid):
    try:
        text = Path("/proc/%d/stat" % int(pid)).read_text()
    except OSError:
        return None
    return text[text.rindex(")") + 1:].split()[19]


class Procs(list):
    """Processes a test starts; every one still running is killed (and a child reaped) at the
    test's end. A bare pid is killed only while it keeps the start time it had when added."""

    def add_pid(self, pid):
        self.append((pid, start_of(pid)))


@pytest.fixture
def procs():
    started = Procs()
    yield started
    for p in started:
        if isinstance(p, tuple):
            pid, start = p
            if start is None or start_of(pid) != start:
                continue
        else:
            pid = p.pid
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        if not isinstance(p, tuple):
            p.wait()


def alive(pid) -> bool:
    try:
        text = Path("/proc/%d/stat" % int(pid)).read_text()
    except OSError:
        return False
    return text[text.rindex(")") + 1:].split()[0] != "Z"


def wait_for(path: Path, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if path.is_file() and path.read_text().strip():
            return True
        time.sleep(0.05)
    return False


def tree_pids(tree: Path):
    return [int((tree / name).read_text().strip())
            for name in ("broker.pid", "app-server.pid", "mcp.pid")]


def track_tree(tree: Path, procs):
    """Register the fake broker tree's pids (those written so far) for the final kill."""
    for name in ("broker.pid", "app-server.pid", "mcp.pid"):
        f = tree / name
        if f.is_file() and f.read_text().strip():
            procs.add_pid(int(f.read_text().strip()))


def wait_dead(pids, seconds=5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not any(alive(p) for p in pids):
            return True
        time.sleep(0.05)
    return not any(alive(p) for p in pids)


def marked_sleeper(marker: str, cmd=None):
    """A process whose environment carries the marker; returns once /proc shows it."""
    env = dict(os.environ)
    env["PLAN_SUITE_CODEX_OWNER"] = marker
    p = subprocess.Popen(cmd or SLEEPER, env=env)
    want = ("PLAN_SUITE_CODEX_OWNER=" + marker).encode()
    end = time.monotonic() + 10
    while time.monotonic() < end:
        try:
            if want in Path("/proc/%d/environ" % p.pid).read_bytes().split(b"\0"):
                break
        except OSError:
            pass
        time.sleep(0.02)
    return p


@pytest.fixture
def rv(repo, tmp_path):
    brief = tmp_path / "task-1.md"
    brief.write_text("### Task 1: x\n", encoding="utf-8")
    return {"repo": repo, "brief": brief, "out": tmp_path / "r.json",
            "base": git(repo, "rev-parse", "HEAD")}


def review_args(rv, *extra):
    return ["--repo", rv["repo"], "--base", rv["base"], "--out", rv["out"], "--brief",
            rv["brief"]] + list(extra)


def review(rv, *extra, **env):
    return run("codex_review.py", *review_args(rv, *extra), env=base_env(**env))


def test_isolation_signatures():
    Opt, List = typing.Optional, typing.List
    hints = typing.get_type_hints
    assert hints(codex_review.isolate) == {"repo": str, "return": Opt[Isolation]}
    assert hints(codex_review.owner_token) == {"pid": int, "return": Opt[str]}
    assert hints(codex_review.stop_owned) == {"owners": List[str], "return": int}
    assert hints(codex_review.release) == {"iso": Opt[Isolation], "return": type(None)}
    assert hints(codex_review.sweep_stale) == {"return": int}
    assert Isolation._fields == ("env", "root", "owner")
    assert str(inspect.signature(codex_review.run_companion)) == "(cmd, timeout, iso=None)"


def test_owner_token_reads_starttime_after_the_last_paren(tmp_path, monkeypatch):
    monkeypatch.setattr(codex_review, "PROC", tmp_path)
    (tmp_path / "123").mkdir()
    # proc(5): after the last ")", index 0 is the state and index 19 the starttime
    (tmp_path / "123" / "stat").write_text(
        "123 (a) b) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 4242 19\n")
    assert codex_review.owner_token(123) == "123:4242"
    assert codex_review.owner_token(124) is None


def test_companion_gets_a_private_plugin_data_dir(rv, tmp_path):
    rec = tmp_path / "env.json"
    res = review(rv, CLAUDE_PLUGIN_DATA=tmp_path / "shared", FAKE_CODEX_ENV=rec)
    assert res.returncode == 0, res.stderr
    got = json.loads(rec.read_text())
    data = Path(got["CLAUDE_PLUGIN_DATA"])
    assert data.parent == Path(tempfile.gettempdir())
    assert data.name.startswith("plan-codex-")
    assert data != tmp_path / "shared"
    pid, start, root = got["PLAN_SUITE_CODEX_OWNER"].split(":", 2)
    assert pid == str(got["ppid"])
    assert start.isdigit()
    assert root == got["CLAUDE_PLUGIN_DATA"]


def test_private_dir_is_removed_after_the_run(rv, tmp_path):
    rec = tmp_path / "env.json"
    res = review(rv, FAKE_CODEX_ENV=rec)
    assert res.returncode == 0, res.stderr
    assert Path(json.loads(rec.read_text())["CLAUDE_PLUGIN_DATA"]).exists() is False


def test_broker_tree_is_stopped_after_a_result(rv, tmp_path, procs):
    tree = tmp_path / "tree"
    tree.mkdir()
    try:
        res = review(rv, FAKE_CODEX_BROKER=tree)
    finally:
        track_tree(tree, procs)
    assert res.returncode == 0, res.stderr
    pids = tree_pids(tree)
    assert [alive(p) for p in pids] == [False, False, False]


def test_broker_tree_is_stopped_after_a_timeout(rv, tmp_path, procs):
    tree = tmp_path / "tree"
    tree.mkdir()
    try:
        res = review(rv, "--timeout", "5", FAKE_CODEX_MODE="slow", FAKE_CODEX_BROKER=tree)
    finally:
        track_tree(tree, procs)
    assert res.returncode == 3, res.stderr
    assert [alive(p) for p in tree_pids(tree)] == [False, False, False]


def test_broker_tree_is_stopped_after_sigterm(rv, tmp_path, procs):
    tree = tmp_path / "tree"
    tree.mkdir()
    cmd = [sys.executable, str(codex_review.__file__)] + [str(a) for a in review_args(rv)]
    p = subprocess.Popen(cmd, env=base_env(FAKE_CODEX_MODE="slow", FAKE_CODEX_BROKER=tree),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    procs.append(p)
    try:
        assert wait_for(tree / "mcp.pid", 15)
        p.send_signal(signal.SIGTERM)
        _, err = p.communicate(timeout=30)
    finally:
        track_tree(tree, procs)
    assert p.returncode == 143, err
    assert [alive(x) for x in tree_pids(tree)] == [False, False, False]


def test_gaps_run_is_isolated_and_stopped(repo, tmp_path, procs):
    tree = tmp_path / "tree"
    tree.mkdir()
    rec = tmp_path / "env.json"
    try:
        res = run("codex_review.py", "--gaps", "--repo", repo, "--plan", LEAN_PLAN,
                  "--checklist", GAP_REVIEW, "--out", tmp_path / "g.json",
                  env=base_env(FAKE_CODEX_BROKER=tree, FAKE_CODEX_ENV=rec))
    finally:
        track_tree(tree, procs)
    assert res.returncode == 0, res.stderr
    assert Path(json.loads(rec.read_text())["CLAUDE_PLUGIN_DATA"]).name.startswith("plan-codex-")
    assert [alive(p) for p in tree_pids(tree)] == [False, False, False]


def test_other_processes_survive_the_teardown(rv, tmp_path, procs):
    a = subprocess.Popen(SLEEPER)
    procs.append(a)
    b = marked_sleeper(codex_review.owner_token(os.getpid()) + ":" + str(tmp_path / "b"))
    procs.append(b)
    res = review(rv)
    assert res.returncode == 0, res.stderr
    assert alive(a.pid) is True
    assert alive(b.pid) is True


def test_sweep_stops_trees_whose_owner_is_gone(tmp_path, monkeypatch, procs):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    dead = subprocess.Popen(["true"])
    dead.wait()
    stale = f"{dead.pid}:1"
    folder = tmp_path / "plan-codex-old"
    folder.mkdir()
    (folder / "owner").write_text(stale + "\n")
    child_file = tmp_path / "child.pid"
    script = ("import subprocess, sys, time; "
              "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], "
              "start_new_session=True, env={}); "
              "open(sys.argv[1], 'w').write(str(c.pid)); time.sleep(120)")
    s = marked_sleeper(stale + ":" + str(folder), [sys.executable, "-c", script, str(child_file)])
    procs.append(s)
    assert wait_for(child_file, 15)
    child = int(child_file.read_text())
    procs.add_pid(child)
    assert codex_review.sweep_stale() >= 2
    assert wait_dead([s.pid, child], 2)
    assert folder.exists() is False


def test_sweep_leaves_a_live_owners_tree(tmp_path, procs):
    folder = tmp_path / "plan-codex-live"
    folder.mkdir()
    s = marked_sleeper(codex_review.owner_token(os.getpid()) + ":" + str(folder))
    procs.append(s)
    codex_review.sweep_stale()
    assert alive(s.pid) is True
    assert folder.exists() is True


def test_sweep_removes_only_private_dirs_under_the_temp_root(tmp_path, monkeypatch, procs):
    root = tmp_path / "tmp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    keep = root / "keep-me"
    outside = tmp_path / "plan-codex-outside"
    keep.mkdir()
    outside.mkdir()
    s1 = marked_sleeper(STALE + ":" + str(keep))
    s2 = marked_sleeper(STALE + ":" + str(outside))
    procs.extend([s1, s2])
    codex_review.sweep_stale()
    assert wait_dead([s1.pid, s2.pid], 2)
    assert keep.exists() is True
    assert outside.exists() is True


def test_sweep_removes_a_leftover_folder_of_a_dead_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    dead = tmp_path / "plan-codex-dead"
    dead.mkdir()
    (dead / "owner").write_text(STALE + "\n")
    noowner = tmp_path / "plan-codex-noowner"
    noowner.mkdir()
    codex_review.sweep_stale()
    assert dead.exists() is False
    assert noowner.exists() is True


def test_check_sweeps_first(tmp_path, procs):
    s = marked_sleeper("4999999:1:" + str(tmp_path / "x"))
    procs.append(s)
    res = run("codex_review.py", "--check")
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "ready"
    assert re.search(r"stopped \d+ process\(es\) left by earlier Codex reviews", res.stderr)
    assert wait_dead([s.pid], 2)


def test_check_runs_setup_on_a_private_broker(tmp_path):
    rec = tmp_path / "env.json"
    res = run("codex_review.py", "--check", env=base_env(FAKE_CODEX_ENV=rec))
    assert res.returncode == 0, res.stderr
    got = json.loads(rec.read_text())
    data = Path(got["CLAUDE_PLUGIN_DATA"])
    assert data.parent == Path(tempfile.gettempdir())
    assert data.name.startswith("plan-codex-")
    assert got["PLAN_SUITE_CODEX_OWNER"]
    assert data.exists() is False


def test_no_proc_runs_as_before_with_a_warning(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(codex_review, "PROC", tmp_path / "noproc")
    assert codex_review.isolate(str(repo)) is None
    assert "no /proc" in capsys.readouterr().err
    assert codex_review.sweep_stale() == 0


def test_broker_record_without_a_marked_process_warns(rv):
    res = review(rv, FAKE_CODEX_BROKER_RECORD=1)
    assert res.returncode == 0, res.stderr
    assert "no process carries PLAN_SUITE_CODEX_OWNER" in res.stderr


def test_sigterm_ignoring_process_is_killed(tmp_path, monkeypatch, procs):
    monkeypatch.setattr(codex_review, "STOP_WAIT", 0.5)
    ready = tmp_path / "ready"
    s = marked_sleeper("4999999:1:x", [sys.executable, "-c", IGNORE_TERM, str(ready)])
    procs.append(s)
    end = time.monotonic() + 15
    while not ready.exists() and time.monotonic() < end:
        time.sleep(0.05)
    assert ready.exists()
    t0 = time.monotonic()
    assert codex_review.stop_owned(["4999999:1"]) == 1
    took = time.monotonic() - t0
    assert alive(s.pid) is False
    assert took >= 0.5


def test_sigkill_survivor_is_reported(tmp_path, monkeypatch, capsys, procs):
    monkeypatch.setattr(codex_review, "STOP_WAIT", 0.2)
    monkeypatch.setattr(codex_review, "KILL_WAIT", 0.2)
    ready = tmp_path / "ready"
    s = marked_sleeper("4999999:1:x", [sys.executable, "-c", IGNORE_TERM, str(ready)])
    procs.append(s)
    try:
        end = time.monotonic() + 15
        while not ready.exists() and time.monotonic() < end:
            time.sleep(0.05)
        assert ready.exists()
        real_kill = os.kill

        def kill(pid, sig):
            if pid == s.pid and sig == signal.SIGKILL:
                return None
            return real_kill(pid, sig)

        monkeypatch.setattr(codex_review.os, "kill", kill)
        codex_review.stop_owned(["4999999:1"])
        monkeypatch.setattr(codex_review.os, "kill", real_kill)
        err = capsys.readouterr().err
        assert "1 process(es) still running after SIGKILL: %d" % s.pid in err
    finally:
        try:
            os.kill(s.pid, signal.SIGKILL)
        except OSError:
            pass


def test_release_and_sweep_remove_only_the_named_session_dir(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    iso = codex_review.isolate(str(repo))
    one, two, three = tmp_path / "cxc-one", tmp_path / "elsewhere" / "cxc-two", tmp_path / "cxc-three"
    for d in (one, two, three):
        d.mkdir(parents=True)
    for name, target in (("a", one), ("b", two)):
        f = iso.root / "state" / name / "broker.json"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({"pid": 0, "sessionDir": str(target)}))
    codex_review.release(iso)
    assert one.exists() is False
    assert two.exists() is True
    assert three.exists() is True
    old = tmp_path / "plan-codex-old"
    four = tmp_path / "cxc-four"
    four.mkdir()
    (old / "state" / "a").mkdir(parents=True)
    (old / "owner").write_text("4999999:1\n")
    (old / "state" / "a" / "broker.json").write_text(json.dumps({"sessionDir": str(four)}))
    codex_review.sweep_stale()
    assert four.exists() is False
    assert old.exists() is False
    assert three.exists() is True


def test_unreadable_or_malformed_owners_are_not_stale(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    (proc / "self").mkdir(parents=True)
    (proc / "self" / "stat").write_text("1 (x) S 0\n")
    (proc / "4999998").mkdir()
    (proc / "4999997").mkdir()
    (proc / "4999997" / "environ").write_bytes(
        b"PLAN_SUITE_CODEX_OWNER=4999998:7:" + str(tmp_path / "plan-codex-a").encode() + b"\0")
    monkeypatch.setattr(codex_review, "PROC", proc)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    a, b = tmp_path / "plan-codex-a", tmp_path / "plan-codex-b"
    a.mkdir()
    b.mkdir()
    (a / "owner").write_text("4999998:7\n")
    (b / "owner").write_text("garbage\n")
    assert codex_review.sweep_stale() == 0
    assert a.exists() is True
    assert b.exists() is True


def test_marker_stays_out_of_the_callers_environment(repo):
    iso = codex_review.isolate(str(repo))
    try:
        assert ("PLAN_SUITE_CODEX_OWNER" in os.environ) is False
        assert iso.owner == codex_review.owner_token(os.getpid())
        assert iso.env["PLAN_SUITE_CODEX_OWNER"] == iso.owner + ":" + str(iso.root)
    finally:
        codex_review.release(iso)
    assert iso.root.exists() is False


def test_mcp_off_flags_signature():
    Opt, List = typing.Optional, typing.List
    assert typing.get_type_hints(codex_review.mcp_off_flags) == {
        "codex": str, "repo": str, "env": Opt[dict], "return": List[str]}


def test_listings_carry_the_marker(repo, tmp_path, monkeypatch):
    listed = tmp_path / "list.txt"
    monkeypatch.setenv("FAKE_CODEX_LIST_ENV", str(listed))
    iso = codex_review.isolate(str(repo))
    try:
        lines = listed.read_text().splitlines()
        assert len(lines) == 2
        assert [line == iso.env["PLAN_SUITE_CODEX_OWNER"] for line in lines] == [True, True]
    finally:
        codex_review.release(iso)


def test_enabled_other_than_false_counts_as_enabled(repo, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_CODEX_MCP", "nems-db")
    monkeypatch.setenv("FAKE_CODEX_MCP_ODD", "1")
    iso = codex_review.isolate(str(repo))
    try:
        assert "MCP servers still enabled: nems-db" in capsys.readouterr().err
    finally:
        codex_review.release(iso)


def test_shim_adds_plugins_off_and_one_flag_per_server(repo, tmp_path, monkeypatch):
    argv_file = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_CODEX_MCP", "nems-db,node_repl")
    monkeypatch.setenv("FAKE_CODEX_APPSERVER_ARGV", str(argv_file))
    iso = codex_review.isolate(str(repo))
    try:
        res = subprocess.run([str(iso.root / "bin" / "codex"), "app-server"], env=iso.env,
                             capture_output=True, text=True, timeout=30)
        assert res.returncode == 0, res.stderr
        recorded = [json.loads(line) for line in argv_file.read_text().splitlines()]
        assert recorded == [["-c", "features.plugins=false",
                             "-c", "mcp_servers.nems-db.enabled=false",
                             "-c", "mcp_servers.node_repl.enabled=false", "app-server"]]
    finally:
        codex_review.release(iso)


def test_app_server_starts_through_the_shim(rv, tmp_path, procs):
    tree = tmp_path / "tree"
    tree.mkdir()
    try:
        res = review(rv, FAKE_CODEX_BROKER=tree, FAKE_CODEX_MCP="nems-db")
    finally:
        track_tree(tree, procs)
    assert res.returncode == 0, res.stderr
    assert json.loads((tree / "app-server.argv.json").read_text()) == [
        "-c", "features.plugins=false", "-c", "mcp_servers.nems-db.enabled=false", "app-server"]
    assert "still enabled" not in res.stderr


def test_plugin_servers_need_the_plugins_flag(rv):
    assert codex_review.mcp_off_flags(str(FAKE_CODEX_BIN / "codex"), str(rv["repo"])) == [
        "-c", "features.plugins=false", "-c", "mcp_servers.nems-db.enabled=false",
        "-c", "mcp_servers.node_repl.enabled=false"]
    res = review(rv)
    assert res.returncode == 0, res.stderr
    assert "cua_repl" not in res.stderr


def test_dotted_server_name_gets_no_flag_and_a_warning(rv, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MCP", "nems-db,a.b")
    assert codex_review.mcp_off_flags(str(FAKE_CODEX_BIN / "codex"), str(rv["repo"])) == [
        "-c", "features.plugins=false", "-c", "mcp_servers.nems-db.enabled=false"]
    res = review(rv, FAKE_CODEX_MCP="nems-db,a.b")
    assert res.returncode == 0, res.stderr
    assert "MCP servers still enabled: a.b" in res.stderr


def test_listing_failure_warns_and_review_runs(rv, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MCP_FAIL", "1")
    assert codex_review.mcp_off_flags(str(FAKE_CODEX_BIN / "codex"), str(rv["repo"])) == [
        "-c", "features.plugins=false"]
    res = review(rv, FAKE_CODEX_MCP_FAIL=1)
    assert res.returncode == 0, res.stderr
    assert "could not list MCP servers" in res.stderr


def test_no_codex_on_path_warns_and_skips_the_shim(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    iso = codex_review.isolate(str(repo))
    try:
        assert iso is not None
        assert (iso.root / "bin" / "codex").exists() is False
        assert iso.env["PATH"] == str(tmp_path / "empty")
        assert "codex not found on PATH" in capsys.readouterr().err
    finally:
        codex_review.release(iso)
