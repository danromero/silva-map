"""scripts/ios_green.py: what changes the hash of the iOS inputs, what stops it, and the records it keeps on the remote.

Every test makes its own repository, with a bare one beside it as origin, so none of them touches this one or the network.
"""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ios_green  # noqa: E402

APP = ios_green.APP_NAME
SWIFT = f'ios/{APP}/OfflineMap.swift'
PROJECT = f'ios/{APP}.xcodeproj/project.pbxproj'
SHARED = 'cloud/test/shared/slope.json'
LABELS = 'cloud/test/label-placement/sample.json'
#: A small app: one file for each path the hash covers, and docs and a web file it doesn't.
FILES = {
    SWIFT: 'let zoom = 1\n',
    f'ios/{APP}/Señal con espacio.swift': 'let bars = 4\n',
    f'ios/{APP}/Empty.swift': '',
    f'ios/{APP}LiveActivity/Widget.swift': 'let lines = 2\n',
    f'ios/{APP}Tests/MapTests.swift': 'let tests = 3\n',
    f'ios/{APP}UITests/FlowTests.swift': 'let flows = 15\n',
    f'ios/{APP}.xcodeproj/xcshareddata/xcschemes/{APP}.xcscheme': '<Scheme/>\n',
    PROJECT: '{"CURRENT_PROJECT_VERSION" = "8";"MARKETING_VERSION" = "1.0";};\n{"CURRENT_PROJECT_VERSION" = "8";};\n',
    'ios/HomeMap/native/layout.json': '{}\n',
    SHARED: '[1]\n',
    LABELS: '[2]\n',
    'ios/README.md': 'How to build it.\n',
    'ios/HomeMap/README.md': 'Where the map comes from.\n',
    'cloud/index.html': '<p>\n',
    'property.toml': '[area]\nbbox = [-82.8, 35.3, -82.7, 35.4]\n[deploy]\ngithub_repo = "example/map"\n',
}


def git(folder, *args, at=None):
    env = {**os.environ, 'GIT_AUTHOR_DATE': f'{at} +0000', 'GIT_COMMITTER_DATE': f'{at} +0000'} if at else None
    return subprocess.run(['git', '-C', str(folder), *args], capture_output=True, text=True, check=True, env=env).stdout.strip()


def configure(repo):
    for name, value in (('user.name', 'Test'), ('user.email', 'test@example.com'), ('commit.gpgsign', 'false')):
        git(repo, 'config', name, value)


class GreenTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='silva-green-test-')
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.remote, self.repo = self.base / 'origin.git', self.base / 'silva'
        git(self.base, 'init', '-q', '--bare', '-b', 'main', str(self.remote))
        git(self.base, 'init', '-q', '-b', 'main', str(self.repo))
        configure(self.repo)
        git(self.repo, 'remote', 'add', 'origin', str(self.remote))
        for path, text in FILES.items():
            self.write(path, text)
        self.first = self.commit()
        root = mock.patch.object(ios_green, 'ROOT', self.repo)
        root.start()
        self.addCleanup(root.stop)

    def write(self, path, text, repo=None):
        file = (repo or self.repo) / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    def commit(self, at=1_800_000_000, repo=None):
        git(repo or self.repo, 'add', '.')
        git(repo or self.repo, 'commit', '-q', '-m', 'change', at=at)
        return git(repo or self.repo, 'rev-parse', 'HEAD')

    def green(self, *args):
        """Run the command. Returns its exit status, what it printed, and what it said on stderr."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                status = ios_green.main(list(args))
            except SystemExit as stopped:  # argparse
                status = stopped.code
        return status, out.getvalue().strip(), err.getvalue().strip()

    def hash(self, *args):
        status, digest, err = self.green('hash', *args)
        self.assertEqual((status, err), (0, ''))
        return digest

    def recorded(self):
        """{hash: tested commit} on the remote."""
        lines = git(self.repo, 'ls-remote', 'origin', 'refs/green/ios/*').splitlines()
        return {ref.rsplit('/', 1)[1]: sha for sha, ref in (line.split('\t') for line in lines)}


class HashTest(GreenTest):
    def test_is_sha256_of_each_path_size_and_contents_in_path_order(self):
        # Worked out here from the plan's description, so a change to the format can't pass unnoticed.
        expected = hashlib.sha256()
        for path in sorted((path for path in FILES if not path.endswith('.md') and path not in ('cloud/index.html', 'property.toml')),
                           key=str.encode):
            data = FILES[path].replace('"CURRENT_PROJECT_VERSION" = "8";', '"CURRENT_PROJECT_VERSION" = "0";').encode()
            expected.update(path.encode() + b'\0' + str(len(data)).encode() + b'\0' + data + b'\0')
        self.assertEqual(self.hash(), expected.hexdigest()[:16])

    def test_head_and_its_sha_hash_the_same_and_an_old_commit_keeps_its_hash(self):
        before = self.hash()
        self.assertEqual(self.hash('--commit', self.first), before)
        self.write(SWIFT, 'let zoom = 2\n')
        self.commit()
        self.assertNotEqual(self.hash(), before)
        self.assertEqual(self.hash('--commit', self.first), before)

    def test_docs_the_web_app_and_the_build_number_do_not_change_it(self):
        before = self.hash()
        for path, text in (('ios/README.md', 'New.\n'), ('ios/HomeMap/README.md', 'New.\n'), (f'ios/{APP}/NOTES.md', 'New.\n'),
                           ('cloud/index.html', '<b>\n'), (PROJECT, FILES[PROJECT].replace('"8"', '"9"'))):
            self.write(path, text)
            self.commit()
            self.assertEqual(self.hash(), before, path)

    def test_every_input_changes_it(self):
        seen = {self.hash()}
        for path in (SWIFT, f'ios/{APP}LiveActivity/Widget.swift', f'ios/{APP}Tests/MapTests.swift', f'ios/{APP}UITests/FlowTests.swift',
                     f'ios/{APP}.xcodeproj/xcshareddata/xcschemes/{APP}.xcscheme', 'ios/HomeMap/native/layout.json', SHARED, LABELS):
            self.write(path, FILES[path] + '\n')
            self.commit()
            digest = self.hash()
            self.assertNotIn(digest, seen, path)
            seen.add(digest)
        self.write(PROJECT, FILES[PROJECT].replace('"1.0"', '"1.1"'))
        self.commit()
        self.assertNotIn(self.hash(), seen, 'only the build number is left out of the project file')

    def test_uncommitted_edits_to_inputs_stop_head_and_nothing_else(self):
        before = self.hash()
        self.write('ios/README.md', 'Edited.\n')
        self.write('ios/HomeMap/README.md', 'Edited.\n')
        self.write('cloud/index.html', 'Edited.\n')
        self.write(f'ios/{APP}/Untracked.swift', 'let new = 1\n')
        self.assertEqual(self.hash(), before, 'none of these is a tracked input')
        self.write(SHARED, '[9]\n')              # Edited
        self.write(LABELS, '[9]\n')
        git(self.repo, 'add', LABELS)            # Staged
        (self.repo / SWIFT).unlink()             # Deleted
        for command in ('hash', 'check'):
            status, out, err = self.green(command)
            self.assertEqual((status, out), (2, ''), command)
            for path in (SHARED, LABELS, SWIFT):
                self.assertIn(path, err)
            self.assertNotIn('README', err)
        self.assertEqual(self.hash('--allow-dirty'), before)
        self.assertEqual(self.hash('--commit', self.first), before, 'a named commit is read whatever is on disk')
        self.assertEqual(self.green('check', '--allow-dirty')[0], 1)

    def test_a_new_build_number_on_disk_is_not_an_edit(self):
        # Shipyard raises it in its own worktree, uncommitted, before it runs the tests.
        before = self.hash()
        raised = FILES[PROJECT].replace('"8"', '"9"')
        self.write(PROJECT, raised)
        self.assertEqual(self.hash(), before)
        self.write(PROJECT, raised.replace('"1.0"', '"1.1"'))
        status, out, err = self.green('hash')
        self.assertEqual((status, out), (2, ''), 'any other edit to the project still stops it')
        self.assertIn(PROJECT, err)
        (self.repo / PROJECT).unlink()
        self.assertEqual(self.green('hash')[0], 2)

    def test_a_folder_that_moved_stops_it_instead_of_dropping_out(self):
        git(self.repo, 'mv', f'ios/{APP}', 'ios/Renamed')
        self.commit()
        status, out, err = self.green('hash')
        self.assertEqual((status, out), (2, ''))
        self.assertIn(f'ios/{APP}/', err)


class RecordTest(GreenTest):
    def commits(self, count, repo=None):
        """That many commits, a minute apart, each with its own hash."""
        made = []
        for number in range(count):
            self.write(SWIFT, f'let zoom = {number + 100}\n', repo)
            made.append(self.commit(1_800_000_060 + 60 * number, repo))
        return made

    def test_check_says_yes_only_once_recorded(self):
        digest = self.hash()
        status, out, err = self.green('check')
        self.assertEqual((status, out), (1, ''))
        self.assertIn(digest, err)
        self.assertEqual(self.green('record', '--commit', 'HEAD')[0], 0)
        self.assertEqual(self.recorded(), {digest: self.first}, 'the ref points at the full commit')
        self.assertEqual(self.green('check'), (0, f'{digest} {self.first}', ''))
        # A later commit with the same iOS inputs is green too, and says which commit was tested.
        self.write(PROJECT, FILES[PROJECT].replace('"8"', '"9"'))
        later = self.commit()
        self.assertEqual(self.green('check'), (0, f'{digest} {self.first}', ''))
        self.assertEqual(self.green('record', '--commit', later)[0], 0)
        self.assertEqual(self.recorded(), {digest: later}, 'recording again moves the ref')

    def test_a_git_or_network_error_is_not_a_missing_record(self):
        for args in (('check', '--remote', str(self.base / 'gone.git')), ('check', '--commit', 'no-such-commit'),
                     ('hash', '--commit', 'no-such-commit'), ('record', '--commit', self.first, '--remote', str(self.base / 'gone.git'))):
            status, out, err = self.green(*args)
            self.assertEqual((status, out), (2, ''), args)
            self.assertTrue(err, args)

    def test_recording_reads_the_commit_and_ignores_uncommitted_edits(self):
        digest = self.hash()
        self.write(SWIFT, 'let zoom = 9\n')
        self.assertEqual(self.green('record', '--commit', self.first), (0, f'{digest} {self.first}', ''))

    def test_keeps_the_newest_ten_and_deletes_older_ones(self):
        *before, last = made = self.commits(12)
        git(self.repo, 'push', '-q', 'origin', *(f'{sha}:refs/green/ios/{number:016x}' for number, sha in enumerate(before)))
        self.assertEqual(self.green('record', '--commit', last)[0], 0)
        self.assertEqual(set(self.recorded().values()), set(made[-10:]))

    def test_newest_goes_by_commit_date_and_the_one_just_recorded_stays(self):
        made = self.commits(4)
        for sha in reversed(made):
            self.assertEqual(self.green('record', '--commit', sha, '--keep', '2')[0], 0)
        # The two newest, and the oldest, which was recorded last; the second went when it did.
        self.assertEqual(set(self.recorded().values()), {made[0], made[2], made[3]})
        self.assertEqual(self.green('record', '--commit', made[3], '--keep', '0')[0], 2)

    def test_reads_another_macs_records_and_leaves_no_refs_behind(self):
        other = self.base / 'other'
        git(self.repo, 'push', '-q', 'origin', 'main')
        git(self.base, 'clone', '-q', str(self.remote), str(other))
        configure(other)
        made = self.commits(3, other)
        for number, sha in enumerate(made):
            git(other, 'push', '-q', 'origin', f'{sha}:refs/green/ios/{number:016x}')
        # A ref that isn't a commit has no date, so it's neither counted nor deleted.
        blob = git(other, 'rev-parse', f'HEAD:{SWIFT}')
        git(other, 'push', '-q', 'origin', f'{blob}:refs/green/ios/{99:016x}')
        self.assertEqual(self.green('record', '--commit', self.first, '--keep', '2')[0], 0)
        self.assertEqual(set(self.recorded().values()), {self.first, *made[1:], blob})
        self.assertEqual(git(self.repo, 'for-each-ref', 'refs/remotes/green-prune', 'refs/green'), '')

    def test_a_record_that_could_not_be_pruned_still_counts(self):
        with mock.patch.object(ios_green, 'prune', side_effect=ios_green.Stop('git push failed: offline')):
            status, out, err = self.green('record', '--commit', self.first)
        self.assertEqual((status, out), (0, f'{self.hash()} {self.first}'))
        self.assertIn('offline', err)


class StatusTest(GreenTest):
    def post(self, answer, *args):
        """Run `status` with a stand-in for gh, which answers or raises. Returns the result and the command gh was given."""
        asked, real = [], subprocess.run

        def run(command, **options):
            if command[0] != 'gh':
                return real(command, **options)
            asked.append(command)
            if isinstance(answer, Exception):
                raise answer
            return subprocess.CompletedProcess(command, answer, '', 'HTTP 502' if answer else '')
        with mock.patch.object(ios_green.subprocess, 'run', run):
            result = self.green('status', *args)
        self.assertEqual(len(asked), 1)
        return result, asked[0]

    def test_posts_to_the_commit_in_the_property_files_repository(self):
        result, command = self.post(0, '--state', 'failure', '--description', 'x' * 200)
        self.assertEqual(result, (0, '', ''))
        self.assertEqual(command, ['gh', 'api', f'repos/example/map/statuses/{self.first}', '-f', 'state=failure',
                                   '-f', 'context=silva/ios-native-full', '-f', f"description={'x' * 140}"])

    def test_without_gh_or_offline_it_only_warns(self):
        for answer in (FileNotFoundError('no gh'), subprocess.TimeoutExpired('gh', 60), 1):
            (status, out, err), _ = self.post(answer, '--commit', self.first, '--state', 'success', '--description', 'passed')
            self.assertEqual((status, out), (0, ''), answer)
            self.assertIn('WARNING', err)


if __name__ == '__main__':
    unittest.main()
