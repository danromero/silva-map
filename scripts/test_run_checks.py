from pathlib import Path
from unittest import mock
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest

import run_checks
import test_ios


class UnlistedChecksTest(unittest.TestCase):
    def test_every_check_file_is_in_a_suite(self):
        self.assertEqual(run_checks.unlisted_checks(), [])

    def test_a_new_check_file_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            scripts = Path(folder)
            for name in ('test_saved_routes.py', 'test_ios.py', 'test_new.py', 'check_new.cjs', 'helper.py'):
                (scripts / name).touch()
            self.assertEqual(run_checks.unlisted_checks(scripts), ['check_new', 'test_new'])


class ChangedSelectionTest(unittest.TestCase):
    def test_docs_need_no_checks(self):
        self.assertEqual(run_checks.checks_for_paths(['docs/web-app-status.md', 'AGENTS.md']), set())

    def test_the_hosted_client_runs_only_the_hosted_checks(self):
        self.assertEqual(run_checks.checks_for_paths(['cloud/src/client/main.ts']), set(run_checks.HOSTED))

    def test_a_changed_check_runs_itself(self):
        self.assertEqual(run_checks.checks_for_paths(['scripts/test_zone_sheets.py']), {'test_zone_sheets', 'test_zone_sheets_land'})

    def test_changes_add_up(self):
        wanted = run_checks.checks_for_paths(['cloud/index.html', 'scripts/map_edit_worker.py'])
        self.assertEqual(wanted, {*run_checks.HOSTED, 'test_map_edit_worker', 'test_nightly_build'})

    def test_an_unknown_path_asks_for_everything(self):
        self.assertIsNone(run_checks.checks_for_paths(['docs/x.md', 'requirements.txt']))

    def test_map_data_and_styles_run_the_package_and_map_checks_not_all_of_core(self):
        self.assertEqual(run_checks.checks_for_paths(['data/map-current.json']), run_checks.with_land(run_checks.MAP_DATA))
        self.assertIn('test_web_map_style_land', run_checks.checks_for_paths(['styles/mobile-map.json']))
        self.assertEqual(run_checks.checks_for_paths(['scripts/build_ios_map.py']), run_checks.with_land(run_checks.PACKAGE))
        self.assertIn('check_hosted_map', run_checks.checks_for_paths(['ios/HomeMap/native/layout.json']))

    def test_app_code_compiles_and_runs_the_native_tests(self):
        self.assertIn('native_recording', run_checks.checks_for_paths(['ios/Silva/OfflineMap.swift']))
        self.assertEqual(run_checks.checks_for_paths(['ios/Silva/LabelPlanner.swift']), {'native_recording', 'cloud_unit'})

    def test_docs_under_ios_need_no_native_tests(self):
        self.assertEqual(run_checks.checks_for_paths(['ios/README.md', 'ios/HomeMap/README.md']), set())
        self.assertFalse(run_checks.native_changed(['ios/README.md']))
        self.assertFalse(run_checks.native_changed(['ios/HomeMap/native/layout.json', 'ios/HomeMap/native/names.json']))
        self.assertTrue(run_checks.native_changed(['ios/README.md', 'ios/Silva/OfflineMap.swift']))

    def test_illustration_builds_and_a_worktrees_links_need_nothing(self):
        self.assertEqual(run_checks.checks_for_paths(['artwork/illustrated-builds/v0036-x/a.png', '.venv', 'cloud/node_modules']), set())

    def test_the_desktop_maps_checks_are_extended_but_its_changes_still_call_for_them(self):
        suites = {check.name: check.suite for check in run_checks.ALL_CHECKS}
        for name in run_checks.DESKTOP:
            self.assertEqual(suites[name], 'extended', name)
        self.assertEqual(suites['check_trail_import'], 'extended')
        self.assertEqual(run_checks.checks_for_paths(['review-map/app.js']), set(run_checks.DESKTOP))
        # Out of core since November 11, but a change to the publishing it shares with the hosted map still runs it.
        self.assertIn('check_trail_import', run_checks.checks_for_paths(['scripts/output_jobs.py']))

    def test_the_quick_pass_guards_what_the_owner_cant_recreate_and_leaves_the_slow_checks_to_the_background(self):
        by_name = {check.name: check for check in run_checks.ALL_CHECKS}
        for name in run_checks.QUICK:
            self.assertIn(name, by_name)
        for name in ('test_map_versions', 'test_label_layout', 'test_saved_routes', 'test_route_sync', 'test_app_database', 'test_map_edit_worker'):
            self.assertIn(name, run_checks.QUICK)
        for name in ('check_trail_import', 'check_hosted_map', 'test_export_pdf'):
            self.assertNotIn(name, run_checks.QUICK)
        # The smoke run is check_hosted_map with two features, and only the quick pass runs it.
        smoke = by_name['hosted_smoke']
        self.assertEqual((smoke.suite, smoke.args, dict(smoke.env)), ('quick', ('scripts/check_hosted_map.cjs',), {'HOSTED_MAP_ONLY': 'map,layers'}))

    def test_a_slow_check_has_room_and_the_scenery_has_its_checks(self):
        self.assertGreater(run_checks.LIMITS['check_trail_import'], 240 * 1.5)
        self.assertEqual(run_checks.checks_for_paths(['scripts/scenery.py', 'styles/scenery.json']), {*run_checks.with_land(run_checks.PACKAGE), 'check_hosted_map', 'test_scenery_places_land'})

    def test_every_named_check_exists(self):
        names = {check.name for check in run_checks.ALL_CHECKS}
        for _, checks in run_checks.RELATED:
            self.assertLessEqual(set(checks), names)


class PublicSelectionTest(unittest.TestCase):
    """The checks a copy of this repository with only the sample property runs."""

    def test_public_leaves_out_this_propertys_land_browsers_and_xcode(self):
        public = {check.name for check in run_checks.ALL_CHECKS if run_checks.public_check(check)}
        self.assertFalse([name for name in public if name.endswith('_land') or name.startswith(('check_', 'native_'))])
        quick = {check.name for check in run_checks.ALL_CHECKS if check.name in run_checks.QUICK and check.kind == 'python'}
        self.assertLessEqual(quick, public)
        self.assertTrue((run_checks.ROOT / run_checks.SAMPLE_PROPERTY / 'property.toml').exists())

    def test_the_privacy_gate_reads_the_checkout_in_the_quick_pass_and_never_in_public(self):
        gate = next(check for check in run_checks.ALL_CHECKS if check.name == 'privacy_gate')
        self.assertIn('privacy_gate', run_checks.QUICK)
        self.assertEqual(run_checks.ALL_CHECKS[0], gate)  # First, so a leak stops the pass at once.
        self.assertFalse(run_checks.public_check(gate))
        command, folder = run_checks.command_for(gate, Path('/tmp/copy'), {})
        self.assertEqual((command[-1], folder), ('--enforce', run_checks.ROOT))
        # Only the private repository has the list of what's private.
        self.assertEqual(run_checks.in_this_repository(gate), (run_checks.ROOT / 'publish/public-paths.txt').exists())

    def test_a_check_whose_script_is_not_here_is_left_out(self):
        self.assertTrue(run_checks.in_this_repository(run_checks.unit('test_run_checks', 'core')))
        self.assertFalse(run_checks.in_this_repository(run_checks.unit('test_not_here_land', 'core')))
        self.assertFalse(run_checks.in_this_repository(run_checks.browser('check_not_here', 'core')))

    def test_a_check_brings_the_part_about_this_propertys_land(self):
        self.assertEqual(run_checks.with_land({'test_map_versions', 'cloud_unit'}), {'test_map_versions', 'test_map_versions_land', 'cloud_unit'})


class FailureOutputTest(unittest.TestCase):
    def test_pulls_out_the_error_lines(self):
        log = 'starting\nAssertionError: 3 is not 4\nall fine\nTimeoutError: waited\n'
        self.assertEqual(run_checks.first_error(log), ['AssertionError: 3 is not 4', 'TimeoutError: waited'])

    def test_keeps_it_short(self):
        self.assertEqual(len(run_checks.first_error('Error\n' * 50)), 6)


@unittest.skipUnless(run_checks.find_node(), 'Node is missing')
class BrowserChoiceTest(unittest.TestCase):
    """scripts/chrome.cjs picks the browser, by which files exist."""

    def pick(self, platform, *existing, env=None):
        code = ("const { findChrome } = require(process.argv[1]), [platform, env, existing] = JSON.parse(process.argv[2]);"
                "console.log(JSON.stringify(findChrome({ platform, env, exists: (path) => existing.includes(path), bundled: () => '/own/chromium' })));")
        done = subprocess.run([run_checks.find_node(), '-e', code, str(run_checks.ROOT / 'scripts/chrome.cjs'),
                               json.dumps([platform, env or {}, existing])], capture_output=True, text=True, check=True)
        return json.loads(done.stdout)

    def test_installed_chrome_wins(self):
        self.assertEqual(self.pick('darwin', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/own/chromium'), {'channel': 'chrome'})
        self.assertEqual(self.pick('linux', '/opt/google/chrome/chrome', '/opt/pw-browsers/chromium'), {'channel': 'chrome'})

    def test_without_chrome_playwrights_chromium_is_used(self):
        self.assertEqual(self.pick('linux', '/opt/pw-browsers/chromium', '/own/chromium'), {'executablePath': '/opt/pw-browsers/chromium'})
        self.assertEqual(self.pick('linux', '/else/chromium', env={'PLAYWRIGHT_BROWSERS_PATH': '/else'}), {'executablePath': '/else/chromium'})
        self.assertEqual(self.pick('darwin', '/own/chromium'), {'executablePath': '/own/chromium'})

    def test_with_neither_the_run_stops_and_says_so(self):
        self.assertIsNone(self.pick('linux'))
        check = run_checks.Check('x', 'core', ('web',), 'browser')
        with mock.patch.object(run_checks, 'browser_found', lambda *_: False), \
                mock.patch.object(run_checks, 'playwright_path', lambda *_: '/packages'):
            problems, _ = run_checks.missing_tools([check])
        self.assertTrue(any('No browser' in problem for problem in problems), problems)

    def test_every_browser_check_launches_through_it(self):
        for path in (run_checks.ROOT / 'scripts').glob('check_*.cjs'):
            source = path.read_text()
            self.assertNotIn("channel:", source, path.name)
            if 'chromium.launch' in source:
                self.assertIn('...chrome()', source, path.name)


class StuckCheckTest(unittest.TestCase):
    def test_browser_checks_get_longer_where_the_processor_draws(self):
        page = run_checks.Check('check_hosted_saves', 'core', ('web',), 'browser')
        types = run_checks.Check('cloud_types', 'core', ('web',), 'node')
        with mock.patch.object(run_checks, 'SOFTWARE_DRAWING', False):
            self.assertEqual((run_checks.usual_limit(page), run_checks.usual_limit(types)), (60, 60))
        with mock.patch.object(run_checks, 'SOFTWARE_DRAWING', True):
            self.assertEqual((run_checks.usual_limit(page), run_checks.usual_limit(types)), (180, 60))

    def test_a_stuck_check_is_stopped_with_its_children(self):
        with tempfile.TemporaryDirectory() as folder:
            check = run_checks.Check('stuck', 'core', ('web',), 'python', ('x',))
            script = Path(folder) / 'hang.py'
            script.write_text('import subprocess,time\nsubprocess.Popen(["sleep","60"])\ntime.sleep(60)\n')
            original = run_checks.command_for
            run_checks.command_for = lambda *_: ([str(run_checks.PYTHON), str(script)], Path(folder))
            try:
                result = run_checks.run_check(check, Path(folder), {**__import__('os').environ}, Path(folder), limit=1)
            finally:
                run_checks.command_for = original
            self.assertEqual(result['status'], 'timed out')
            self.assertLess(result['seconds'], 15)


class PoolSimulatorTest(unittest.TestCase):
    """Native checks borrow from the shared simulator pool. A stand-in for garden.py plays the line."""

    def test_the_wait_in_line_is_outside_the_time_limit_and_a_failed_check_gives_the_simulator_back(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            garden = folder / 'garden.py'
            garden.write_text('import sys, time, pathlib\n'
                              'if sys.argv[1] == "checkout":\n    time.sleep(1.5)\n    print("POOL-UDID")\n'
                              'else:\n    pathlib.Path(__file__).with_name("released").write_text(sys.argv[2])\n')
            script = folder / 'native.py'
            script.write_text('import os, sys\nsys.exit(3 if os.environ["GARDEN_SIM_UDID"] == "POOL-UDID" else 4)\n')
            check = run_checks.Check('native_x', 'core', ('iphone',), 'native')
            outside = {name: value for name, value in os.environ.items()
                       if name not in ('GARDEN_SIM_UDID', 'SILVA_NATIVE_LOCK_HELD')}
            with mock.patch.dict(os.environ, {**outside, 'SILVA_LOCK_DIR': str(folder)}, clear=True), \
                    mock.patch.object(test_ios, 'GARDEN', garden), \
                    mock.patch.object(run_checks, 'command_for', lambda *_: ([str(run_checks.PYTHON), str(script)], folder)):
                result = run_checks.run_check(check, folder, dict(os.environ), folder, limit=1)
            self.assertEqual(result['status'], 3)
            self.assertEqual((folder / 'released').read_text(), 'POOL-UDID')

    def test_a_run_inside_garden_run_uses_its_simulator_and_leaves_it_held(self):
        with mock.patch.dict(os.environ, {'GARDEN_SIM_UDID': 'THEIRS'}), \
                mock.patch.object(test_ios.subprocess, 'run') as ran:
            with test_ios.pool_simulator('x') as udid:
                self.assertEqual(udid, 'THEIRS')
        ran.assert_not_called()


class NativeRunTest(unittest.TestCase):
    """The full native run in scripts/test_ios.py: what each theme runs, where, and what it writes. No simulator and no Xcode."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.started, self.garden = [], []
        # The app's ID is property.toml's, which a copy with only the sample property has none of.
        ids = mock.patch.object(test_ios, 'app_id', lambda: 'com.example.map.dev')
        ids.start()
        self.addCleanup(ids.stop)

    def flows(self, second, fails=()):
        """run_flows with stand-ins: `second` is what checking out another simulator answers, `fails` the themes that fail."""
        test = self

        class Flows:
            def __init__(self, device, theme, selection, plan, work):
                self.theme, self.result = theme, work / f'{theme}.xcresult'
                test.started.append((theme, device))

            def passed(self):
                test.started.append(f'{self.theme} waited for')
                return self.theme not in fails

            def end(self):
                test.started.append(f'{self.theme} ended')

        def answer(command, **options):
            test.garden.append(command[2:])
            status = second if command[2] == 'checkout' else 0
            return test_ios.subprocess.CompletedProcess(command, status, 'SECOND\n' if not status else '')
        with mock.patch.object(test_ios, 'Flows', Flows), mock.patch.object(test_ios, 'settle'), mock.patch.object(test_ios, 'run'), \
                mock.patch.object(test_ios.subprocess, 'run', answer), contextlib.redirect_stdout(io.StringIO()) as said:
            try:
                return test_ios.run_flows('FIRST', {'light': [], 'dark': []}, None, self.folder)[0], said.getvalue()
            except RuntimeError as error:
                return str(error), said.getvalue()

    def test_dark_repeats_only_the_screens_and_all_dark_everything(self):
        everything = ['-only-testing:SilvaUITests']
        self.assertEqual(test_ios.ui_selection('light'), everything)
        self.assertEqual(test_ios.ui_selection('dark'), [
            f'-only-testing:SilvaUITests/{name}' for name in test_ios.DARK_UI_TESTS
            if (run_checks.ROOT / f"ios/SilvaUITests/{name.split('/')[0]}.swift").exists()])
        self.assertEqual(len(test_ios.DARK_UI_TESTS), 3)
        self.assertEqual(test_ios.ui_selection('dark', all_dark=True), everything)

    def test_a_renamed_dark_flow_stops_the_run(self):
        (self.folder / 'HikeFlowTests.swift').write_text('func testSomethingElse() {}')
        with self.assertRaisesRegex(SystemExit, 'testRecordPauseWaypointSaveAndRelaunch'):
            test_ios.ui_selection('dark', folder=self.folder)

    def test_a_free_second_simulator_runs_dark_beside_light_and_is_given_back(self):
        how, _ = self.flows(second=0)
        self.assertEqual(how, 'parallel')
        self.assertEqual(self.started[:3], [('light', 'FIRST'), ('dark', 'SECOND'), 'light waited for'])
        self.assertIn('--no-wait', self.garden[0])
        self.assertEqual(self.garden[-1], ['release', 'SECOND'])

    def test_with_the_pool_busy_dark_follows_light_on_the_same_simulator(self):
        how, said = self.flows(second=test_ios.POOL_BUSY)
        self.assertEqual(how, 'sequential')
        self.assertEqual(self.started[:3], [('light', 'FIRST'), 'light waited for', ('dark', 'FIRST')])
        self.assertIn('Second simulator busy; running light then dark sequentially.', said)
        self.assertEqual([command[0] for command in self.garden], ['checkout'], 'nothing to give back')

    def test_either_theme_failing_fails_the_run_and_gives_the_simulator_back(self):
        for theme in ('light', 'dark'):
            self.started, self.garden = [], []
            self.assertIn('UI flows failed', self.flows(second=0, fails=(theme,))[0])
            self.assertIn('dark waited for', self.started, 'both are waited for, so one run says everything that failed')
            self.assertEqual(self.started[-2:], ['light ended', 'dark ended'])
            self.assertEqual(self.garden[-1], ['release', 'SECOND'])
        self.started = []
        self.assertIn('UI flows failed', self.flows(second=test_ios.POOL_BUSY, fails=('light',))[0])
        self.assertNotIn(('dark', 'FIRST'), self.started)

    def test_no_reports_writes_none(self):
        for args, written in (([], True), (['--no-reports'], False)):
            with mock.patch.object(test_ios, 'new_folder', return_value=('stamp', self.folder)), \
                    mock.patch.object(test_ios, 'refuse_files_outside_project'), mock.patch.object(test_ios, 'build', return_value=([], None)), mock.patch.object(test_ios, 'run'), \
                    mock.patch.object(test_ios, 'run_flows', return_value=('parallel', {})), \
                    mock.patch.object(test_ios, 'write_reports') as reports, \
                    mock.patch.object(test_ios, 'pool_simulator', lambda purpose: contextlib.nullcontext('FIRST')), \
                    mock.patch.object(test_ios.native_lock, 'held', lambda name: contextlib.nullcontext()), \
                    mock.patch.object(test_ios.sys, 'argv', ['test_ios.py', *args]), \
                    contextlib.redirect_stdout(io.StringIO()) as said:
                test_ios.main()
            self.assertEqual(reports.called, written, args)
            self.assertRegex(said.getvalue(), r'flows passed \(parallel, \d+s\)\.')


if __name__ == '__main__':
    unittest.main()
