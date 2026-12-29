#!/usr/bin/env python3
"""Export the engine as the public repository would hold it, and look through the export for private data.

    .venv/bin/python scripts/publish_engine.py --dry-run                 # into a new temporary folder
    .venv/bin/python scripts/publish_engine.py --dry-run --out <folder>  # into a folder that is new or empty
    .venv/bin/python scripts/publish_engine.py --target <checkout>       # and commit it in a checkout of the public repository
    .venv/bin/python scripts/publish_engine.py --target <checkout> --push    # and push that commit: public, and can't be undone

It exports the last commit, never the working tree, so uncommitted work is left out:

1. `git archive HEAD` of the paths publish/public-paths.txt allows.
2. publish/root/ moves to the export's root: the public README, LICENSE, CONTRIBUTING, AGENTS.md, .gitignore and CI. Every other
   path is the same in both repositories, so an outside pull request applies here with `git am`; one that changes those root files
   needs `git am --directory=publish/root`.
3. The privacy gate reads every exported file (scripts/privacy_gate.py). Findings are listed by file, never by value, and the exit
   status is 1. The folder is still there to look at.
4. The public checks run in a copy of the export, as the public repository's CI runs them: `run_checks.py public` and the hosted
   map's tests. --no-checks leaves them out of a dry run.
5. With --target, the export replaces what the checkout holds and is committed there as "Sync from private <commit>", by the
   public address in AUTHOR. It refuses a checkout with work of its own: a change merged in public comes here first.
6. With --push as well, that commit goes to `main` of PUBLIC_URLS and nowhere else. A finding or a failed check stops before 5.
"""
from __future__ import annotations

import argparse
from collections import Counter
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import privacy_gate  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = 'publish/root'
#: The only repository --push writes to.
PUBLIC_URLS = frozenset({'https://github.com/danromero/silva-map', 'git' + '@github.com:danromero/silva-map'})
#: Who the public commits are by. Never this machine's Git identity, whose email would be public in every commit.
AUTHOR = ('Dan Romero', '86492+danromero@users.noreply.github.com')
SYNC = 'Sync from private '


class ExportError(RuntimeError):
    """The export can't be made. The message says why."""


def git(root, *args):
    done = subprocess.run(['git', *args], cwd=root, capture_output=True)
    if done.returncode:
        raise ExportError(f'git {args[0]} failed: {done.stderr.decode().strip()}')
    return done.stdout


def export(root, folder, commit='HEAD'):
    """The allowed files of `commit`, in `folder`, laid out as the public repository. Returns their paths."""
    root, folder = Path(root), Path(folder)
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ExportError(f'{folder} is not empty. Name a new folder, or empty this one yourself.')
    # The committed allowlist, as the files are: an edit to it that isn't committed changes nothing.
    with tempfile.TemporaryDirectory() as scratch:
        listed = Path(scratch) / 'public-paths.txt'
        listed.write_bytes(git(root, 'show', f'{commit}:{privacy_gate.PATHS_FILE}'))
        includes, excludes = privacy_gate.read_pathspecs(listed)
    if not includes:
        raise ExportError(f'{privacy_gate.PATHS_FILE} allows nothing.')
    archive = git(root, 'archive', '--format=tar', commit, '--', *includes, *(f':!{path}' for path in excludes))
    folder.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(folder, filter='data')
    top = folder / ROOT_FILES
    if top.is_dir():
        for item in sorted(top.iterdir()):
            if (folder / item.name).exists():
                raise ExportError(f'{ROOT_FILES}/{item.name} would replace {item.name}, which the allowlist also exports.')
            shutil.move(item, folder / item.name)
        top.rmdir()
        if not any(top.parent.iterdir()):
            top.parent.rmdir()
    return privacy_gate.tree_files(folder)


def gate_lines(findings, limit=20):
    """The findings by file, most first, by category and without the values."""
    by_file = {}
    for finding in findings:
        by_file.setdefault(finding.path, Counter())[finding.category] += 1
    ranked = sorted(by_file.items(), key=lambda item: (-item[1].total(), item[0]))
    lines = [f'  {path}: ' + ', '.join(f'{category} {count}' for category, count in counts.most_common())
             for path, counts in ranked[:limit]]
    return lines + ([f'  and {len(ranked) - limit} more files'] if len(ranked) > limit else [])


def run_public_checks(folder):
    """What the public CI runs, in a disposable copy of the export with this checkout's tools. Returns whether all of it passed."""
    with tempfile.TemporaryDirectory(prefix='silva-export-checks-') as scratch:
        copy = Path(scratch) / 'silva'
        shutil.copytree(folder, copy, symlinks=True)
        # run_checks.py lists its files with Git, and a public checkout is one.
        git(copy, 'init', '-q', '-b', 'main')
        git(copy, 'add', '-A')
        git(copy, *identity(), 'commit', '-q', '-m', 'Export')
        (copy / '.venv').symlink_to(ROOT / '.venv')
        (copy / 'cloud/node_modules').symlink_to(ROOT / 'cloud/node_modules')
        env = {key: value for key, value in os.environ.items() if key != 'SILVA_PROPERTY'}
        commands = ([str(ROOT / '.venv/bin/python'), 'scripts/run_checks.py', 'public'], ['npm', 'test', '--prefix', 'cloud'])
        return all([subprocess.run(command, cwd=copy, env=env).returncode == 0 for command in commands])


def identity():
    return ['-c', f'user.name={AUTHOR[0]}', '-c', f'user.email={AUTHOR[1]}', '-c', 'commit.gpgsign=false', '-c', 'core.hooksPath=/dev/null']


def origin_urls(target):
    """Where the checkout's origin fetches from and pushes to, without a trailing ".git"."""
    done = subprocess.run(['git', 'remote', 'get-url', '--push', '--all', 'origin'], cwd=target, capture_output=True, text=True)
    return {line.strip().removesuffix('/').removesuffix('.git') for line in done.stdout.splitlines()}


def check_target(root, target, push):
    """Refuse a checkout this shouldn't write to, before anything is exported."""
    if not (target / '.git').exists():
        raise ExportError(f'{target} is not the top of a Git checkout. Clone the public repository there first.')
    common = lambda folder: Path(git(folder, 'rev-parse', '--path-format=absolute', '--git-common-dir').decode().strip()).resolve()
    private = [path for path in (privacy_gate.PATHS_FILE, privacy_gate.TERMS_FILE, 'property.toml') if (target / path).exists()]
    if common(target) == common(root) or private:
        raise ExportError(f'{target} is a checkout of the private repository.')
    if git(target, 'status', '--porcelain').strip():
        raise ExportError(f'{target} has uncommitted changes.')
    has_commits = subprocess.run(['git', 'rev-parse', '-q', '--verify', 'HEAD'], cwd=target, capture_output=True).returncode == 0
    if has_commits:
        others = [line for line in git(target, 'log', '--format=%s').decode().splitlines() if not line.startswith(SYNC)]
        if others:
            raise ExportError(f'{target} has commits this script did not make, first "{others[-1]}". Apply them to the private '
                              'repository; its next export carries them.')
    if push:
        if not origin_urls(target) or not origin_urls(target) <= PUBLIC_URLS:
            raise ExportError(f"{target}'s origin is not the public repository, so --push has nowhere to go.")
        if git(target, 'branch', '--show-current').decode().strip() != 'main':
            raise ExportError(f'{target} is not on main.')


def commit_to(target, folder, files, commit):
    """Make the checkout hold exactly the export, and commit it. Returns whether there was anything to commit."""
    tracked = [path for path in git(target, 'ls-files', '-z').decode().split('\0') if path]
    for path in tracked:
        (target / path).unlink(missing_ok=True)
    for path in files:
        (target / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(folder / path, target / path, follow_symlinks=False)
    # Only the export's own files, by name, and forced: the public .gitignore can't drop one, and nothing else lying there gets in.
    listed = '\0'.join(sorted({*files, *tracked})).encode()
    done = subprocess.run(['git', '--literal-pathspecs', 'add', '-A', '-f', '--pathspec-from-file=-', '--pathspec-file-nul'], cwd=target, input=listed, capture_output=True)
    if done.returncode:
        raise ExportError(f'git add failed in {target}: {done.stderr.decode().strip()}')
    held = sorted(path for path in git(target, 'ls-files', '-z').decode().split('\0') if path)
    if held != sorted(files):
        raise ExportError(f'{target} would not hold exactly the export, so nothing was committed.')
    if subprocess.run(['git', 'diff', '--cached', '--quiet'], cwd=target).returncode == 0:
        return False
    git(target, *identity(), 'commit', '-q', '-m', f'{SYNC}{commit}')
    return True


def main(argv=None, root=ROOT, checks=run_public_checks):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0], allow_abbrev=False)
    parser.add_argument('--dry-run', action='store_true', help='export and check, and commit nothing')
    parser.add_argument('--target', type=Path, help='commit the export in this checkout of the public repository')
    parser.add_argument('--push', action='store_true', help="with --target: push the commit to the public repository. It can't be undone")
    parser.add_argument('--no-checks', action='store_true', help='with --dry-run: leave out the public checks')
    parser.add_argument('--out', type=Path, help='the folder to export into, new or empty (default: a new temporary folder)')
    args = parser.parse_args(argv)
    if args.dry_run == bool(args.target):
        parser.error('choose --dry-run or --target <checkout>')
    if args.push and not args.target:
        parser.error('--push goes with --target')
    if args.no_checks and not args.dry_run:
        parser.error('--no-checks goes with --dry-run: nothing is committed for the public without them')
    target = args.target and args.target.resolve()
    try:
        missing = privacy_gate.missing_sources(root)
        if missing:
            raise ExportError('the private files the privacy gate reads are missing: ' + ', '.join(missing))
        if target:
            check_target(root, target, args.push)
        folder = (args.out or Path(tempfile.mkdtemp(prefix='silva-export-'))).resolve()
        files = export(root, folder)
        commit = git(root, 'rev-parse', '--short', 'HEAD').decode().strip()
    except ExportError as error:
        print(f'publish_engine.py: {error}', file=sys.stderr)
        return 2
    size = sum((folder / path).stat().st_size for path in files)
    print(f'Exported {len(files)} files, {size / 1e6:.1f} MB, from {commit} to {folder}')
    rules, _ = privacy_gate.load_rules(root)
    findings = privacy_gate.scan(folder, files, rules)
    print(f'Privacy gate: {len(findings)} findings in {len({finding.path for finding in findings})} files.')
    for line in gate_lines(findings):
        print(line)
    if findings:
        print('Public checks: not run, because of the findings. Nothing was committed or pushed.')
        return 1
    if args.no_checks:
        print('Public checks: not run, as asked. Nothing was committed or pushed.')
        return 0
    print('Public checks:', flush=True)
    if not checks(folder):
        print('Public checks: FAILED. Nothing was committed or pushed.')
        return 1
    if not target:
        print('Public checks: passed. Nothing was committed or pushed.')
        return 0
    try:
        changed = commit_to(target, folder, files, commit)
        print(f'Public checks: passed. {"Committed" if changed else "Nothing new to commit"} in {target}.')
        if args.push:
            git(target, 'push', 'origin', 'HEAD:refs/heads/main')
            print('Pushed to the public repository.')
        else:
            print('Nothing was pushed.')
    except ExportError as error:
        print(f'publish_engine.py: {error}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
