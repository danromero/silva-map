"""Desktop and hosted routes staying one set. Everything here talks to a stand-in; nothing reaches the live service."""
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
import uuid

import sample_pack
import map_versions as versions
import route_sync
from route_sync import HISTORY, HostedRoutes, RouteSync, decide, edited_at, fingerprint, hosted_problem, plan, run_once, start, state_of, sync, to_hosted, to_local
from saved_routes import build_route, read_store, route_database, route_summary, update_store
from serve_map import MapServer

NOW = int(time.time() * 1000)
HOUR = 3_600_000


class StandIn:
    """Answers the way cloud/src/routes.ts does: versions, 409s with the current copy, and deleted routes left out of the list."""

    def __init__(self):
        self.rows, self.puts, self.lists = {}, [], 0
        self.down = False

    def public(self, row):
        return json.loads(json.dumps(row))

    def list(self):
        if self.down:
            raise OSError('offline')
        self.lists += 1
        return [self.public(row) for row in self.rows.values() if not row['deleted']]

    def put(self, route_id, body):
        if self.down:
            raise OSError('offline')
        self.puts.append((route_id, body))
        row = self.rows.get(route_id)
        if body['base_version'] == 0 and row or row and row['version'] != body['base_version']:
            return 409, self.public(row)
        if not row and body['base_version']:
            return 404, None
        created = row['created_at'] if row else NOW
        version = row['version'] + 1 if row else 1
        self.rows[route_id] = {**{k: body[k] for k in ('name', 'map_revision', 'segments', 'deleted')}, 'id': route_id, 'created_at': created, 'updated_at': NOW, 'version': version}
        return 200, self.public(self.rows[route_id])

    def add(self, name='From the hosted map', at=NOW, **fields):
        route_id = fields.pop('id', str(uuid.uuid4()))
        self.rows[route_id] = {'id': route_id, 'name': name, 'map_revision': fields.pop('map_revision', 'v0033'), 'segments': fields.pop('segments'), 'created_at': at, 'updated_at': at, 'deleted': False, 'version': 1, **fields}
        return route_id

    def edit(self, route_id, name, at):
        row = self.rows[route_id]
        self.rows[route_id] = {**row, 'name': name, 'updated_at': at, 'version': row['version'] + 1}

    def delete(self, route_id):
        row = self.rows[route_id]
        self.rows[route_id] = {**row, 'deleted': True, 'version': row['version'] + 1}


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'routes.json'
        self.db = route_database(self.path)
        start(self.db)
        self.hosted = StandIn()
        self.revision = versions.current()['revision']
        core = versions.read(versions.revision_dir(self.revision) / 'core.geojson')
        self.trail = next(f for f in core['features'] if f['properties']['category'] == 'existing' and f['geometry']['type'] == 'LineString')
        self.segment = {'feature_id': self.trail['id'], 'name': self.trail['properties']['name'], 'traversals': 1, 'length_m': 100.0,
                        'geometry': {'type': 'LineString', 'coordinates': [c[:2] for c in self.trail['geometry']['coordinates']]}}

    def local(self):
        return read_store(self.path)['routes']

    def save_here(self, name='Walk', uid=None, store_version=None):
        version = read_store(self.path)['store_version'] if store_version is None else store_version
        return update_store({'name': name, 'id': uid, 'store_version': version, 'base_revision': self.revision,
                             'segments': [{'feature_id': self.trail['id'], 'traversals': 1}]}, self.path)

    def delete_here(self, uid):
        update_store({'action': 'delete', 'id': uid, 'store_version': read_store(self.path)['store_version']}, self.path)

    def add_hosted(self, *args, **fields):
        return self.hosted.add(*args, segments=[self.segment], **fields)

    def run_sync(self):
        return sync(self.db, self.hosted)

    def pair(self, name='Walk'):
        """One route that has synced, on both sides."""
        uid = self.save_here(name)['routes'][-1]['id']
        self.run_sync()
        return uid

    def sync_history(self):
        with self.db.connection() as con:
            return [json.loads(r['payload']) for r in con.execute('SELECT payload FROM route_history WHERE namespace=? ORDER BY version', (HISTORY,))]


class ReachingBothSides(Base):
    def test_new_routes_reach_each_side_and_a_second_sync_changes_nothing(self):
        mine = self.save_here('From the Mac')['routes'][0]['id']
        theirs = self.add_hosted()
        self.assertEqual(self.run_sync(), {'sent': 1, 'received': 1})
        self.assertEqual({r['name'] for r in self.local()}, {'From the Mac', 'From the hosted map'})
        self.assertEqual(self.hosted.rows[mine]['name'], 'From the Mac')
        arrived = next(r for r in self.local() if r['id'] == theirs)
        self.assertEqual(set(arrived), set(self.local()[0]))
        self.assertEqual(arrived['total_miles'], route_summary(arrived['segments'])['total_miles'])
        before, puts = self.local(), len(self.hosted.puts)
        self.assertEqual(self.run_sync(), {})
        self.assertEqual(self.local(), before)
        self.assertEqual(len(self.hosted.puts), puts)

    def test_an_edit_on_one_side_reaches_the_other(self):
        uid = self.pair()
        self.save_here('Edited on the Mac', uid)
        self.assertEqual(self.run_sync(), {'sent': 1})
        self.assertEqual(self.hosted.rows[uid]['name'], 'Edited on the Mac')
        self.assertEqual(self.hosted.rows[uid]['version'], 2)
        self.hosted.edit(uid, 'Edited on the web', NOW + HOUR)
        self.assertEqual(self.run_sync(), {'received': 1})
        self.assertEqual(self.local()[0]['name'], 'Edited on the web')
        self.assertEqual(self.run_sync(), {})

    def test_the_body_sent_is_only_what_the_hosted_map_keeps(self):
        with self.db.transaction() as con:
            store = {'schema_version': 1, 'store_version': 0, 'routes': [{**build_route({'name': 'Walk', 'segments': [{'feature_id': self.trail['id']}]}, {'features': [self.trail]}, self.revision), 'id': str(uuid.uuid4()), 'created_at': '2026-11-01T00:00:00+00:00', 'updated_at': '2026-11-01T00:00:00+00:00'}]}
            store['routes'][0]['segments'][0]['geometry']['coordinates'] = [[*c[:2], 210.0] for c in store['routes'][0]['segments'][0]['geometry']['coordinates']]
            self.db.save_routes(store, con)
        self.run_sync()
        body = self.hosted.puts[0][1]
        self.assertEqual(set(body), {'name', 'map_revision', 'segments', 'deleted', 'base_version'})
        self.assertEqual(set(body['segments'][0]), {'feature_id', 'name', 'traversals', 'length_m', 'geometry'})
        self.assertEqual({len(c) for c in body['segments'][0]['geometry']['coordinates']}, {2})
        self.assertIs(body['deleted'], False)
        self.assertEqual(body['base_version'], 0)
        # The copy on this Mac keeps what the hosted map doesn't store, and isn't seen as changed.
        self.assertEqual({len(c) for c in self.local()[0]['segments'][0]['geometry']['coordinates']}, {3})
        self.assertEqual(self.run_sync(), {})

    def test_a_route_saved_with_the_same_content_on_both_sides_is_one_route(self):
        uid = self.save_here('Same')['routes'][0]['id']
        self.add_hosted('Same', id=uid, map_revision=self.revision)
        self.assertEqual(self.run_sync(), {})
        self.assertEqual(len(self.hosted.puts), 0)
        self.assertEqual(state_of(self.db)['routes'][uid]['version'], 1)


class SameRouteEditedOnBothSides(Base):
    def conflict(self, hosted_at):
        uid = self.pair()
        before = next(r for r in self.local() if r['id'] == uid)
        self.save_here('Edited on the Mac', uid)
        self.hosted.edit(uid, 'Edited on the web', hosted_at)
        return uid, before

    def test_the_more_recent_edit_wins_when_it_is_the_hosted_one(self):
        uid, _ = self.conflict(NOW + HOUR)
        self.assertEqual(self.run_sync(), {'received': 1})
        self.assertEqual(self.local()[0]['name'], 'Edited on the web')
        self.assertEqual(self.hosted.rows[uid]['name'], 'Edited on the web')
        self.assertEqual(self.run_sync(), {})

    def test_the_more_recent_edit_wins_when_it_is_the_local_one(self):
        uid, _ = self.conflict(NOW - HOUR)
        self.assertEqual(self.run_sync(), {'sent': 1})
        self.assertEqual(self.hosted.rows[uid]['name'], 'Edited on the Mac')
        self.assertEqual(self.local()[0]['name'], 'Edited on the Mac')
        self.assertEqual(self.run_sync(), {})

    def test_a_tie_goes_to_the_hosted_copy(self):
        uid, _ = self.conflict(NOW)
        with self.db.transaction() as con:
            store = self.db.routes(con)
            store['routes'][0]['updated_at'] = datetime.fromtimestamp(NOW / 1000).astimezone().isoformat()
            self.db.save_routes(store, con)
        self.assertEqual(edited_at(self.local()[0]), NOW)
        self.hosted.rows[uid]['updated_at'] = NOW
        self.assertEqual(self.run_sync(), {'received': 1})
        self.assertEqual(self.local()[0]['name'], 'Edited on the web')

    def test_the_losing_copy_on_this_mac_is_kept(self):
        self.conflict(NOW + HOUR)
        self.run_sync()
        self.assertEqual([entry['route']['name'] for entry in self.sync_history()], ['Edited on the Mac'])

    def test_a_write_beaten_to_the_hosted_map_is_settled_by_the_next_sync(self):
        uid = self.pair()
        self.save_here('Edited on the Mac', uid)
        real, raced = self.hosted.put, []
        def beaten(route_id, body):
            if not raced:
                raced.append(1)
                self.hosted.edit(uid, 'Edited on the web', NOW + HOUR)
            return real(route_id, body)
        with patch.object(self.hosted, 'put', beaten):
            self.assertEqual(self.run_sync(), {'later': 1})
        self.assertEqual(self.local()[0]['name'], 'Edited on the Mac')
        self.assertEqual(self.run_sync(), {'received': 1})
        self.assertEqual(self.local()[0]['name'], 'Edited on the web')


class Deleting(Base):
    def test_a_route_deleted_here_is_deleted_there_and_stays_deleted(self):
        uid = self.pair()
        self.delete_here(uid)
        self.assertEqual(self.run_sync(), {'removed_there': 1})
        self.assertTrue(self.hosted.rows[uid]['deleted'])
        self.assertEqual(self.hosted.list(), [])
        self.assertNotIn(uid, state_of(self.db)['routes'])
        self.assertEqual(self.run_sync(), {})
        self.assertEqual(self.local(), [])
        self.assertTrue(self.hosted.rows[uid]['deleted'])

    def test_a_route_deleted_there_is_deleted_here_and_stays_deleted(self):
        uid = self.pair('Going away')
        self.hosted.delete(uid)
        self.assertEqual(self.run_sync(), {'removed_here': 1})
        self.assertEqual(self.local(), [])
        self.assertEqual([entry['route']['name'] for entry in self.sync_history()], ['Going away'])
        self.assertEqual(self.run_sync(), {})
        self.assertEqual(self.hosted.rows[uid]['deleted'], True)

    def test_a_delete_here_beats_a_later_edit_there(self):
        uid = self.pair()
        self.delete_here(uid)
        self.hosted.edit(uid, 'Edited on the web', NOW + HOUR)
        self.assertEqual(self.run_sync(), {'removed_there': 1})
        self.assertTrue(self.hosted.rows[uid]['deleted'])
        self.assertEqual(self.local(), [])

    def test_a_delete_there_beats_a_later_edit_here(self):
        uid = self.pair()
        self.save_here('Edited on the Mac', uid)
        self.hosted.delete(uid)
        self.assertEqual(self.run_sync(), {'removed_here': 1})
        self.assertEqual(self.local(), [])
        self.assertEqual(self.sync_history()[-1]['route']['name'], 'Edited on the Mac')

    def test_a_route_this_mac_never_shared_is_not_taken_for_a_delete(self):
        self.save_here('Never sent')
        self.assertEqual(self.run_sync(), {'sent': 1})
        self.assertEqual(len(self.local()), 1)

    def test_a_route_already_deleted_on_the_hosted_map_comes_off_this_mac(self):
        uid = self.save_here('Old')['routes'][0]['id']
        self.add_hosted('Old', id=uid)
        self.hosted.delete(uid)
        self.assertEqual(self.run_sync(), {'removed_here': 1})
        self.assertEqual(self.local(), [])

    def test_both_deleted_just_forgets_the_route(self):
        uid = self.pair()
        self.delete_here(uid)
        self.hosted.delete(uid)
        self.assertEqual(self.run_sync(), {})
        self.assertNotIn(uid, state_of(self.db)['routes'])


class NeverInTheWayOfASave(Base):
    def test_a_page_opened_before_a_sync_can_still_save(self):
        page_version = read_store(self.path)['store_version']
        self.add_hosted()
        self.run_sync()
        result = self.save_here('Saved from the open page', store_version=page_version)
        self.assertEqual(result['store_version'], page_version + 1)
        self.assertEqual({r['name'] for r in self.local()}, {'From the hosted map', 'Saved from the open page'})

    def test_a_local_save_during_a_sync_is_not_overwritten(self):
        uid = self.pair()
        self.hosted.edit(uid, 'Edited on the web', NOW + HOUR)
        real = plan
        def then_saved(db, hosted):
            actions = real(db, hosted)
            self.save_here('Saved while syncing', uid)
            return actions
        with patch('route_sync.plan', then_saved):
            self.assertEqual(self.run_sync(), {'later': 1})
        self.assertEqual(self.local()[0]['name'], 'Saved while syncing')

    def test_offline_a_route_still_saves_and_goes_up_later(self):
        self.hosted.down = True
        with self.assertRaises(OSError):
            self.run_sync()
        self.save_here('Saved offline')
        self.assertEqual(len(self.local()), 1)
        self.hosted.down = False
        self.assertEqual(self.run_sync(), {'sent': 1})

    def test_what_finished_before_the_connection_dropped_stays_finished(self):
        self.save_here('First')
        self.save_here('Second')
        real, calls = self.hosted.put, []
        def drops(route_id, body):
            calls.append(route_id)
            if len(calls) == 2:
                raise OSError('dropped')
            return real(route_id, body)
        with patch.object(self.hosted, 'put', drops), self.assertRaises(OSError):
            self.run_sync()
        self.assertEqual(len(state_of(self.db)['routes']), 1)
        self.assertEqual(self.run_sync(), {'sent': 1})
        self.assertEqual(len(self.hosted.rows), 2)


class OffUnlessStarted(Base):
    def finish(self, background):
        background.kick()
        for _ in range(500):
            if not background.running:
                return
            time.sleep(0.01)
        self.fail('The sync never finished')

    def test_a_mac_without_the_token_works_as_before(self):
        self.save_here('Stays here')
        background = RouteSync(self.db, make_api=lambda: None)
        self.finish(background)
        self.assertEqual(background.status()['state'], 'off')
        self.assertEqual(len(self.local()), 1)
        self.assertEqual(state_of(self.db)['routes'], {})
        self.assertIsNone(run_once(self.db, lambda: None))

    def test_a_database_that_never_started_sync_makes_no_requests_even_with_a_token(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db = route_database(Path(directory.name) / 'other.json')
        asked = []
        self.assertIsNone(run_once(db, lambda: asked.append(1) or self.hosted))
        self.assertEqual(asked, [])
        self.assertEqual(self.hosted.lists, 0)

    def test_a_failed_sync_is_reported_and_leaves_routes_alone(self):
        self.save_here('Stays here')
        self.hosted.down = True
        background = RouteSync(self.db, make_api=lambda: self.hosted)
        self.finish(background)
        self.assertEqual(background.status()['state'], 'failed')
        self.assertEqual(len(self.local()), 1)

    def test_the_generation_only_moves_when_this_macs_routes_changed(self):
        background = RouteSync(self.db, make_api=lambda: self.hosted)
        self.save_here('Going up')
        self.finish(background)
        self.assertEqual(background.status(), {'state': 'ok', 'generation': 0})
        self.add_hosted()
        self.finish(background)
        self.assertEqual(background.status(), {'state': 'ok', 'generation': 1})

    def test_only_one_sync_runs_at_a_time_across_processes(self):
        background = RouteSync(self.db, make_api=lambda: self.hosted)
        self.save_here('Waits')
        with route_sync.one_at_a_time(self.db) as first:
            self.assertTrue(first)
            self.finish(background)
        self.assertEqual(self.hosted.puts, [])


class TheTwoStoresDiffer(Base):
    def stored(self, **fields):
        return {'name': 'Walk', 'map_revision': 'v0033', 'segments': [self.segment], **fields}

    def test_an_older_route_id_becomes_a_uuid_the_same_way_on_every_mac(self):
        with self.db.transaction() as con:
            self.db.save_routes({'schema_version': 1, 'store_version': 3, 'routes': [{**self.stored(), 'id': 'legacy route 7', 'created_at': 'x', 'updated_at': 'y'}]}, con)
        self.assertEqual(self.run_sync(), {'sent': 1})
        new_id = str(uuid.uuid5(route_sync.OLD_ID_NAMESPACE, 'legacy route 7'))
        self.assertEqual(self.local()[0]['id'], new_id)
        self.assertIn(new_id, self.hosted.rows)
        self.assertEqual(read_store(self.path)['store_version'], 3)

    def test_routes_the_hosted_map_would_refuse_stay_on_this_mac(self):
        many = [{**self.segment, 'feature_id': f'trail-{i}'} for i in range(201)]
        cases = {
            'name': self.stored(name='x' * 121), 'map revision': self.stored(map_revision='v12345'),
            'segments': self.stored(segments=many), 'trail id': self.stored(segments=[{**self.segment, 'feature_id': 'bad/id'}]),
            'trail name': self.stored(segments=[{**self.segment, 'name': 'x' * 121}]), 'length': self.stored(segments=[{**self.segment, 'length_m': 100001}]),
            'points': self.stored(segments=[{**self.segment, 'geometry': {'type': 'LineString', 'coordinates': [[-92.13, 36.68]] * 50001}}]),
            'geometry': self.stored(segments=[{**self.segment, 'geometry': {'type': 'LineString', 'coordinates': [[0, 0], [0, 91]]}}]),
            'traversals': self.stored(segments=[{**self.segment, 'traversals': 3}]),
        }
        for reason, route in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(hosted_problem(route), reason)
        self.assertIsNone(hosted_problem(self.stored()))
        self.assertIsNone(hosted_problem(self.stored(name='x' * 120)))
        with self.db.transaction() as con:
            self.db.save_routes({'schema_version': 1, 'store_version': 0, 'routes': [{**cases['map revision'], 'id': str(uuid.uuid4()), 'created_at': 'x', 'updated_at': 'y'}]}, con)
        self.assertEqual(self.run_sync(), {'skipped': 1})
        self.assertEqual(self.hosted.puts, [])
        self.assertEqual(len(self.local()), 1)

    def test_a_name_too_long_for_the_old_desktop_limit_comes_down_and_can_be_edited(self):
        uid = self.add_hosted('n' * 120, id=str(uuid.uuid4()), map_revision=self.revision)
        self.run_sync()
        self.assertEqual(self.local()[0]['name'], 'n' * 120)
        self.save_here('m' * 120, uid)
        self.assertEqual(self.local()[0]['name'], 'm' * 120)

    def test_revision_pins_and_desktop_history_survive(self):
        first = self.save_here('Pinned')['routes'][0]
        uid = first['id']
        self.save_here('Pinned again', uid)
        with self.db.transaction() as con:
            store = self.db.routes(con)
            store['routes'][0]['map_revision'] = 'v0010'
            self.db.save_routes(store, con)
        history = [json.loads(r['payload']) for r in self.history_rows('main')]
        self.run_sync()
        self.assertEqual(self.hosted.rows[uid]['map_revision'], 'v0010')
        self.assertEqual(self.local()[0]['map_revision'], 'v0010')
        self.hosted.edit(uid, 'Renamed on the web', NOW + HOUR)
        self.run_sync()
        route = self.local()[0]
        self.assertEqual(route['name'], 'Renamed on the web')
        self.assertEqual(route['map_revision'], 'v0010')
        self.assertEqual(route['created_at'], first['created_at'])
        self.assertEqual([json.loads(r['payload']) for r in self.history_rows('main')], history)
        self.assertEqual(len(history), 2)

    def history_rows(self, namespace):
        with self.db.connection() as con:
            return con.execute('SELECT payload FROM route_history WHERE namespace=? ORDER BY version', (namespace,)).fetchall()

    def test_a_summary_from_segments_matches_a_saved_route(self):
        built = build_route({'name': 'Walk', 'segments': [{'feature_id': self.trail['id'], 'traversals': 2}]}, {'features': [self.trail]}, self.revision)
        hosted = {**json.loads(json.dumps(to_hosted(built, 0))), 'id': str(uuid.uuid4()), 'created_at': NOW, 'updated_at': NOW}
        pulled = to_local(hosted)
        for field in ('total_m', 'total_miles', 'connected_components', 'connection_status'):
            self.assertEqual(pulled[field], built[field])
        self.assertEqual(fingerprint(pulled), fingerprint(built))


class Decisions(unittest.TestCase):
    def route(self, name='A', **fields):
        return {'name': name, 'map_revision': 'v0033', 'segments': [{'feature_id': 'a', 'traversals': 1}], 'updated_at': '2026-11-08T12:00:00+00:00', **fields}

    def test_every_case_of_who_has_what(self):
        same, other = self.route(), self.route('B')
        at = edited_at(same)
        known = {'version': 2, 'fingerprint': fingerprint(same)}
        cases = [
            (None, None, known, 'forget'), (None, {**same, 'version': 2}, known, 'delete_hosted'), (same, None, known, 'delete_here'),
            (None, {**same, 'version': 1}, None, 'pull'), (same, None, None, 'push'), (same, {**same, 'version': 2}, known, 'agree'),
            (other, {**same, 'version': 2, 'updated_at': at}, known, 'push'), (same, {**other, 'version': 3, 'updated_at': at}, known, 'pull'),
            (other, {**self.route('C'), 'version': 3, 'updated_at': at - 1}, known, 'push'),
            (other, {**self.route('C'), 'version': 3, 'updated_at': at + 1}, known, 'pull'),
            (other, {**self.route('C'), 'version': 3, 'updated_at': at}, known, 'pull'),
            (same, {**other, 'version': 1, 'updated_at': at - 1}, None, 'push'),
            (same, {**other, 'version': 1, 'updated_at': at + 1}, None, 'pull'),
        ]
        for mine, theirs, was, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(decide(mine, theirs, was), expected)


class TheServer(Base):
    def setUp(self):
        super().setUp()
        served = patch('serve_map.ROOT', sample_pack.ROOT)
        served.start()
        self.addCleanup(served.stop)
        self.server = MapServer(('127.0.0.1', 0), self.path)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        self.thread.start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def get(self, path):
        with urlopen(self.origin + path, timeout=5) as response:
            return json.load(response)

    def post_save(self, name='Walk'):
        body = {'name': name, 'store_version': read_store(self.path)['store_version'], 'base_revision': self.revision, 'layout_token': self.server.layout_token,
                'segments': [{'feature_id': self.trail['id'], 'traversals': 1}]}
        request = Request(self.origin + '/api/routes', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json', 'Origin': self.origin})
        with urlopen(request, timeout=5) as response:
            return json.load(response)

    def settle(self):
        for _ in range(500):
            if not self.server.route_sync.running:
                return
            time.sleep(0.01)
        self.fail('The sync never finished')

    def test_a_store_passed_in_for_tests_never_syncs(self):
        self.assertIsNone(self.server.route_sync)
        self.assertEqual(self.get('/api/routes')['sync'], {'state': 'off', 'generation': 0})
        self.assertEqual(self.post_save()['sync'], {'state': 'off', 'generation': 0})
        self.assertEqual(self.get('/api/routes-sync'), {'state': 'off', 'generation': 0})

    def test_the_list_and_a_save_each_start_a_sync_without_waiting_for_it(self):
        release = threading.Event()
        real, entered = self.hosted.list, threading.Event()
        def slow():
            entered.set()
            self.assertTrue(release.wait(10))
            return real()
        self.server.route_sync = RouteSync(self.db, make_api=lambda: self.hosted)
        with patch.object(self.hosted, 'list', slow):
            answer = self.post_save()
            self.assertEqual(answer['sync']['state'], 'running')
            self.assertTrue(entered.wait(5))
            listed = self.get('/api/routes')
            self.assertEqual(listed['sync']['state'], 'running')
            self.assertEqual(len(listed['routes']), 1)
            release.set()
            self.settle()
        self.assertEqual(self.get('/api/routes-sync')['state'], 'ok')
        self.assertEqual(len(self.hosted.rows), 1)
        self.settle()

    def test_reading_the_list_after_a_sync_does_not_start_another(self):
        self.server.route_sync = RouteSync(self.db, make_api=lambda: self.hosted)
        self.add_hosted()
        self.get('/api/routes')
        self.settle()
        before = self.hosted.lists
        answer = self.get('/api/routes?sync=0')
        self.assertEqual(len(answer['routes']), 1)
        self.assertEqual(answer['sync']['generation'], 1)
        self.settle()
        self.assertEqual(self.hosted.lists, before)

    def test_a_sync_that_cannot_start_does_not_fail_the_save(self):
        class Broken:
            def kick(self):
                raise RuntimeError('no threads')

            def status(self):
                return {'state': 'failed', 'generation': 0}
        self.server.route_sync = Broken()
        self.assertEqual(self.post_save()['routes'][0]['name'], 'Walk')
        self.assertEqual(self.get('/api/routes')['routes'][0]['name'], 'Walk')


class TheClient(unittest.TestCase):
    """The real HTTP client, against a local stand-in for the Worker."""

    def setUp(self):
        seen = self.seen = []
        answers = self.answers = {}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self):
                length = int(self.headers.get('Content-Length') or 0)
                seen.append((self.command, self.path, dict(self.headers), self.rfile.read(length)))
                status, body = answers[self.command]
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_GET = do_PUT = respond
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.api = HostedRoutes('the-id', 'the-secret', base=f'http://127.0.0.1:{self.server.server_port}')

    def test_it_lists_with_the_device_token_and_nothing_else(self):
        self.answers['GET'] = (200, b'{"routes":[{"id":"a"}]}')
        self.assertEqual(self.api.list(), [{'id': 'a'}])
        method, path, headers, _ = self.seen[0]
        headers = {key.lower(): value for key, value in headers.items()}
        self.assertEqual((method, path), ('GET', '/api/routes'))
        self.assertEqual(headers['cf-access-client-id'], 'the-id')
        self.assertEqual(headers['cf-access-client-secret'], 'the-secret')
        self.assertNotIn('origin', headers)

    def test_anything_but_the_list_stops_the_sync(self):
        for status, body in ((200, b'<html>Sign in</html>'), (403, b'Forbidden'), (500, b'{}'), (200, b'{"routes":"none"}')):
            with self.subTest(status=status, body=body):
                self.answers['GET'] = (status, body)
                with self.assertRaises((ValueError, OSError)):
                    self.api.list()

    def test_it_puts_json_with_a_length_and_reads_the_answer(self):
        route_id = '00000000-0000-4000-8000-3d4e5f6a7b8c'
        self.answers['PUT'] = (200, b'{"route":{"version":1}}')
        self.assertEqual(self.api.put(route_id, {'base_version': 0}), (200, {'version': 1}))
        method, path, headers, body = self.seen[0]
        self.assertEqual((method, path, json.loads(body)), ('PUT', f'/api/routes/{route_id}', {'base_version': 0}))
        self.assertEqual(headers['Content-Type'], 'application/json')
        self.assertEqual(int(headers['Content-Length']), len(body))
        self.answers['PUT'] = (409, b'{"route":{"version":4,"deleted":true}}')
        self.assertEqual(self.api.put(route_id, {'base_version': 1}), (409, {'version': 4, 'deleted': True}))
        self.answers['PUT'] = (404, b'Not found')
        self.assertEqual(self.api.put(route_id, {'base_version': 1}), (404, None))


if __name__ == '__main__':
    unittest.main()
