"""build_property.py init, and a pack outside this repository built end to end.

The boundary is a made-up square in Pisgah National Forest, North Carolina, the plan's sample place. Nothing here reaches the
network: the 3DEP coverage search is a stand-in, and the DEM is a made-up hill that a pinned project's catalog, written into
the pack, points at as a local file, so terrain.py reads it as it reads USGS's tiles. The build runs as build_property.py
does from the command line, in its own processes, and must leave this repository's own copies of what it builds as it found them."""
import contextlib
import hashlib
import io
import json
import math
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import build_property
import property_config
import usgs_3dep

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
#: A square about 300 m across in Pisgah National Forest: west, south, east, north.
SQUARE = (-82.7520, 35.3290, -82.7487, 35.3317)


def kml(box=SQUARE, name='Test'):
    west, south, east, north = box
    ring = ' '.join(f'{x},{y},0' for x, y in ((west, south), (east, south), (east, north), (west, north), (west, south)))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark>'
            f'<name>{name}</name><Polygon><outerBoundaryIs><LinearRing><coordinates>{ring}</coordinates></LinearRing>'
            '</outerBoundaryIs></Polygon></Placemark></Document></kml>\n')


def gpx(points, name='North Loop', kind='trk'):
    tag, point = ('trk', 'trkpt') if kind == 'trk' else ('rte', 'rtept')
    body = ''.join(f'<{point} lat="{y}" lon="{x}"/>' for x, y in points)
    inner = f'<trkseg>{body}</trkseg>' if kind == 'trk' else body
    return (f'<?xml version="1.0"?>\n<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><{tag}><name>{name}</name>'
            f'{inner}</{tag}></gpx>\n')


def trail_points(box=SQUARE):
    west, south, east, north = box
    return [(west + (east - west) * t, south + (north - south) * (0.2 + 0.6 * t * t)) for t in (0.1, 0.3, 0.5, 0.7, 0.9)]


def offline(cfg):
    """The coverage search, as it fails with no network."""
    raise OSError('no network in the tests')


def write_dem(path, bbox, crs='EPSG:26917', margin_m=150):
    """A made-up hill and valley over the bbox, 1 m cells in the bbox's UTM zone, as a USGS 1 m tile would be."""
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    from pyproj import Transformer
    to_utm = Transformer.from_crs('EPSG:4326', crs, always_xy=True).transform
    corners = [to_utm(x, y) for x in bbox[::2] for y in bbox[1::2]]
    x0, y0 = math.floor(min(x for x, _ in corners) - margin_m), math.floor(min(y for _, y in corners) - margin_m)
    x1, y1 = math.ceil(max(x for x, _ in corners) + margin_m), math.ceil(max(y for _, y in corners) + margin_m)
    rows, cols = y1 - y0, x1 - x0
    yy, xx = np.mgrid[0:rows, 0:cols].astype('float32')
    height = 900 + 0.04 * xx - 0.06 * yy + 25 * np.sin(xx / 170) * np.cos(yy / 230)
    with rasterio.open(path, 'w', driver='GTiff', width=cols, height=rows, count=1, dtype='float32', crs=crs,
                       transform=from_origin(x0, y1, 1, 1), nodata=-9999.0, compress='deflate') as dem:
        dem.write(height.astype('float32'), 1)


def run(*args, pack):
    """build_property.py, as from the command line."""
    return subprocess.run([sys.executable, str(SCRIPTS / 'build_property.py'), *args, '--property', str(pack)],
                          cwd=ROOT, capture_output=True, text=True, timeout=600)


def repository_files():
    """What's in the repository's folders that a build could write to, by content. Not `git status`: run_checks.py runs this in a copy
    with no .git."""
    return {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
            for folder in ('build', 'data', 'ios/HomeMap', 'output', 'reports', 'review-map') for path in (ROOT / folder).rglob('*')
            if path.is_file() and 'map-versions' not in path.parts and '.application' not in path.parts}


class ReadingTest(unittest.TestCase):
    """The boundary and trail files init reads."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.dir = Path(self.folder.name)

    def file(self, name, text):
        path = self.dir / name
        path.write_text(text)
        return path

    def test_kml_polygon(self):
        [(name, polygon)] = build_property.read_boundary(self.file('land.kml', kml()))
        self.assertEqual(name, 'Test')
        self.assertEqual(polygon.bounds, SQUARE)

    def test_kml_holes_are_kept(self):
        west, south, east, north = SQUARE
        hole = f'{west + .001},{south + .001} {west + .002},{south + .001} {west + .002},{south + .002} {west + .001},{south + .001}'
        text = kml().replace('</outerBoundaryIs>', f'</outerBoundaryIs><innerBoundaryIs><LinearRing><coordinates>{hole}'
                                                   '</coordinates></LinearRing></innerBoundaryIs>')
        [(_, polygon)] = build_property.read_boundary(self.file('land.kml', text))
        self.assertEqual(len(polygon.interiors), 1)

    def test_gpx_track_closes_into_a_ring(self):
        west, south, east, north = SQUARE
        [(_, polygon)] = build_property.read_boundary(self.file('walk.gpx', gpx([(west, south), (east, south), (east, north), (west, north)])))
        self.assertTrue(polygon.exterior.is_closed)
        self.assertAlmostEqual(polygon.bounds[2], east)

    def test_geojson_multipolygon_is_one_parcel_each(self):
        west, south, east, north = SQUARE
        middle = (west + east) / 2
        square = lambda a, b: [[[a, south], [b, south], [b, north], [a, north], [a, south]]]
        data = {'type': 'FeatureCollection', 'features': [{'type': 'Feature', 'properties': {'name': 'Both'}, 'geometry': {
            'type': 'MultiPolygon', 'coordinates': [square(west, middle - .0005), square(middle + .0005, east)]}}]}
        found = build_property.read_boundary(self.file('land.geojson', json.dumps(data)))
        self.assertEqual([name for name, _ in found], ['Both', 'Both'])

    def test_bare_geometry_geojson(self):
        west, south, east, north = SQUARE
        geometry = {'type': 'Polygon', 'coordinates': [[[west, south], [east, south], [east, north], [west, south]]]}
        self.assertEqual(len(build_property.read_boundary(self.file('land.json', json.dumps(geometry)))), 1)

    def test_refusals_name_the_file(self):
        cases = {
            'land.shp': 'a .kml, .gpx or .geojson',
            'points.kml': 'no boundary',
            'far.geojson': 'longitude and latitude',
            'bowtie.geojson': 'crosses itself',
        }
        self.file('land.shp', '')
        self.file('points.kml', kml().replace('<Polygon><outerBoundaryIs><LinearRing><coordinates>', '<Point><coordinates>')
                  .replace('</coordinates></LinearRing></outerBoundaryIs></Polygon>', '</coordinates></Point>'))
        self.file('far.geojson', json.dumps({'type': 'Polygon', 'coordinates': [[[500000, 3900000], [500100, 3900000],
                                                                                   [500100, 3900100], [500000, 3900000]]]}))
        self.file('bowtie.geojson', json.dumps({'type': 'Polygon', 'coordinates': [[[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]]]}))
        for name, words in cases.items():
            with self.subTest(name), self.assertRaises(build_property.InitError) as caught:
                build_property.read_boundary(self.dir / name)
            self.assertIn(name, str(caught.exception))
            self.assertIn(words, str(caught.exception))

    def test_trails_from_gpx_routes_and_kml_lines(self):
        points = trail_points()
        [(name, line)] = build_property.read_trails(self.file('route.gpx', gpx(points, 'Ridge', 'rte')))
        self.assertEqual((name, len(line)), ('Ridge', len(points)))
        coordinates = ' '.join(f'{x},{y}' for x, y in points)
        text = f'<kml><Placemark><name>Brook path</name><LineString><coordinates>{coordinates}</coordinates></LineString></Placemark></kml>'
        self.assertEqual(build_property.read_trails(self.file('path.kml', text))[0][0], 'Brook path')
        with self.assertRaises(build_property.InitError):
            build_property.read_trails(self.file('dot.gpx', gpx(points[:1])))


class SettingsTest(unittest.TestCase):

    def test_bbox_is_the_bounds_plus_500_m_rounded_outward(self):
        from shapely.geometry import box
        west, south, east, north = build_property.bbox_around([box(*SQUARE)])
        self.assertAlmostEqual((SQUARE[1] - south) * build_property.METERS_PER_DEGREE, 500, delta=12)
        lon_m = build_property.METERS_PER_DEGREE * math.cos(math.radians(35.33))
        self.assertAlmostEqual((SQUARE[0] - west) * lon_m, 500, delta=12)
        self.assertTrue(west < SQUARE[0] and south < SQUARE[1] and east > SQUARE[2] and north > SQUARE[3])
        for value in (west, south, east, north):
            self.assertEqual(round(value, build_property.BBOX_PLACES), value)

    def test_written_settings_load_with_the_derived_zone_and_centre(self):
        with tempfile.TemporaryDirectory() as folder:
            bbox = [-82.7576, 35.3245, -82.7431, 35.3362]
            text = build_property.settings_text('Test "Woods"', bbox, property_config.utm_crs(bbox), 35.33035, 'land.kml',
                                                ['boundary', 'trails', 'terrain'], 'a note')
            (Path(folder) / 'property.toml').write_text(text)
            cfg = property_config.load(folder)
        self.assertEqual(cfg.property.name, 'Test "Woods"')
        self.assertEqual(cfg.area.bbox, tuple(bbox))
        self.assertEqual(cfg.area.local_crs, 'EPSG:26917')
        self.assertEqual(cfg.area.center_lat, 35.33035)
        self.assertEqual(cfg.modules.enabled, ('boundary', 'trails', 'terrain'))

    def test_coverage_turns_off_what_the_place_lacks(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'property.toml').write_text(build_property.settings_text('Test', list(SQUARE), 'EPSG:26917', 35.33, 'x.kml'))
            cfg = property_config.load(folder)
            def dem(lidar):
                return usgs_3dep.record({'dataset': usgs_3dep.DEM_1M if lidar else usgs_3dep.NED_13, 'project': 'P 2020',
                                         'year': 2020, 'tiles': ['x1y1'], 'zones': [17], 'coverage': 1.0, 'lidar': lidar,
                                         'others': []}, SQUARE)
            cloud = {'usgs_id': 'P_2020', 'flown': ['2020-01-01', '2020-02-01'], 'tiles': [], 'matches_dem': True}
            no_lidar = build_property.coverage(cfg, lambda _: {'dem': dem(False)})
            no_cloud = build_property.coverage(cfg, lambda _: {'dem': dem(True), 'lidar': None})
            full = build_property.coverage(cfg, lambda _: {'dem': dem(True), 'lidar': cloud})
            unknown = build_property.coverage(cfg, offline)
        for module in usgs_3dep.LIDAR_MODULES:
            self.assertNotIn(module, no_lidar[0])
        self.assertIn(usgs_3dep.NO_LIDAR, no_lidar[1])
        self.assertNotIn('canopy', no_cloud[0])
        self.assertIn('equipment_slope', no_cloud[0])
        self.assertIsNone(full[0])
        self.assertIsNone(unknown[0])
        self.assertTrue(unknown[2])

    def test_init_refuses_a_pack_that_exists(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'property.toml').write_text('')
            with self.assertRaisesRegex(build_property.InitError, 'already has a property.toml'):
                build_property.init(folder, 'Test', Path(folder) / 'land.kml', search=offline, out=lambda _: None)
        # The sample, and this repository when it holds a property of its own.
        for pack in (ROOT / 'examples/sample-property', ROOT):
            if (pack / 'property.toml').exists():
                with self.assertRaisesRegex(build_property.InitError, 'already has a property.toml'):
                    build_property.init(pack, 'Test', pack / 'land.kml', search=offline, out=lambda _: None)


class EndToEndTest(unittest.TestCase):
    """init, then fetch and build for a pack in a temporary folder, with no network."""

    @classmethod
    def setUpClass(cls):
        cls.before = repository_files()
        cls.folder = tempfile.TemporaryDirectory()
        here = Path(cls.folder.name)
        cls.pack = here / 'test-pack'
        files = here / 'given'
        files.mkdir()
        (files / 'square.kml').write_text(kml())
        (files / 'north-loop.gpx').write_text(gpx(trail_points()))
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            cls.cfg = build_property.init(cls.pack, 'Test', files / 'square.kml', [files / 'north-loop.gpx'], search=offline)
        cls.init_output = printed.getvalue()
        cls.settings = (cls.pack / 'property.toml').read_text()
        # The DEM: a pinned project whose catalog, as fetch_reference.py saves USGS's, names a local tile.
        bbox = list(cls.cfg.area.bbox)
        write_dem(here / 'fixture-dem.tif', bbox)
        (cls.pack / 'reports/dem_products-catalog.json').write_text(json.dumps({'total': 1, 'items': [{
            'title': 'USGS 1 Meter 17 x99y999 Fixture Hill 2020', 'downloadURL': str(here / 'fixture-dem.tif'),
            'publicationDate': '2021-01-01', 'boundingBox': {'minX': bbox[0] - .01, 'maxX': bbox[2] + .01,
                                                             'minY': bbox[1] - .01, 'maxY': bbox[3] + .01}}]}))
        (cls.pack / 'property.toml').write_text(cls.settings + '\n[terrain]\ndem_project = "Fixture Hill 2020"\n')
        cls.fetched = run('fetch', '--only', 'terrain', pack=cls.pack)
        cls.built = run('build', pack=cls.pack)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_init_writes_the_settings_from_the_boundary(self):
        self.assertIn('name = "Test"', self.settings)
        self.assertEqual(self.cfg.area.local_crs, 'EPSG:26917')
        west, south, east, north = self.cfg.area.bbox
        self.assertAlmostEqual(self.cfg.area.center_lat, (south + north) / 2, places=6)
        self.assertTrue(west < SQUARE[0] < SQUARE[2] < east and south < SQUARE[1] < SQUARE[3] < north)
        # [brand] and [deploy] are there to fill in, commented out: the pack still has the engine's defaults and no hosted map.
        for line in ('[brand]', '# app_name = "Silva"', '# color = "#004225"', '[deploy]', '# map_host = "map.example.com"', '# editors = []'):
            self.assertIn(line, self.settings)
        self.assertEqual((self.cfg.brand.app_name, self.cfg.brand.color, self.cfg.deploy.editors), ('Silva', '#004225', ()))
        self.assertFalse(self.cfg.deploy.is_set)
        # Offline, the coverage is unknown: the defaults stay, and init says so.
        self.assertNotIn('[modules]', self.settings)
        self.assertIn('no network', self.init_output)

    def test_init_copies_the_files_and_seeds_the_first_revision(self):
        self.assertTrue((self.pack / 'sources/boundary/square.kml').is_file())
        self.assertTrue((self.pack / 'sources/trails/north-loop.gpx').is_file())
        seed = json.loads((self.pack / 'sources/boundary/seed.geojson').read_text())
        kinds = [(f['properties']['category'], f['properties'].get('parcel_role')) for f in seed['features']]
        self.assertEqual(kinds, [('boundary', 'owner'), ('existing', None)])
        self.assertEqual(seed['features'][1]['properties']['name'], 'North Loop')
        current = json.loads((self.pack / 'data/map-current.json').read_text())
        self.assertEqual(current['revision'], 'v0001')
        manifest = json.loads((self.pack / 'data/map-versions/v0001/manifest.json').read_text())
        self.assertIn('sources/boundary/square.kml', manifest['source_files'])
        self.assertIn('sources/trails/north-loop.gpx', manifest['source_files'])

    def test_fetch_reads_the_dem(self):
        self.assertEqual(self.fetched.returncode, 0, self.fetched.stderr[-3000:])
        self.assertIn('fetched  terrain', self.fetched.stdout)
        self.assertTrue((self.pack / 'data/terrain-1m.tif').is_file())

    def test_build_makes_the_package_pdf_and_geopackage(self):
        self.assertEqual(self.built.returncode, 0, self.built.stderr[-3000:])
        for name in ('boundary', 'trails', 'terrain', 'gpkg', 'package', 'pdf', 'standalone', 'equipment_slope', 'fall_line'):
            self.assertRegex(self.built.stdout, rf'(built|skipped)  {name}\b')
        layout = json.loads((self.pack / 'build/package/native/layout.json').read_text())
        self.assertEqual(layout['site']['name'], 'Test')
        self.assertEqual(layout['site']['utm_zone'], 17)
        self.assertIn('package', layout['site']['modules'])
        self.assertNotIn('water', layout['site']['modules'])
        self.assertEqual((self.pack / 'build/package/revision.txt').read_text().strip(), 'v0001')
        self.assertTrue((self.pack / 'build/package/native/fall_line.geojson').is_file())
        pdf = self.pack / 'build/pdf/test-trail-map.pdf'
        self.assertTrue(pdf.read_bytes().startswith(b'%PDF'))
        with sqlite3.connect(self.pack / 'build/property.gpkg') as gpkg:
            layers = {row[0] for row in gpkg.execute('SELECT table_name FROM gpkg_contents')}
        self.assertLessEqual({'boundary_areas', 'existing_lines', 'terrain_contours_10ft'}, layers)
        self.assertTrue((self.pack / 'review-map/standalone/property-map.html').is_file())

    def test_the_repository_is_untouched(self):
        # Only what the pack's build made: other checks may be writing their own files beside this one.
        made = {str(path.relative_to(self.pack)) for path in self.pack.rglob('*') if path.is_file()}
        after = repository_files()
        if (ROOT / 'property.toml').exists():  # Then the repository has built files of its own, which the pack's build could overwrite.
            self.assertGreater(len(made & set(self.before)), 5)
        self.assertEqual({name: after.get(name) for name in made}, {name: self.before.get(name) for name in made})


if __name__ == '__main__':
    unittest.main()
