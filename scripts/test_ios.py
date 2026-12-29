"""Build/test on a simulator borrowed from the shared pool. Only Silva's own app (Silva Dev) is reset there.

The full run: every unit test, then the UI flows, all of them in light and DARK_UI_TESTS in dark, side by side when the pool has a
second iPhone free and one after the other when it doesn't."""
from pathlib import Path
import argparse
import contextlib
import datetime
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

import native_lock
import property_config

ROOT = Path(__file__).resolve().parents[1]
TEMP = ROOT / 'tmp/ios-qa'
OUT = ROOT / 'reports/ui/ios'
DERIVED = ROOT / 'DerivedData.noindex/tests'
#: bp's shared simulator pool (the xcode-garden skill). Silva has no simulator of its own and never creates one.
GARDEN = ROOT / '.claude/skills/xcode-garden/garden.py'
#: Unit test classes core leaves out, and why. Every other class in ios/SilvaTests runs in core, so a new one can't be missed.
NOT_CORE = {'LayoutTests': 'Screenshots of every layout, for the full run. Only its check against the hosted map is core.'}
CORE_METHODS = ['LayoutTests/testPlacesNamesLikeTheHostedMap']
#: The UI flows dark mode repeats, by Dan's decision on December 6: the three that see every main screen, the labels zoomed in and the
#: slope card. What a flow does is the same in either, so light mode runs all of them. --all-dark runs all of them in both.
DARK_UI_TESTS = ('HikeFlowTests/testRecordPauseWaypointSaveAndRelaunch',
                 'HikeFlowTests/testTypeAtDefaultSizeKeepsLabelsReadableWhenZoomedIn',
                 'TractorSlopeFlowLandTests/testCheckSlopeReadsASteepBank')
#: garden.py's exit status for --no-wait with every simulator taken.
POOL_BUSY = 75
#: The folders scripts/generate_ios_project.py builds into the project.
SOURCE_FOLDERS = ('Silva', 'SilvaTests', 'SilvaUITests', 'SilvaLiveActivity')


def app_id():
    """These runs build Debug, which is the separate dev app. Read when a run starts, so this loads in a repository without a pack."""
    return property_config.load(ROOT).ios.bundle_id + '.dev'


def test_classes(folder=ROOT / 'ios/SilvaTests'):
    pattern = re.compile(r'^(?:@MainActor\s+)?(?:final\s+)?class\s+(\w+)\s*:\s*XCTestCase\b', re.M)
    return sorted({name for path in folder.glob('*.swift') for name in pattern.findall(path.read_text())})


def core_selection(folder=ROOT / 'ios/SilvaTests'):
    """Found, not listed by hand: on November 10 the audit found a new class would silently never run in core."""
    classes = test_classes(folder)
    stale = sorted(set(NOT_CORE) - set(classes))
    if stale:
        raise SystemExit(f"NOT_CORE names {', '.join(stale)}, which no longer exist in {folder}.")
    return [f'-only-testing:SilvaTests/{name}' for name in classes if name not in NOT_CORE] + \
           [f'-only-testing:SilvaTests/{method}' for method in CORE_METHODS]


def ui_selection(theme, all_dark=False, folder=ROOT / 'ios/SilvaUITests'):
    """What to run in a theme. Refuses a DARK_UI_TESTS entry that no longer exists: xcodebuild would run nothing and pass. The
    classes ending in LandTests test one property's own land, so a repository without them runs the rest."""
    source = {path.stem: path.read_text() for path in folder.glob('*.swift')}
    dark = [name for name in DARK_UI_TESTS if name.split('/')[0] in source or not name.split('/')[0].endswith('LandTests')]
    gone = [name for name in dark if f"func {name.split('/')[1]}(" not in source.get(name.split('/')[0], '')]
    if gone:
        raise SystemExit(f"DARK_UI_TESTS names {', '.join(gone)}, which no longer exist in {folder}.")
    if theme == 'light' or all_dark:
        return ['-only-testing:SilvaUITests']
    return [f'-only-testing:SilvaUITests/{name}' for name in dark]


def refuse_files_outside_project(ios=ROOT / 'ios'):
    """A Swift file the project doesn't list is never built, so its tests never run and nothing says so."""
    file = ios / 'Silva.xcodeproj/project.pbxproj'
    if not file.exists():
        raise SystemExit('No Xcode project yet. Run .venv/bin/python scripts/generate_ios_project.py.')
    project = file.read_text()
    missing = [f'{folder}/{path.name}' for folder in SOURCE_FOLDERS for path in sorted((ios / folder).glob('*.swift'))
               if f'path = "{folder}/{path.name}"' not in project]
    if missing:
        raise SystemExit(f"Not in the Xcode project, so never built: {', '.join(missing)}. "
                         'Run .venv/bin/python scripts/generate_ios_project.py.')


def run(args, log=None, check=True):
    if log:
        with log.open('w') as output:
            result = subprocess.run(args, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT)
    else:
        result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    if check and result.returncode:
        if log:
            print(log.read_text()[-6000:], file=sys.stderr)
        else:
            print(result.stderr, file=sys.stderr)
        raise RuntimeError(f'Failed: {args[0]} ({result.returncode})')
    return result


@contextlib.contextmanager
def pool_simulator(purpose):
    """A pool iPhone's UDID for one run: GARDEN_SIM_UDID when the caller already holds one (garden.py run), else one
    checked out here, waiting in line while all are busy, and given back however the run ends."""
    held = os.environ.get('GARDEN_SIM_UDID')
    if held:
        yield held
        return
    # Not while another run still has the build folder, so a shared simulator isn't held just to wait for it.
    with native_lock.held('DerivedData'):
        pass
    garden = ['/usr/bin/python3', str(GARDEN)]
    udid = subprocess.run([*garden, 'checkout', '--project', 'Silva', '--purpose', purpose], cwd=ROOT,
                          stdout=subprocess.PIPE, text=True, check=True).stdout.strip()
    try:
        yield udid
    finally:
        subprocess.run([*garden, 'release', udid], cwd=ROOT)


@contextlib.contextmanager
def second_simulator(purpose):
    """Another pool iPhone when one is free now, else None. Never waits: this run already holds one that others may want."""
    garden = ['/usr/bin/python3', str(GARDEN)]
    taken = subprocess.run([*garden, 'checkout', '--no-wait', '--project', 'Silva', '--purpose', purpose], cwd=ROOT,
                           stdout=subprocess.PIPE, text=True)
    if taken.returncode == POOL_BUSY:
        print('Second simulator busy; running light then dark sequentially.', flush=True)
        yield None
        return
    taken.check_returncode()
    udid = taken.stdout.strip()
    try:
        yield udid
    finally:
        run(['xcrun', 'simctl', 'uninstall', udid, app_id()], check=False)
        subprocess.run([*garden, 'release', udid], cwd=ROOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--core', action='store_true', help='Only recording, storage and sync tests, writing nothing to reports/.')
    parser.add_argument('--no-reports', action='store_true', help='The full run, writing nothing to reports/.')
    parser.add_argument('--all-dark', action='store_true', help='Every UI flow in dark mode too, not only DARK_UI_TESTS.')
    args = parser.parse_args()
    refuse_files_outside_project()
    selection = core_selection()
    flows = {theme: ui_selection(theme, args.all_dark) for theme in ('light', 'dark')}
    with pool_simulator('native core tests' if args.core else 'native tests, light and dark') as device:
        with native_lock.held('DerivedData'):  # One run at a time in DerivedData.noindex/tests, across worktrees.
            try:
                if args.core:
                    core_check(device, selection)
                else:
                    full_check(device, flows, reports=not args.no_reports)
            finally:
                # However the run ended: a recording left going would have iOS open Silva Dev at every boot of this
                # shared simulator.
                run(['xcrun', 'simctl', 'uninstall', device, app_id()], check=False)


def new_folder():
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    work = TEMP / stamp
    work.mkdir(parents=True)
    return stamp, work


def settle(device):
    """Another project may have had this simulator last, so set what these tests need."""
    run(['xcrun', 'simctl', 'bootstatus', device, '-b'])
    run(['xcrun', 'simctl', 'ui', device, 'appearance', 'light'])
    run(['xcrun', 'simctl', 'status_bar', device, 'clear'])
    run(['xcrun', 'simctl', 'location', device, 'clear'])
    run(['xcrun', 'simctl', 'terminate', device, app_id()], check=False)
    run(['xcrun', 'simctl', 'uninstall', device, app_id()], check=False)


def build(device, work):
    """Build the app and its tests. Returns the xcodebuild command the unit tests share, and what the UI flows run from."""
    settle(device)
    base = ['xcodebuild', '-project', 'ios/Silva.xcodeproj', '-scheme', 'Silva',
            '-configuration', 'Debug', '-destination', f'platform=iOS Simulator,id={device}',
            '-derivedDataPath', str(DERIVED), '-parallel-testing-enabled', 'NO', 'CODE_SIGNING_ALLOWED=NO']
    products = DERIVED / 'Build/Products'
    for old in products.glob('*.xctestrun'):
        old.unlink()  # Named for the SDK, so an Xcode update would leave two.
    print('Building native app and tests…', flush=True)
    run(base + ['build-for-testing'], log=work / 'build.log')
    [plan] = products.glob('*.xctestrun')
    return base, plan


def core_check(device, selection):
    _, work = new_folder()
    base, _ = build(device, work)
    print('Running core recording/storage tests…', flush=True)
    print(f'{len(selection)} selections: every test class but {", ".join(NOT_CORE)}, plus {", ".join(CORE_METHODS)}.', flush=True)
    run(base + selection + ['-resultBundlePath', str(work / 'core.xcresult'), 'test-without-building'], log=work / 'core.log')
    print('Core native tests passed.', flush=True)


class Flows:
    """One theme's UI flows on one simulator, in a process of their own. Each has its own derived data, since two xcodebuilds can't
    write results into one, and both run what build() made."""
    def __init__(self, device, theme, selection, plan, work):
        self.theme, self.result, self.log = theme, work / f'{theme}.xcresult', work / f'{theme}.log'
        run(['xcrun', 'simctl', 'terminate', device, app_id()], check=False)
        run(['xcrun', 'simctl', 'uninstall', device, app_id()], check=False)
        run(['xcrun', 'simctl', 'install', device, str(DERIVED / 'Build/Products/Debug-iphonesimulator/Silva.app')])
        run(['xcrun', 'simctl', 'privacy', device, 'grant', 'location', app_id()])
        run(['xcrun', 'simctl', 'ui', device, 'appearance', theme])
        print(f'Running {theme} native hike flow…', flush=True)
        with self.log.open('w') as output:
            self.process = subprocess.Popen(
                ['xcodebuild', 'test-without-building', '-xctestrun', str(plan), '-destination', f'platform=iOS Simulator,id={device}',
                 '-derivedDataPath', str(work / f'derived-{theme}'), '-parallel-testing-enabled', 'NO', *selection,
                 '-resultBundlePath', str(self.result)], cwd=ROOT, stdout=output, stderr=subprocess.STDOUT)

    def passed(self):
        if self.process.wait() == 0:
            return True
        print(f'{self.theme} UI flows failed:\n{self.log.read_text()[-6000:]}', file=sys.stderr, flush=True)
        return False

    def end(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(30)
            except subprocess.TimeoutExpired:
                self.process.kill()


def run_flows(device, flows, plan, work):
    """The light and dark UI flows, on two simulators at once if the pool has a second one free. Returns how they ran and their results."""
    running = []
    with second_simulator('native dark UI tests') as other:
        try:
            running.append(Flows(device, 'light', flows['light'], plan, work))
            if other:
                settle(other)
            if not other and not running[0].passed():  # On one simulator, dark waits for light.
                raise RuntimeError(f'UI flows failed. Logs: {work}')
            running.append(Flows(other or device, 'dark', flows['dark'], plan, work))
            # Both are waited for, so one run says everything that failed.
            if not all([flow.passed() for flow in running]):
                raise RuntimeError(f'UI flows failed. Logs: {work}')
        finally:
            for flow in running:
                flow.end()
    return 'parallel' if other else 'sequential', {flow.theme: flow.result for flow in running}


def export_screenshots(result, folder, theme='light'):
    run(['xcrun', 'xcresulttool', 'export', 'attachments', '--path', str(result), '--output-path', str(folder), '--filter', '*.png'])
    for test in json.loads((folder / 'manifest.json').read_text()):
        for attachment in test['attachments']:
            name = attachment['suggestedHumanReadableName'].split('_0_')[0]
            if theme == 'dark':
                name = name.replace('-light', '-dark')
            shutil.copyfile(folder / attachment['exportedFileName'], OUT / f'{name}.png')


def full_check(device, flows, reports=True):
    started = time.monotonic()
    stamp, work = new_folder()
    base, plan = build(device, work)
    print('Running recording/storage tests…', flush=True)
    unit = work / 'unit.xcresult'
    run(base + ['-only-testing:SilvaTests', '-resultBundlePath', str(unit), 'test-without-building'], log=work / 'unit.log')
    how, results = run_flows(device, flows, plan, work)
    if reports:
        write_reports(device, stamp, work, {'unit': unit, **results})
    print(f'Native unit and light/dark UI flows passed ({how}, {time.monotonic() - started:.0f}s).'
          + (' Screenshots: reports/ui/ios/' if reports else ''), flush=True)


def write_reports(device, stamp, work, results):
    OUT.mkdir(parents=True, exist_ok=True)
    for kind, result in results.items():
        export_screenshots(result, work / f'{kind}-attachments', theme=kind)
    summaries = {}
    for kind, result in results.items():
        summary = run(['xcrun', 'xcresulttool', 'get', 'test-results', 'summary', '--path', str(result)])
        value = json.loads(summary.stdout)
        summaries[kind] = {k: value.get(k) for k in ['title', 'result', 'totalTestCount', 'passedTests', 'failedTests']}
    devices = json.loads(run(['xcrun', 'simctl', 'list', 'devices', '-j']).stdout)['devices']
    runtime, model = next((runtime, found['deviceTypeIdentifier']) for runtime, group in devices.items()
                          for found in group if found['udid'] == device)
    report = {'checked_at_utc': stamp, 'runtime': runtime.rsplit('.', 1)[-1].replace('iOS-', 'iOS ').replace('-', '.'),
              'device': model.rsplit('.', 1)[-1].replace('-', ' '), 'simulated_location': True, 'physical_device_tested': False,
              'results': summaries, 'xcode': run(['xcodebuild', '-version']).stdout.strip()}
    (ROOT / 'reports/ios-native-validation.json').write_text(json.dumps(report, indent=2) + '\n')


def stop(signum, frame):
    raise KeyboardInterrupt  # So a stopped run still gives the simulator back.


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop)
    main()
