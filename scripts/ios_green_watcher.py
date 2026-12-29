#!/usr/bin/env python3
"""Test each new set of iOS sources on main, on a Mac that stays on, so a TestFlight upload finds them already tested.

launchd starts this every five minutes in a worktree of its own (scripts/launchd/ios-green.plist.template says how to
install it). Each run moves that worktree to origin/main, and stops there unless the iOS sources have changed since they last passed
(scripts/ios_green.py). Then it runs the full native tests and records a pass on origin. It waits in line for a simulator like any
other run.

A failure goes in tmp/check-results/ios-green-watcher.json, which .claude/hooks/session-start.sh reads out to the next session. That commit
isn't tried again until main moves; delete the file to try it sooner. Trouble reaching GitHub is never a failure: the next run tries again.
Plan: plans/faster-testflight-plan.md, section 4.
"""
import datetime
import fcntl
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / 'tmp/check-results'
STATE = RESULTS / 'ios-green-watcher.json'
LOCK = RESULTS / 'ios-green-watcher.lock'
LOG = Path.home() / 'Library/Logs/silva-ios-green.log'
PYTHON = ROOT / '.venv/bin/python'


def say(text):
    print(f'{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {text}', flush=True)


def run(*command):
    return subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def green(*args):
    return run(str(PYTHON), 'scripts/ios_green.py', *args)


def last():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def write(sha, digest, state, log):
    finished = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    STATE.write_text(json.dumps({'commit': sha, 'hash': digest, 'state': state, 'finished_at': finished, 'log': str(log)}, indent=2) + '\n')


def tick():
    """One look at main. Returns the exit status."""
    if run('git', 'symbolic-ref', '-q', 'HEAD').returncode == 0:
        say("This worktree is on a branch, so it isn't the watcher's own. Nothing was done.")
        return 2
    fetched = run('git', 'fetch', '--quiet', 'origin', 'main')
    if fetched.returncode:
        say(f'Could not fetch: {fetched.stdout.strip()}')
        return 0
    moved = run('git', 'checkout', '--quiet', '--detach', 'origin/main')
    if moved.returncode:
        say(f'Could not move to origin/main: {moved.stdout.strip()}')
        return 1
    # Pinned: main can move during the tests, and the record is for what was tested.
    sha = run('git', 'rev-parse', 'HEAD').stdout.strip()
    hashed = green('hash', '--commit', sha, '--allow-dirty')
    if hashed.returncode:
        say(f'Could not hash {sha[:7]}: {hashed.stdout.strip()}')
        return 1
    digest = hashed.stdout.strip()
    checked = green('check', '--commit', sha, '--allow-dirty')
    if checked.returncode == 0:
        return 0
    if checked.returncode != 1:
        say(f'Could not look for a record of {digest}: {checked.stdout.strip()}')
        return 0
    before = last()
    known = before.get('state') if (before.get('commit'), before.get('hash')) == (sha, digest) else None
    if known == 'failed':
        return 0
    if known != 'passed':  # Passed with no record on origin: only the push failed, so don't test again.
        say(f'Testing {sha[:7]}, iOS input hash {digest}.')
        tested = run(str(PYTHON), 'scripts/run_checks.py', 'extended', '--only', 'native_full')
        print(tested.stdout, flush=True)
        logs = re.findall(r'Logs: (\S+)', tested.stdout)
        if tested.returncode:
            write(sha, digest, 'failed', logs[-1] if logs else LOG)
            say(f'{sha[:7]} failed.')
            green('status', '--commit', sha, '--state', 'failure', '--description', f'native_full failed ({digest})')
            return 0
        write(sha, digest, 'passed', logs[-1] if logs else LOG)
    recorded = green('record', '--commit', sha)
    if recorded.returncode:
        say(f'{sha[:7]} passed, but the record was not pushed: {recorded.stdout.strip()}')
        return 0
    say(f'{sha[:7]} passed and is recorded.')
    green('status', '--commit', sha, '--state', 'success', '--description', f'native_full passed ({digest})')
    return 0


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)
    with LOCK.open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        return tick()


if __name__ == '__main__':
    from only_arguments import refuse_unknown
    refuse_unknown(__doc__)
    sys.exit(main())
