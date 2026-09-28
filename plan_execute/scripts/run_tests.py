#!/usr/bin/env python3
"""Run a plan run's test command detached, and wait on it in bounded calls.

  run_tests.py RUN_DIR start LOG               start run.json's test_command in run.json's repo,
                                               detached; its output, then a last line
                                               `run_tests exit <code>`, go to LOG (always fresh)
  run_tests.py RUN_DIR wait LOG [--seconds S]  block until LOG has that last line: print the
                                               last lines, exit with the command's code; after
                                               S seconds (default 100) print `still running`
                                               and exit 124

A test command can outlast one Bash call (10 min at most), and a workflow agent returns its
result the moment its turn ends. So an agent never waits by ending its turn: it runs `wait`
again until the command's result is printed. The 100 s default fits Bash's default 120 s
timeout, so a `wait` call is never moved to the background.
"""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

WAIT_SECONDS = 100
POLL_SECONDS = 5
STILL_RUNNING = 124
TAIL_LINES = 30
DONE_LINE = re.compile(r'^run_tests exit (\d+)$', re.M)


def start(run_dir: Path, log: Path) -> int:
    run = json.loads((run_dir / 'run.json').read_text(encoding='utf-8'))
    log.parent.mkdir(parents=True, exist_ok=True)
    # a subshell, so an `exit` inside the test command still reaches the last line
    script = '(\n' + run['test_command'] + '\n)\nprintf "\\nrun_tests exit %s\\n" "$?"\n'
    with open(log, 'wb') as out:
        subprocess.Popen(['nohup', 'bash', '-c', script], cwd=run['repo'], stdin=subprocess.DEVNULL,
                         stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    print(f'started · {log} · now run: run_tests.py {run_dir} wait {log}')
    return 0


def wait(log: Path, seconds: float) -> int:
    if not log.exists():
        print(f'no log {log}: run start first', file=sys.stderr)
        return 2
    deadline = time.monotonic() + seconds
    while True:
        text = log.read_text(encoding='utf-8', errors='replace')
        done = DONE_LINE.findall(text)
        if done:
            print('\n'.join(text.rstrip('\n').splitlines()[-TAIL_LINES:]))
            return int(done[-1])
        if time.monotonic() >= deadline:
            print(f'still running · {log} · run this wait command again')
            return STILL_RUNNING
        time.sleep(POLL_SECONDS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('run_dir', type=Path)
    ap.add_argument('action', choices=('start', 'wait'))
    ap.add_argument('log', type=Path)
    ap.add_argument('--seconds', type=float, default=WAIT_SECONDS)
    a = ap.parse_args(argv)
    if a.action == 'start':
        return start(a.run_dir, a.log)
    return wait(a.log, a.seconds)


if __name__ == '__main__':
    sys.exit(main())
