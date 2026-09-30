import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
FAKE_PA = FIXTURES / "fake_plan_artifact"
FAKE_COMPANION = FIXTURES / "fake_companion.mjs"
FAKE_CODEX_BIN = FIXTURES / "fake_codex"
LEAN_PLAN = FIXTURES / "2026-09-24-temp-units.md"
LEAN_DECISIONS = FIXTURES / "2026-09-24-temp-units.decisions.md"
REAL_PA_SCRIPTS = SKILL.parent / "plan_artifact" / "scripts"

sys.path.insert(0, str(SCRIPTS))

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
}

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def base_env(**extra):
    env = dict(os.environ)
    env.update(GIT_ENV)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PLAN_ARTIFACT_DIR"] = str(FAKE_PA)
    env["CODEX_COMPANION"] = str(FAKE_COMPANION)
    env["PATH"] = str(FAKE_CODEX_BIN) + os.pathsep + env.get("PATH", "")
    for k in ("FAKE_CODEX_READY", "FAKE_CODEX_MODE", "FAKE_CODEX_RESULT", "FAKE_CODEX_ARGV",
              "FAKE_CODEX_PID", "FAKE_CODEX_GAPS", "CODEX_REVIEW_TIMEOUT", "FAKE_CODEX_ENV",
              "FAKE_CODEX_BROKER", "FAKE_CODEX_BROKER_RECORD", "PLAN_SUITE_CODEX_OWNER",
              "FAKE_CODEX_MCP", "FAKE_CODEX_MCP_FAIL", "FAKE_CODEX_MCP_ODD", "FAKE_CODEX_LIST_ENV",
              "FAKE_CODEX_APPSERVER_ARGV"):
        env.pop(k, None)
    for k, v in extra.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = str(v)
    return env


def run(script, *args, env=None, cwd=None):
    return subprocess.run([sys.executable, str(SCRIPTS / script)] + [str(a) for a in args],
                          capture_output=True, text=True, env=env or base_env(), cwd=cwd)


def git(repo, *args):
    out = subprocess.run(["git", "-C", str(repo)] + list(args), capture_output=True, text=True,
                         env=base_env())
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "work")
    (r / "README.md").write_text("temps\n")
    git(r, "add", "README.md")
    git(r, "commit", "-q", "-m", "init")
    return r


@pytest.fixture
def plan(repo):
    d = repo / "docs" / "plans"
    d.mkdir(parents=True)
    # plans live in a git-ignored folder (plan_artifact adds it to .git/info/exclude)
    (repo / ".git" / "info").mkdir(exist_ok=True)
    with open(repo / ".git" / "info" / "exclude", "a", encoding="utf-8") as fh:
        fh.write("docs/plans/\n")
    p = d / LEAN_PLAN.name
    p.write_text(LEAN_PLAN.read_text(encoding="utf-8"), encoding="utf-8")
    (d / LEAN_DECISIONS.name).write_text(LEAN_DECISIONS.read_text(encoding="utf-8"), encoding="utf-8")
    return p
