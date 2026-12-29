"""scripts/ios_green_watcher.py: when it tests, what it records, and what counts as a failure. Git, the tests and GitHub are stand-ins."""
import contextlib
import io
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest import mock

import ios_green_watcher as watcher

SHA, HASH = 'a' * 40, '0123456789abcdef'


class WatcherTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, value in (('RESULTS', Path(folder.name)), ('STATE', Path(folder.name) / 'state.json'), ('LOCK', Path(folder.name) / 'lock')):
            patch = mock.patch.object(watcher, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        #: What each command answers: its exit status and what it prints. A detached HEAD, a new hash, and tests that pass.
        self.answers = {'symbolic-ref': (1, ''), 'rev-parse': (0, SHA), 'hash': (0, HASH), 'check': (1, 'No green record'),
                        'extended': (0, 'extended: 1 of 1 passed in 900s. Logs: /logs/today')}

    def tick(self, **changed):
        """Run once. Returns the exit status and the commands it ran, by name."""
        answers, ran = {**self.answers, **{name.replace('_', '-'): value for name, value in changed.items()}}, []

        def run(command, **options):
            name = command[1] if command[0] == 'git' else command[2]
            ran.append(name if name != 'status' else f"status {command[command.index('--state') + 1]}")
            status, said = answers.get(name, (0, ''))
            return subprocess.CompletedProcess(command, status, said + '\n')
        with mock.patch.object(watcher.subprocess, 'run', run), contextlib.redirect_stdout(io.StringIO()):
            return watcher.main(), ran

    def test_new_sources_are_tested_and_recorded(self):
        status, ran = self.tick()
        self.assertEqual((status, ran[-3:]), (0, ['extended', 'record', 'status success']))
        state = watcher.last()
        self.assertEqual((state['commit'], state['hash'], state['state'], state['log']), (SHA, HASH, 'passed', '/logs/today'))

    def test_sources_that_already_passed_are_left_alone(self):
        self.assertNotIn('extended', self.tick(check=(0, f'{HASH} {SHA}'))[1])
        self.assertEqual(watcher.last(), {})

    def test_a_failure_is_kept_and_not_repeated_until_main_moves(self):
        self.assertEqual(self.tick(extended=(1, 'FAIL native_full Logs: /logs/bad'))[1][-1], 'status failure')
        self.assertEqual((watcher.last()['state'], watcher.last()['log']), ('failed', '/logs/bad'))
        self.assertNotIn('extended', self.tick()[1])
        self.assertIn('extended', self.tick(rev_parse=(0, 'b' * 40))[1])
        self.assertEqual(watcher.last()['state'], 'passed')

    def test_trouble_reaching_github_is_not_a_failure(self):
        for trouble in ({'fetch': (128, 'offline')}, {'check': (2, 'offline')}):
            status, ran = self.tick(**trouble)
            self.assertEqual(status, 0)
            self.assertNotIn('extended', ran)
            self.assertEqual(watcher.last(), {})

    def test_a_pass_that_was_not_pushed_is_pushed_later_without_testing_again(self):
        self.assertEqual(self.tick(record=(2, 'offline'))[1][-1], 'record')
        status, ran = self.tick()
        self.assertEqual(ran[-2:], ['record', 'status success'])
        self.assertNotIn('extended', ran)

    def test_it_never_moves_a_worktree_that_is_on_a_branch(self):
        self.assertEqual(self.tick(symbolic_ref=(0, 'refs/heads/main')), (2, ['symbolic-ref']))

    def test_a_second_run_steps_aside(self):
        with watcher.LOCK.open('w') as lock:
            watcher.fcntl.flock(lock, watcher.fcntl.LOCK_EX)
            self.assertEqual(self.tick(), (0, []))

    def test_the_launchd_job_runs_this_script_and_can_find_gh_and_node(self):
        [template] = (watcher.ROOT / 'scripts/launchd').glob('*.template')
        job = plistlib.loads(template.read_text().replace('__WORKTREE__', '/tree').replace('__HOME__', '/home').replace('__LABEL__', 'org.example.ios-green').encode())
        self.assertEqual(job['ProgramArguments'], ['/tree/.venv/bin/python', '/tree/scripts/ios_green_watcher.py'])
        self.assertEqual((job['StartInterval'], job['WorkingDirectory']), (300, '/tree'))
        self.assertIn('/home/.local/bin', job['EnvironmentVariables']['PATH'].split(':'))
        self.assertEqual(job['Label'], 'org.example.ios-green')


if __name__ == '__main__':
    unittest.main()
