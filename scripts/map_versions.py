"""Immutable map revisions: raw → maintained core → smoothed display.

save creates a draft; publish selects a reviewed revision; rollback republishes
an earlier revision. Generated current files are always rebuilt from snapshots.
"""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import copy
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import fcntl
import threading
from contextlib import contextmanager
from functools import wraps
from shapely import force_2d
from shapely.geometry import Point, shape
from shapely.ops import transform
from smooth_trails import build_display, to_geo, to_m
import app_database
from app_database import database
import map_layers
import property_config

#: The engine's own files (this script's smoothing code, rebuild_map.py) are here; everything the map reads and writes is in
#: the pack, ROOT, which is this repository's root for Dan's own map.
ENGINE = Path(__file__).resolve().parents[1]
CONFIG = property_config.load()
ROOT = CONFIG.pack_root
#: The first revision's description when init is given none: Dan's, from November 2026.
BASELINE = 'Baseline: focused GPS tracks and named destinations; existing smoothing retained. No gap or meadow geometry edits.'
#: The sources/ folders whose files a revision's manifest lists, when it brings a new raw import. `boundary` and `trails` are
#: where `build_property.py init` copies a new pack's boundary and GPX trails. A pack names its own others in [sources] folders.
SOURCE_FOLDERS = ('boundary', 'trails', 'focused', 'meadows', 'original', 'property-boundary', 'structures', 'neighbor-fields',
                  'municipal-parcels', 'gis-reference', *CONFIG.sources.folders, 'adjacent-properties', 'imports')
CROSSING_ON_TRAIL_M = .01
CROSSING_VERTEX_M = .5
CROSSING_SNAP_RADIUS_M = 8
_thread_lock = threading.RLock()
_lock_state = threading.local()


@contextmanager
def project_lock():
    """One reentrant lock for geographic writers in every process."""
    with _thread_lock:
        if getattr(_lock_state, 'depth', 0):
            _lock_state.depth += 1
            try:
                yield
            finally:
                _lock_state.depth -= 1
            return
        path = ROOT / 'data/.map-publication.lock'
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            _lock_state.depth = 1
            try:
                if (ROOT / 'data/import-history').exists() or (ROOT / app_database.DATABASE).exists():
                    from import_publication import recover_pending
                    recover_pending()
                yield
            finally:
                _lock_state.depth = 0
                fcntl.flock(stream, fcntl.LOCK_UN)


def locked(function):
    @wraps(function)
    def call(*args, **kwargs):
        with project_lock():
            return function(*args, **kwargs)
    return call


def browser_source(manifest):
    """Keep browser notes/layout identities stable when additional files arrive."""
    if manifest.get('browser_source'):
        return manifest['browser_source']
    files = manifest['source_files']
    path = next((p for p in files if '.kml' in p.lower()), next(iter(files), None))
    return {'sha256': files[path], 'file': Path(path).name} if path else {'sha256': 'no-source', 'file': 'Map'}


def read(path):
    path = Path(path)
    try:
        relative=path.absolute().relative_to(ROOT.absolute())
    except ValueError:
        relative=None
    if relative and len(relative.parts)==4 and relative.parts[:2]==('data','map-versions') and path.name in ('raw.geojson','core.geojson','display.geojson','smoothing.json','manifest.json'):
        db=database(ROOT)
        revision=relative.parts[2]
        if not db.has_revision(revision):db.register_revision(revision)
        return db.revision_data(revision,path.name)
    return json.loads(path.read_text())


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')
    temporary.replace(path)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate(data):
    if data.get('type') != 'FeatureCollection' or not data.get('features'):
        raise ValueError('Expected a nonempty GeoJSON FeatureCollection')
    ids = set()
    for f in data['features']:
        uid = f.get('id')
        if not isinstance(uid, str) or not uid or uid in ids:
            raise ValueError('Every feature must have a unique string ID')
        ids.add(uid)
        p = f['properties']
        if p.get('category') not in ('existing', 'potential', 'points', 'boundary', 'reference') or not p.get('name'):
            raise ValueError(f'{uid}: missing name or supported category')
        if p.get('disposition') not in ('keep', 'review', 'exclude'):
            raise ValueError(f'{uid}: invalid disposition')
        g = shape(f['geometry'])
        allowed = ('LineString', 'Point', 'Polygon')
        if p['category'] == 'reference':
            allowed += ('MultiLineString', 'MultiPolygon')
        if p['category'] == 'boundary' and p.get('parcel_role') == 'neighbor':
            # The map crop can break a tax boundary into several visible pieces.
            allowed += ('MultiLineString',)
        if g.geom_type not in allowed or g.is_empty or not g.is_valid:
            raise ValueError(f'{uid}: invalid or unsupported geometry')
        if not all(math.isfinite(n) for n in g.bounds):
            raise ValueError(f'{uid}: non-finite geometry')
        x1, y1, x2, y2 = g.bounds
        if not (-180 <= x1 <= x2 <= 180 and -90 <= y1 <= y2 <= 90):
            raise ValueError(f'{uid}: coordinates must be WGS84 longitude/latitude')


def revision_dir(revision):
    if not re.fullmatch(r'v\d{4,}', revision):
        raise ValueError('Revision must be v followed by at least four digits')
    return ROOT / 'data/map-versions' / revision


def current():
    path = ROOT / 'data/map-current.json'
    if not path.exists():return None
    selected=json.loads(path.read_text())
    db=database(ROOT)
    if db.get_meta('selected_map')!=selected:
        if not db.has_revision(selected['revision']):db.register_revision(selected['revision'])
        history=ROOT/'data/map-publications.json'
        db.select(selected,json.loads(history.read_text()) if history.exists() else None)
    return selected


def load_revision(revision):
    directory = revision_dir(revision)
    manifest = read(directory / 'manifest.json')
    if json.loads((directory/'manifest.json').read_text())!=manifest:
        raise ValueError(f'{revision}/manifest.json: checksum mismatch')
    expected = {'raw.geojson', 'core.geojson', 'display.geojson', 'smoothing.json'}
    if manifest['revision'] != revision or set(manifest['files']) != expected:
        raise ValueError('Invalid revision manifest')
    for filename, sha in manifest['files'].items():
        if digest(directory / filename) != sha:
            raise ValueError(f'{revision}/{filename}: snapshot checksum mismatch')
    for filename in ('raw.geojson', 'core.geojson', 'display.geojson'):
        validate(read(directory / filename))
    return manifest


def snap_crossings(core):
    """A crossing is part of its trail, so saves keep each one on the nearest drawn trail.

    Returns a copy and a report. A crossing farther away than the radius has probably lost its trail, so it stays put and
    is flagged. Owner label positions never move; a label anchor follows only if it was the marker itself.
    """
    core = copy.deepcopy(core)
    catalog_path = ROOT / 'data/map-catalog.json'
    types = json.loads(catalog_path.read_text()).get('feature_types', {}) if catalog_path.exists() else {}
    trails = [(f, transform(to_m, force_2d(shape(f['geometry'])))) for f in core['features']
              if f['geometry']['type'] == 'LineString' and f['properties'].get('category') == 'existing'
              and f['properties'].get('disposition') != 'exclude' and f['properties'].get('render_on_map') is not False]
    report = []
    for f in core['features']:
        p = f['properties']
        crossing = p.get('marker_style') == 'crossing-bars' or p.get('feature_type') == 'crossing' or types.get(f['id']) == 'crossing'
        if f['geometry']['type'] != 'Point' or not crossing:
            continue
        old = f['geometry']['coordinates']
        marker = transform(to_m, Point(old[:2]))
        trail, line = min(trails, key=lambda pair: pair[1].distance(marker), default=(None, None))
        distance = line.distance(marker) if line else None
        if line and distance < CROSSING_ON_TRAIL_M:
            continue
        if not line or distance > CROSSING_SNAP_RADIUS_M:
            report.append({'id': f['id'], 'name': p['name'], 'action': 'needs review', 'distance_m': distance})
            continue
        on_line = line.interpolate(line.project(marker))
        index = min(range(len(line.coords)), key=lambda i: on_line.distance(Point(line.coords[i])))
        vertex = on_line.distance(Point(line.coords[index])) <= CROSSING_VERTEX_M
        new = list(trail['geometry']['coordinates'][index][:2]) if vertex else list(to_geo(on_line.x, on_line.y))
        if p.get('label_anchor_coordinates') == old[:2]:
            p['label_anchor_coordinates'] = new
        p.setdefault('snapped_from_coordinates', old[:2])
        f['geometry']['coordinates'] = new + old[2:]
        report.append({'id': f['id'], 'name': p['name'], 'action': 'snapped', 'distance_m': distance, 'trail_id': trail['id'], 'to': new})
    return core, report


@locked
def latest_revision_on_github():
    """The highest revision number on origin/main, or None if that can't be read. Offline saves still work."""
    def git(*args):
        return subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True, text=True, timeout=10,
                              env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    try:
        top = git('rev-parse', '--show-toplevel')
        if top.returncode or Path(top.stdout.strip()).resolve() != ROOT.resolve():
            return None
        try:
            git('fetch', '--quiet', 'origin', 'main')
        except subprocess.TimeoutExpired:
            pass  # Fall back to what was last fetched.
        listing = git('ls-tree', '--name-only', 'origin/main', 'data/map-versions/')
    except (OSError, subprocess.SubprocessError):
        return None
    if listing.returncode:
        return None
    found = [re.fullmatch(r'data/map-versions/v(\d{4,})', line) for line in listing.stdout.splitlines()]
    return max((int(match.group(1)) for match in found if match), default=None)


def save_revision(core, message, raw=None):
    if not message.strip():
        raise ValueError('A change description is required')
    validate(core)
    core, crossing_snaps = snap_crossings(core)
    selected = current()
    parent = selected['revision'] if selected else None
    if parent:
        load_revision(parent)
    inherited_raw = raw is None and parent is not None
    if raw is None:
        raw = read(revision_dir(parent) / 'raw.geojson') if parent else read(ROOT / CONFIG.paths.seed)
    validate(raw)
    raw_ids = {f['id'] for f in raw['features']}
    for f in core['features']:
        origins = f['properties'].get('source_ids', [f['properties'].get('source_id', f['id'])])
        if not origins or not set(origins) <= raw_ids:
            raise ValueError(f"{f['id']}: source_ids must identify retained raw features")
    trails, smoothing = build_display(core)
    by_id = {f['id']: f for f in trails['features']}
    display = {**copy.deepcopy(core), 'features': [by_id.get(f['id'], copy.deepcopy(f)) for f in core['features']]}
    validate(display)
    versions = ROOT / 'data/map-versions'
    versions.mkdir(parents=True, exist_ok=True)
    numbers = [int(p.name[1:]) for p in versions.iterdir() if re.fullmatch(r'v\d{4,}', p.name)]
    number = max(numbers, default=0) + 1
    revision = f'v{number:04d}'
    # A revision number used on two machines can't be merged, and the app won't load the one it didn't register.
    latest = latest_revision_on_github()
    if latest is not None and latest >= number:
        raise ValueError(f'GitHub already has map revision v{latest:04d}, which this machine does not. '
                         'Pull the latest main, then save again.')
    previous = read(revision_dir(parent) / 'core.geojson') if parent else raw
    before = {f['id']: f for f in previous['features']}
    after = {f['id']: f for f in core['features']}
    manifest = {
        'schema_version': 1, 'revision': revision, 'parent': parent,
        'created_at': datetime.now(timezone.utc).isoformat(), 'message': message,
        'changed_ids': [uid for uid in after if before.get(uid) != after[uid]],
        'removed_ids': sorted(before.keys() - after.keys()),
        'raw_feature_count': len(raw['features']), 'core_feature_count': len(core['features']),
        'smoothing_script_sha256': digest(ENGINE / 'scripts/smooth_trails.py'),
        **({'crossing_snaps': crossing_snaps} if crossing_snaps else {}),
        'source_files': read(revision_dir(parent) / 'manifest.json')['source_files'] if inherited_raw else {
            str(p.relative_to(ROOT)): digest(p) for p in sorted(
                p for folder in SOURCE_FOLDERS
                for p in (ROOT / 'sources' / folder).glob('**/*' if folder == 'imports' else '*')
                if p.is_file() and not p.name.startswith('.')
            )
        },
        'files': {},
    }
    manifest['browser_source'] = browser_source(read(revision_dir(parent) / 'manifest.json') if parent else manifest)
    temporary = Path(tempfile.mkdtemp(prefix='.revision-', dir=versions))
    try:
        for name, value in [('raw.geojson', raw), ('core.geojson', core), ('display.geojson', display), ('smoothing.json', smoothing)]:
            write(temporary / name, value)
            manifest['files'][name] = digest(temporary / name)
        write(temporary / 'manifest.json', manifest)
        temporary.rename(revision_dir(revision))
        database(ROOT).register_revision(revision)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return revision


def materialize(revision=None):
    selected = current()
    revision = revision or (selected and selected['revision'])
    if not revision:
        raise ValueError('No published revision; run init first')
    manifest = load_revision(revision)
    if selected and selected['revision'] == revision and selected['manifest_sha256'] != digest(revision_dir(revision) / 'manifest.json'):
        raise ValueError('Published manifest checksum mismatch')
    directory = revision_dir(revision)
    core, raw, display = [read(directory / n) for n in ('core.geojson', 'raw.geojson', 'display.geojson')]
    for name, value in [('map-cleaned.geojson', core), ('map-display.geojson', display)]:
        write(ROOT / 'data' / name, value)
    trails = {**display, 'features': [f for f in display['features'] if f['geometry']['type'] == 'LineString' and f['properties']['category'] == 'existing']}
    write(ROOT / 'data/trails-display.geojson', trails)
    write(ROOT / 'reports/smoothing-validation.json', read(directory / 'smoothing.json'))
    source_file = browser_source(manifest)
    config = {'sourceSignature': source_file['sha256'], 'sourceFile': source_file['file'],
              'featureCount': len(core['features']), 'mode': 'versioned-network',
              'revision': revision, 'revisionMessage': manifest['message'], 'geometryStages': ['raw', 'cleaned', 'display']}
    # The desktop map lists these with their own switches (review-map/app.js). A map with none is written as it always was.
    layers = map_layers.added(core['features'])
    if layers:
        config['layers'] = [{'id': layer.id, 'name': layer.title, 'color': layer.color, 'visible': layer.on} for layer in layers]
    def js(value):
        return json.dumps(value, ensure_ascii=False).replace('</', '<\\/')
    browser_core = copy.deepcopy(core)
    for f in browser_core['features']:
        f['properties'].update(map_revision=revision)
        f['properties'].setdefault('geometry_role','maintained core')
    (ROOT / 'review-map').mkdir(exist_ok=True)
    (ROOT / 'review-map/data.js').write_text('window.ONX_DATA = ' + js(browser_core) + ';\nwindow.RAW_MAP_DATA = ' + js(raw) + ';\nwindow.MAP_CONFIG = ' + js(config) + ';\n')
    (ROOT / 'review-map/smoothed.js').write_text('window.SMOOTHED_TRAILS = ' + js(trails) + ';\n')
    return manifest


def refuse_stale(revision, manifest, old, history):
    """A revision published for the first time must be built on the one published now. Otherwise a draft saved before one of
    Dan's hosted edits would quietly drop that edit. Selecting a revision that was published before is a rollback, and allowed."""
    if not old or revision == old['revision'] or manifest.get('parent') == old['revision']:
        return
    if any(entry['revision'] == revision for entry in history):
        return
    raise ValueError(f"{revision} was saved from {manifest.get('parent')}, but {old['revision']} is published now, so publishing "
                     f"{revision} would undo every change since. Save it again from {old['revision']}. Nothing published.")


@locked
def publish(revision, reason, materialize_outputs=True, queue=False):
    manifest = load_revision(revision)
    pointer = {'schema_version': 1, 'revision': revision,
               'manifest_sha256': digest(revision_dir(revision) / 'manifest.json'),
               'published_at': datetime.now(timezone.utc).isoformat(), 'reason': reason}
    old = current()
    # Keep every selection, including rollback; publishing does not edit snapshots.
    history_path = ROOT / 'data/map-publications.json'
    history = read(history_path) if history_path.exists() else []
    refuse_stale(revision, manifest, old, history)
    history.append({**pointer, 'previous_revision': old['revision'] if old else None})
    if materialize_outputs:materialize(revision)
    db=database(ROOT)
    previous_history=read(history_path) if history_path.exists() else None
    try:
        with db.transaction() as con:
            db.select(pointer,history,con)
            if queue:
                con.execute("INSERT INTO output_jobs(revision,status,updated_at) VALUES(?,'pending',?) ON CONFLICT(revision) DO UPDATE SET status='pending',owner_pid=NULL,updated_at=excluded.updated_at,error=NULL",(revision,datetime.now(timezone.utc).isoformat()))
            write(history_path, history)
            write(ROOT / 'data/map-current.json', pointer)
    except BaseException:
        if old:write(ROOT/'data/map-current.json',old)
        else:(ROOT/'data/map-current.json').unlink(missing_ok=True)
        if previous_history is not None:write(history_path,previous_history)
        else:history_path.unlink(missing_ok=True)
        raise
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    init = sub.add_parser('init', help='Save the first revision from the seed and publish it.')
    init.add_argument('--seed', type=Path, help='The seed GeoJSON. Default: [paths] seed in the pack\'s property.toml.')
    init.add_argument('--message', default=BASELINE, help='The first revision\'s description.')
    sub.add_parser('list')
    sub.add_parser('rebuild')
    save = sub.add_parser('save')
    save.add_argument('--input', type=Path, required=True)
    save.add_argument('--raw', type=Path, help='Explicit new raw import, otherwise inherit parent snapshot')
    save.add_argument('--message', required=True)
    select = sub.add_parser('publish')
    select.add_argument('revision')
    select.add_argument('--message', required=True, help='Review or rollback reason')
    args = parser.parse_args()
    if args.command == 'init':
        if current():
            raise ValueError('Already initialized; use save to create a revision')
        raw = read(args.seed or ROOT / CONFIG.paths.seed)
        revision = save_revision(raw, args.message, raw)
        publish(revision, 'Existing map migrated to versioned baseline' if args.message == BASELINE else 'The first revision')
        print(revision)
    elif args.command == 'save':
        print(save_revision(read(args.input), args.message, read(args.raw) if args.raw else None))
    elif args.command == 'publish':
        publish(args.revision, args.message,queue=True)
        subprocess.run([sys.executable, str(ENGINE / 'scripts/rebuild_map.py')], check=True)
        print('Published', args.revision)
    elif args.command == 'rebuild':
        print(materialize()['revision'])
    else:
        for path in sorted((ROOT / 'data/map-versions').glob('v*/manifest.json')):
            m = load_revision(path.parent.name)
            print(m['revision'], '*' if current() and current()['revision'] == m['revision'] else ' ', m['message'])


if __name__ == '__main__':
    # import_publication imports this module; a second copy would wait on this lock forever.
    sys.modules['map_versions'] = sys.modules['__main__']
    main()
