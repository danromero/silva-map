"""Tests for the desktop's copy of synced hikes, against a stand-in for the service."""
from pathlib import Path
import gzip
import hashlib
import json
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analyze_hike_tracks  # noqa: E402
import fetch_cloud_hikes as fetch  # noqa: E402

UNIX_START = 1_800_000_000.25
FIX = {
    'coordinate': {'latitude': 36.754, 'longitude': -92.146}, 'timestamp': UNIX_START, 'accuracy': 4.7,
    'altitude': 250.5, 'verticalAccuracy': 8.5, 'speed': 1.5,
}
ID = '00000000-0000-4000-8000-abcdef000001'


class Service:
    """Answers the two requests the desktop makes, a page at a time, counting track downloads."""

    def __init__(self, tracks, rows, page=2):
        self.files = {}
        self.rows = rows
        self.page = page
        self.downloads = 0
        for row, track in zip(rows, tracks):
            if track is not None:
                data = gzip.compress(json.dumps(track).encode())
                row['track_hash'] = hashlib.sha256(data).hexdigest()
                self.files[row['track_hash']] = data

    def get(self, path):
        if path.startswith('/api/files/'):
            self.downloads += 1
            return self.files[path.rsplit('/', 1)[1]]
        since = int(path.split('since=')[1])
        later = [row for row in self.rows if row['seq'] > since]
        chosen = later[:self.page]
        return json.dumps({'changes': chosen, 'cursor': chosen[-1]['seq'] if chosen else since, 'more': len(later) > self.page}).encode()


def row(seq, id=ID, **fields):
    return {
        'id': id, 'name': 'Hike, Jan 15', 'activity': 'hike', 'map_revision': 'v0034', 'started_at': UNIX_START * 1000, 'ended_at': (UNIX_START + 600) * 1000,
        'distance_m': 1200.5, 'active_seconds': 590.25, 'track_hash': None, 'deleted': False, 'seq': seq, **fields,
    }


TRACK = {'format': 1, 'segments': [[FIX, {**FIX, 'timestamp': UNIX_START + 2}], [{**FIX, 'timestamp': UNIX_START + 60}]]}


class FetchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        self.path = self.out / f'{ID.upper()}.json'

    def test_keeps_every_fix_in_the_phone_shape(self):
        service = Service([TRACK], [row(1)])
        self.assertEqual(fetch.sync(service.get, self.out)['fetched'], 1)
        saved = json.loads(self.path.read_text())
        self.assertEqual([len(s) for s in saved['segments']], [2, 1])
        first = saved['segments'][0][0]
        self.assertEqual(first['accuracy'], 4.7)
        self.assertEqual(first['altitude'], 250.5)
        self.assertEqual(first['verticalAccuracy'], 8.5)
        self.assertEqual(first['speed'], 1.5)
        self.assertAlmostEqual(first['timestamp'], UNIX_START - fetch.APPLE_EPOCH_UNIX, places=6)
        self.assertAlmostEqual(saved['startedAt'], UNIX_START - fetch.APPLE_EPOCH_UNIX, places=3)

    def test_the_analyzer_reads_the_copy(self):
        service = Service([TRACK], [row(1)])
        fetch.sync(service.get, self.out)
        analyze_hike_tracks.load_hike(self.path)

    def test_pages_through_every_hike_and_keeps_only_the_latest_version(self):
        other = '00000000-0000-4000-8000-111111111111'
        third = '00000000-0000-4000-8000-222222222222'
        rows = [row(1), row(2, id=other), row(3, id=third)]
        service = Service([TRACK] * 3, rows)
        result = fetch.list_hikes(service.get)
        self.assertEqual(sorted(h['id'] for h in result), sorted([ID, other, third]))

    def test_doesnt_fetch_a_track_again_but_takes_a_new_name(self):
        service = Service([TRACK], [row(1)])
        fetch.sync(service.get, self.out)
        service.rows[0]['name'] = 'UTV ride'
        service.rows[0]['activity'] = 'drive'
        self.assertEqual(fetch.sync(service.get, self.out)['already_here'], 1)
        self.assertEqual(service.downloads, 1)
        saved = json.loads(self.path.read_text())
        self.assertEqual((saved['name'], saved['activity']), ('UTV ride', 'drive'))
        self.assertEqual(len(saved['segments']), 2)

    def test_a_deleted_hike_leaves_this_folder(self):
        service = Service([TRACK], [row(1)])
        fetch.sync(service.get, self.out)
        service.rows[0]['deleted'] = True
        self.assertEqual(fetch.sync(service.get, self.out)['removed'], 1)
        self.assertFalse(self.path.exists())

    def test_a_purged_track_is_skipped(self):
        self.assertEqual(fetch.sync(Service([None], [row(1)]).get, self.out)['no_track'], 1)
        self.assertFalse(self.path.exists())

    def test_refuses_a_track_that_doesnt_match_its_hash(self):
        service = Service([TRACK], [row(1)])
        service.files[service.rows[0]['track_hash']] = gzip.compress(b'{}')
        with self.assertRaises(ValueError):
            fetch.sync(service.get, self.out)
        self.assertFalse(self.path.exists())

    def test_refuses_a_format_it_doesnt_know(self):
        service = Service([{'format': 2, 'segments': []}], [row(1)])
        with self.assertRaises(ValueError):
            fetch.sync(service.get, self.out)


class CredentialsTests(unittest.TestCase):
    @staticmethod
    def read(*args):
        return 'the-secret\n' if args == ('-w',) else '    "acct"<blob>="abc.access"\n    "svce"<blob>="silva-cloud-desktop"\n'

    def test_reads_the_keychain(self):
        self.assertEqual(fetch.credentials({}, self.read), ('abc.access', 'the-secret'))

    def test_the_environment_overrides_it(self):
        environ = {'SILVA_CLOUD_CLIENT_ID': 'env.access', 'SILVA_CLOUD_CLIENT_SECRET': 'env-secret'}
        self.assertEqual(fetch.credentials(environ, self.read), ('env.access', 'env-secret'))

    def test_empty_without_either(self):
        self.assertEqual(fetch.credentials({}, lambda *args: ''), ('', ''))


if __name__ == '__main__':
    unittest.main()
