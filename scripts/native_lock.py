"""One native test run, and one phone install, at a time on this Mac, across the main checkout and every worktree.

Worktrees share the paired phone and DerivedData.noindex, so two runs at once would collide. A second run waits and says
who it's waiting for. Simulators aren't locked here: they're borrowed from the shared pool, which has its own line
(.claude/skills/xcode-garden). The locks live in Git's shared folder, which every worktree of this repository sees; a run
in a copy outside Git, such as run_checks.py's, gets that folder in SILVA_LOCK_DIR.

    with native_lock.held('DerivedData'): ...                           # scripts/test_ios.py
    /usr/bin/python3 scripts/native_lock.py phone -- scripts/phone.sh  # how scripts/phone.sh wraps itself
"""
from pathlib import Path
import contextlib
import fcntl
import os
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
#: The locks this process and its children already hold, so a nested run doesn't wait on itself.
HELD = 'SILVA_NATIVE_LOCK_HELD'


def lock_folder():
    if os.environ.get('SILVA_LOCK_DIR'):
        return Path(os.environ['SILVA_LOCK_DIR'])
    found = subprocess.run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=ROOT,
                           capture_output=True, text=True)
    return Path(found.stdout.strip()) if found.returncode == 0 and found.stdout.strip() else None


@contextlib.contextmanager
def held(name):
    already = [held for held in os.environ.get(HELD, '').split(',') if held]
    folder = lock_folder()
    if name in already or folder is None:
        if folder is None:
            print(f'No {name} lock: not in a Git checkout and SILVA_LOCK_DIR is unset.', file=sys.stderr, flush=True)
        yield
        return
    with open(folder / f'silva-{name}.lock', 'a+') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.seek(0)
            print(f'Waiting for the {name}, in use by {handle.read().strip() or "another run"}.', flush=True)
            fcntl.flock(handle, fcntl.LOCK_EX)
        handle.truncate(0)
        handle.write(f'process {os.getpid()} in {ROOT}, since {time.strftime("%H:%M:%S")}\n')
        handle.flush()
        os.environ[HELD] = ','.join([*already, name])
        try:
            yield
        finally:
            os.environ[HELD] = ','.join(already)


def main():
    if len(sys.argv) < 4 or sys.argv[2] != '--':
        raise SystemExit(f'Usage: {sys.argv[0]} NAME -- COMMAND [ARGS...]')
    with held(sys.argv[1]):
        return subprocess.call(sys.argv[3:])


if __name__ == '__main__':
    sys.exit(main())
