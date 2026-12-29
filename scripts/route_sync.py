"""One set of routes. The hosted map holds the shared record, and each Mac keeps a working copy in SQLite so the desktop map
still works offline.

Sync runs on its own thread when the route list loads and after a save, through GET /api/routes and PUT /api/routes/<id> with
this Mac's device token. A local save never waits for it and can't fail because of it.

    .venv/bin/python scripts/route_sync.py --dry-run     Reads the hosted list and says what a sync would do.
    .venv/bin/python scripts/route_sync.py --start       Turns sync on for this Mac and runs the first one.
    .venv/bin/python scripts/route_sync.py               Runs one sync, once it's on.

It stays off until --start is run against this Mac's real database, so test servers and copies of the project can't reach
the hosted map, even on a Mac with the token. A Mac without the token works as it always did.

The rule when the same route changed on both sides: the more recent edit wins, going by each side's own updated time, and
a tie goes to the hosted copy. A delete on either side beats any edit, so a deleted route stays deleted. The losing or
deleted copy on this Mac is kept in route_history under the namespace 'sync'.
"""
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import argparse
import fcntl
import hashlib
import json
import math
import re
import sys
import threading
import urllib.error
import urllib.request
import uuid

from app_database import encode, stamp
from fetch_cloud_hikes import BASE, credentials
from saved_routes import route_database, route_summary

META = 'route_sync'
HISTORY = 'sync'
TIMEOUT = 30
# The hosted map's limits, from cloud/src/routes.ts. A route past one of these stays on this Mac and is counted as skipped.
ID_FORM = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
FEATURE_ID = re.compile(r'[A-Za-z0-9:_.-]{1,100}')
REVISION = re.compile(r'v\d{4}')
NAME_LIMIT = 120
MAX_SEGMENTS = 200
MAX_POINTS = 50_000
MAX_LENGTH_M = 100_000
MAX_BODY_BYTES = 1_000_000
# Gives an older route the same new ID on any Mac.
OLD_ID_NAMESPACE = uuid.UUID('6f1d3c52-8a44-4f0b-9d3e-2b7a5c1e9f40')


class HostedRoutes:
    """The hosted route list, reached the way scripts/fetch_cloud_hikes.py reaches the hikes."""

    def __init__(self, client_id, client_secret, base=BASE):
        self.base = base
        self.headers = {'CF-Access-Client-Id': client_id, 'CF-Access-Client-Secret': client_secret, 'User-Agent': 'map-desktop'}

    def send(self, method, path, body=None):
        headers = {**self.headers, 'Content-Type': 'application/json'} if body is not None else self.headers
        data = None if body is None else encode(body).encode()
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def list(self):
        """Every route that isn't deleted. Anything but the list, such as a login page, stops the sync before it changes anything."""
        status, data = self.send('GET', '/api/routes')
        if status != 200:
            raise OSError(f'The hosted route list answered {status}')
        routes = json.loads(data)['routes']
        if not isinstance(routes, list):
            raise ValueError('The hosted route list was not a list')
        return routes

    def put(self, route_id, body):
        """Returns the status and, for a save or a stale write, the route as it now stands."""
        status, data = self.send('PUT', f'/api/routes/{route_id}', body)
        return status, json.loads(data)['route'] if status in (200, 409) else None


def open_hosted():
    client_id, client_secret = credentials()
    return HostedRoutes(client_id, client_secret) if client_id and client_secret else None


def fingerprint(route):
    """What makes two copies the same route. Geometry follows from the trail and revision, and the hosted map drops elevations."""
    return hashlib.sha256(encode([route['name'].strip(), route['map_revision'],
                                  [[s['feature_id'], s['traversals']] for s in route['segments']]]).encode()).hexdigest()


def edited_at(route):
    """A local route's updated time in the hosted map's units."""
    try:
        return datetime.fromisoformat(route['updated_at']).timestamp() * 1000
    except (KeyError, TypeError, ValueError):
        return 0


def iso(milliseconds):
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).isoformat()


def to_hosted(route, base_version, deleted=False):
    segments = [{'feature_id': s['feature_id'], 'name': s['name'], 'traversals': s['traversals'], 'length_m': s['length_m'],
                 'geometry': {'type': 'LineString', 'coordinates': [c[:2] for c in s['geometry']['coordinates']]}} for s in route['segments']]
    return {'name': route['name'], 'map_revision': route['map_revision'], 'segments': segments, 'deleted': deleted, 'base_version': base_version}


def to_local(route, existing=None):
    """A hosted route as the desktop stores it. Its revision pin comes along, and an existing route keeps its creation time."""
    segments = [{'feature_id': s['feature_id'], 'name': s['name'], 'traversals': s['traversals'], 'length_m': s['length_m'], 'geometry': s['geometry']} for s in route['segments']]
    return dict(name=route['name'], map_revision=route['map_revision'], segments=segments, **route_summary(segments),
                id=route['id'], created_at=existing['created_at'] if existing else iso(route['created_at']), updated_at=iso(route['updated_at']))


def hosted_problem(route):
    """Why the hosted map would refuse this route, or None. Mirrors parseRoute in cloud/src/routes.ts."""
    name, revision, segments = route.get('name'), route.get('map_revision'), route.get('segments')
    if not isinstance(name, str) or not name.strip() or len(name) > NAME_LIMIT:
        return 'name'
    if not isinstance(revision, str) or not REVISION.fullmatch(revision):
        return 'map revision'
    if not isinstance(segments, list) or not 1 <= len(segments) <= MAX_SEGMENTS:
        return 'segments'
    features, points = set(), 0
    for segment in segments:
        feature, label, length = segment.get('feature_id'), segment.get('name'), segment.get('length_m')
        if not isinstance(feature, str) or not FEATURE_ID.fullmatch(feature) or feature in features:
            return 'trail id'
        features.add(feature)
        if not isinstance(label, str) or not 1 <= len(label) <= NAME_LIMIT:
            return 'trail name'
        if segment.get('traversals') not in (1, 2) or isinstance(segment.get('traversals'), bool):
            return 'traversals'
        if not isinstance(length, (int, float)) or not math.isfinite(length) or not 0 <= length <= MAX_LENGTH_M:
            return 'length'
        geometry = segment.get('geometry') or {}
        coordinates = geometry.get('coordinates')
        if geometry.get('type') != 'LineString' or not isinstance(coordinates, list) or len(coordinates) < 2:
            return 'geometry'
        points += len(coordinates)
        for point in coordinates:
            if not isinstance(point, list) or len(point) < 2 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in point[:2]):
                return 'geometry'
            if abs(point[0]) > 180 or abs(point[1]) > 90:
                return 'geometry'
    if points > MAX_POINTS:
        return 'points'
    if len(encode(to_hosted(route, 0)).encode()) > MAX_BODY_BYTES:
        return 'size'
    return None


def state_of(db, con=None):
    return db.get_meta(META, {'enabled': False, 'routes': {}}, con=con)


def start(db):
    with db.transaction() as con:
        db.put_meta(META, {**state_of(db, con), 'enabled': True}, con)


def record(db, con, route_id, version=None, mark=None):
    """Notes where a route stands on both sides, or forgets it."""
    state = state_of(db, con)
    if version is None:
        state['routes'].pop(route_id, None)
    else:
        state['routes'][route_id] = {'version': version, 'fingerprint': mark}
    db.put_meta(META, state, con)


def give_routes_hosted_ids(db):
    """The hosted map requires a lowercase UUID. New routes already have one, so this is for older ones."""
    with db.transaction() as con:
        store = db.routes(con)
        if all(ID_FORM.fullmatch(route['id']) for route in store['routes']):
            return
        for route in store['routes']:
            if not ID_FORM.fullmatch(route['id']):
                route['id'] = str(uuid.uuid5(OLD_ID_NAMESPACE, route['id']))
        db.save_routes(store, con)


def change_here(db, route_id, expected, replacement, version=None, mark=None):
    """Replaces or removes this Mac's copy, if it's still what the sync read. Keeps the copy it replaces.

    The store version stays put, so a save already under way in the page isn't refused as stale.
    """
    with db.transaction() as con:
        store = db.routes(con)
        present = next((route for route in store['routes'] if route['id'] == route_id), None)
        if (fingerprint(present) if present else None) != (fingerprint(expected) if expected else None):
            return False
        if present:
            number = con.execute('SELECT COALESCE(MAX(version),0)+1 AS n FROM route_history WHERE namespace=?', (HISTORY,)).fetchone()['n']
            con.execute('INSERT INTO route_history VALUES(?,?,?)', (HISTORY, number, encode({'replaced_at': stamp(), 'route': present})))
        if present and replacement:
            store['routes'] = [replacement if route is present else route for route in store['routes']]
        elif present:
            store['routes'] = [route for route in store['routes'] if route is not present]
        elif replacement:
            store['routes'].append(replacement)
        db.save_routes(store, con)
        record(db, con, route_id, version, mark)
        return True


def decide(mine, theirs, known):
    """What to do with one route, given this Mac's copy, the hosted copy and where they last agreed."""
    if mine is None and theirs is None:
        return 'forget'
    if mine is None:
        return 'delete_hosted' if known else 'pull'
    if theirs is None:
        return 'delete_here' if known else 'push'
    if fingerprint(mine) == fingerprint(theirs):
        return 'agree'
    changed_here = not known or fingerprint(mine) != known['fingerprint']
    changed_there = not known or theirs['version'] != known['version']
    return 'push' if changed_here and (not changed_there or edited_at(mine) > theirs['updated_at']) else 'pull'


def plan(db, hosted):
    local = {route['id']: route for route in db.routes()['routes']}
    known = state_of(db)['routes']
    return [(route_id, decide(local.get(route_id), hosted.get(route_id), known.get(route_id)), local.get(route_id), hosted.get(route_id))
            for route_id in sorted(local.keys() | hosted.keys() | known.keys())]


def sync(db, api):
    """Brings both sides together and returns counts. What finished stays finished if the connection drops part way."""
    hosted = {route['id']: route for route in api.list()}
    give_routes_hosted_ids(db)
    counts = Counter()
    for route_id, action, mine, theirs in plan(db, hosted):
        if action == 'push':
            problem = hosted_problem(mine)
            if problem:
                print(f'Route sync skipped a route the hosted map would refuse ({problem}).', file=sys.stderr)
                counts['skipped'] += 1
                continue
            status, answer = api.put(route_id, to_hosted(mine, theirs['version'] if theirs else 0))
            if status == 200:
                with db.transaction() as con:
                    record(db, con, route_id, answer['version'], fingerprint(mine))
                counts['sent'] += 1
            elif status == 409 and answer['deleted']:
                counts['removed_here' if change_here(db, route_id, mine, None) else 'later'] += 1
            else:
                counts['later'] += 1
        elif action == 'delete_hosted':
            status, _ = api.put(route_id, to_hosted(theirs, theirs['version'], deleted=True))
            if status in (200, 404):
                with db.transaction() as con:
                    record(db, con, route_id)
                counts['removed_there'] += 1
            else:
                counts['later'] += 1
        elif action == 'pull':
            counts['received' if change_here(db, route_id, mine, to_local(theirs, mine), theirs['version'], fingerprint(theirs)) else 'later'] += 1
        elif action == 'delete_here':
            counts['removed_here' if change_here(db, route_id, mine, None) else 'later'] += 1
        else:
            with db.transaction() as con:
                if action == 'agree':
                    record(db, con, route_id, theirs['version'], fingerprint(theirs))
                else:
                    record(db, con, route_id)
    return dict(counts)


@contextmanager
def one_at_a_time(db):
    """Keeps the server and a command-line run from syncing at the same moment. Yields whether this one gets to."""
    with Path(db.path).with_name('.route-sync.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def run_once(db, make_api=open_hosted):
    """One sync if this Mac has started syncing and has its token. Returns counts, or None if it's off."""
    if not state_of(db)['enabled']:
        return None
    api = make_api()
    if api is None:
        return None
    with one_at_a_time(db) as mine:
        return sync(db, api) if mine else {}


class RouteSync:
    """Runs on its own thread, one at a time. A request that arrives mid-run gets one more run after it."""

    def __init__(self, db=None, make_api=open_hosted):
        self.db, self.make_api = db, make_api
        self.guard = threading.Lock()
        self.running = self.again = False
        self.state, self.generation = 'off', 0

    def kick(self):
        with self.guard:
            if self.running:
                self.again = True
                return
            self.running = True
        threading.Thread(target=self.work, daemon=True).start()

    def work(self):
        while True:
            try:
                counts = run_once(self.db or route_database(), self.make_api)
                self.state = 'off' if counts is None else 'ok'
                if counts and (counts.get('received') or counts.get('removed_here')):
                    self.generation += 1
            except Exception as error:
                # Only the kind of failure: the details could name a route.
                print('Route sync failed:', type(error).__name__, file=sys.stderr)
                self.state = 'failed'
            with self.guard:
                if not self.again:
                    self.running = False
                    return
                self.again = False

    def status(self):
        """The generation goes up whenever a sync changes this Mac's routes, so an open page knows to read them again."""
        return {'state': 'running' if self.running else self.state, 'generation': self.generation}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--start', action='store_true', help='Turn sync on for this Mac and run the first one.')
    parser.add_argument('--dry-run', action='store_true', help="Read the hosted list and say what would happen. Writes nothing.")
    args = parser.parse_args()
    api = open_hosted()
    if api is None:
        raise SystemExit('No device token for this Mac. Run scripts/cloud_add_device.py, or see plans/cloud-sync-plan.md.')
    db = route_database()
    if args.dry_run:
        print(dict(Counter(action for _, action, _, _ in plan(db, {route['id']: route for route in api.list()}))))
        return
    if args.start:
        start(db)
    if not state_of(db)['enabled']:
        raise SystemExit('Sync is off on this Mac. Check it with --dry-run, then turn it on with --start.')
    print(run_once(db, lambda: api))


if __name__ == '__main__':
    main()
