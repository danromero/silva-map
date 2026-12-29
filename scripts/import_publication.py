"""Staged map publication for trail imports, with durable recovery and undo."""
import copy
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
import map_versions as versions
from saved_routes import atomic_write
from app_database import database,stamp
from segment_distances import annotate
from smooth_trails import to_m, to_geo
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform
from merge_short_segments import join, meets
from trail_import import ImportConflict, JOINABLE, STATUS, clean_name, load_draft, save_draft, preview, build_geometry, now
import property_config

CONFIG = property_config.load()
PDF_DIR = CONFIG.paths.pdf_dir
REQUIRED = (
    'review-map/data.js', 'review-map/smoothed.js',
    'review-map/map-style.js','review-map/woodland.png','review-map/woodland-dark.png','reports/web-map-style.json',
    'data/map-cleaned.geojson', 'data/map-display.geojson', 'data/trails-display.geojson',
    CONFIG.paths.gpkg, 'reports/smoothing-validation.json', 'reports/gis-validation.json',
    'reports/pdf-map-export.json', f'{PDF_DIR}/{CONFIG.property.slug}-trail-map.pdf',
    f'{PDF_DIR}/hosted-sheets.pdf', f'{PDF_DIR}/hosted-sheets.json',
    'data/map-publications.json', 'data/map-current.json',
)


UNDO_REASONS = {'import': 'Undo last trail import', 'removal': 'Undo last trail removal',
                'combine': 'Undo combining trails', 'split': 'Undo breaking trails into parts',
                'cut': 'Undo splitting a trail', 'status': 'Undo marking a trail cleared', 'parcel_name': 'Undo naming a neighbor'}


def run(root, script, *args):
    result = subprocess.run([sys.executable, str(root / 'scripts' / script), *args], cwd=root,
                            capture_output=True, text=True, timeout=240)
    if result.returncode:
        raise RuntimeError(f'{script} could not complete. The previous map is retained. ' + result.stderr[-500:])


def prepare_outputs(stage, revision, reason, phone=True):
    """phone=False leaves the phone package out. Only check_trail_import asks, for an export it reads only the PDF of."""
    root = versions.ROOT
    for name in ('scripts', 'review-map'):
        shutil.copytree(root / name, stage / name, ignore=shutil.ignore_patterns('__pycache__'))
    if (root / 'styles').exists():
        shutil.copytree(root / 'styles', stage / 'styles')
    # Every script reads the property's settings from the pack root, which for the staged scripts is the stage.
    settings = root / property_config.FILE_NAME
    shutil.copy2(settings if settings.exists() else CONFIG.file, stage / property_config.FILE_NAME)
    # The pack's private modules, which those settings turn on by name. Without them every staged export failed, December 20 to 21.
    if (root / 'modules').exists():
        shutil.copytree(root / 'modules', stage / 'modules', ignore=shutil.ignore_patterns('__pycache__'))
    for name in ('data', 'reports', PDF_DIR):
        (stage / name).mkdir(parents=True, exist_ok=True)
    for file in (root / 'data').iterdir():
        if file.is_file():
            if file.suffix == '.tif':
                (stage / 'data' / file.name).symlink_to(file)
            else:
                shutil.copy2(file, stage / 'data' / file.name)
    (stage / 'data/map-versions').symlink_to(root / 'data/map-versions', target_is_directory=True)
    (stage / 'sources').symlink_to(root / 'sources', target_is_directory=True)
    shutil.copy2(root / 'reports/terrain-inventory.json', stage / 'reports/terrain-inventory.json')
    # The phone package carries the tractor trail study, which build_ios_map.py copies in from here.
    # Only a pack with that study has it. Without this check every other pack's exports failed after an import.
    study = 'reports/tractor-routes/web.geojson'
    if (root / study).exists():
        (stage / study).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / study, stage / study)
    # publish/rebuild only touch the isolated stage. Immutable snapshots are read-only inputs.
    run(stage, 'map_versions.py', 'publish', revision, '--message', reason)
    files = list(REQUIRED)
    phone = phone and (root / 'ios/HomeMap').exists()
    if phone:
        # The package's images, so the build can leave them alone when their pixels haven't changed.
        (stage / 'ios/HomeMap').mkdir(parents=True, exist_ok=True)
        for image in (root / 'ios/HomeMap').glob('*.png'):
            shutil.copy2(image, stage / 'ios/HomeMap' / image.name)
        # The last build's scenery key and files, so unchanged grounds, sheets and glyph places aren't made again (about 20 s).
        (stage / 'ios/HomeMap/native').mkdir(exist_ok=True)
        for made in (root / 'ios/HomeMap/native').glob('scenery*'):
            shutil.copy2(made, stage / 'ios/HomeMap/native' / made.name)
        if (root / 'reports/ios-map-package.json').exists():
            shutil.copy2(root / 'reports/ios-map-package.json', stage / 'reports/ios-map-package.json')
        # The 3D view's trees and buildings, which the package carries (build_ios_map.TREES_3D), read-only like sources. Every
        # staged export failed without them from December 2, when 3D joined the package, to December 3.
        trees = f'{CONFIG.paths.hosted}/trees3d'
        (stage / trees).parent.mkdir(parents=True, exist_ok=True)
        (stage / trees).symlink_to(root / trees, target_is_directory=True)
    # The PDF and the phone package both read the published stage and write files the other never reads (output/pdf/ and
    # tmp/pdfs/; ios/HomeMap/), so they run side by side: about 15 s to 9 a publish (code audit pass 6, December 1, 2026).
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(run, stage, 'export_pdf.py')] + ([pool.submit(run, stage, 'build_ios_map.py')] if phone else [])
        for job in jobs:
            job.result()
    if phone:
        files += [str(p.relative_to(stage)) for p in (stage / 'ios/HomeMap').rglob('*') if p.is_file()]
        files.append('reports/ios-map-package.json')
    # Remove staging absolute paths from reports delivered with the project.
    for name in files:
        p = stage / name
        if not p.is_file():
            raise RuntimeError(f'A required output was not generated: {name}')
        if name.startswith('reports/'):
            p.write_text(p.read_text().replace(str(stage), str(root)))
    if versions.read(stage / 'data/map-current.json')['revision'] != revision:
        raise RuntimeError('The staged selection does not match the reviewed draft.')
    for name, field in [('reports/gis-validation.json', 'map_revision'), ('reports/pdf-map-export.json', 'revision')]:
        if versions.read(stage / name).get(field) != revision:
            raise RuntimeError('A staged output belongs to a different map revision.')
    return files


def _replace_file(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name('.' + target.name + '.install')
    try:
        with source.open('rb') as src, temporary.open('wb') as dst:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def _restore(job):
    root = versions.ROOT
    backup = root / 'data/.import-recovery' / job['id'] / 'backup'
    for item in job['files']:
        target = root / item['path']
        if item['existed']:
            _replace_file(backup / item['path'], target)
        else:
            target.unlink(missing_ok=True)
        target.with_name('.' + target.name + '.install').unlink(missing_ok=True)
    job['phase'] = 'recovered'
    job['recovered_at'] = now()
    database(versions.ROOT).put_job(job)


@versions.locked
def recover_pending():
    """Run before serving the map, or before any map writer proceeds."""
    for job in database(versions.ROOT).jobs():
        if job.get('phase') == 'installing':
            _restore(job)
        elif job.get('phase') == 'selecting':
            recover_selection(job)
    from output_jobs import recover_installations
    recover_installations()


def last_import():
    jobs = database(versions.ROOT).jobs()
    committed = sorted((j for j in jobs if j.get('phase') == 'committed'), key=lambda j: j['finished_at'], reverse=True)
    latest = committed[0] if committed else None
    if latest:
        return {'id': latest['id'], 'kind': latest['kind'], 'revision': latest['revision'], 'previous_revision': latest['previous_revision'],
                'can_undo': latest['kind'] in UNDO_REASONS and versions.current()['revision'] == latest['revision'],
                'result': latest['result']}
    return None


def publish_outputs(revision, reason, job, builder=None):
    root = versions.ROOT
    recovery = root / 'data/.import-recovery' / job['id']
    recovery.mkdir(parents=True, exist_ok=True)
    stage = recovery / 'stage'
    stage.mkdir()
    job.update(phase='building', revision=revision)
    database(versions.ROOT).put_job(job)
    files = (builder or prepare_outputs)(stage, revision, reason)
    # Put the selection pointer last. Server readers share the publication lock.
    files = sorted(set(files) - {'data/map-current.json'}) + ['data/map-current.json']
    entries = []
    for name in files:
        target = root / name
        existed = target.exists()
        if existed:
            backup = recovery / 'backup' / name
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
        entries.append({'path': name, 'existed': existed})
    job.update(files=entries, phase='installing')
    database(versions.ROOT).put_job(job)
    try:
        for item in entries:
            _replace_file(stage / item['path'], root / item['path'])
        job.update(phase='committed', finished_at=now())
        database(versions.ROOT).put_job(job)
    except BaseException:
        _restore(job)
        raise
    shutil.rmtree(recovery, ignore_errors=True)
    return job['result']


@versions.locked
def publish_draft(body, builder=None, illustration=True, background=False):
    recover_pending()
    d = load_draft(body.get('id'))
    if d.get('result'):
        return d['result']
    # Recover the successful result if the process stopped just after commit.
    for j in database(versions.ROOT).jobs():
        if j.get('draft_id') == d['id'] and j.get('draft_version') == d['version'] and j.get('phase') == 'committed':
            d.update(status='published', result=j['result'])
            save_draft(d)
            return d['result']
    if d['status'] != 'draft' or body.get('version') != d['version']:
        raise ImportConflict('The draft changed. Reopen it before publishing.')
    reviewed = preview(d)
    if reviewed['stale']:
        raise ImportConflict('The map changed. Review this draft against the current map before publishing.')
    if body.get('review_hash') != reviewed['review_hash']:
        raise ImportConflict('The reviewed geometry changed. Refresh the preview before publishing.')
    if reviewed['undecided']:
        raise ValueError('Answer every stretch before adding them.')
    if not reviewed['core']['features']:
        raise ValueError('Keep at least one stretch to add it to the map.')
    base, core, proposals = build_geometry(d)
    original_ids = {f['id'] for f in base['features']}
    raw = versions.read(versions.revision_dir(d['base_revision']) / 'raw.geojson')
    known = {f['id'] for f in raw['features']}
    for f in d['raw']['features']:
        if f['id'] not in known:
            raw['features'].append(copy.deepcopy(f))
            known.add(f['id'])
    archive = versions.ROOT / 'sources/imports' / d['source_sha256']
    archive.mkdir(parents=True, exist_ok=True)
    source = archive / ('source.' + d['format'])
    original = draft_source(d)
    if source.exists() and versions.digest(source) != d['source_sha256']:
        raise RuntimeError('The retained source checksum does not match. Original files were preserved.')
    if not source.exists():
        temporary=source.with_name('.'+source.name+'.install')
        try:
            with temporary.open('wb') as stream:
                stream.write(original);stream.flush();os.fsync(stream.fileno())
            os.replace(temporary,source)
        finally:temporary.unlink(missing_ok=True)
    metadata = archive / 'source.json'
    if not metadata.exists():
        atomic_write(metadata, {k: d[k] for k in ('filename', 'source_sha256', 'format', 'created_at')})
    names = [p['name'] for p in reviewed['parts'] if p['decision'] in ('cleared', 'potential') and not p['duplicate']]
    reason = 'Reviewed trail import: ' + ', '.join(names)
    if d.get('prepared_hash') == reviewed['review_hash'] and d.get('prepared_revision'):
        revision = d['prepared_revision']
        versions.load_revision(revision)
    else:
        revision = versions.save_revision(core, reason, raw)
        d.update(prepared_revision=revision, prepared_hash=reviewed['review_hash'])
        save_draft(d)
    result = {'revision': revision, 'previous_revision': d['base_revision'], 'added_sections': len(reviewed['core']['features']),
              'affected_route_segments': [uid for uid in original_ids if uid not in {f['id'] for f in core['features']}],
              'outputs': {'map': revision, 'pdf': revision, 'gis': revision,
                          'ios_bundle': revision if (versions.ROOT / 'ios/HomeMap').exists() else None,
                          'installed_phone': 'Install an updated app build to get this map.',
                          'illustration': 'Previous edition retained; candidate needs review.'}}
    # Illustration publication stays explicit even when a candidate builds cleanly.
    if illustration and not background and (versions.ROOT / 'styles/illustrated.json').exists():
        try:
            run(versions.ROOT, 'build_illustrated_map.py', '--revision', revision)
            candidates = list((versions.ROOT / 'artwork/illustrated-builds').glob(revision + '-*/review.html'))
            if candidates:
                result['illustration_candidate'] = str(candidates[0].relative_to(versions.ROOT))
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            result['outputs']['illustration'] = 'Candidate build needs retry; previous edition retained.'
            result['illustration_build_error'] = str(error)
    job = {'id': uuid.uuid4().hex, 'kind': 'import', 'draft_id': d['id'], 'draft_version': d['version'],
           'previous_revision': d['base_revision'], 'review_hash': reviewed['review_hash'],
           'source_sha256': d['source_sha256'], 'reviewed_connections': proposals,
           'created_at': now(), 'result': result}
    if background:
        result['outputs'].update(pdf='pending',gis='pending',ios_bundle='pending')
        return publish_selection(revision,reason,job,d)
    result = publish_outputs(revision, reason, job, builder)
    d.update(status='published', result=result)
    save_draft(d)
    return result


def draft_source(d):
    return database(versions.ROOT).source(d['source_sha256'])


def recover_selection(job):
    db=database(versions.ROOT)
    pointer=versions.read(versions.ROOT/'data/map-current.json')
    if pointer['revision'] == job['revision']:
        with db.transaction() as con:
            db.select(pointer,versions.read(versions.ROOT/'data/map-publications.json'),con)
            con.execute("INSERT INTO output_jobs(revision,status,updated_at) VALUES(?,'pending',?) ON CONFLICT(revision) DO NOTHING",(job['revision'],stamp()))
            if job.get('draft_id'):
                draft=db.draft(job['draft_id'])
                draft.update(status='published',result=job['result'])
                save_draft(draft)
            job.update(phase='committed',finished_at=now())
            db.put_job(job,con)
    else:
        job.update(phase='interrupted',error='Selection was not installed; draft retained for retry.')
        db.put_job(job)


def publish_selection(revision,reason,job,draft=None):
    """Commit reviewed application records now; durable exports run afterward."""
    db=database(versions.ROOT)
    previous=versions.current()
    previous_history=versions.read(versions.ROOT/'data/map-publications.json')
    job.update(phase='selecting',revision=revision)
    db.put_job(job)  # Durable intent allows recovery across the selection-file mirror.
    try:
        with db.transaction() as con:
            versions.publish(revision,reason,materialize_outputs=False,queue=True)
            job.update(phase='committed',finished_at=now())
            db.put_job(job,con)
            if draft:
                draft.update(status='published',result=job['result'])
                save_draft(draft)
    except BaseException:
        versions.write(versions.ROOT/'data/map-current.json',previous)
        versions.write(versions.ROOT/'data/map-publications.json',previous_history)
        raise
    return job['result']


@versions.locked
def undo_import(body, builder=None, background=False):
    recover_pending()
    for job in database(versions.ROOT).jobs():
        if job.get('undoes_id') == body.get('job_id') and job.get('phase') == 'committed':
            return job['result']
    latest = last_import()
    if not latest or latest['id'] != body.get('job_id') or not latest['can_undo'] or body.get('base_revision') != versions.current()['revision']:
        raise ImportConflict('Only the latest import or removal can be undone before another map change. Your map is retained.')
    revision = latest['previous_revision']
    job = {'id': uuid.uuid4().hex, 'kind': 'undo', 'undoes_id': latest['id'], 'previous_revision': latest['revision'], 'created_at': now(),
           'result': {'revision': revision, 'undone_revision': latest['revision']}}
    reason = UNDO_REASONS[latest['kind']]
    if background:return publish_selection(revision,reason,job)
    return publish_outputs(revision, reason, job, builder)


@versions.locked
def remove_trails(body):
    """Publish a revision without the chosen trails. Archives and raw sources stay intact."""
    recover_pending()
    selected = versions.current()['revision']
    if body.get('base_revision') != selected:
        raise ImportConflict('The map changed. Reload it before removing trails. Nothing was removed.')
    core = versions.read(versions.revision_dir(selected) / 'core.geojson')
    names, chosen = _remove(core, body.get('feature_ids'))
    reason = 'Removed trail segments: ' + ', '.join(names)
    revision = versions.save_revision(core, reason)
    routes = [r['name'] for r in database(versions.ROOT).routes()['routes'] if any(s['feature_id'] in chosen for s in r['segments'])]
    result = {'revision': revision, 'previous_revision': selected, 'removed_sections': len(chosen), 'removed_names': names,
              'affected_routes': routes,
              'outputs': {'map': revision, 'pdf': 'pending', 'gis': 'pending', 'ios_bundle': 'pending',
                          'installed_phone': 'Install an updated app build to get this map.',
                          'illustration': 'Previous edition retained; candidate needs review.'}}
    job = {'id': uuid.uuid4().hex, 'kind': 'removal', 'previous_revision': selected, 'removed_ids': sorted(chosen),
           'created_at': now(), 'result': result}
    return publish_selection(revision, reason, job)


def _remove(core, ids):
    """Take the chosen trails out of `core`. Returns their names and IDs. The hosted map's Worker ports this
    (cloud/src/trail-edits.ts), and scripts/test_trail_edit_parity.py keeps the two in step."""
    if not isinstance(ids, list) or not ids or len(ids) > 200 or not all(isinstance(uid, str) for uid in ids):
        raise ValueError('Choose at least one trail segment to remove.')
    chosen = set(ids)
    trails = {f['id']: f for f in core['features'] if f['properties'].get('category') in JOINABLE and f['geometry']['type'] == 'LineString'}
    if not chosen <= trails.keys():
        raise ValueError('Only trail segments on the current map can be removed.')
    if not {uid for uid, f in trails.items() if f['properties']['category'] == 'existing'} - chosen:
        raise ValueError('Keep at least one trail segment on the map.')
    names = [trails[uid]['properties']['name'] for uid in trails if uid in chosen]
    core['features'] = [f for f in core['features'] if f['id'] not in chosen]
    return names, chosen


def _edit_trails(body, kind, reason, change):
    """A one-step edit to the current map: a new revision, undoable until the next change."""
    recover_pending()
    selected = versions.current()['revision']
    if body.get('base_revision') != selected:
        raise ImportConflict('The map changed. Reload it and try again. Nothing was saved.')
    core = versions.read(versions.revision_dir(selected) / 'core.geojson')
    summary, removed = change(core)
    routes = [r['name'] for r in database(versions.ROOT).routes()['routes'] if any(s['feature_id'] in removed for s in r['segments'])]
    revision = versions.save_revision(core, reason(summary))
    result = {'revision': revision, 'previous_revision': selected, 'summary': summary, 'affected_routes': routes,
              'outputs': {'map': revision, 'pdf': 'pending', 'gis': 'pending', 'ios_bundle': 'pending',
                          'illustration': 'Previous edition retained; candidate needs review.'}}
    job = {'id': uuid.uuid4().hex, 'kind': kind, 'previous_revision': selected, 'created_at': now(), 'result': result}
    return publish_selection(revision, reason(summary), job)


@versions.locked
def mark_cleared(body):
    """A potential trail has been cut: it joins the real trails, keeping its ID."""
    return _edit_trails(body, 'status', lambda name: f'Marked cleared: {name}', lambda core: _mark_cleared(core, body.get('feature_id')))


def _mark_cleared(core, uid):
    """Make a potential trail in `core` a trail. Returns its name and no removed IDs."""
    f = next((f for f in core['features'] if f['id'] == uid and f['properties'].get('category') == 'potential'), None)
    if f is None:
        raise ValueError('Only a potential trail on the current map can be marked cleared.')
    f['properties'].update(STATUS['cleared'])
    f['properties'].update(annotate({'type': 'FeatureCollection', 'features': [f]})[0]['features'][0]['properties'])
    return f['properties']['name'], set()


#: The longest name a neighbor's parcel takes, as the hosted map's Worker checks it too.
PARCEL_NAME_LIMIT = 60


@versions.locked
def name_parcel(body):
    """Dan's name for a neighbor, shown on their parcel. The owner of record stays as the town lists it.

    An empty name shows none. Only a neighbor's parcel takes one, so the owner's land never carries a name."""
    name = body.get('name')
    if not isinstance(name, str) or len(name.strip()) > PARCEL_NAME_LIMIT:
        raise ValueError(f'A neighbor name is at most {PARCEL_NAME_LIMIT} characters.')
    name = ' '.join(name.split())
    def change(core):
        f = next((f for f in core['features'] if f['id'] == body.get('feature_id') and f['properties'].get('category') == 'boundary'
                  and f['properties'].get('parcel_role') == 'neighbor'), None)
        if f is None:
            raise ValueError("Only a neighbor's parcel on the current map can be named.")
        f['properties'].update({'neighbor_name': name, 'neighbor_name_basis': 'edited on the map'})
        return f"{f['properties'].get('parcel_id') or f['id']}: {name or 'no name'}", set()
    return _edit_trails(body, 'parcel_name', lambda summary: f'Named neighbor parcel {summary}', change)


def chain(pieces):
    """Put trails in end-to-end order, or say they don't make one line."""
    ends = lambda f: (tuple(f['geometry']['coordinates'][0][:2]), tuple(f['geometry']['coordinates'][-1][:2]))
    for first in pieces:
        for tip in ends(first):
            order, left, at = [first], [f for f in pieces if f is not first], tip
            while left:
                # Ends that differ only in the last digits meet (merge_short_segments.meets).
                following = [f for f in left if any(meets(at, end) for end in ends(f))]
                if len(following) != 1:
                    break
                a, b = ends(following[0])
                at = b if meets(a, at) else a
                order.append(following[0])
                left.remove(following[0])
            if not left:
                return order
    raise ValueError('Only trails that meet end to end can be combined.')


def _measured(f):
    """Refresh a trail's length and mileage label from its line. A pinned label stays where its owner put it."""
    p = f['properties']
    anchor = p.get('label_anchor_coordinates') if p.get('label_pinned') else None
    p.update(annotate({'type': 'FeatureCollection', 'features': [f]})[0]['features'][0]['properties'])
    if anchor:
        p['label_anchor_coordinates'] = anchor


def _line_digest(coordinates):
    """Says later whether a part's line is still exactly what was combined."""
    return hashlib.sha256(json.dumps(coordinates, separators=(',', ':')).encode()).hexdigest()


def _ranges(coordinates, parts):
    """Each part's first and last vertex on the line, or None if a stored break isn't there any more."""
    where = {}
    for index, c in enumerate(coordinates):
        where.setdefault(tuple(c[:2]), []).append(index)
    ranges, at = [], 0
    if parts[0]['start'][:2] != coordinates[0][:2]:
        return None
    for part in parts:
        spots = where.get(tuple(part['end'][:2]), [])
        if part['end_repeat'] >= len(spots) or spots[part['end_repeat']] <= at:
            return None
        ranges.append((at, spots[part['end_repeat']]))
        at = spots[part['end_repeat']]
    return ranges if at == len(coordinates) - 1 else None


def _no_longer_matches(name):
    return ValueError(f"{name} has changed since it was combined, so its parts can't be found. Nothing was saved.")


def _same_line(a, b):
    """The same vertices, allowing the noise `meets` allows."""
    return len(a) == len(b) and all(meets(p, q) for p, q in zip(a, b))


def _joined_parts(pieces, line):
    """The pieces' parts in order along the joined line. A piece that was combined before lends its own parts, so the list stays flat."""
    joined, at = [], 0
    for f in pieces:
        coordinates = f['geometry']['coordinates']
        last = len(coordinates) - 1
        stored = f['properties'].get('parts')
        if stored:
            ranges = _ranges(coordinates, stored)
            if ranges is None:
                raise _no_longer_matches(f['properties']['name'])
            spans = list(zip(stored, ranges))
        else:
            spans = [({'id': f['id'], 'name': f['properties']['name'], 'properties': copy.deepcopy(f['properties']),
                       'reversed': False, 'line_digest': _line_digest(coordinates)}, (0, last))]
        # The joined line keeps one copy of an end that differed in the last digits, so this matches to within that.
        if not _same_line(line[at:at + last + 1], coordinates):
            spans = [({**part, 'reversed': not part['reversed']}, (last - b, last - a)) for part, (a, b) in reversed(spans)]
        for part, (a, b) in spans:
            # A coordinate, not a vertex count, so a vertex added later doesn't lose the break. The line can pass a point twice.
            joined.append({**part, 'start': line[at + a], 'end': line[at + b], 'end_repeat': sum(c[:2] == line[at + b][:2] for c in line[:at + b])})
        at += last
    return joined


def _combine(core, ids, name=None):
    """Join trails in `core`. Returns the names involved, the combined one first, and the IDs that left the map."""
    trails = {f['id']: f for f in core['features'] if f['properties'].get('category') in JOINABLE and f['geometry']['type'] == 'LineString'}
    if not set(ids) <= trails.keys():
        raise ValueError('Only trails on the current map can be combined.')
    chosen = [trails[uid] for uid in dict.fromkeys(ids)]
    if len({f['properties']['category'] for f in chosen}) > 1:
        raise ValueError('Only trails of the same kind can be combined.')
    pieces = chain(chosen)
    length = lambda f: transform(to_m, shape(f['geometry'])).length
    keep = max(pieces, key=lambda f: (bool(f['properties'].get('label_pinned')), length(f)))
    others = [f for f in pieces if f is not keep]
    p = keep['properties']
    line = join([f['geometry']['coordinates'] for f in pieces])
    parts = _joined_parts(pieces, line)
    keep['geometry']['coordinates'] = line
    old_names = [f['properties']['name'] for f in others] + ([p['name']] if name and name != p['name'] else [])
    p['merged_from_ids'] = [*p.get('merged_from_ids', []), *[f['id'] for f in others]]
    p['merged_old_names'] = [*p.get('merged_old_names', []), *old_names]
    p['source_ids'] = sorted({s for f in pieces for s in f['properties']['source_ids']})
    p['parts'] = parts
    p['name'] = name or p['name']
    _measured(keep)
    removed = {f['id'] for f in others}
    core['features'] = [f for f in core['features'] if f['id'] not in removed]
    return [p['name'], *old_names], removed


def _split(core, uid):
    """Put a combined trail's parts back in `core`. Returns its name then its parts' names, and its own ID, since routes that used it now differ."""
    f = next((f for f in core['features'] if f['id'] == uid and f['properties'].get('category') in JOINABLE and f['geometry']['type'] == 'LineString'), None)
    if f is None:
        raise ValueError('Only a trail on the current map can be broken into parts.')
    name, parts = f['properties']['name'], f['properties'].get('parts')
    if not parts:
        if f['properties'].get('merged_from_ids'):
            raise ValueError(f"{name} was merged before parts were remembered. Its breaks were never stored, so it can't be broken apart.")
        raise ValueError(f'{name} is not a combined trail.')
    line = f['geometry']['coordinates']
    ranges = _ranges(line, parts)
    if ranges is None:
        raise _no_longer_matches(name)
    taken = {g['id'] for g in core['features'] if g is not f}
    clash = [part['name'] for part in parts if part['id'] in taken]
    if clash:
        raise ValueError(f"Another feature now has the same ID as {', '.join(clash)}. Nothing was saved.")
    restored = []
    for part, (a, b) in zip(parts, ranges):
        coordinates = line[a:b + 1][::-1] if part['reversed'] else line[a:b + 1]
        piece = {'type': 'Feature', 'id': part['id'], 'properties': copy.deepcopy(part['properties']),
                 'geometry': {'type': 'LineString', 'coordinates': coordinates}}
        if _line_digest(coordinates) != part['line_digest']:
            _measured(piece)  # A vertex added since, so its length has to follow the line. Otherwise the properties are exactly what they were.
        restored.append(piece)
    at = core['features'].index(f)
    core['features'][at:at + 1] = restored
    return [name, *[part['name'] for part in parts]], {uid}


def _split_all(core):
    """Break every trail that has stored parts, in one change. One that can't be broken stops them all."""
    combined = [f['id'] for f in core['features'] if f['properties'].get('parts')]
    if not combined:
        raise ValueError('No trail on the current map has stored parts.')
    names, removed = [], set()
    for uid in combined:
        involved, ids = _split(core, uid)
        names.append(involved[0])
        removed |= ids
    return names, removed


@versions.locked
def split_trail(body):
    """Restore one combined trail's parts as separate trails, with their original IDs, names and label data."""
    uid = body.get('feature_id')
    if not isinstance(uid, str):
        raise ValueError('Choose a trail to break into parts.')
    return _edit_trails(body, 'split', lambda names: f'Broke {names[0]} into parts: {", ".join(names[1:])}', lambda core: _split(core, uid))


@versions.locked
def split_all_trails(body):
    """The same, for every trail that has parts, as one revision with one undo."""
    return _edit_trails(body, 'split', lambda names: f'Broke every combined trail into parts: {", ".join(names)}', _split_all)


@versions.locked
def combine_trails(body):
    """Join trails that meet end to end. The piece with a moved label, or else the longest, keeps its ID, name and label, unless a name is given.

    The result remembers its parts, in order, so it can be broken back apart."""
    ids = body.get('feature_ids')
    if not isinstance(ids, list) or not 2 <= len(set(ids)) <= 20 or not all(isinstance(uid, str) for uid in ids):
        raise ValueError('Choose at least two trails to combine.')
    name = clean_name(body['name']) if body.get('name') is not None else None
    return _edit_trails(body, 'combine', lambda names: f'Combined into {names[0]}: {", ".join(names[1:])}', lambda core: _combine(core, ids, name))


CUT_REACH_M = 15.0  # How far from the line a split point may be. The page draws the display line, within 2 m of this one.
JUNCTION_SNAP_M = 4.0  # A point this close to where another trail meets the line goes exactly there.
VERTEX_SNAP_M = 1.0  # One this close to a vertex uses it, rather than adding a vertex beside it.
MIN_PIECE_M = 5.0
MAX_CUTS = 20


def numbered_names(name, count, taken):
    """Names for new pieces: the trail's name with the next free numbers, so splitting "Fox Path 2" again gives "Fox Path 3"."""
    base = re.sub(r' [1-9]\d*$', '', name)
    names, number = [], 2
    while len(names) < count:
        candidate = f'{base} {number}'
        if candidate not in taken and candidate != name:
            names.append(candidate)
        number += 1
    return names


def _cut_points(f, cuts, others):
    """Each split point as a distance along the trail, with the vertex it lands on or the coordinate to add there."""
    coords = f['geometry']['coordinates']
    meters = [to_m(*c[:2]) for c in coords]
    line = LineString(meters)
    along = [0.0]
    for a, b in zip(meters, meters[1:]):
        along.append(along[-1] + math.dist(a, b))
    # Where other trails end on this one, which is where a split is most often wanted.
    meets = [list(c[:2]) for g in others for c in (g['geometry']['coordinates'][0], g['geometry']['coordinates'][-1])]
    meets = [c for c in meets if line.distance(Point(to_m(*c))) <= 0.5]
    name, chosen = f['properties']['name'], []
    for cut in cuts:
        p = Point(to_m(*cut[:2]))
        if line.distance(p) > CUT_REACH_M:
            raise ValueError(f'A split point is more than {CUT_REACH_M:.0f} m from {name}. Nothing was saved.')
        meeting = min(meets, key=lambda c: Point(to_m(*c)).distance(p), default=None)
        if meeting and Point(to_m(*meeting)).distance(p) <= JUNCTION_SNAP_M:
            at = line.project(Point(to_m(*meeting)))
            same = [i for i, c in enumerate(coords) if c[:2] == meeting]
            if same:
                index = min(same, key=lambda i: abs(along[i] - at))
                chosen.append((along[index], index, None))
                continue
            point = meeting
        else:
            at = line.project(p)
            index = min(range(len(coords)), key=lambda i: abs(along[i] - at))
            if abs(along[index] - at) <= VERTEX_SNAP_M:
                chosen.append((along[index], index, None))
                continue
            point = list(to_geo(*line.interpolate(at).coords[0]))
        last = max(i for i in range(len(coords)) if along[i] < at)
        chosen.append((at, None, [*point, *coords[last][2:]]))
    chosen.sort(key=lambda c: c[0])
    ends = [0.0, *[c[0] for c in chosen], along[-1]]
    if min(b - a for a, b in zip(ends, ends[1:])) < MIN_PIECE_M:
        raise ValueError(f'Each piece of {name} has to be at least {MIN_PIECE_M:.0f} m long. Nothing was saved.')
    return chosen, along


def _cut_lines(coords, chosen, along):
    """The trail's line in pieces. Each split point ends one piece and starts the next, so they meet exactly."""
    pieces, head, at = [], [], 0
    for position, index, point in chosen:
        if index is not None:
            pieces.append(head + [list(c) for c in coords[at:index + 1]])
            head, at = [], index
        else:
            last = max(i for i in range(len(coords)) if along[i] < position)
            pieces.append(head + [list(c) for c in coords[at:last + 1]] + [point])
            head, at = [point], last + 1
    pieces.append(head + [list(c) for c in coords[at:]])
    return pieces


def _cut(core, uid, cuts, keep=None, names=None):
    """Split one trail at the given points. The piece at `keep`, or else the longest, keeps its ID, name, notes and label;
    the others are new trails named from it. Returns the names, the kept one first, and the trail's ID, since routes on it change."""
    f = next((f for f in core['features'] if f['id'] == uid and f['properties'].get('category') in JOINABLE and f['geometry']['type'] == 'LineString'), None)
    if f is None:
        raise ValueError('Only a trail on the current map can be split.')
    point = lambda c: isinstance(c, list) and len(c) == 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in c)
    if not isinstance(cuts, list) or not 1 <= len(cuts) <= MAX_CUTS or not all(point(c) for c in cuts):
        raise ValueError('Choose where to split the trail.')
    others = [g for g in core['features'] if g is not f and g['properties'].get('category') in JOINABLE and g['geometry']['type'] == 'LineString']
    chosen, along = _cut_points(f, cuts, others)
    lines = _cut_lines(f['geometry']['coordinates'], chosen, along)
    lengths = [b - a for a, b in zip([0.0, *[c[0] for c in chosen]], [*[c[0] for c in chosen], along[-1]])]
    if keep is None:
        keep = max(range(len(lines)), key=lambda k: lengths[k])
    if not isinstance(keep, int) or isinstance(keep, bool) or not 0 <= keep < len(lines):
        raise ValueError('Choose which piece keeps the name.')
    p, name = f['properties'], f['properties']['name']
    taken = {g['properties'].get('name') for g in core['features'] if g is not f}
    if names is None:
        new = iter(numbered_names(name, len(lines) - 1, taken))
        names = [name if k == keep else next(new) for k in range(len(lines))]
    if not isinstance(names, list) or len(names) != len(lines):
        raise ValueError('Give each piece a name.')
    names = [clean_name(n) for n in names]
    if len(set(names)) != len(names):
        raise ValueError('Give each piece its own name.')
    # A moved distance label stays with the piece it sits on.
    pinned = p.get('label_position_coordinates') if p.get('label_pinned') else None
    near = (min(range(len(lines)), key=lambda k: transform(to_m, LineString([c[:2] for c in lines[k]])).distance(Point(to_m(*pinned[:2]))))
            if pinned else None)
    ids = {g['id'] for g in core['features']}
    pieces = []
    for k, coordinates in enumerate(lines):
        props = copy.deepcopy(p)
        props.pop('parts', None)  # Stored breaks no longer match the line. Undo brings them back.
        if k == keep:
            piece_id = uid
        else:
            piece_id = 'split-' + hashlib.sha256(json.dumps([uid, coordinates[0][:2], coordinates[-1][:2]]).encode()).hexdigest()[:16]
            if piece_id in ids:
                raise ValueError(f'A feature already has the ID {piece_id}. Nothing was saved.')
            ids.add(piece_id)
            for field in ('merged_from_ids', 'merged_old_names', 'previous_name', 'former_species_name'):
                props.pop(field, None)
            props.update(split_from_id=uid, split_from_name=name)  # Its source fields still say where the line came from.
        if k != near:
            for field in ('label_pinned', 'label_position_coordinates', 'label_anchor_coordinates'):
                props.pop(field, None)
        props['name'] = names[k]
        if 'vertex_count' in props:
            props['vertex_count'] = len(coordinates)
        piece = {**{key: value for key, value in f.items() if key not in ('id', 'properties', 'geometry')}, 'type': 'Feature', 'id': piece_id,
                 'properties': props, 'geometry': {**f['geometry'], 'coordinates': coordinates}}
        _measured(piece)
        pieces.append(piece)
    at = core['features'].index(f)
    core['features'][at:at + 1] = pieces
    return [names[keep], *[n for k, n in enumerate(names) if k != keep]], {uid}


@versions.locked
def cut_trail(body):
    """Split a trail into pieces at points along it, as one revision with one undo."""
    uid = body.get('feature_id')
    if not isinstance(uid, str):
        raise ValueError('Choose a trail to split.')
    return _edit_trails(body, 'cut', lambda names: f'Split {names[0]} into {len(names)} trails: {", ".join(names[1:])}',
                        lambda core: _cut(core, uid, body.get('cuts'), body.get('keep'), body.get('names')))
