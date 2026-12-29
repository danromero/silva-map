#!/usr/bin/env python3
"""Which iOS sources have passed the full native tests: a hash of everything the app and its tests are built from, and a record of
each hash that passed, kept as a Git ref on origin so every Mac sees it. A TestFlight upload whose hash is recorded skips the tests.

    .venv/bin/python scripts/ios_green.py hash                     # the hash of HEAD's iOS inputs
    .venv/bin/python scripts/ios_green.py check                    # has HEAD's hash passed? Prints "<hash> <tested commit>"
    .venv/bin/python scripts/ios_green.py record --commit <sha>    # this commit passed: push its record, delete old ones
    .venv/bin/python scripts/ios_green.py status --state success --description "native_full passed"    # on GitHub, for people

The record is refs/green/ios/<hash>, pointing at the commit that was tested. Files are read from the commit, never from disk, so
untracked files don't count; an uncommitted edit to a tracked input, but for the build number, stops `hash` and `check` on HEAD,
unless --allow-dirty.
Exit status: 0 for yes or done, 1 when `check` finds no record, 2 for uncommitted edits or a Git or network error.
Plan: plans/faster-testflight-plan.md, section 1.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import property_config  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
#: The app's folder under ios/ and its Xcode project, which its other targets' folders are named after too.
APP_NAME = 'Silva'
PROJECT_FILE = f'ios/{APP_NAME}.xcodeproj/project.pbxproj'
#: Everything the app and its tests are built from, and the fixtures its tests share with the hosted map. Docs under ios/ are left out.
INPUTS = (f'ios/{APP_NAME}/', f'ios/{APP_NAME}LiveActivity/', f'ios/{APP_NAME}Tests/', f'ios/{APP_NAME}UITests/', 'ios/HomeMap/',
          f'ios/{APP_NAME}.xcodeproj/xcshareddata/', PROJECT_FILE, 'cloud/test/shared/', 'cloud/test/label-placement/')
#: testflight.sh raises this for each upload, which changes nothing the tests look at, so every build number hashes as 0.
BUILD_NUMBER = re.compile(rb'"CURRENT_PROJECT_VERSION" = "[0-9]+";')
REFS = 'refs/green/ios/'
FETCHED = 'refs/remotes/green-prune/'
STATUS_CONTEXT = 'silva/ios-native-full'


class Stop(Exception):
    """Ends the command with exit status 2, saying why."""


def git(*args, data=None):
    """What Git printed, as bytes."""
    ran = subprocess.run(['git', *args], cwd=ROOT, input=data, capture_output=True)
    if ran.returncode:
        raise Stop(f"git {args[0]} failed: {ran.stderr.decode(errors='replace').strip()}")
    return ran.stdout


def full_sha(commit):
    return git('rev-parse', '--verify', f'{commit}^{{commit}}').decode().strip()


def without_build_number(project):
    return BUILD_NUMBER.sub(b'"CURRENT_PROJECT_VERSION" = "0";', project)


def uncommitted():
    """Tracked inputs with edits HEAD doesn't have. A new build number alone isn't one: the hash leaves it out, and Shipyard
    raises it before it runs the tests."""
    lines = git('status', '--porcelain', '-uno', '--', *INPUTS, ':(exclude)ios/*.md').decode().splitlines()
    edited = [line[3:] for line in lines]
    on_disk = ROOT / PROJECT_FILE
    if PROJECT_FILE in edited and on_disk.is_file() and \
            without_build_number(on_disk.read_bytes()) == without_build_number(git('show', f'HEAD:{PROJECT_FILE}')):
        edited.remove(PROJECT_FILE)
    return edited


def input_hash(sha):
    """The hash of a commit's iOS inputs, read from Git alone, so every checkout gets the same one."""
    files = {}
    for entry in filter(None, git('ls-tree', '-r', '-z', '--full-tree', sha, *INPUTS).split(b'\0')):
        about, path = entry.split(b'\t', 1)
        _, kind, blob = about.split()
        if kind == b'blob' and not (path.startswith(b'ios/') and path.endswith(b'.md')):
            files[path] = blob
    # A renamed folder would otherwise drop out of the hash, and every edit in it would look tested.
    missing = [given for given in INPUTS if not any(path.startswith(given.encode()) for path in files)]
    if missing:
        raise Stop(f"{sha[:10]} has nothing at {', '.join(missing)}. Update the paths in scripts/ios_green.py.")
    order = sorted(files)
    contents = git('cat-file', '--batch', data=b''.join(files[path] + b'\n' for path in order))
    digest, at = hashlib.sha256(), 0
    for path in order:
        # Each file comes as "<blob> blob <size>", its bytes, and a line end.
        start = contents.index(b'\n', at) + 1
        header = contents[at:start].split()
        if len(header) != 3:
            raise Stop(f'Git has no contents for {path.decode()} in {sha[:10]}.')
        at = start + int(header[2]) + 1
        data = contents[start:at - 1]
        if path == PROJECT_FILE.encode():
            data = without_build_number(data)
        digest.update(path + b'\0' + str(len(data)).encode() + b'\0' + data + b'\0')
    return digest.hexdigest()[:16]


def hash_for(commit, allow_dirty):
    if commit == 'HEAD' and not allow_dirty:
        edited = uncommitted()
        if edited:
            raise Stop('\n  '.join(['These iOS inputs have uncommitted edits, so HEAD is not what would be tested:', *edited]))
    return input_hash(full_sha(commit))


def records(remote, name='*'):
    """The green records on the remote, as {ref: tested commit}."""
    lines = git('ls-remote', remote, REFS + name).decode().splitlines()
    return {ref: sha for sha, ref in (line.split('\t') for line in lines) if ref.startswith(REFS)}


def committed_at(sha):
    """When a commit was made, or None when this checkout doesn't have it."""
    try:
        return int(git('show', '-s', '--format=%ct', f'{sha}^{{commit}}'))
    except Stop:
        return None


def prune(remote, digest, keep):
    """Delete all but the newest `keep` records, by commit date. The one for `digest` always stays, and one whose commit can't be
    read is left alone."""
    found = records(remote)
    dates = {ref: committed_at(sha) for ref, sha in found.items()}
    if None in dates.values():
        try:
            git('fetch', '--quiet', '--no-tags', remote, f'+{REFS}*:{FETCHED}*')
        except Stop as error:
            print(f"Some older records couldn't be read, so they stay: {error}", file=sys.stderr)
        # The commits stay readable without the refs that brought them.
        for ref in git('for-each-ref', '--format=%(refname)', FETCHED).decode().split():
            git('update-ref', '-d', ref)
        dates = {ref: date or committed_at(found[ref]) for ref, date in dates.items()}
    newest = sorted((ref for ref in dates if dates[ref] is not None), key=lambda ref: (dates[ref], ref), reverse=True)
    old = [ref for ref in newest[keep:] if ref != REFS + digest]
    if old:
        git('push', '--quiet', remote, *(f':{ref}' for ref in old))
    return old


def record(commit, remote, keep):
    sha = full_sha(commit)
    digest = input_hash(sha)
    git('push', '--quiet', remote, f'+{sha}:{REFS}{digest}')
    print(f'{digest} {sha}')
    try:
        old = prune(remote, digest, keep)
        if old:
            print(f'Deleted {len(old)} older record(s).')
    except Stop as error:
        # The record is what matters, and it's pushed. The next one prunes again.
        print(f'Recorded, but older records were not deleted: {error}', file=sys.stderr)


def post_status(commit, state, description):
    """Best effort: a commit's status on GitHub is for people to read, and nothing here depends on it."""
    sha = full_sha(commit)
    repo = property_config.load(ROOT).deploy.github_repo
    try:
        ran = subprocess.run(['gh', 'api', f'repos/{repo}/statuses/{sha}', '-f', f'state={state}', '-f', f'context={STATUS_CONTEXT}',
                              '-f', f'description={description[:140]}'], cwd=ROOT, capture_output=True, text=True, timeout=60)
        problem = f'gh exited {ran.returncode}: {ran.stderr.strip()}' if ran.returncode else None
    except (OSError, subprocess.TimeoutExpired) as error:
        problem = str(error)
    if problem:
        print(f'WARNING: no GitHub status for {sha[:10]}. {problem}', file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    hasher = commands.add_parser('hash', help="Print the hash of a commit's iOS inputs.")
    checker = commands.add_parser('check', help='Say whether that hash has passed the full native tests.')
    recorder = commands.add_parser('record', help='Record that a commit passed, and delete old records.')
    poster = commands.add_parser('status', help="Set a commit's status on GitHub.")
    for command in (hasher, checker, poster):
        command.add_argument('--commit', default='HEAD')
    recorder.add_argument('--commit', required=True)
    for command in (hasher, checker):
        command.add_argument('--allow-dirty', action='store_true', help='Ignore uncommitted edits to the inputs.')
    for command in (checker, recorder):
        command.add_argument('--remote', default='origin')
    recorder.add_argument('--keep', type=int, default=10, help='How many records to keep.')
    poster.add_argument('--state', choices=('success', 'failure', 'error'), required=True)
    poster.add_argument('--description', required=True)
    args = parser.parse_args(argv)
    if args.command == 'record' and args.keep < 1:
        parser.error('--keep must be at least 1')
    try:
        if args.command == 'hash':
            print(hash_for(args.commit, args.allow_dirty))
        elif args.command == 'check':
            digest = hash_for(args.commit, args.allow_dirty)
            tested = records(args.remote, digest).get(REFS + digest)
            if not tested:
                print(f'No green record for iOS input hash {digest} on {args.remote}.', file=sys.stderr)
                return 1
            print(f'{digest} {tested}')
        elif args.command == 'record':
            record(args.commit, args.remote, args.keep)
        else:
            post_status(args.commit, args.state, args.description)
    except (Stop, OSError, property_config.ConfigError) as error:
        print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
