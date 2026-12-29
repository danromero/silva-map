"""Durable, revision-pinned trail selections, separate from map geography."""
from datetime import datetime, timezone
from pathlib import Path
import copy
import json
import math
import os
import tempfile
import uuid

import networkx as nx
from shapely.geometry import shape
from shapely.ops import transform
import map_versions as versions
from smooth_trails import to_m

ROUTES_PATH = versions.ROOT / 'data/saved-routes.json'


class RouteConflict(ValueError):
    pass


def route_database(path=ROUTES_PATH):
    from app_database import database
    if Path(path)==ROUTES_PATH:
        return database(versions.ROOT)
    # Explicit alternative stores are used by isolated QA and the route API tests.
    db=database(versions.ROOT,Path(path).with_suffix('.sqlite3'),migrate=False)
    with db.transaction() as con:
        if not db.get_meta('routes_migrated',con=con):
            if Path(path).exists():
                db.save_routes(json.loads(Path(path).read_text()),con)
            db.put_meta('routes_migrated',True,con)
    return db


def read_store(path=ROUTES_PATH):
    return route_database(path).routes()


def atomic_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def build_route(body, core, revision):
    name = body.get('name')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise ValueError('Give the route a name of 1–120 characters.')
    selected = body.get('segments')
    if not isinstance(selected, list) or not 1 <= len(selected) <= 200:
        raise ValueError('Select at least one trail segment (up to 200).')
    by_id = {f['id']: f for f in core['features']}
    segments, seen = [], set()
    for item in selected:
        if not isinstance(item, dict):
            raise ValueError('Invalid trail selection.')
        uid, count = item.get('feature_id'), item.get('traversals', 1)
        if not isinstance(uid, str) or uid in seen:
            raise ValueError('Each selected segment must have a unique feature ID.')
        f = by_id.get(uid)
        if not f or f['properties'].get('category') != 'existing' or f['geometry']['type'] != 'LineString' or f['properties'].get('render_on_map') is False or f['properties'].get('disposition') == 'exclude':
            raise ValueError('A selected segment is no longer available. Reload the map.')
        if type(count) is not int or count not in (1, 2):
            raise ValueError('A segment may be walked once or twice.')
        seen.add(uid)
        line = transform(to_m, shape(f['geometry']))
        if not math.isfinite(line.length):
            raise ValueError('Invalid trail geometry.')
        segments.append(dict(feature_id=uid, name=f['properties']['name'], traversals=count,
                             length_m=line.length, geometry=copy.deepcopy(f['geometry'])))
    return dict(name=name.strip(), map_revision=revision, segments=segments, **route_summary(segments))


def route_summary(segments):
    """Length and how the trails connect, from the route's own segments, so it holds for a route pinned to any revision."""
    # A trail can end part way along another, so any trail end on a line is a junction on it.
    node = lambda c: tuple(round(v, 8) for v in c[:2])
    junctions = {node(s['geometry']['coordinates'][i]) for s in segments for i in (0, -1)}
    graph, total = nx.MultiGraph(), 0
    for segment in segments:
        coords = segment['geometry']['coordinates']
        nodes = [node(c) for i, c in enumerate(coords) if i in (0, len(coords) - 1) or node(c) in junctions]
        for _ in range(segment['traversals']):
            graph.add_edges_from(zip(nodes, nodes[1:]))
        total += segment['length_m'] * segment['traversals']
    components = nx.number_connected_components(graph)
    odd = sum(degree % 2 for _, degree in graph.degree())
    status = (f'{components} separate sections' if components > 1 else
              'Closed walk possible' if odd == 0 else
              'Connected path' if odd == 2 else 'Connected selection with branches')
    return dict(total_m=total, total_miles=total / 1609.344, connected_components=components, connection_status=status)


@versions.locked
def update_store(body, path=ROUTES_PATH):
    """The collection, optimistic version and history commit in one transaction."""
    db=route_database(path)
    with db.transaction() as con:
        store=db.routes(con)
        result=_updated_store(body,store)
        db.save_routes(result,con,retain_history=True)
        return result


def _updated_store(body, store):
    if type(body.get('store_version')) is not int or body['store_version'] != store['store_version']:
        raise RouteConflict('Saved routes changed in another tab. Refresh the route list, then try again. Your selection is retained.')
    action = body.get('action', 'save')
    uid = body.get('id')
    existing = next((r for r in store['routes'] if r['id'] == uid), None)
    now = datetime.now(timezone.utc).isoformat()
    if action == 'delete':
        if not existing:
            raise ValueError('That saved route was not found.')
        store['routes'] = [r for r in store['routes'] if r['id'] != uid]
    elif action == 'save':
        if uid is not None and not existing:
            raise RouteConflict('That saved route was removed. Save your selection as a new route.')
        revision = versions.current()['revision']
        if body.get('base_revision') != revision:
            raise RouteConflict('The map changed. Reload before saving this route. Your selection is retained.')
        versions.load_revision(revision)
        route = build_route(body, versions.read(versions.revision_dir(revision) / 'core.geojson'), revision)
        route.update(id=existing['id'] if existing else str(uuid.uuid4()),
                     created_at=existing['created_at'] if existing else now, updated_at=now)
        store['routes'] = [r for r in store['routes'] if r['id'] != route['id']] + [route]
        if len(store['routes']) > 500:
            raise ValueError('The project already has 500 saved routes.')
    else:
        raise ValueError('Unknown route action.')
    store['store_version'] += 1
    return store
