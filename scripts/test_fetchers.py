"""The national vector fetchers (scripts/fetchers.py) and the modules that use them, on responses recorded from the live
services and trimmed small (scripts/fixtures/fetchers/). Runs offline: every network read is replayed by URL, and a URL with no
recording fails the test.

The recordings are of a 0.02 degree box in Pisgah National Forest, North Carolina (FIXTURE_BBOX), public land with wetlands,
Forest Service roads, a summit and a few buildings. To record them again, with the network:

    .venv/bin/python scripts/test_fetchers.py --record
"""
from contextlib import contextmanager
from datetime import date
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import urllib.parse

from shapely.geometry import box, mapping, shape

import fetchers
import modules
import property_config

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / 'fixtures/fetchers'
INDEX = FIXTURES / 'index.json'
#: West, south, east, north: in Pisgah National Forest, NC, 0.01 degrees south of [-82.80, 35.30, -82.78, 35.32], which has no
#: Microsoft footprints. Public land, not anyone's property.
FIXTURE_BBOX = (-82.80, 35.27, -82.78, 35.29)
DAY = date(2026, 12, 20)
#: The NWI page size the paging test asks for, below the box's six wetlands.
PAGE = 4
#: What each recorded fetch found in the box, as recorded on December 20, 2026.
EXPECTED = {'nwi': 6, 'tiger': 6, 'gnis': 4, 'microsoft': 13}


def replay(url):
    index = json.loads(INDEX.read_text())
    if url not in index:
        raise AssertionError(f'No recorded response for {url}; record again with --record.')
    return (FIXTURES / index[url]).read_bytes()


def refuse(url):
    raise AssertionError(f'A network read: {url}')


@contextmanager
def offline(http=replay):
    with mock.patch.object(fetchers, 'http_get', side_effect=http) as get:
        yield get


@contextmanager
def scratch_pack(text=''):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        bbox = ', '.join(str(value) for value in FIXTURE_BBOX)
        (root / 'property.toml').write_text(f'[property]\nname = "Test Hollow"\n\n[area]\nbbox = [{bbox}]\n' + text)
        yield root


def quiet(_):
    pass


class ArcGisTest(unittest.TestCase):
    def test_pages_until_the_server_stops_saying_exceeded(self):
        with offline() as get, tempfile.TemporaryDirectory() as folder:
            done = fetchers.fetch('nwi', FIXTURE_BBOX, Path(folder), today=DAY, page_size=PAGE, log=quiet)
            urls = [call.args[0] for call in get.call_args_list]
            data = json.loads(done.path.read_text())
            readme = done.readme.read_text()
        self.assertEqual(len(urls), 2)
        self.assertEqual([dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))['resultOffset'] for url in urls], ['0', '4'])
        self.assertEqual(done.count, EXPECTED['nwi'])
        self.assertEqual(len({feature['id'] for feature in data['features']}), EXPECTED['nwi'])
        self.assertEqual(data['type'], 'FeatureCollection')
        self.assertTrue(all(feature['geometry']['type'] in ('Polygon', 'MultiPolygon') for feature in data['features']))
        for url in urls:
            self.assertIn(url, readme)

    def test_one_page_when_the_server_takes_all(self):
        with offline() as get, tempfile.TemporaryDirectory() as folder:
            done = fetchers.fetch('nwi', FIXTURE_BBOX, Path(folder), today=DAY, log=quiet)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(done.count, EXPECTED['nwi'])

    def test_the_exceeded_flag_is_read_where_arcgis_puts_it(self):
        self.assertTrue(fetchers.exceeded({'exceededTransferLimit': True}))
        self.assertTrue(fetchers.exceeded({'properties': {'exceededTransferLimit': True}}))
        self.assertFalse(fetchers.exceeded({'type': 'FeatureCollection', 'properties': {}}))

    def test_queries_by_envelope_in_wgs84(self):
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(fetchers.query_url(fetchers.NWI_LAYER, FIXTURE_BBOX)).query))
        self.assertEqual(query['geometry'], '-82.8,35.27,-82.78,35.29')
        self.assertEqual((query['geometryType'], query['inSR'], query['outSR'], query['f']),
                         ('esriGeometryEnvelope', '4326', '4326', 'geojson'))
        self.assertEqual(fetchers.envelope((-122.1234567, 44, -122.0000004, 44.1)), '-122.123457,44.0,-122.0,44.1')

    def test_an_error_response_raises_and_writes_nothing(self):
        def failing(url):
            return b'{"error": {"code": 400, "message": "Invalid query"}}'
        with offline(failing), tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(fetchers.FetchError, 'Invalid query'):
                fetchers.fetch('nwi', FIXTURE_BBOX, Path(folder), today=DAY, log=quiet)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_roads_come_from_each_tiger_layer_with_names(self):
        with offline() as get, tempfile.TemporaryDirectory() as folder:
            done = fetchers.fetch('tiger', FIXTURE_BBOX, Path(folder), today=DAY, log=quiet)
            features = json.loads(done.path.read_text())['features']
        self.assertEqual([call.args[0].split('/MapServer/')[1].split('/')[0] for call in get.call_args_list], ['2', '6', '8'])
        self.assertEqual(len(features), EXPECTED['tiger'])
        self.assertEqual({feature['properties']['layer'] for feature in features}, {'Local Roads'})
        self.assertTrue(all(feature['geometry']['type'] in ('LineString', 'MultiLineString') for feature in features))
        self.assertTrue(any(feature['properties'].get('NAME') for feature in features))

    def test_names_come_from_each_gnis_layer(self):
        with offline(), tempfile.TemporaryDirectory() as folder:
            done = fetchers.fetch('gnis', FIXTURE_BBOX, Path(folder), today=DAY, log=quiet)
            features = json.loads(done.path.read_text())['features']
        self.assertEqual(len(features), EXPECTED['gnis'])
        self.assertIn('Summit', {feature['properties']['gaz_featureclass'] for feature in features})


class MicrosoftTest(unittest.TestCase):
    def test_quadkeys(self):
        self.assertEqual(fetchers.quadkey(*fetchers.tile_xy(-82.79, 35.29, 9), 9), '032003030')
        # Bing's documented example: tile (3, 5) at zoom 3.
        self.assertEqual(fetchers.quadkey(3, 5, 3), '213')
        self.assertEqual(fetchers.quadkeys_covering(FIXTURE_BBOX, 9), {'032003030'})
        # A box across a tile's south-east corner touches four tiles, the first of them this one.
        x, y = fetchers.tile_xy(-82.79, 35.29, 9)
        n = 2 ** 9
        east = (x + 1) / n * 360 - 180
        south = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
        corner = fetchers.quadkeys_covering((east - .01, south - .01, east + .01, south + .01), 9)
        self.assertEqual(corner, {fetchers.quadkey(x + dx, y + dy, 9) for dx in (0, 1) for dy in (0, 1)})
        self.assertIn('032003030', corner)

    def test_tiles_are_this_countrys_at_the_csvs_zoom(self):
        links = ('Location,QuadKey,Url,Size,UploadDate\n'
                 'Mexico,032003030,https://example.com/mx.csv.gz,1KB,2026-02-23\n'
                 'UnitedStates,032003030,https://example.com/us.csv.gz,1KB,2026-02-23\n'
                 'UnitedStates,032003031,https://example.com/us-east.csv.gz,1KB,2026-02-23\n')
        self.assertEqual([row['Url'] for row in fetchers.microsoft_tiles(links, FIXTURE_BBOX)], ['https://example.com/us.csv.gz'])
        # At zoom 8 the same box is in tile 03200303.
        self.assertEqual(len(fetchers.microsoft_tiles(links.replace('032003030', '03200303'), FIXTURE_BBOX)), 1)
        with self.assertRaises(fetchers.FetchError):
            fetchers.microsoft_tiles('a,b\n1,2\n', FIXTURE_BBOX)

    def test_downloads_only_the_covering_tile_and_keeps_footprints_in_the_box(self):
        with offline() as get, tempfile.TemporaryDirectory() as folder:
            done = fetchers.fetch('microsoft', FIXTURE_BBOX, Path(folder), today=DAY, log=quiet)
            features = json.loads(done.path.read_text())['features']
            readme = done.readme.read_text()
        urls = [call.args[0] for call in get.call_args_list]
        self.assertEqual(urls[0], fetchers.MICROSOFT_LINKS)
        self.assertEqual(len(urls), 2)
        self.assertIn('quadkey=032003030', urls[1])
        self.assertEqual(done.count, EXPECTED['microsoft'])
        area = box(*FIXTURE_BBOX)
        self.assertTrue(all(shape(feature['geometry']).intersects(area) for feature in features))
        # The recorded tile holds footprints outside the box too, and they're left out.
        tile = gzip.decompress(replay(urls[1])).decode().splitlines()
        self.assertGreater(len(tile), len(features))
        self.assertIn('ODbL', readme)
        self.assertIn(fetchers.MICROSOFT_CREDIT, readme)


class ClippingTest(unittest.TestCase):
    """What a fetcher writes is cut to the bbox, so a river polygon that runs for miles doesn't make a 3 MB file."""
    BOX = (0.0, 0.0, 1.0, 1.0)

    def feature(self, geometry, **properties):
        return {'type': 'Feature', 'id': 7, 'properties': properties, 'geometry': geometry}

    def clip(self, geometry):
        done = fetchers.clip_features([self.feature(geometry, NAME='x')], self.BOX)
        return done[0]['geometry'] if done else None

    def test_a_polygon_running_far_past_the_box_is_cut_at_its_edge(self):
        big = {'type': 'Polygon', 'coordinates': [[[-50, 0.2], [50, 0.2], [50, 0.4], [-50, 0.4], [-50, 0.2]]]}
        cut = self.clip(big)
        self.assertEqual(cut['type'], 'Polygon')
        self.assertEqual(shape(cut).bounds, (0.0, 0.2, 1.0, 0.4))
        self.assertAlmostEqual(shape(cut).area, 0.2)

    def test_a_line_is_cut_and_a_line_in_two_pieces_stays_a_multiline(self):
        line = {'type': 'LineString', 'coordinates': [[-1, 0.5], [0.5, 0.5], [0.5, 2], [0.7, 2], [0.7, 0.2], [0.9, 0.2], [0.9, 3]]}
        cut = self.clip(line)
        self.assertEqual(cut['type'], 'MultiLineString')
        self.assertEqual(shape(cut).bounds, (0.0, 0.2, 0.9, 1.0))
        self.assertEqual(self.clip({'type': 'LineString', 'coordinates': [[-1, 0.5], [2, 0.5]]})['type'], 'LineString')

    def test_what_only_touches_or_lies_outside_is_dropped(self):
        outside = {'type': 'Polygon', 'coordinates': [[[2, 2], [3, 2], [3, 3], [2, 3], [2, 2]]]}
        touching = {'type': 'Polygon', 'coordinates': [[[1, 0], [2, 0], [2, 1], [1, 1], [1, 0]]]}
        for geometry in (outside, touching, {'type': 'Point', 'coordinates': [1.5, 0.5]}):
            self.assertIsNone(self.clip(geometry), geometry)
        self.assertEqual(self.clip({'type': 'Point', 'coordinates': [0.5, 0.5]}), {'type': 'Point', 'coordinates': [0.5, 0.5]})

    def test_a_feature_inside_is_unchanged_and_keeps_its_keys(self):
        inside = self.feature({'type': 'Polygon', 'coordinates': [[[0.1, 0.1], [0.2, 0.1], [0.2, 0.2], [0.1, 0.1]]]}, NAME='keep')
        self.assertEqual(fetchers.clip_features([inside], self.BOX), [inside])
        cut = fetchers.clip_features([self.feature({'type': 'LineString', 'coordinates': [[-1, 0.5], [2, 0.5]]}, NAME='keep')], self.BOX)
        self.assertEqual((cut[0]['id'], cut[0]['properties']), (7, {'NAME': 'keep'}))

    def test_an_invalid_polygon_is_repaired_not_lost(self):
        bowtie = {'type': 'Polygon', 'coordinates': [[[-1, -1], [2, 2], [2, -1], [-1, 2], [-1, -1]]]}
        self.assertIsNotNone(self.clip(bowtie))

    def test_coordinates_snap_to_a_tenth_of_a_metre(self):
        cut = self.clip({'type': 'LineString', 'coordinates': [[-1, 0.123456789], [0.5, 0.123456789]]})
        self.assertEqual(cut['coordinates'][0], (0.0, 0.123457))

    def test_fetch_writes_only_what_is_inside_and_says_so(self):
        with offline(), tempfile.TemporaryDirectory() as folder:
            wide = fetchers.fetch('nwi', FIXTURE_BBOX, Path(folder), today=DAY, log=quiet)
            features = json.loads(wide.path.read_text())['features']
            readme = wide.readme.read_text()
        self.assertIn('Clipped to the bbox', readme)
        edge = box(*FIXTURE_BBOX).buffer(1e-6)
        self.assertTrue(all(edge.contains(shape(feature['geometry'])) for feature in features))

    def test_buildings_are_kept_whole(self):
        with offline(), tempfile.TemporaryDirectory() as folder:
            done = fetchers.fetch('microsoft', FIXTURE_BBOX, Path(folder), today=DAY, log=quiet)
            readme = done.readme.read_text()
        self.assertNotIn('Clipped', readme)
        self.assertFalse(fetchers.SOURCES['microsoft'].clip)

    def test_a_recorded_response_with_a_feature_past_the_box_is_cut(self):
        """The same recorded responses, asked about a smaller box: the features that cross its edge come back cut."""
        small = (-82.795, 35.275, -82.785, 35.285)
        with offline():
            result = fetchers.read_nwi(FIXTURE_BBOX)
            before = sum(shape(f['geometry']).area for f in result.features)
            after = fetchers.clip_features(result.features, small)
        self.assertLess(sum(shape(f['geometry']).area for f in after), before)
        self.assertTrue(all(box(*small).buffer(1e-6).contains(shape(f['geometry'])) for f in after))


class WritingTest(unittest.TestCase):
    def test_writes_the_days_file_and_a_readme_with_provenance(self):
        with offline(), tempfile.TemporaryDirectory() as folder:
            done = fetchers.fetch('gnis', FIXTURE_BBOX, Path(folder) / 'names', today=DAY, log=quiet)
            self.assertEqual(done.path, Path(folder) / 'names/2026-12-20.geojson')
            readme = done.readme.read_text()
        for text in ('# USGS GNIS place names', '## 2026-12-20.geojson', 'Retrieved: December 20, 2026', 'Public domain',
                     fetchers.GNIS_SERVICE, '-82.8,35.27,-82.78,35.29', f'Features: {EXPECTED["gnis"]}'):
            self.assertIn(text, readme)

    def test_a_later_fetch_adds_its_entry_first_and_reads_newest(self):
        with offline(), tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            fetchers.fetch('gnis', FIXTURE_BBOX, folder, today=date(2026, 12, 1), log=quiet)
            fetchers.fetch('gnis', FIXTURE_BBOX, folder, today=DAY, log=quiet)
            fetchers.fetch('gnis', FIXTURE_BBOX, folder, today=DAY, log=quiet)
            readme = (folder / 'README.md').read_text()
            self.assertEqual(property_config.newest_fetched(folder), folder / '2026-12-20.geojson')
            (folder / 'notes.geojson').write_text('{}')
            self.assertEqual(property_config.newest_fetched(folder), folder / '2026-12-20.geojson')
        self.assertEqual(readme.count('## '), 2)
        self.assertLess(readme.index('## 2026-12-20'), readme.index('## 2026-12-01'))
        self.assertIsNone(property_config.newest_fetched(ROOT / 'no-such-folder'))

    def test_unknown_fetcher_and_bad_bbox_raise(self):
        with offline(refuse):
            with self.assertRaisesRegex(fetchers.FetchError, 'osm'):
                fetchers.fetch('osm', FIXTURE_BBOX, Path('unused'))
            with self.assertRaisesRegex(fetchers.FetchError, 'bbox'):
                fetchers.fetch('nwi', (-82.78, 35.28, -82.80, 35.30), Path('unused'))


class ModulesTest(unittest.TestCase):
    """The wetlands, roads_names and buildings modules fetch into a pack anywhere, then read what they fetched."""

    def test_fetch_then_the_modules_are_on_and_read_the_fetched_files(self):
        with scratch_pack() as root:
            before = modules.load(property_config.load(root))
            for name, key, fetcher in (('wetlands', 'wetlands', 'nwi'), ('buildings', 'buildings', 'microsoft')):
                self.assertEqual(before.status(name), (False, f'[sources] {key} is "{fetcher}", and nothing is fetched yet: '
                                                              'build_property.py fetch'))
            self.assertEqual(before.credits(), [])
            with offline(), mock.patch.object(fetchers, 'date') as clock:
                clock.today.return_value = DAY
                results = modules.fetch(property_config.load(root), only=['wetlands', 'roads_names', 'buildings'], log=quiet)
            self.assertEqual({name: status for name, status, _ in results},
                             {'wetlands': 'fetched', 'roads_names': 'fetched', 'buildings': 'fetched'})
            self.assertIn('6 features from tiger into sources/roads/2026-12-20.geojson', dict((n, note) for n, _, note in results)['roads_names'])
            for key in ('wetlands', 'roads', 'names', 'buildings'):
                self.assertTrue((root / f'sources/{key}/2026-12-20.geojson').is_file(), key)
                self.assertTrue((root / f'sources/{key}/README.md').is_file(), key)

            cfg = property_config.load(root)
            after = modules.load(cfg)
            self.assertEqual(after.status('wetlands'), (True, 'reads sources/wetlands/2026-12-20.geojson'))
            self.assertEqual(after.status('roads_names'), (True, 'reads sources/roads/2026-12-20.geojson, sources/names/2026-12-20.geojson'))
            self.assertTrue(after.on('buildings'))
            self.assertEqual(after.credits(), [fetchers.MICROSOFT_CREDIT])
            self.assertEqual(cfg.source_file('roads'), root.resolve() / 'sources/roads/2026-12-20.geojson')

            # A second fetch keeps what's there and reaches no network.
            with offline(refuse):
                again = modules.fetch(cfg, only=['wetlands', 'roads_names', 'buildings'], log=quiet)
            self.assertEqual({status for _, status, _ in again}, {'skipped'})
            self.assertIn('delete it to fetch nwi again', again[0][2])

    def test_file_and_none_sources_are_never_fetched(self):
        with scratch_pack('[sources]\nwetlands = "none"\nbuildings = "none"\nroads = "file:roads.geojson"\nnames = "none"\n') as root:
            (root / 'roads.geojson').write_text('{"type": "FeatureCollection", "features": []}')
            with offline(refuse):
                results = modules.fetch(property_config.load(root), only=['wetlands', 'roads_names', 'buildings'], log=quiet)
        self.assertEqual([(name, status) for name, status, _ in results],
                         [('wetlands', 'skipped'), ('roads_names', 'skipped'), ('buildings', 'skipped')])
        self.assertEqual(results[1][2], 'file: source (roads.geojson); [sources] names is "none"')

    def test_the_package_site_carries_the_microsoft_credit(self):
        import build_ios_map
        with scratch_pack('[credits]\nlines = ["USGS 3DEP"]\n') as root:
            folder = root / 'sources/buildings'
            folder.mkdir(parents=True)
            (folder / '2026-12-20.geojson').write_text(fetchers.geojson_text([]))
            site = build_ios_map.site(property_config.load(root))
        self.assertEqual(site['credits'], ['USGS 3DEP', fetchers.MICROSOFT_CREDIT])
        self.assertIn('buildings', site['modules'])


class PlaceNamesTest(unittest.TestCase):
    """map_place_names.py reads a fetched TIGER and GNIS file as it reads the state roads and the GNIS query it had."""

    def test_reads_fetched_tiger_roads_by_name(self):
        import map_place_names
        with offline(), tempfile.TemporaryDirectory() as folder:
            done = fetchers.fetch('tiger', FIXTURE_BBOX, Path(folder), today=DAY, log=quiet)
            features = json.loads(done.path.read_text())['features']
            roads = map_place_names.read_roads(done.path)
        named = {feature['properties']['NAME'].strip() for feature in features if feature['properties'].get('NAME')}
        self.assertEqual(set(roads), named)
        self.assertTrue(all(isinstance(line[0][0], float) for lines in roads.values() for line in lines))

    def test_reads_state_roads_by_street_first(self):
        import map_place_names
        line = {'type': 'LineString', 'coordinates': [[-82.79, 35.29], [-82.78, 35.29]]}
        multi = {'type': 'MultiLineString', 'coordinates': [[[-82.79, 35.28], [-82.78, 35.28]], [[-82.78, 35.28], [-82.77, 35.28]]]}
        data = {'type': 'FeatureCollection', 'features': [
            {'type': 'Feature', 'geometry': line, 'properties': {'STREET': ' Mill Rd ', 'NAME': 'County Road 12'}},
            {'type': 'Feature', 'geometry': multi, 'properties': {'NAME': 'Forest Rd'}},
            {'type': 'Feature', 'geometry': line, 'properties': {'NAME': None, 'MTFCC': 'S1400'}}]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'roads.geojson'
            path.write_text(json.dumps(data))
            roads = map_place_names.read_roads(path)
        self.assertEqual(list(roads), ['Mill Rd', 'Forest Rd'])
        self.assertEqual(len(roads['Forest Rd']), 2)
        self.assertEqual(map_place_names.read_roads(None), {})

    def test_reads_summits_from_fetched_geojson_and_arcgis_json(self):
        import map_place_names
        with offline(), tempfile.TemporaryDirectory() as folder:
            done = fetchers.fetch('gnis', FIXTURE_BBOX, Path(folder), today=DAY, log=quiet)
            summits = [feature for feature in json.loads(done.path.read_text())['features']
                       if feature['properties']['gaz_featureclass'] == 'Summit']
            fetched = map_place_names.read_hills(done.path, FIXTURE_BBOX)
            arcgis = {'features': [{'attributes': feature['properties'],
                                    'geometry': {'points': feature['geometry']['coordinates']}} for feature in summits]}
            path = Path(folder) / 'query.json'
            path.write_text(json.dumps(arcgis))
            answered = map_place_names.read_hills(path, FIXTURE_BBOX)
            outside = map_place_names.read_hills(done.path, (-80.0, 30.0, -79.9, 30.1))
        self.assertEqual(len(fetched), len(summits))
        self.assertTrue(fetched)
        self.assertEqual(fetched, answered)
        self.assertEqual(outside, [])
        self.assertEqual(map_place_names.read_hills(None, FIXTURE_BBOX), [])


# --- Recording ------------------------------------------------------------------------------------------------------------------

#: A recorded geometry keeps at most this many points, so the fixtures stay small; the tests need its shape, not its detail.
MAX_POINTS = 40
#: Footprints from outside the box kept in the recorded tile, to show they're left out.
OUTSIDE_KEPT = 5


def count_points(geometry):
    def walk(value):
        return 1 if value and isinstance(value[0], (int, float)) else sum(walk(item) for item in value)
    return walk(geometry['coordinates'])


def rounded(value):
    return round(value, 6) if isinstance(value, float) else [rounded(item) for item in value]


def trim_geometry(geometry):
    if not geometry:
        return geometry
    tolerance = 1e-5
    while count_points(geometry) > MAX_POINTS and tolerance < 1:
        geometry = mapping(shape(geometry).simplify(tolerance, preserve_topology=True))
        geometry = json.loads(json.dumps(geometry))
        tolerance *= 2
    return {'type': geometry['type'], 'coordinates': rounded(geometry['coordinates'])}


def trim(url, body):
    """A recorded response cut down: ArcGIS pages with simpler geometry and no GlobalID, the links CSV to the rows near the
    box, a tile to its footprints in the box and a few outside."""
    if url == fetchers.MICROSOFT_LINKS:
        lines = body.decode().splitlines()
        wanted = fetchers.quadkeys_covering(FIXTURE_BBOX, 9)
        rows = [i for i, line in enumerate(lines[1:], 1) if line.startswith('UnitedStates,') and line.split(',')[1] in wanted]
        keep = {1, 2, *(i + d for i in rows for d in range(-2, 3))}
        return ('\n'.join([lines[0], *(lines[i] for i in sorted(keep) if 0 < i < len(lines))]) + '\n').encode()
    if url.endswith('.csv.gz'):
        area, inside, outside = box(*FIXTURE_BBOX), [], []
        for line in gzip.decompress(body).decode().splitlines():
            feature = json.loads(line)
            (inside if shape(feature['geometry']).intersects(area) else outside).append(line)
        out = io.BytesIO()
        with gzip.GzipFile(fileobj=out, mode='wb', mtime=0) as packed:
            packed.write(('\n'.join(inside + outside[:OUTSIDE_KEPT]) + '\n').encode())
        return out.getvalue()
    data = json.loads(body)
    for feature in data.get('features', []):
        feature['geometry'] = trim_geometry(feature.get('geometry'))
        # NWI's GlobalIDs are public, but they read as identifiers to the privacy gate, and no test needs them.
        (feature.get('properties') or {}).pop('GlobalID', None)
    return json.dumps(data, separators=(',', ':')).encode()


def record():
    """Runs each fetch the tests replay against the live services, and saves every response, trimmed, by URL."""
    recorded = {}
    real = fetchers.http_get

    def saving(url):
        body = trim(url, real(url))
        suffix = '.csv' if url.endswith('.csv') else '.csv.gz' if url.endswith('.csv.gz') else '.json'
        name = f'{urllib.parse.urlsplit(url).hostname.split(".")[0]}-{hashlib.sha1(url.encode()).hexdigest()[:10]}{suffix}'
        recorded[url] = name
        (FIXTURES / name).write_bytes(body)
        return body

    for stale in FIXTURES.glob('*'):
        stale.unlink()
    FIXTURES.mkdir(parents=True, exist_ok=True)
    with mock.patch.object(fetchers, 'http_get', side_effect=saving), tempfile.TemporaryDirectory() as folder:
        counts = {'nwi paged': fetchers.fetch('nwi', FIXTURE_BBOX, Path(folder) / 'paged', today=DAY, page_size=PAGE).count}
        for name in ('nwi', 'tiger', 'gnis', 'microsoft'):
            counts[name] = fetchers.fetch(name, FIXTURE_BBOX, Path(folder) / name, today=DAY).count
    INDEX.write_text(json.dumps(dict(sorted(recorded.items())), indent=2) + '\n')
    print(f'Recorded {len(recorded)} responses into {FIXTURES.relative_to(ROOT)}: {counts}')


if __name__ == '__main__':
    if sys.argv[1:] == ['--record']:
        record()
    else:
        unittest.main()
