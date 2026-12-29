"""Local GPX/KML review: each stretch no trail covers becomes one card to keep or skip.

Drafts and original upload bytes are durable but never enter the selected map.
The browser sends edit operations, never authoritative geographic replacements.
New trails stay new: one that joins another ends on it, and the other keeps its ID, name and labels.
"""
from pathlib import Path
from datetime import datetime, timezone
import base64
import copy
import hashlib
import json
import math
import re
import uuid
import xml.etree.ElementTree as ET
from shapely import force_2d
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform, unary_union
import map_versions as versions
from off_trail import stretches
from smooth_trails import to_m, to_geo
from segment_distances import annotate
from app_database import database

MAX_BYTES = 4 * 1024 * 1024
MAX_POINTS = 20000
MAX_PARTS = 200
SEARCH_M = 12.0  # Bounded candidate search, never a sufficient connection rule.
REMEMBERED_M = 15.0  # A later hike along a skipped stretch: about 4 times the GPS range across a line.
REMEMBERED_SHARE = 0.8
MIN_TRIMMED_M = 5.0
JOINABLE = ('existing', 'potential')
DECISIONS = ('cleared', 'potential', 'skip')
# What each answer on a card means on the map. Anything that selects `existing` leaves a potential trail out.
STATUS = {
    'cleared': {'category': 'existing', 'feature_type': 'trail', 'vehicle_access': 'drivable (owner reported)',
                'surface_status': 'Existing cleared/graded trail (owner reported)',
                'classification_basis': 'Owner marked cleared in trail review'},
    'potential': {'category': 'potential', 'feature_type': 'potential', 'vehicle_access': 'no',
                  'surface_status': 'Potential trail; not cleared',
                  'classification_basis': 'Owner marked potential in trail review'},
}


class ImportConflict(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def hashed(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def fc(features):
    return {'type': 'FeatureCollection', 'features': features}


def local_tag(element):
    return element.tag.rsplit('}', 1)[-1]


def child_text(element, name):
    return next((c.text or '' for c in element if local_tag(c) == name), '')


def coordinate(lon, lat):
    try:
        x, y = float(lon), float(lat)
    except (TypeError, ValueError):
        raise ValueError('A trail contains an unreadable coordinate.') from None
    if not (math.isfinite(x) and math.isfinite(y) and -180 <= x <= 180 and -85 <= y <= 85):
        raise ValueError('Trail coordinates must be finite longitude/latitude between 85° south and north.')
    return [x, y]


def canonical(coords):
    points = [tuple(round(v, 7) for v in c[:2]) for c in coords]
    # Duplicate points and reversed order do not create a second trail.
    points = [p for i, p in enumerate(points) if not i or p != points[i - 1]]
    return tuple(min(points, points[::-1]))


def new_trail_name(times):
    """Named for its day when the source says which."""
    try:
        day = datetime.fromisoformat(times[0].replace('Z', '+00:00')).astimezone()
    except (IndexError, ValueError, AttributeError, TypeError):
        return 'New trail'
    return f'New trail, {day:%b} {day.day}'


def parse_file(data, filename):
    if not data or len(data) > MAX_BYTES:
        raise ValueError('Choose a GPX or KML file up to 4 MB.')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValueError('Use an onX GPX or KML export encoded as UTF-8.') from None
    if re.search(r'<!\s*(DOCTYPE|ENTITY)', text, re.I):
        raise ValueError('XML document types and external entities are not supported.')
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise ValueError('The file is not readable GPX or KML XML.') from None
    kind = local_tag(root).lower()
    if kind not in ('gpx', 'kml'):
        raise ValueError('Choose a GPX or KML trail export.')
    source_hash = hashlib.sha256(data).hexdigest()
    parts, unsupported, point_count = [], {'waypoints': 0, 'areas': 0, 'other': 0}, 0

    def add(name, coords, samples, metadata, broken):
        nonlocal point_count
        point_count += len(coords)
        if point_count > MAX_POINTS or len(parts) >= MAX_PARTS:
            raise ValueError('Import up to 200 trail sections and 20,000 points at a time.')
        clean = [c for i, c in enumerate(coords) if not i or c != coords[i - 1]]
        length = transform(to_m, LineString(clean)).length if len(clean) >= 2 else 0
        if not math.isfinite(length):
            raise ValueError('This trail is outside the supported local projection. Choose an export from around your property.')
        if len(clean) < 2 or length < .1:
            unsupported['other'] += 1
            return
        uid = f'import-{source_hash[:20]}-{len(parts) + 1}'
        times = [s.get('time') for s in samples if s.get('time')]
        props = {'name': (name.strip() or new_trail_name(times))[:100],
                 'source_name': name, 'source_id': uid, 'source_ids': [uid],
                 'onx_source_id': metadata.get('id'), 'source_file': Path(filename).name,
                 'source_format': kind.upper(), 'source_sha256': source_hash,
                 'source_metadata': metadata, 'samples': samples,
                 'category': 'existing', 'disposition': 'keep', 'feature_type': 'trail',
                 'accuracy': 'unknown', 'vehicle_access': 'unverified',
                 'acquisition': 'Imported recording or drawn line; reviewed by owner',
                 'surface_status': 'Owner-added trail; surface conditions unverified',
                 'classification_basis': 'Selected in the trail import review',
                 'timestamp_start': min(times) if times else None,
                 'timestamp_end': max(times) if times else None,
                 'recording_break': broken, 'geometry_role': 'retained source line'}
        parts.append({'type': 'Feature', 'id': uid, 'properties': props,
                      'geometry': {'type': 'LineString', 'coordinates': coords}})

    if kind == 'gpx':
        for element in root:
            tag = local_tag(element)
            if tag == 'wpt':
                unsupported['waypoints'] += 1
                continue
            if tag not in ('trk', 'rte'):
                continue
            name = child_text(element, 'name')
            desc = child_text(element, 'desc')
            meta = dict(s.split('=', 1) for s in desc.splitlines() if '=' in s)
            meta['description'] = desc
            for ext in element.iter():
                if local_tag(ext) in ('id', 'uuid') and ext.text:
                    meta.setdefault('id', ext.text)
            groups = [e for e in element if local_tag(e) == 'trkseg'] if tag == 'trk' else [element]
            for group in groups:
                coords, samples = [], []
                chunks = []
                previous_time = None
                for p in group:
                    if local_tag(p) not in ('trkpt', 'rtept'):
                        continue
                    c = coordinate(p.get('lon'), p.get('lat'))
                    timestamp = child_text(p, 'time') or None
                    try:
                        parsed_time = datetime.fromisoformat(timestamp.replace('Z', '+00:00')) if timestamp else None
                        gap = (parsed_time - previous_time).total_seconds() if parsed_time and previous_time else 0
                    except (ValueError, TypeError):
                        parsed_time, gap = None, 0
                    if gap > 120 or gap < 0:
                        chunks.append((coords, samples))
                        coords, samples = [], []
                    previous_time = parsed_time
                    coords.append(c)
                    samples.append({'coordinates': c, 'time': timestamp,
                                    'elevation': child_text(p, 'ele') or None})
                chunks.append((coords, samples))
                for cs, ss in chunks:
                    add(name, cs, ss, meta, len(groups) > 1 or len(chunks) > 1)
    else:
        for place in root.iter():
            if local_tag(place) != 'Placemark':
                continue
            name, desc = child_text(place, 'name'), child_text(place, 'description')
            meta = {'description': desc}
            for entry in place.iter():
                if local_tag(entry) == 'Data' and entry.get('name'):
                    meta[entry.get('name')] = child_text(entry, 'value')
            lines = [e for e in place.iter() if local_tag(e) == 'LineString']
            unsupported['waypoints'] += sum(local_tag(e) == 'Point' for e in place.iter())
            unsupported['areas'] += sum(local_tag(e) == 'Polygon' for e in place.iter())
            for line in lines:
                coords, samples = [], []
                for item in child_text(line, 'coordinates').split():
                    values = item.split(',')
                    if len(values) < 2:
                        raise ValueError('A KML line has an unreadable coordinate.')
                    c = coordinate(*values[:2])
                    coords.append(c)
                    samples.append({'coordinates': c, 'elevation': values[2] if len(values) > 2 else None})
                add(name, coords, samples, meta, len(lines) > 1)
            if not lines and not any(local_tag(e) in ('Point', 'Polygon') for e in place.iter()):
                unsupported['other'] += 1
    if not parts:
        raise ValueError('No usable trail lines found. Waypoints and areas are not imported here.')
    return {'features': parts, 'unsupported': unsupported, 'source_sha256': source_hash, 'format': kind}


def validate_draft_id(uid):
    if not isinstance(uid, str) or not re.fullmatch(r'[a-f0-9]{32}', uid):
        raise ValueError('Invalid import draft.')
    return uid


def upgraded(d):
    """A draft from the old section list reopens as cards, cut again from its retained source."""
    if d.get('schema_version', 1) < 2 and d.get('status') == 'draft':
        revision = versions.current()['revision']
        d.update(schema_version=2, base_revision=revision, state={'parts': card_parts(d['raw']['features'], revision), 'connections': {}})
        for key in ('initial', 'undo', 'redo'):
            d.pop(key, None)
    return d


def load_draft(uid):
    validate_draft_id(uid)
    return upgraded(database(versions.ROOT).draft(uid))


def save_draft(draft):
    draft['updated_at'] = now()
    database(versions.ROOT).put_draft(draft)


def list_drafts():
    return database(versions.ROOT).list_drafts()


def joinable(features):
    return [f for f in features if f['properties'].get('category') in JOINABLE and f['geometry']['type'] == 'LineString'
            and f['properties'].get('disposition') != 'exclude']


def between(coords, line, start, end):
    """A line's own vertices between two distances, with exact ends, and which vertices those were."""
    points, along = list(line.coords), [0.0]
    for a, b in zip(points, points[1:]):
        along.append(along[-1] + math.dist(a[:2], b[:2]))
    inside = [i for i, d in enumerate(along) if start < d < end]
    point = lambda d: list(transform(to_geo, line.interpolate(d)).coords[0])[:2]
    return [coords[0] if start <= 0 else point(start), *[coords[i] for i in inside], coords[-1] if end >= line.length else point(end)], inside


def piece(f, line, start, end, ordinal):
    """One card's worth of a source line, keeping that part's samples."""
    result = copy.deepcopy(f)
    if start <= 0 and end >= line.length:
        return result
    p = result['properties']
    coords, inside = between(f['geometry']['coordinates'], line, start, end)
    kept = {tuple(f['geometry']['coordinates'][i][:2]) for i in inside}
    p['samples'] = [s for s in p.get('samples', []) if tuple(s['coordinates'][:2]) in kept]
    times = [s['time'] for s in p['samples'] if s.get('time')]
    p.update(timestamp_start=min(times) if times else None, timestamp_end=max(times) if times else None)
    # A cut end is where a trail was left, not a break in the recording.
    p['recording_break'] = bool(p.get('recording_break')) and (start <= 0 or end >= line.length)
    if ordinal > 1:
        p['name'] = f"{p['name'][:96]} {ordinal}"
    result['id'] = f"{f['id']}-{ordinal}"
    result['geometry']['coordinates'] = coords
    return result


def card_parts(features, revision):
    """The cards for a source: what isn't already mapped, once. Exact repeats of retained lines aren't offered at all."""
    folder = versions.revision_dir(revision)
    raw, core = versions.read(folder / 'raw.geojson'), versions.read(folder / 'core.geojson')
    known = {canonical(f['geometry']['coordinates']) for f in raw['features'] + core['features'] if f['geometry']['type'] == 'LineString'}
    trails = [transform(to_m, force_2d(shape(f['geometry']))) for f in joinable(core['features'])]
    sources = []
    for f in features:
        key = canonical(f['geometry']['coordinates'])
        if key in known:
            continue
        known.add(key)
        working = copy.deepcopy(f)
        coords = working['geometry']['coordinates']
        working['geometry']['coordinates'] = [c for i, c in enumerate(coords) if not i or c != coords[i - 1]]
        sources.append(working)
    lines = [transform(to_m, LineString(f['geometry']['coordinates'])) for f in sources]
    recorded = [bool(f['properties'].get('timestamp_start')) for f in sources]
    return [{'feature': piece(f, line, start, end, n), 'decision': None, 'include': False, 'duplicate': False}
            for f, line, spans in zip(sources, lines, stretches(lines, trails, recorded))
            for n, (start, end) in enumerate(spans, 1)]


def without_skipped(parts):
    """Leaves out a stretch that repeats one that was skipped before, as on a walk taken often."""
    skipped = [transform(to_m, LineString(part['feature']['geometry']['coordinates']))
               for review in database(versions.ROOT).reviews() for part in review.get('state', {}).get('parts', []) if part.get('decision') == 'skip']
    if not skipped:
        return parts
    area = unary_union(skipped).buffer(REMEMBERED_M)

    def repeated(part):
        line = transform(to_m, LineString(part['feature']['geometry']['coordinates']))
        return line.intersection(area).length >= REMEMBERED_SHARE * line.length
    return [part for part in parts if not repeated(part)]


@versions.locked
def create_draft(body):
    filename = body.get('filename')
    if not isinstance(filename, str) or not 1 <= len(filename) <= 255:
        raise ValueError('Choose a named GPX or KML file.')
    try:
        content = base64.b64decode(body.get('data', ''), validate=True)
    except (ValueError, TypeError):
        raise ValueError('The file upload could not be decoded.') from None
    parsed = parse_file(content, filename)
    selected = versions.current()
    if body.get('base_revision') != selected['revision']:
        raise ImportConflict('The map changed. Reload it before importing.')
    parts = card_parts(parsed['features'], selected['revision'])
    hike_id = body.get('hike_id')
    found = len(parts)
    if hike_id:
        parts = without_skipped(parts)
        if not parts:
            # Recorded, so the hike stops being offered. It has no cards, so it never appears under Resume.
            database(versions.ROOT).put_draft({'id': uuid.uuid4().hex, 'version': 1, 'status': 'empty', 'base_revision': selected['revision'], 'updated_at': now(), 'hike_id': hike_id})
            raise ValueError('Nothing new on this hike.')
    elif not parts:
        raise ValueError('Nothing new in this file. All of it is already on the map.')
    d = {'schema_version': 2, 'id': uuid.uuid4().hex, 'version': 1, 'status': 'draft',
         'filename': Path(filename).name, 'format': parsed['format'], 'source_sha256': parsed['source_sha256'],
         'base_revision': selected['revision'], 'created_at': now(),
         'raw': fc(parsed['features']), 'unsupported': parsed['unsupported'],
         'state': {'parts': parts, 'connections': {}}}
    if hike_id:
        d.update(hike_id=hike_id, remembered_skips=found - len(parts))
    d['updated_at'] = now()
    db = database(versions.ROOT)
    with db.transaction() as con:
        db.put_source(d, content, con)
        db.put_draft(d, con)
    return preview(d)


def candidates(f, endpoint, targets, water):
    line = transform(to_m, shape(f['geometry']))
    start = endpoint == 0
    point = Point(line.coords[0 if start else -1])
    inward = line.interpolate(min(8, line.length / 2) if start else max(0, line.length - min(8, line.length / 2)))
    outward = (point.x - inward.x, point.y - inward.y)
    options = []
    for target in targets:
        other = transform(to_m, force_2d(shape(target['geometry'])))
        distance = point.distance(other)
        if distance > SEARCH_M:
            continue
        along = other.project(point)
        q = other.interpolate(along)
        # Use an exact existing vertex when there is one, avoiding a near but unequal junction.
        coords = target['geometry']['coordinates']
        near = min(range(len(coords)), key=lambda i: q.distance(Point(other.coords[i])))
        if along <= .05:
            snapped = coords[0][:2]
        elif other.length - along <= .05:
            snapped = coords[-1][:2]
        elif q.distance(Point(other.coords[near])) <= .05:
            snapped = coords[near][:2]
        else:
            snapped = list(transform(to_geo, q).coords[0])[:2]
        dx, dy = q.x - point.x, q.y - point.y
        alignment = (outward[0] * dx + outward[1] * dy) / max(.000001, math.hypot(*outward) * distance)
        tangent_a, tangent_b = other.interpolate(max(0, along - 3)), other.interpolate(min(other.length, along + 3))
        tangent = (tangent_b.x - tangent_a.x, tangent_b.y - tangent_a.y)
        parallel = abs((outward[0] * tangent[0] + outward[1] * tangent[1]) / max(.000001, math.hypot(*outward) * math.hypot(*tangent))) > .9
        interior = .1 < along < other.length - .1
        crosses_water = distance > .05 and water is not None and LineString([point, q]).intersects(water)
        auto = (distance <= .02 or alignment >= .5) and not (interior and parallel) and not crosses_water and not f['properties'].get('recording_break')
        options.append({'target_id': target['id'], 'target_name': target['properties']['name'],
                        'distance_m': round(distance, 2), 'coordinates': snapped, 'auto': bool(auto)})
    return sorted(options, key=lambda c: (c['distance_m'], c['target_id']))


def add_junction(target, coordinate):
    """Put a vertex on a line exactly where another trail ends. The line doesn't move and keeps its identity."""
    coords = target['geometry']['coordinates']
    if any(c[:2] == coordinate for c in coords):
        return
    line = transform(to_m, force_2d(shape(target['geometry'])))
    point = transform(to_m, Point(coordinate))
    index = min(range(len(coords) - 1), key=lambda i: LineString(line.coords[i:i + 2]).distance(point))
    coords.insert(index + 1, [*coordinate, *coords[index][2:]])
    if 'vertex_count' in target['properties']:
        target['properties']['vertex_count'] += 1


def build_geometry(d):
    """The map with this draft's trails on it. Undecided cards are included so they can be previewed; publishing requires none."""
    base = versions.read(versions.revision_dir(d['base_revision']) / 'core.geojson')
    state = d['state']
    base_trails = joinable(base['features'])
    hydro_path = versions.ROOT / 'data/hydro-reference.geojson'
    water_features = versions.read(hydro_path)['features'] if hydro_path.exists() else []
    water = unary_union([transform(to_m, shape(f['geometry'])) for f in water_features]) if water_features else None
    imported, proposals, attachments = [], [], []
    for part in state['parts']:
        if part.get('decision') == 'skip' or part['duplicate']:
            continue
        f = copy.deepcopy(part['feature'])
        f['properties'].update(STATUS[part.get('decision') or 'cleared'], geometry_role='reviewed imported trail', display_smoothing=True)
        for endpoint in (0, -1):
            key = f'{f["id"]}:{endpoint}'
            options = candidates(f, endpoint, base_trails + imported, water)
            if not options:
                continue
            choice = state['connections'].get(key)
            nearest = options[0]
            # Multiple sections meeting at exactly the same junction are one target.
            distinct = [c for c in options[1:] if c['coordinates'] != nearest['coordinates']]
            ambiguous = bool(distinct and distinct[0]['distance_m'] - nearest['distance_m'] < 2)
            chosen = next((c for c in options if c['target_id'] == choice), None)
            if choice is None and nearest['auto'] and not ambiguous:
                chosen = nearest
            proposals.append({'id': key, 'feature_id': f['id'], 'endpoint': endpoint, 'options': options,
                              'chosen': chosen['target_id'] if chosen else None, 'ambiguous': ambiguous})
            if chosen:
                f['geometry']['coordinates'][endpoint] = chosen['coordinates']
                attachments.append({'target_id': chosen['target_id'], 'coordinate': chosen['coordinates']})
        if transform(to_m, shape(f['geometry'])).length < .1:
            raise ValueError('An edit collapsed this trail. Move its end back.')
        imported.append(f)
    core = fc(copy.deepcopy(base['features']) + imported)
    by_id = {f['id']: f for f in core['features']}
    for attachment in attachments:
        add_junction(by_id[attachment['target_id']], attachment['coordinate'])
    original_ids = {f['id'] for f in base['features']}
    new = [f for f in core['features'] if f['id'] not in original_ids]
    annotated, _ = annotate(fc(new)) if new else (fc([]), [])
    updated = {f['id']: f for f in annotated['features']}
    core['features'] = [updated.get(f['id'], f) for f in core['features']]
    return base, core, proposals


def preview(d):
    base, core, proposals = build_geometry(d)
    by_id = {f['id']: f for f in core['features']}
    base_bounds = unary_union([shape(f['geometry']) for f in base['features'] if not f['properties'].get('exclude_from_fit')]).envelope.buffer(.02)
    parts, kept = [], []
    for part in d['state']['parts']:
        uid = part['feature']['id']
        f = by_id.get(uid, part['feature'])
        decision = part.get('decision')
        if decision in ('cleared', 'potential') and not part['duplicate']:
            kept.append(f)
        parts.append({'id': uid, 'name': part['feature']['properties']['name'], 'decision': decision, 'duplicate': part['duplicate'],
                      'length_m': transform(to_m, shape(f['geometry'])).length, 'recorded': part['feature']['properties'].get('timestamp_start'),
                      'outside': not base_bounds.covers(shape(f['geometry'])), 'geometry': f['geometry'],
                      'full': part.get('full') or part['feature']['geometry']['coordinates']})
    undecided = [p for p in parts if not p['decision'] and not p['duplicate']]
    return {'id': d['id'], 'version': d['version'], 'filename': d['filename'], 'base_revision': d['base_revision'],
            'status': d['status'], 'parts': parts, 'proposals': proposals, 'core': fc(kept), 'undecided': len(undecided),
            'total_m': sum(transform(to_m, shape(f['geometry'])).length for f in kept),
            'review_hash': hashed({'base': d['base_revision'], 'core': core, 'state': d['state']}),
            'stale': versions.current()['revision'] != d['base_revision'], 'result': d.get('result'), 'remembered_skips': d.get('remembered_skips', 0)}


def clean_name(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
        raise ValueError('Give the trail a name of 1–100 characters.')
    return name.strip()


@versions.locked
def edit_draft(body):
    d = load_draft(body.get('id'))
    if d['status'] != 'draft':
        raise ImportConflict('This import has already been published or discarded.')
    if body.get('version') != d['version']:
        raise ImportConflict('The draft changed in another tab. Reopen it; your saved work is retained.')
    action, state = body.get('action'), d['state']
    if action == 'rebase':
        d['base_revision'] = versions.current()['revision']
        state['connections'] = {}
        root = versions.revision_dir(d['base_revision'])
        current = versions.read(root / 'core.geojson')['features'] + versions.read(root / 'raw.geojson')['features']
        known = {canonical(f['geometry']['coordinates']) for f in current if f['geometry']['type'] == 'LineString'}
        raw_by_id = {f['id']: f for f in d['raw']['features']}
        for part in state['parts']:
            source = raw_by_id.get(part['feature']['properties']['source_id'], part['feature'])
            if canonical(source['geometry']['coordinates']) in known:
                part.update(duplicate=True, include=False)
    elif action == 'discard':
        d['status'] = 'discarded'
    elif action == 'connection':
        proposal = next((p for p in preview(d)['proposals'] if p['id'] == body.get('proposal_id')), None)
        choice = body.get('target_id')
        if not proposal or (choice != 'none' and not any(c['target_id'] == choice for c in proposal['options'])):
            raise ValueError('Choose a connection shown in this preview.')
        state['connections'][proposal['id']] = choice
    else:
        part = next((p for p in state['parts'] if p['feature']['id'] == body.get('feature_id')), None)
        if part is None:
            raise ValueError('Choose a stretch first.')
        f = part['feature']
        if action == 'decide':
            if body.get('decision') not in DECISIONS:
                raise ValueError('Choose Cleared, Potential or Skip.')
            part.update(decision=body['decision'], include=body['decision'] != 'skip')
            if body.get('name') is not None:
                f['properties']['name'] = clean_name(body['name'])
        elif action == 'rename':
            f['properties']['name'] = clean_name(body.get('name'))
        elif action == 'trim':
            endpoint, at = body.get('endpoint'), body.get('coordinate')
            if endpoint not in (0, -1) or not isinstance(at, list) or len(at) != 2:
                raise ValueError('Drag an end of the stretch along it.')
            # Always measured on the whole card, so an end can be dragged back out.
            full = part.setdefault('full', copy.deepcopy(f['geometry']['coordinates']))
            line = transform(to_m, LineString(full))
            point = transform(to_m, Point(coordinate(*at)))
            if line.distance(point) > 25:
                raise ValueError('Drag an end of the stretch along it.')
            start, end = part.get('trim', [0.0, line.length])
            start, end = (line.project(point), end) if endpoint == 0 else (start, line.project(point))
            if end - start < MIN_TRIMMED_M:
                raise ValueError('Leave at least 5 m of the stretch.')
            part['trim'] = [start, end]
            f['geometry']['coordinates'] = between(full, line, start, end)[0]
            state['connections'].pop(f'{f["id"]}:{endpoint}', None)
        else:
            raise ValueError('Unknown import edit.')
    d['version'] += 1
    result = preview(d)  # Validate before replacing the durable checkpoint.
    save_draft(d)
    return result
