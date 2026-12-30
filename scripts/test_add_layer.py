"""build_property.py add-layer and remove-layer: reading each kind of file, what becomes a map feature, setting property.toml, and
a pack outside this repository with layers added, built and taken off again.

The pack is test_build_property's made-up square in Pisgah National Forest, on its made-up hill, so nothing reaches the network."""
import contextlib
import http.server
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from unittest import mock
import zipfile

import fiona
from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, box, mapping, shape

import add_layer
import build_ios_map
import build_property
import map_layers
from test_build_property import SQUARE, kml, offline, run, write_dem

W, S, E, N = SQUARE
CX, CY = (W + E) / 2, (S + N) / 2
AREA = (W - .005, S - .005, E + .005, N + .005)
#: The parcel east of the square, one far away, and the square itself, as a county would list them.
EAST = box(E, S, E + .003, N)
COUNTY = [(EAST, 'Pat Example', 'P-1'), (box(E + 1, S, E + 1.1, N), 'Far Away', 'P-2'), (box(W, S, E, N), 'The Owner', 'P-3')]
FARM = ('<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><Folder>'
        f'<Placemark><name>Old well</name><Point><coordinates>{CX},{CY},0</coordinates></Point></Placemark>'
        f'<Placemark><name>Fence</name><ExtendedData><Data name="Made"><value>1990</value></Data></ExtendedData>'
        f'<LineString><coordinates>{CX},{CY} {CX + .001},{CY}</coordinates></LineString></Placemark>'
        '<Placemark><name>Nothing</name></Placemark></Folder></Document></kml>')


def geojson(path, shapes):
    path.write_text(json.dumps({'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'properties': properties, 'geometry': mapping(geometry)} for geometry, properties in shapes]}))
    return path


def shapefile(folder, crs='EPSG:26917'):
    """The county's parcels in UTM, as a shapefile, and as the zip a county would offer."""
    move = Transformer.from_crs('EPSG:4326', crs, always_xy=True).transform
    path = folder / 'parcels.shp'
    with fiona.open(path, 'w', driver='ESRI Shapefile', crs=crs, schema={'geometry': 'Polygon', 'properties': {'OWNER': 'str', 'PIN': 'str'}}) as out:
        for polygon, owner, pin in COUNTY:
            out.write({'geometry': mapping(Polygon([move(*point) for point in polygon.exterior.coords])), 'properties': {'OWNER': owner, 'PIN': pin}})
    with zipfile.ZipFile(folder / 'parcels.zip', 'w') as archive:
        for part in folder.glob('parcels.*'):
            if part.suffix != '.zip':
                archive.write(part, f'county/{part.name}')
    return path


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)


class ReadingTest(Folder):
    def test_a_shapefile_and_its_zip_come_out_in_longitude_and_latitude(self):
        path = shapefile(self.dir)
        for each in (path, self.dir / 'parcels.zip'):
            found = add_layer.read(each)
            self.assertEqual([p['OWNER'] for _, p in found.shapes], ['Pat Example', 'Far Away', 'The Owner'])
            for a, b in zip(found.shapes[0][0].bounds, EAST.bounds):
                self.assertAlmostEqual(a, b, places=6)

    def test_a_shapefile_without_its_coordinate_system_asks_for_it(self):
        path = shapefile(self.dir)
        (self.dir / 'parcels.prj').unlink()
        with self.assertRaisesRegex(ValueError, '--crs'):
            add_layer.read(path)
        self.assertAlmostEqual(add_layer.read(path, crs='EPSG:26917').shapes[0][0].bounds[0], E, places=6)

    def test_kmz_reads_points_lines_and_details_and_counts_the_rest(self):
        with zipfile.ZipFile(self.dir / 'farm.kmz', 'w') as archive:
            archive.writestr('doc.kml', FARM)
        found = add_layer.read(self.dir / 'farm.kmz')
        self.assertEqual([g.geom_type for g, _ in found.shapes], ['Point', 'LineString'])
        self.assertEqual(found.shapes[1][1], {'name': 'Fence', 'Made': '1990'})
        self.assertEqual(found.skipped, 1)

    def test_files_that_cannot_be_used_say_why(self):
        meters = geojson(self.dir / 'meters.geojson', [(Point(300000, 4000000), {})])
        (self.dir / 'entity.kml').write_text('<!DOCTYPE kml [<!ENTITY a "b">]>' + kml())
        (self.dir / 'broken.zip').write_text('no')
        (self.dir / 'notes.txt').write_text('no')
        # GDAL would read this as a pointer to another file, whatever its name says.
        (self.dir / 'pointer.geojson').write_text('<OGRVRTDataSource><OGRVRTLayer name="a"><SrcDataSource>/etc/passwd</SrcDataSource></OGRVRTLayer></OGRVRTDataSource>')
        for path, reason in ((meters, 'longitude and latitude'), (self.dir / 'entity.kml', 'entities'), (self.dir / 'broken.zip', 'zip'),
                             (self.dir / 'notes.txt', 'a layer is'), (self.dir / 'gone.kml', 'no such file'), (self.dir / 'pointer.geojson', "can't be read")):
            with self.subTest(path.name), self.assertRaisesRegex(ValueError, reason):
                add_layer.read(path)

    def test_a_file_that_points_elsewhere_is_refused_before_gdal_opens_it(self):
        pointer = ('<OGRVRTDataSource><OGRVRTLayer name="a"><SrcDataSource>/vsicurl/http://127.0.0.1:9/a.geojson</SrcDataSource>'
                   '</OGRVRTLayer></OGRVRTDataSource>')
        with zipfile.ZipFile(self.dir / 'pointer.zip', 'w') as archive:
            archive.writestr('pointer.shp', pointer)
        for ending in ('geojson', 'json', 'shp', 'gpkg', 'zip'):
            path = self.dir / f'pointer.{ending}'
            if ending != 'zip':
                path.write_text(pointer)
            # Refusing it isn't enough: GDAL would already have asked the address.
            with self.subTest(ending), mock.patch('fiona.open') as opened, mock.patch('fiona.listlayers') as listed:
                with self.assertRaisesRegex(ValueError, "can't be read"):
                    add_layer.read(path)
                opened.assert_not_called()
                listed.assert_not_called()

    def test_a_pointer_inside_a_file_that_begins_well_reaches_nothing(self):
        asked = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                self.send_error(404)
            do_HEAD = do_GET
            def log_message(self, *_): pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        pointer = ('<OGRVRTDataSource><OGRVRTLayer name="a"><SrcDataSource>/vsicurl/http://127.0.0.1:%d/a.geojson</SrcDataSource>'
                   '</OGRVRTLayer></OGRVRTDataSource>' % server.server_port)
        (self.dir / 'a.geojson').write_text(json.dumps({'type': 'FeatureCollection', 'note': pointer.replace('"', "'"), 'features': []}))
        (self.dir / 'b.geojson').write_text('{' + pointer)
        (self.dir / 'c.shp').write_bytes(add_layer.BEGINS['ESRI Shapefile'] + pointer.encode())
        (self.dir / 'd.gpkg').write_bytes(add_layer.BEGINS['GPKG'] + pointer.encode())
        # GDAL holds this process still while it waits for an answer, so each file is read in a process of its own.
        code = ('import sys, add_layer\nfor path in sys.argv[1:]:\n    try: add_layer.read(path)\n    except ValueError: pass\nprint("read all")')
        env = {**{k: v for k, v in os.environ.items() if k != 'GDAL_SKIP'}, 'no_proxy': '127.0.0.1', 'NO_PROXY': '127.0.0.1'}
        read = subprocess.run([sys.executable, '-c', code, *map(str, sorted(self.dir.iterdir()))], cwd=Path(__file__).parent, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertIn('read all', read.stdout, read.stderr[-2000:])
        self.assertEqual(asked, [])

    def test_a_zip_with_a_password_or_odd_names_gives_a_message(self):
        path = self.dir / 'locked.kmz'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('doc.kml', FARM)
        data = bytearray(path.read_bytes())
        data[6] |= 1  # The flag that says a member is encrypted, in its own header and in the list at the end.
        data[data.index(b'PK\x01\x02') + 8] |= 1
        path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'password'):
            add_layer.read(path)
        shapefile(self.dir)
        with zipfile.ZipFile(self.dir / 'parcels.zip', 'a') as archive:
            archive.writestr('county/parcels/a/b', 'x')
            archive.writestr('county/parcels/abc', 'x')
        self.assertEqual(len(add_layer.read(self.dir / 'parcels.zip').shapes), 3)

    def test_several_layers_need_one_named(self):
        path = self.dir / 'land.gpkg'
        for name in ('wells', 'fences'):
            with fiona.open(path, 'w', driver='GPKG', layer=name, crs='EPSG:4326', schema={'geometry': 'Point', 'properties': {'name': 'str'}}) as out:
                out.write({'geometry': mapping(Point(CX, CY)), 'properties': {'name': name}})
        with self.assertRaisesRegex(ValueError, '--layer'):
            add_layer.read(path)
        self.assertEqual(add_layer.read(path, layer='fences').shapes[0][1]['name'], 'fences')


class FeatureTest(unittest.TestCase):
    def features(self, kind, shapes, title='Things'):
        layer = map_layers.Layer(kind if kind != 'other' else 'things', title, kind, '#112233', True)
        return add_layer.features(kind, layer, shapes, add_layer.columns(shapes, {}), AREA, box(W, S, E, N), 'sources/x.geojson', 'x.geojson')

    def test_parcels_keep_the_whole_polygon_and_leave_out_the_owners(self):
        wide = box(E, S, E + .1, N)
        change = self.features('parcels', [(wide, {'OWNER': 'Pat Example', 'PIN': 'P-1', 'ACRES': '1,250.5'}), (box(W, S, E, N), {'OWNER': 'Me'}), (Point(CX, CY), {})])
        self.assertEqual(change.left_out, {"the owner's own land": 1, 'not polygons': 1})
        [core], [raw] = change.core, change.raw
        self.assertEqual((core['properties']['neighbor_name'], core['properties']['parcel_id'], core['properties']['reported_acres']), ('Pat Example', 'P-1', 1250.5))
        self.assertIn(core['geometry']['type'], ('LineString', 'MultiLineString'))
        self.assertLessEqual(shape(core['geometry']).bounds[2], AREA[2])  # The line stops at the map's edge, with none along it.
        self.assertEqual(shape(core['geometry']).intersection(LineString([(AREA[2], S), (AREA[2], N)])).length, 0)
        self.assertAlmostEqual(shape(raw['geometry']).bounds[2], E + .1)

    def test_shapes_are_cut_repaired_and_split(self):
        bowtie = Polygon([(CX, CY), (CX + .001, CY + .001), (CX + .001, CY), (CX, CY + .001)])
        across = box(E, S, E + 1, N)
        change = self.features('other', [(bowtie, {}), (across, {'name': 'Across'}), (Point(0, 0), {})])
        self.assertEqual([f['geometry']['type'] for f in change.core], ['Polygon'] * 3)
        self.assertTrue(all(shape(f['geometry']).is_valid for f in change.core))
        self.assertAlmostEqual(shape(change.core[-1]['geometry']).bounds[2], AREA[2])
        self.assertEqual([f['properties']['name'] for f in change.core], ['Things', 'Things', 'Across'])
        self.assertEqual(change.left_out, {'outside the area': 1})
        self.assertEqual(len({f['id'] for f in change.core}), 3)

    def test_a_column_can_be_chosen(self):
        shapes = [(Point(CX, CY), {'Label': 'a', 'KIND': 'well'})]
        self.assertEqual(add_layer.columns(shapes, {})['name'], 'Label')
        self.assertEqual(add_layer.columns(shapes, {'name': 'kind'})['name'], 'KIND')
        with self.assertRaisesRegex(ValueError, 'It has Label, KIND'):
            add_layer.columns(shapes, {'name': 'nope'})


class SettingsTest(unittest.TestCase):
    TEXT = '# Mine\n[property]\nname = "x"   # keep\n\n[modules]\nenabled = [\n  "trails",  # one\n  "terrain",\n]   # why\n\n[modules.stands]\nplan = "a"\n'

    def test_one_key_changes_and_the_rest_stays(self):
        text = add_layer.set_key(self.TEXT, 'modules', 'enabled', ['trails', 'parcels'])
        self.assertIn('enabled = ["trails", "parcels"]   # why\n\n[modules.stands]\nplan = "a"', text)
        self.assertIn('name = "x"   # keep', text)
        text = add_layer.set_key(text, 'sources', 'parcels', 'file:a.geojson')
        text = add_layer.set_key(text, 'sources', 'stone_walls', 'file:b.geojson')
        self.assertEqual(tomllib.loads(text)['sources'], {'parcels': 'file:a.geojson', 'stone_walls': 'file:b.geojson'})
        self.assertTrue(text.startswith('# Mine\n'))


class StyleTest(unittest.TestCase):
    def test_a_map_without_added_layers_has_the_style_it_had(self):
        self.assertEqual(map_layers.switches([]), [])
        self.assertEqual(map_layers.added([{'properties': {'category': 'reference', 'reference_layer': 'wetlands'}}]), [])

    def test_each_layer_is_drawn_under_the_trails(self):
        colors = {name: '#000000' for name in ('track', 'ink', 'map', 'paper', 'structure_fill', 'structure_stroke')}
        colors.update({'theme': 'light'})
        class Any(dict):
            def __missing__(self, key): return '#000000'
        layer = map_layers.Layer('old-wells', 'Old wells', 'other', '#112233', True)
        style = build_ios_map.native_style(Any(colors), 'woodland.png', [[S, W], [N, E]], added=[layer])
        ids = [each['id'] for each in style['layers']]
        self.assertLess(ids.index('layer-old-wells-point'), ids.index('trail-halo'))
        self.assertEqual(style['sources']['layer_old_wells'], {'type': 'geojson', 'data': 'asset://Map/native/layer_old_wells.geojson'})
        self.assertLessEqual(set(map_layers.switches([layer])[0]['layers']), set(ids))


class EndToEndTest(unittest.TestCase):
    """Layers added to a pack, built, replaced and taken off, from the command line."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        here = Path(cls.folder.name)
        cls.files, cls.pack = here / 'given', here / 'pack'
        cls.files.mkdir()
        (cls.files / 'square.kml').write_text(kml())
        (cls.files / 'farm.kml').write_text(FARM)
        shapefile(cls.files)
        geojson(cls.files / 'barns.geojson', [(box(CX, CY, CX + .0002, CY + .0002), {})])
        geojson(cls.files / 'line.geojson', [(LineString([(W, S), (E, N)]), {'name': 'North Loop'})])
        with contextlib.redirect_stdout(io.StringIO()):
            cfg = build_property.init(cls.pack, 'Test', cls.files / 'square.kml', search=offline)
        bbox = list(cfg.area.bbox)
        write_dem(here / 'dem.tif', bbox)
        (cls.pack / 'reports/dem_products-catalog.json').write_text(json.dumps({'total': 1, 'items': [{
            'title': 'USGS 1 Meter 17 x99y999 Fixture Hill 2020', 'downloadURL': str(here / 'dem.tif'), 'publicationDate': '2021-01-01',
            'boundingBox': {'minX': bbox[0] - .01, 'maxX': bbox[2] + .01, 'minY': bbox[1] - .01, 'maxY': bbox[3] + .01}}]}))
        with open(cls.pack / 'property.toml', 'a') as settings:
            settings.write('\n[terrain]\ndem_project = "Fixture Hill 2020"\n')
        cls.runs = [run('add-layer', str(cls.files / 'parcels.zip'), '--kind', 'parcels', pack=cls.pack),
                    run('add-layer', str(cls.files / 'farm.kml'), '--name', 'Farm things', '--color', '#123456', pack=cls.pack),
                    run('add-layer', str(cls.files / 'barns.geojson'), '--kind', 'buildings', '--off', pack=cls.pack),
                    run('fetch', '--only', 'terrain', pack=cls.pack), run('build', pack=cls.pack)]

    def read(self, name):
        return json.loads((self.pack / name).read_text())

    def test_the_layers_reach_every_output(self):
        for each in self.runs:
            self.assertEqual(each.returncode, 0, each.stdout[-1000:] + each.stderr[-3000:])
        switches = {s['title']: s['on'] for s in self.read('build/package/native/layout.json')['switches']}
        self.assertEqual((switches['Farm things'], switches['Buildings']), (True, False))
        self.assertEqual(len(self.read('build/package/native/layer_farm_things.geojson')['features']), 2)
        self.assertEqual([f['properties']['name'] for f in self.read('build/package/native/parcels.geojson')['features']], ['Pat Example'])
        style = {layer['id']: layer for layer in self.read('build/package/native/style-dark.json')['layers']}
        self.assertEqual(style['layer-buildings-fill']['layout']['visibility'], 'none')
        self.assertNotIn('visibility', style['layer-farm-things-line']['layout'])
        self.assertIn('"name": "Farm things"', (self.pack / 'review-map/data.js').read_text())
        import pypdf
        text = pypdf.PdfReader(next((self.pack / 'build/pdf').glob('*-trail-map.pdf'))).pages[0].extract_text()
        self.assertIn('Farm things', text)
        self.assertNotIn('Buildings', text)  # It starts off, so it isn't printed.
        with sqlite3.connect(self.pack / 'build/property.gpkg') as gpkg:
            self.assertEqual(gpkg.execute('SELECT count(*) FROM reference_areas').fetchone(), (1,))

    def test_the_pack_keeps_what_was_read_and_its_modules_are_on(self):
        settings = tomllib.loads((self.pack / 'property.toml').read_text())
        self.assertEqual(settings['sources']['parcels'], 'file:sources/parcels/parcels.geojson')
        self.assertIn('parcels', settings['modules']['enabled'])
        # Only what touches the area is kept, so a county's file doesn't put every owner in the pack.
        self.assertNotIn('Far Away', (self.pack / 'sources/parcels/parcels.geojson').read_text())
        self.assertTrue((self.pack / 'sources/layers/farm-things.geojson').is_file())

    def test_replace_dry_run_draft_and_remove(self):
        selected = lambda: self.read('data/map-current.json')['revision']
        core = lambda: self.read(f'data/map-versions/{selected()}/core.geojson')['features']
        ours = lambda: [f['properties'] for f in core() if f['properties'].get('added_layer') == 'things-here']
        before = selected()
        add = lambda *more: run('add-layer', str(self.files / 'line.geojson'), '--name', 'Things here', *more, pack=self.pack)
        self.assertEqual(add('--dry-run').returncode, 0)
        self.assertEqual(add('--draft').returncode, 0)
        self.assertEqual(selected(), before)
        self.assertEqual(add().returncode, 0)
        self.assertEqual(add('--off').returncode, 0)
        [only] = ours()
        self.assertFalse(only['layer_on'])
        self.assertEqual(run('remove-layer', 'Things here', pack=self.pack).returncode, 0)
        self.assertEqual(ours(), [])
        refused = run('remove-layer', 'Things here', pack=self.pack)
        self.assertEqual((refused.returncode, 'Traceback' in refused.stderr), (2, False))
        self.assertIn('Added: parcels, farm-things, buildings', refused.stderr)


if __name__ == '__main__':
    unittest.main()
