"""The nightly build of live trails: what it merges, when it builds, and when it refuses."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sample_pack  # noqa: E402
with sample_pack.hosted():
    import nightly_build  # noqa: E402
    import map_edit_worker as publisher  # noqa: E402

line = lambda *points: {'type': 'LineString', 'coordinates': [list(p) for p in points]}


def feature(uid, category, *points, **properties):
    return {'type': 'Feature', 'id': uid, 'properties': {'category': category, 'name': uid, **properties}, 'geometry': line(*points)}


def live(uid, category, *points, **properties):
    return {'id': uid, 'kind': 'trail' if category == 'existing' else 'potential', 'properties': {'category': category, 'name': uid, **properties},
            'core': line(*points), 'display': line(*points)}


CORE = {'type': 'FeatureCollection', 'features': [
    {'type': 'Feature', 'id': 'parcel', 'properties': {'category': 'boundary'}, 'geometry': {'type': 'Polygon', 'coordinates': [[[0, 0], [1, 0], [1, 1], [0, 0]]]}},
    feature('a', 'existing', (0, 0), (1, 0)),
    feature('b', 'existing', (1, 0), (2, 0)),
    feature('hidden', 'existing', (5, 5), (6, 6), render_on_map=False),
    feature('p', 'potential', (2, 0), (3, 0)),
    {'type': 'Feature', 'id': 'spring', 'properties': {'category': 'points'}, 'geometry': {'type': 'Point', 'coordinates': [9, 9]}},
]}


class FakeDatabase:
    def __init__(self, rows=None, error=None):
        self.rows, self.error = rows, error

    def query(self, sql, *params):
        if self.error:
            raise RuntimeError(self.error)
        return self.rows


class MergedCore(unittest.TestCase):
    def test_live_trails_replace_the_revisions_and_nothing_else_moves(self):
        document = {'revision': 'v0051', 'features': [
            live('a', 'existing', (0, 0), (0.5, 0.1), split_note='cut here'),
            live('split-1', 'existing', (0.5, 0.1), (1, 0), split_from_id='a'),
            live('p', 'existing', (2, 0), (3, 0)),  # Marked cleared.
            live('restored-part', 'existing', (3, 0), (4, 0)),
        ]}
        merged = nightly_build.merged_core(CORE, document)
        self.assertEqual([f['id'] for f in merged['features']], ['parcel', 'a', 'split-1', 'hidden', 'p', 'restored-part', 'spring'])
        by_id = {f['id']: f for f in merged['features']}
        self.assertEqual(by_id['a']['geometry']['coordinates'], [[0, 0], [0.5, 0.1]])
        self.assertEqual(by_id['a']['properties']['split_note'], 'cut here')
        self.assertEqual(by_id['p']['properties']['category'], 'existing')
        self.assertNotIn('b', by_id, 'A trail the document no longer has is gone')
        self.assertIs(by_id['hidden'], CORE['features'][3], 'A hidden trail, which the document never held, stays')
        self.assertIs(by_id['parcel'], CORE['features'][0])
        self.assertEqual(merged['type'], 'FeatureCollection')


class Build(unittest.TestCase):
    def setUp(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [p.unlink() for p in folder.iterdir()] and folder.rmdir())
        self.exported = folder / 'live-trails-export.json'
        patches = [mock.patch.object(nightly_build, 'EXPORTED', self.exported),
                   mock.patch('map_versions.current', return_value={'revision': 'v0051'}),
                   mock.patch('map_versions.read', return_value=CORE),
                   mock.patch('import_publication.publish_selection')]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.calls = []
        self.document = {'revision': 'v0051', 'features': [live('a', 'existing', (0, 0), (1, 0)), live('p', 'potential', (2, 0), (3, 0))]}

    def run_build(self, db):
        return nightly_build.build(db, sync=lambda: self.calls.append('sync'), save=lambda core, reason: self.calls.append(reason) or 'v0052',
                                   outputs=lambda: self.calls.append('outputs'), ship=lambda message: self.calls.append(message), clock=lambda: 1)

    def test_nothing_is_built_before_trails_are_saved_live(self):
        self.assertIsNone(self.run_build(FakeDatabase(error='cf d1 query failed: no such table: trails')))
        self.assertIsNone(self.run_build(FakeDatabase(rows=[])))
        self.assertEqual(self.calls, ['sync', 'sync'])

    def test_a_new_version_becomes_a_revision_and_ships(self):
        rows = [{'document': json.dumps(self.document), 'version': 4}]
        self.assertEqual(self.run_build(FakeDatabase(rows)), 'v0052')
        self.assertEqual(self.calls, ['sync', 'Nightly build of live trails version 4', 'outputs', 'Nightly build v0052: live trails version 4'])
        self.assertEqual(json.loads(self.exported.read_text()), {'version': 4, 'revision': 'v0052', 'built_at': 1})

    def test_an_unchanged_version_builds_nothing(self):
        self.exported.write_text(json.dumps({'version': 4, 'revision': 'v0051'}))
        self.assertIsNone(self.run_build(FakeDatabase([{'document': json.dumps(self.document), 'version': 4}])))
        self.assertEqual(self.calls, ['sync'])

    def test_a_map_published_outside_live_trails_stops_the_build(self):
        self.exported.write_text(json.dumps({'version': 3, 'revision': 'v0049'}))
        with self.assertRaisesRegex(RuntimeError, 'The map is v0051, published since live trails last matched v0049'):
            self.run_build(FakeDatabase([{'document': json.dumps(self.document), 'version': 4}]))
        self.assertEqual(self.calls, ['sync'])

    def test_a_push_rejected_builds_again_from_the_new_main(self):
        shipped = iter([publisher.PushRejected('main moved'), None])
        def ship(message):
            self.calls.append(message)
            error = next(shipped)
            if error:
                raise error
        rows = [{'document': json.dumps(self.document), 'version': 4}]
        # The real sync resets the clone to origin/main, which takes back the export record the rejected push didn't land.
        reset = lambda: (self.calls.append('sync'), self.exported.unlink(missing_ok=True))
        revision = nightly_build.build(FakeDatabase(rows), sync=reset, save=lambda core, reason: 'v0052',
                                       outputs=lambda: None, ship=ship, clock=lambda: 1)
        self.assertEqual(revision, 'v0052')
        self.assertEqual(self.calls.count('sync'), 2)


if __name__ == '__main__':
    unittest.main()
