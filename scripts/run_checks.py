#!/usr/bin/env python3
"""Run the checks in a disposable copy and report every result.

    .venv/bin/python scripts/run_checks.py changed          # while working: only what your changes touch, stops at the first failure
    .venv/bin/python scripts/run_checks.py quick            # before every push: the quick pass, under 90 seconds
    .venv/bin/python scripts/run_checks.py background --detach   # after a push: the slow checks, on the pushed commit, off your path
    .venv/bin/python scripts/run_checks.py core             # the whole core suite, when a change is wide
    .venv/bin/python scripts/run_checks.py core --area web
    .venv/bin/python scripts/run_checks.py extended
    .venv/bin/python scripts/run_checks.py public           # everything that needs only the sample property, as on public CI
    .venv/bin/python scripts/run_checks.py --list

The copy holds the working tree, including uncommitted edits, so screenshots and reports
that checks write never dirty this checkout. Tests of one property's own land end in `_land`
and go wherever the test they were split from goes; a repository without them runs the rest. A check that can't run counts as a failure.
Exit status is 0 only when every selected check ran and passed.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import test_ios

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / '.venv/bin/python'
LOGS = ROOT / 'tmp/check-results'
# Node is on PATH (cloud/package.json's engines gives the version) and Playwright is a dev dependency in cloud/package.json,
# so both come from this repository's setup. pdftoppm can still come from a bundled runtime when Poppler isn't installed.
CLOUD_PACKAGES = ROOT / 'cloud/node_modules'
BUNDLED_PDF_TOOLS = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/bin/override'
NEEDS_PDFTOPPM = {'check_trail_import', 'test_illustrated_pipeline_land'}
NEEDS_CLOUD_PACKAGES = {'cloud_types', 'cloud_unit', 'check_hosted_map', 'check_hosted_saves', 'test_shared_rules'}
AREAS = ('web', 'maps', 'iphone')
COVERED_ELSEWHERE = {'test_ios'}  # The native_recording and native_full checks run it.
# A check over its limit is stuck, not slow: about twice its usual time, measured November 11. Others take their kind's.
TIME_LIMITS = {'gate': 60, 'python': 180, 'browser': 240, 'node': 240, 'native': 2700}
LIMITS = {'check_trail_import': 480, 'check_hosted_map': 150, 'check_hosted_saves': 60, 'hosted_smoke': 90, 'cloud_unit': 60,
          'cloud_types': 60, 'native_recording': 300,
          'check_view_limits': 420}  # Eight window sizes of real wheel and drag input: 214 s on December 2.
# Without a graphics card, as in a cloud container, the processor draws every WebGL frame and browser checks take up to three times as
# long: check_hosted_saves took 63 s and check_hosted_map 189 s there on December 27, both past the Mac's limits.
SOFTWARE_DRAWING = sys.platform == 'linux'
# The quick pass, asked for on November 11: under 90 seconds before every push. The tests guarding what the owner can't recreate
# (revisions, labels, routes, the database, the publisher, the phone's package), the hosted page's types and units, a smoke run of
# the hosted map, and the native core tests only when ios/ changed. The rest runs in the background after the push.
QUICK = ('privacy_gate', 'test_run_checks', 'test_app_database', 'test_saved_routes', 'test_route_sync', 'test_trail_import', 'test_trail_removal',
         'test_map_versions', 'test_label_layout', 'test_map_edit_worker', 'test_ios_map_style', 'test_sample_map',
         'test_shared_rules', 'test_property_config', 'test_parity_snapshot', 'cloud_types', 'cloud_unit', 'hosted_smoke',
         'test_privacy_gate', 'test_modules', 'test_fetchers', 'test_usgs_3dep', 'test_deploy_config', 'test_ios_green', 'test_ios_green_watcher')
# What `public` runs on: the sample property every copy of this repository has.
SAMPLE_PROPERTY = 'examples/sample-property'
# Where the background pass keeps its state, for the next session's start to report.
BACKGROUND = LOGS / 'background.json'
BACKGROUND_LOCK = LOGS / 'background.lock'
BACKGROUND_AGAIN = LOGS / 'background.again'
ERROR_LINE = re.compile(r'Error|FAIL|Timeout|Traceback|expected|actual', re.IGNORECASE)


@dataclass(frozen=True)
class Check:
    name: str
    suite: str
    areas: tuple[str, ...]
    kind: str  # python, browser, node, native or gate
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()


def unit(module, suite, *areas):
    return Check(module, suite, areas, 'python', (f'{module}.py',))


def browser(script, suite, *areas):
    return Check(script, suite, areas, 'browser', (f'scripts/{script}.cjs',))


ALL_CHECKS = (
    # Dan's private data in a file the public repository would get: any finding fails. Ten seconds. The public repository has no
    # list of what's private, so it has no such check.
    Check('privacy_gate', 'core', ('web', 'maps', 'iphone'), 'gate', ('--enforce',)),
    unit('test_run_checks', 'core', 'web'),
    unit('test_worktree_setup', 'core', 'web', 'maps', 'iphone'),
    # A property pack's settings, which every area's scripts read: well under a second.
    unit('test_property_config', 'core', 'web', 'maps', 'iphone'),
    unit('test_property_config_land', 'core', 'web', 'maps', 'iphone'),
    unit('test_app_database', 'core', 'web'),
    unit('test_saved_routes', 'core', 'web'),
    unit('test_route_sync', 'core', 'web'),
    unit('test_trail_import', 'core', 'web'),
    unit('test_trail_import_land', 'core', 'web'),
    unit('test_trail_removal', 'core', 'web', 'maps'),
    unit('test_web_map_style_land', 'core', 'web'),
    unit('test_cloud_backup', 'core', 'web'),
    unit('test_cloud_deploy', 'core', 'web'),
    unit('test_deploy_config', 'core', 'web'),
    unit('test_deploy_config_land', 'core', 'web'),
    unit('test_zone_sheets', 'core', 'maps'),
    unit('test_zone_sheets_land', 'core', 'maps'),
    unit('test_export_pdf', 'core', 'web', 'maps'),
    unit('test_export_pdf_land', 'core', 'web', 'maps'),
    unit('test_map_edit_worker', 'core', 'web', 'maps'),
    unit('test_trail_edit_parity', 'core', 'web', 'maps'),
    unit('test_trail_edit_parity_land', 'core', 'web', 'maps'),
    # Rules kept in step by hand, against one list of cases in cloud/test/shared/: about a second. cloud_unit runs the hosted
    # side of the same cases and native_recording the phone's.
    unit('test_shared_rules', 'core', 'web', 'maps', 'iphone'),
    unit('test_run_local_map', 'core', 'web'),
    unit('test_build_demo_site', 'core', 'web'),
    unit('test_deploy_demo_land', 'core', 'web'),
    unit('test_nightly_build', 'core', 'web', 'maps'),
    unit('test_publisher_parity', 'core', 'web', 'maps'),
    unit('test_package_gis', 'core', 'maps'),
    unit('test_package_gis_land', 'core', 'maps'),
    unit('test_canopy_height_land', 'core', 'maps'),
    unit('test_canopy_download', 'core', 'maps'),
    unit('test_scenery_places_land', 'core', 'maps', 'iphone'),
    unit('test_trees_3d', 'core', 'web', 'iphone'),
    unit('test_trees_3d_land', 'core', 'web', 'iphone'),
    unit('test_label_layout', 'core', 'maps'),
    unit('test_map_versions', 'core', 'maps'),
    unit('test_map_versions_land', 'core', 'maps'),
    unit('test_segment_distances', 'core', 'maps'),
    unit('test_fetch_cloud_hikes', 'core', 'maps'),
    unit('test_illustrated_export_land', 'extended', 'maps'),
    unit('test_illustrated_pipeline_land', 'extended', 'maps'),
    unit('test_ios_map_style', 'core', 'iphone'),
    unit('test_ios_map_style_land', 'core', 'iphone'),
    # Which iOS sources have passed the full native tests, on repositories the tests make: offline, 9 s on a busy Mac.
    unit('test_ios_green', 'core', 'iphone'),
    unit('test_ios_green_watcher', 'core', 'iphone'),
    # The parity snapshot's normalising and diff; the snapshot itself is a command (plans/open-source-plan.md, step 1).
    unit('test_parity_snapshot', 'core', 'maps'),
    unit('test_sample_map', 'core', 'iphone'),
    unit('test_sample_map_land', 'core', 'iphone'),
    # The privacy gate and the public export, on fixtures.
    unit('test_privacy_gate', 'core', 'web', 'maps', 'iphone'),
    # The module registry and build_property.py, plus one package build in a copy with two modules off: about 30 s.
    unit('test_modules', 'core', 'maps'),
    unit('test_modules_land', 'core', 'maps'),
    # The national vector fetchers (NWI, TIGER, GNIS, Microsoft buildings) and their modules, on recorded responses: offline, 1 s.
    unit('test_fetchers', 'core', 'maps'),
    unit('test_fetchers_land', 'core', 'maps'),
    # Which USGS DEM and lidar "auto" chooses for a bbox, on recorded search responses: offline, under a second.
    unit('test_usgs_3dep', 'core', 'maps'),
    # build_property.py init, then fetch and build for a pack in a temporary folder, offline: about 12 s.
    unit('test_build_property', 'core', 'maps'),
    # build_property.py add-layer on every kind of file, and a pack in a temporary folder with layers added and built: about 20 s.
    unit('test_add_layer', 'core', 'maps'),
    # The hosted page's type check, a quarter of a second, so a typo fails here rather than at deploy.
    Check('cloud_types', 'core', ('web',), 'node', ('cloud/node_modules/typescript/bin/tsc', '-p', 'cloud/src/client')),
    Check('cloud_unit', 'core', ('web',), 'node', ('cloud/node_modules/vitest/vitest.mjs', 'run', '--root', 'cloud')),
    # The desktop map is frozen and for internal testing, so its own browser checks are extended since November 10, by the
    # audit Dan approved, and check_trail_import since November 11, by Dan's decision: it took 191 to 238 s of a core run. Its
    # publishing is shared with the hosted map's edits, so `changed` still runs it for the publishing code (PUBLISHING below),
    # and its Python twins stay in core. test_app_database and test_route_sync keep the storage and sync rules in core.
    browser('check_map_interactions', 'extended', 'web'),
    browser('check_map_drag', 'extended', 'web'),
    browser('check_trail_import', 'extended', 'web'),
    browser('check_view_limits', 'extended', 'web'),
    browser('check_web_map_style', 'extended', 'web'),
    browser('check_sqlite_storage', 'extended', 'web'),
    browser('check_route_sync', 'extended', 'web'),
    browser('check_hosted_map', 'core', 'web'),
    # The quick pass's look at the hosted map: it draws, and Layers works. check_hosted_map runs every feature in core.
    Check('hosted_smoke', 'quick', ('web',), 'browser', ('scripts/check_hosted_map.cjs',), (('HOSTED_MAP_ONLY', 'map,layers'),)),
    browser('check_hosted_saves', 'core', 'web'),
    browser('check_illustrated_preview', 'extended', 'maps'),
    browser('check_hike_prototype', 'extended', 'iphone'),
    Check('native_recording', 'core', ('iphone',), 'native', ('--core',)),
    Check('native_full', 'extended', ('iphone',), 'native'),
)


def in_this_repository(check):
    """Whether the check's script is here. The public repository has no tests of one property's own land."""
    if check.kind == 'python':
        return (ROOT / 'scripts' / check.args[0]).exists()
    if check.kind == 'gate':
        return (ROOT / 'publish/public-paths.txt').exists()
    return check.kind != 'browser' or (ROOT / check.args[0]).exists()


CHECKS = tuple(check for check in ALL_CHECKS if in_this_repository(check))


def with_land(names):
    """These checks, and the ones split from them that test this property's own land."""
    listed = {check.name for check in ALL_CHECKS}
    return {*names, *(f'{name}_land' for name in names if f'{name}_land' in listed)}


def public_check(check):
    """Whether a copy of this repository with only the sample property can run the check, without a browser or Xcode. The hosted
    map's own tests run beside these as `npm test --prefix cloud`."""
    return check.suite == 'core' and check.kind in ('python', 'node') and check.name != 'cloud_unit' and not check.name.endswith('_land')


# What a changed path needs, first match wins. A path nothing here covers runs all of core, so a new area can't go unchecked.
# `changed` runs what's named here even when it's an extended check, since the change called for it.
HOSTED = ('cloud_types', 'cloud_unit', 'check_hosted_map', 'check_hosted_saves')
DESKTOP = ('check_map_interactions', 'check_map_drag', 'check_web_map_style', 'check_sqlite_storage')
PUBLISHING = ('test_trail_import', 'test_trail_removal', 'test_map_versions', 'test_label_layout', 'check_trail_import', 'test_trail_edit_parity',
              'test_shared_rules')
# The phone's map package, which the hosted map draws too.
PACKAGE = ('test_ios_map_style', 'test_sample_map', 'cloud_unit')
MAP_DATA = ('test_map_versions', 'test_label_layout', 'test_trail_removal', 'test_package_gis', 'test_export_pdf', 'test_zone_sheets', *PACKAGE)
RELATED = (
    # The tractor trail study's web file is packaged for the hosted map and phones, so it's checked like the site and the package.
    (r'modules/analyze_tractor_routes\.py|reports/tractor-routes/web\.geojson', (*HOSTED, 'test_ios_map_style')),
    # Each session's worktree and its links to the main checkout, set up by the startup hook; and the native-run locks.
    (r'scripts/(worktree_setup\.sh|native_lock\.py)|\.claude/hooks/|\.codex/hooks', ('test_worktree_setup',)),
    (r'(docs/|plans/|ideas/|reports/|prototypes/|archives/|tmp/|\.claude/)|(README|AGENTS|CLAUDE|TODO|IDEAS)\.md$|.*\.(MP4|mov)$', ()),
    # Illustration builds and artwork, whose checks are extended; git settings; a worktree's links to the shared tools.
    (r'artwork/|\.gitignore$|\.gitattributes$|cloud/\.gitignore$|\.venv$|cloud/node_modules$|DerivedData\.noindex$|data/\.application$', ()),
    # The live trail edits, ported from the publisher, and the test that keeps the two in step.
    (r'cloud/src/(trail-edits|trail-document|utm|sha256)\.ts|scripts/trail_edits_runner\.cjs', (*HOSTED, 'test_trail_edit_parity', 'test_shared_rules')),
    # The shared cases, which the publisher, the stand-in, the hosted page and the phone all run.
    (r'cloud/test/shared/', ('cloud_unit', 'test_shared_rules', 'native_recording')),
    (r'scripts/shared_rules_runner\.cjs|scripts/hosted-map/stand-in\.cjs', (*HOSTED, 'test_shared_rules')),
    (r'scripts/tractor_slope\.py', (*PACKAGE, 'test_shared_rules')),
    (r'scripts/(segment_distances|merge_short_segments)\.py', PUBLISHING),
    # The 3D trees' build and its files, which the hosted map draws.
    (r'scripts/trees_3d\.py|scripts/trees3d_cases\.mjs|cloud/public/trees3d/|cloud/src/client/(trees3d|heights)\.ts', (*HOSTED, 'test_trees_3d')),
    (r'cloud/migrations/', (*HOSTED, 'test_run_local_map')),
    (r'cloud/', HOSTED),
    (r'scripts/(run_local_map\.cjs|local_map_edit\.py)', ('test_run_local_map', 'test_build_demo_site')),
    (r'scripts/build_demo_site\.cjs', ('test_build_demo_site',)),
    (r'scripts/deploy_demo\.py', ('test_deploy_demo_land',)),
    # The demo property, which nothing is built from: its README says how to look at it.
    (r'examples/demo-property/', ('privacy_gate',)),
    (r'scripts/check_hosted_map\.cjs|scripts/check_hosted_saves\.cjs|scripts/hosted_map_page\.cjs|scripts/hosted-map/', HOSTED),
    (r'scripts/cloud_deploy\.py', ('test_cloud_deploy',)),
    (r'scripts/property_config\.py|property\.toml$|examples/property\.example\.toml$', ('test_property_config', 'test_deploy_config')),
    (r'scripts/deploy_config\.py|cloud/test/deploy\.fixture\.json$', ('test_deploy_config',)),
    (r'scripts/export_pdf\.py|output/pdf/', ('test_export_pdf', 'test_zone_sheets', 'cloud_unit')),
    (r'scripts/map_edit_worker\.py', ('test_map_edit_worker', 'test_nightly_build')),
    (r'scripts/nightly_build\.py', ('test_nightly_build',)),
    (r'scripts/publisher_parity\.py|\.github/workflows/map-publisher\.yml', ('test_publisher_parity',)),
    (r'scripts/run_checks\.py', ('test_run_checks',)),
    # The browser every browser check launches: its rules, and one real launch.
    (r'scripts/chrome\.cjs', ('test_run_checks', 'check_hosted_saves')),
    (r'scripts/(privacy_gate|publish_engine)\.py|publish/', ('privacy_gate', 'test_privacy_gate')),
    (r'scripts/parity_snapshot\.py', ('test_parity_snapshot',)),
    # The national vector fetchers, their recorded responses, and the modules that run them.
    (r'scripts/fetchers\.py|scripts/fixtures/fetchers/', ('test_fetchers',)),
    (r'scripts/modules/(wetlands|roads_names|buildings|_sources)\.py', ('test_modules', 'test_fetchers')),
    # The module registry, its engine and private modules, and the one command that runs them.
    (r'scripts/(add_layer|map_layers)\.py', ('test_add_layer',)),
    (r'scripts/modules/|modules/|scripts/build_property\.py', ('test_modules', 'test_usgs_3dep', 'test_build_property', 'test_add_layer')),
    # The DEM and lidar choice for "auto", its recorded responses, and the scripts that read it.
    (r'scripts/usgs_3dep\.py|scripts/fixtures/3dep/', ('test_usgs_3dep', 'test_modules')),
    (r'scripts/(import_publication|trail_import|label_layout|map_versions|output_jobs)\.py', PUBLISHING),
    (r'scripts/serve_map\.py', ('test_saved_routes', *DESKTOP)),
    (r'review-map/', DESKTOP),
    # The label rules are kept in step between the phone and the hosted map by a shared fixture.
    (r'ios/Silva/LabelPlanner\.swift', ('native_recording', 'cloud_unit')),
    (r'ios/HomeMap/', (*PACKAGE, 'check_hosted_map')),
    (r'ios/', ('test_ios_map_style', 'test_sample_map', 'native_recording')),
    (r'scripts/test_ios\.py', ('native_recording',)),
    (r'scripts/ios_green\.py', ('test_ios_green', 'test_ios_green_watcher')),
    (r'scripts/ios_green_watcher\.py|scripts/launchd/', ('test_ios_green_watcher',)),
    (r'scripts/map_place_names\.py', (*PACKAGE, 'test_fetchers')),
    (r'scripts/(build_ios_map|build_sample_map|tractor_slope|fall_line|terrain_views|owner_outline)\.py', PACKAGE),
    # The enchanted base map's ground, glyphs and seasons, which the hosted map loads too.
    (r'scripts/scenery\.py|styles/scenery\.json', (*PACKAGE, 'check_hosted_map', 'test_scenery_places_land')),
    (r'scripts/(map_style_assets|smooth_trails)\.py', (*PACKAGE, 'test_web_map_style_land', 'test_export_pdf', 'test_trail_import')),
    (r'scripts/package_gis\.py', ('test_package_gis',)),
    # Canopy height is read by nothing else yet, so it doesn't call for the map data checks below.
    (r'scripts/canopy_height\.py|data/canopy-height-.*\.tif', ('test_canopy_height_land', 'test_canopy_download')),
    (r'scripts/drawn_kinds\.py', (*PACKAGE, 'test_export_pdf')),
    (r'styles/', (*PACKAGE, 'test_web_map_style_land', 'test_export_pdf')),
    # What the tests share: made-up trails and the trail edit comparison. sample_pack.py, which most of them use, runs all of core.
    (r'scripts/trail_fixtures\.py', (*PUBLISHING, 'test_app_database', 'test_route_sync', 'test_saved_routes')),
    (r'scripts/trail_edit_parity\.py', ('test_trail_edit_parity', 'test_shared_rules')),
    (r'data/style-overrides\.json', (*PACKAGE, 'test_web_map_style_land', 'test_export_pdf', 'test_illustrated_pipeline_land')),
    (r'data/', MAP_DATA),
    (r'sources/', ('test_map_versions',)),
)


def ios_doc(path):
    """A doc under ios/, which no check reads and nothing is built from."""
    return path.startswith('ios/') and path.endswith('.md')


def native_changed(paths):
    """Whether the quick pass needs the native tests. ios/HomeMap/ is the generated map package, which has its own checks."""
    return any(path.startswith('ios/') and not path.startswith('ios/HomeMap/') and not ios_doc(path) for path in paths)


def checks_for_paths(paths, names=None):
    """The checks these paths call for, or None when one of them is something the table doesn't cover."""
    names = {check.name for check in CHECKS} if names is None else names
    wanted = set()
    for path in paths:
        if ios_doc(path):
            continue
        own = re.fullmatch(r'scripts/((?:test|check)_\w+)\.(?:py|cjs)', path)
        if own and own[1] in names and not any(re.match(pattern, path) for pattern, _ in RELATED):
            wanted.add(own[1])
            continue
        match = next((checks for pattern, checks in RELATED if re.match(pattern, path)), None)
        if match is None:
            return None
        wanted.update(match)
    return with_land(wanted)


def changed_paths():
    """Everything not yet on origin/main: commits, edits and new files."""
    git = lambda *args: subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    base = git('merge-base', 'HEAD', 'origin/main').strip()
    committed = git('diff', '--name-only', base).splitlines()
    untracked = git('ls-files', '--others', '--exclude-standard').splitlines()
    return sorted({*committed, *untracked})


def first_error(text, lines=6):
    """The lines worth reading from a failed check's log, so nobody has to go and open it."""
    return [line[:220] for line in text.splitlines() if ERROR_LINE.search(line)][:lines]


def unlisted_checks(scripts=ROOT / 'scripts'):
    """Name check files on disk that no suite runs, so a new one can't silently never run."""
    listed = {check.name for check in CHECKS} | COVERED_ELSEWHERE
    found = {path.stem for pattern in ('test_*.py', 'check_*.cjs') for path in scripts.glob(pattern)}
    return sorted(found - listed)


def find_node():
    return shutil.which('node')


def playwright_path(node):
    """Return a NODE_PATH that resolves Playwright, or None if nothing does."""
    candidates = [str(CLOUD_PACKAGES), os.environ.get('NODE_PATH', '')]
    for candidate in filter(None, candidates):
        result = subprocess.run([node, '-e', "require('playwright')"], capture_output=True,
                                env={**os.environ, 'NODE_PATH': candidate}, cwd=tempfile.gettempdir())
        if result.returncode == 0:
            return candidate
    return None


def browser_found(node, env):
    """Whether the browser checks have one to launch. scripts/chrome.cjs decides, since they launch what it names."""
    return subprocess.run([node, str(ROOT / 'scripts/chrome.cjs')], capture_output=True, env=env).returncode == 0


def missing_tools(selected):
    """Say what's missing up front, so a long run doesn't fail late for a setup reason."""
    problems, env = [], {**os.environ}
    # A native run in a copy outside Git still takes the shared lock (scripts/native_lock.py).
    common = subprocess.run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=ROOT, capture_output=True, text=True)
    if common.returncode == 0 and 'SILVA_LOCK_DIR' not in env:
        env['SILVA_LOCK_DIR'] = common.stdout.strip()
    kinds = {check.kind for check in selected}
    if not PYTHON.exists():
        problems.append(f'{PYTHON} is missing. Build it from requirements.txt; see README.md.')
    if kinds & {'browser', 'node'}:
        node = find_node()
        if not node:
            problems.append('Node is missing. Install it, or put it on PATH.')
        else:
            env['PATH'] = f'{Path(node).parent}{os.pathsep}{env["PATH"]}'
            env['NODE_BINARY'] = node
            if 'browser' in kinds:
                resolved = playwright_path(node)
                if resolved is None:
                    problems.append('Playwright is missing. Run PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci in cloud/; the '
                                    'checks use the installed Chrome or Chromium.')
                else:
                    env['NODE_PATH'] = resolved
                if not browser_found(node, env):
                    problems.append("No browser for the checks. Install Google Chrome, or Playwright's Chromium.")
    if NEEDS_PDFTOPPM & {check.name for check in selected} and not shutil.which('pdftoppm'):
        if (BUNDLED_PDF_TOOLS / 'pdftoppm').exists():
            env['PATH'] = f'{BUNDLED_PDF_TOOLS}{os.pathsep}{env["PATH"]}'
        else:
            problems.append('pdftoppm is missing. Install Poppler.')
    if NEEDS_CLOUD_PACKAGES & {check.name for check in selected} and not (ROOT / 'cloud/node_modules').exists():
        problems.append('cloud/node_modules is missing. Run npm ci in cloud/.')
    if 'native' in kinds and not shutil.which('xcodebuild'):
        problems.append('Xcode is missing. Install it, or pass --no-native.')
    return problems, env


def make_copy(commit=None):
    """Clone the working tree, tracked and untracked, skipping what Git ignores. Given a commit, the copy is that commit instead,
    so the background pass checks what was pushed and not another session's edits, plus the local-only artwork under artwork/
    that Git doesn't carry and the import check reads."""
    if commit:
        copy = Path(tempfile.mkdtemp(prefix='silva-checks-'))
        archive = subprocess.run(['git', 'archive', '--format=tar', commit], cwd=ROOT, capture_output=True, check=True).stdout
        subprocess.run(['tar', '-x', '-C', str(copy)], input=archive, check=True)
        local = subprocess.run(['git', 'ls-files', '-o', '--exclude-standard', '-z', '--', 'artwork/'], cwd=ROOT,
                               capture_output=True, check=True).stdout
        for raw in local.split(b'\0'):
            if raw and (ROOT / raw.decode()).is_file():
                (copy / raw.decode()).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / raw.decode(), copy / raw.decode())
        return link_tools(copy)
    listed = subprocess.run(['git', 'ls-files', '-co', '--exclude-standard', '-z'], cwd=ROOT,
                            capture_output=True, check=True).stdout
    by_directory = {}
    for raw in listed.split(b'\0'):
        path = raw.decode()
        if path and (ROOT / path).is_file():
            by_directory.setdefault(str(Path(path).parent), []).append(ROOT / path)
    copy = Path(tempfile.mkdtemp(prefix='silva-checks-'))
    for directory, files in by_directory.items():
        target = copy / directory
        target.mkdir(parents=True, exist_ok=True)
        cloned = subprocess.run(['cp', '-c', *map(str, files), str(target)], capture_output=True)
        if cloned.returncode:
            for file in files:
                shutil.copy2(file, target)
    return link_tools(copy)


def link_tools(copy):
    (copy / '.venv').symlink_to(ROOT / '.venv')
    if (ROOT / 'cloud/node_modules').exists():
        (copy / 'cloud/node_modules').symlink_to(ROOT / 'cloud/node_modules')  # The hosted page's check builds it.
    (copy / 'tmp').mkdir(exist_ok=True)  # Browser checks write their failure logs here.
    return copy


def command_for(check, copy, env):
    if check.kind == 'python':
        return [str(PYTHON), '-W', 'ignore::DeprecationWarning', '-m', 'unittest', 'discover', '-s', 'scripts',
                '-p', check.args[0]], copy
    if check.kind in {'browser', 'node'}:
        return [env['NODE_BINARY'], *check.args], copy
    # A core native run stays in this checkout so Xcode can reuse its build; it writes only to tmp/.
    if check.args == ('--core',):
        return [str(PYTHON), str(ROOT / 'scripts/test_ios.py'), '--core'], ROOT
    # The gate asks Git which files are public, and the copy isn't a checkout. It only reads.
    if check.kind == 'gate':
        return [str(PYTHON), str(ROOT / 'scripts/privacy_gate.py'), *check.args], ROOT
    return [str(PYTHON), str(copy / 'scripts/test_ios.py')], copy


def stop_group(process):
    """Politely first, so Playwright can close its Chrome, and then for certain."""
    for sign, wait in ((signal.SIGTERM, 5), (signal.SIGKILL, 5)):
        try:
            os.killpg(process.pid, sign)
            process.wait(timeout=wait)
            return
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue


def usual_limit(check):
    limit = LIMITS.get(check.name) or TIME_LIMITS[check.kind]
    return limit * 3 if SOFTWARE_DRAWING and check.kind == 'browser' else limit


def run_check(check, copy, env, logs, limit=None):
    if check.kind == 'native' and 'GARDEN_SIM_UDID' not in env:
        # Borrowed here, not by test_ios.py, so waiting in the shared pool's line never counts toward the check's limit.
        with test_ios.pool_simulator(f'run_checks {check.name}') as udid:
            return run_check(check, copy, {**env, 'GARDEN_SIM_UDID': udid}, logs, limit)
    command, cwd = command_for(check, copy, env)
    env = {**env, **dict(check.env)}
    log = logs / f'{check.name}.log'
    start = time.monotonic()
    limit = limit or usual_limit(check)
    with log.open('w') as output:
        # Its own process group, so a stuck check takes its helpers down with it.
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            status = process.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            status = 'timed out'
            stop_group(process)
    seconds = time.monotonic() - start
    passed = status == 0
    print(f"{'pass' if passed else 'FAIL'}  {seconds:7.1f}s  {check.name}", flush=True)
    errors = [f'stuck: stopped after {limit}s'] if status == 'timed out' else [] if passed else first_error(log.read_text(errors='replace'))
    for line in errors:
        print(f'      {line}', flush=True)
    return {'name': check.name, 'suite': check.suite, 'areas': list(check.areas), 'passed': passed,
            'status': status, 'seconds': round(seconds, 1), 'log': str(log), 'errors': errors}


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def background_running():
    """The background pass's process ID while one runs, or None."""
    try:
        pid = int(BACKGROUND_LOCK.read_text())
    except (OSError, ValueError):
        return None
    return pid if alive(pid) else None


def detach():
    """Start the background pass in a process of its own and return at once. A pass already running checks the newest commit
    again when it's done, so a push made meanwhile is checked too."""
    LOGS.mkdir(parents=True, exist_ok=True)
    if background_running():
        BACKGROUND_AGAIN.touch()
        print('A background pass is already running; it checks the newest commit again when it finishes.')
        return 0
    output = (LOGS / 'background.out').open('a')
    subprocess.Popen([str(PYTHON), str(Path(__file__).resolve()), 'background'], cwd=ROOT, stdout=output, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    print(f'Background pass started. The next session start reports how it went, from {BACKGROUND.relative_to(ROOT)}.')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('suite', nargs='?', choices=('changed', 'quick', 'background', 'core', 'extended', 'public', 'all'),
                        help='changed while you work; quick before every push; background after it; core for a wide change; '
                             'extended, core plus the rest, when asked; public, what needs only the sample property.')
    parser.add_argument('--detach', action='store_true', help='With background: start it in a process of its own and return at once.')
    parser.add_argument('--area', choices=AREAS, action='append', help='Only this area. Can repeat.')
    parser.add_argument('--only', action='append', help='Only the check with this name. Can repeat.')
    parser.add_argument('--jobs', type=int, default=1,
                        help='Checks to run at once, apart from native tests. Not reliable: on November 10 two at once slowed the CPU-bound import check past its limit.')
    parser.add_argument('--no-native', action='store_true',
                        help='Skip Xcode tests, such as while another session is using the simulator. Reported as skipped.')
    parser.add_argument('--fail-fast', action='store_true', help='Stop at the first failure. Always on for changed.')
    parser.add_argument('--timeout', type=int, help='Seconds before a check counts as stuck, in place of the usual limits.')
    parser.add_argument('--keep', action='store_true', help='Keep the disposable copy after a failure, to look inside it.')
    parser.add_argument('--list', action='store_true', help='List the checks and exit.')
    parser.add_argument('--report', type=Path, help='Also write the results as JSON to this path.')
    args = parser.parse_args()

    if args.list:
        for check in CHECKS:
            print(f"{check.suite:9} {','.join(check.areas):12} {check.name}")
        return 0
    if not args.suite:
        parser.error('choose changed, quick, background, core, extended or public')
    if args.detach:
        if args.suite != 'background':
            parser.error('--detach goes with background')
        return detach()

    unlisted = unlisted_checks()
    if unlisted:
        print('Add these to CHECKS in scripts/run_checks.py, or no suite runs them:', *unlisted, sep='\n  ', file=sys.stderr)
        return 2
    wanted = None
    if args.suite == 'changed':
        paths = changed_paths()
        wanted = checks_for_paths(paths)
        args.fail_fast = True
        if wanted is not None and not wanted:
            print(f'Nothing to check for {len(paths)} changed path(s).' if paths else 'Nothing has changed from origin/main.')
            return 0
        if wanted is None:
            print('A changed path has no specific checks, so this runs all of core.', flush=True)
    commit = None
    if args.suite == 'public':
        wanted = {check.name for check in CHECKS if public_check(check)}
    elif args.suite == 'quick':
        wanted = with_land(QUICK) | ({'native_recording'} if native_changed(changed_paths()) else set())
        args.fail_fast = True
    elif args.suite == 'background':
        # What left the quick pass, on the commit checked out now, which is what was just pushed. No native tests: those would take
        # a pool simulator and the CPU from whichever session is working, and the quick pass runs them when ios/ changes.
        wanted = {check.name for check in CHECKS if check.suite == 'core' and check.kind != 'native'} | {'check_trail_import'}
        commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    selected = [check for check in CHECKS
                if (args.suite not in ('core', 'changed') or check.suite == 'core' or (args.suite == 'changed' and wanted is not None))
                and (wanted is None or check.name in wanted)
                and (args.suite == 'quick' or check.suite != 'quick')
                and (not args.area or set(check.areas) & set(args.area))
                and (not args.only or check.name in args.only)]
    skipped = [check.name for check in selected if args.no_native and check.kind == 'native']
    selected = [check for check in selected if check.name not in skipped]
    if args.only and {check.name for check in selected} | set(skipped) != set(args.only):
        parser.error(f"unknown or unselected check in: {', '.join(args.only)}")
    problems, env = missing_tools(selected)
    if args.suite == 'public':
        env['SILVA_PROPERTY'] = SAMPLE_PROPERTY
    if problems:
        print('Checks did not run:', *problems, sep='\n  ', file=sys.stderr)
        if args.suite == 'background':
            LOGS.mkdir(parents=True, exist_ok=True)
            BACKGROUND.write_text(json.dumps({'state': 'failed', 'commit': commit, 'finished_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                                              'failed': [{'name': 'setup', 'errors': problems}]}, indent=2) + '\n')
        return 2

    if args.suite == 'background':
        if background_running() not in (None, os.getpid()):
            BACKGROUND_AGAIN.touch()
            return 0
        BACKGROUND_LOCK.write_text(str(os.getpid()))
    logs = LOGS / time.strftime('%Y%m%d-%H%M%S')
    logs.mkdir(parents=True)
    if args.suite == 'background':
        # The last finished pass stays beside this one, so a pass started straight after a failure can't hide it.
        try:
            last = json.loads(BACKGROUND.read_text())
            last = last if last.get('state') in ('passed', 'failed') else last.get('previous')
        except (OSError, ValueError):
            last = None
        BACKGROUND.write_text(json.dumps({'state': 'running', 'commit': commit, 'started_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                                          'logs': str(logs), 'previous': last}, indent=2) + '\n')
    copy = make_copy(commit)
    start = time.monotonic()
    # Native tests share one build folder and are timed, so they run alone after the rest.
    native = [check for check in selected if check.kind == 'native']
    others = [check for check in selected if check.kind != 'native']
    run = lambda check: run_check(check, copy, env, logs, args.timeout)
    results = []
    if args.jobs > 1 and not args.fail_fast:
        with ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(run, others))
    else:
        for check in others:
            results.append(run(check))
            if args.fail_fast and not results[-1]['passed']:
                break
    if not (args.fail_fast and any(not result['passed'] for result in results)):
        results += [run(check) for check in native]

    failed = [result for result in results if not result['passed']]
    total = time.monotonic() - start
    print(f'\n{args.suite}: {len(results) - len(failed)} of {len(results)} passed in {total:.0f}s. Logs: {logs}')
    if skipped:
        print('NOT RUN: ' + ', '.join(skipped))
    if args.report:
        args.report.write_text(json.dumps({
            'suite': args.suite, 'areas': args.area or list(AREAS), 'jobs': args.jobs,
            'commit': subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip(),
            'finished_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'wall_seconds': round(total, 1),
            'not_run': skipped,
            'results': [{key: value for key, value in result.items() if key != 'log'} for result in results],
        }, indent=2) + '\n')
    # Screenshots a failed browser check saved outlive the copy, so nobody has to clean up after a failure.
    for picture in (copy / 'tmp').glob('*.png'):
        shutil.copy2(picture, logs / picture.name)
    if failed:
        print('FAILED: ' + ', '.join(result['name'] for result in failed))
    if failed and args.keep:
        print(f'The copy is kept for inspection: {copy}')
    else:
        shutil.rmtree(copy, ignore_errors=True)
    if args.suite == 'background':
        BACKGROUND.write_text(json.dumps({
            'state': 'failed' if failed else 'passed', 'commit': commit, 'finished_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
            'seconds': round(total), 'logs': str(logs), 'passed': len(results) - len(failed),
            'failed': [{'name': result['name'], 'errors': result['errors']} for result in failed]}, indent=2) + '\n')
        BACKGROUND_LOCK.unlink(missing_ok=True)
        if BACKGROUND_AGAIN.exists():
            BACKGROUND_AGAIN.unlink()
            return detach()
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
