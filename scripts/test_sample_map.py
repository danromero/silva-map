"""The phone app's made-up sample map holds together. test_sample_map_land.py compares it with the property's own map."""
from pathlib import Path
import json
import math
import re
import unittest

from shapely.geometry import LineString, Point, Polygon

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / 'ios/Silva/Resources/Sample'


def features(name, folder=SAMPLE):
    return json.loads((folder / 'native' / f'{name}.geojson').read_text())['features']


def coordinates(value):
    if isinstance(value[0], (int, float)):
        yield tuple(value[:2])
    else:
        for item in value:
            yield from coordinates(item)


class SampleMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = json.loads((SAMPLE / 'native/layout.json').read_text())

    def test_styles_read_only_the_sample_folder(self):
        for theme in ('light', 'dark'):
            text = (SAMPLE / f'native/style-{theme}.json').read_text()
            urls = re.findall(r'asset://[^"]+', text)
            self.assertTrue(urls)
            for url in urls:
                self.assertTrue(url.startswith('asset://Map/'), url)
                self.assertTrue((SAMPLE / url.removeprefix('asset://Map/')).exists(), url)

    def test_trails_can_be_tapped_and_are_named_once(self):
        trails = features('trails')
        self.assertTrue(all(f['properties']['id'] and f['properties']['name'] and f['properties']['length_m'] > 0 for f in trails))
        self.assertEqual(len({f['properties']['name'] for f in trails}), len(trails))

    def test_site_is_made_up(self):
        site = self.layout['site']
        self.assertEqual((site['name'], site['units'], site['credits'], site['lidar_label'], site['imagery']),
                         ('Sample map', 'imperial', ['Made-up place'], '', 'usgs'))
        # Its zone and latitude are its own centre's.
        west, south, east, north = self.layout['terrain']
        self.assertEqual(math.floor(((west + east) / 2 + 180) / 6) + 1, site['utm_zone'])
        self.assertAlmostEqual(site['center_lat'], (south + north) / 2, places=6)

    def test_builder_reads_no_pack_settings(self):
        source = (ROOT / 'scripts/build_sample_map.py').read_text()
        self.assertNotIn('property_config.load', source)
        self.assertNotIn('property.toml', source)

    def test_builder_reads_no_geography(self):
        source = (ROOT / 'scripts/build_sample_map.py').read_text()
        for path in ('map-current', 'map-versions', 'review-map', 'hydro', 'contours.js', 'terrain-inventory', '.tif', 'open('):
            self.assertNotIn(path, source)

    def test_trails_are_connected_and_inside_the_boundary(self):
        lines = [LineString(f['geometry']['coordinates']) for f in features('trails')]
        boundary = Polygon(next(f for f in features('boundary') if not f['properties']['neighbor'])['geometry']['coordinates'][0])
        for line in lines:
            self.assertTrue(boundary.contains(line))
            self.assertTrue(any(line.touches(other) or line.intersects(other) for other in lines if other is not line))

    def test_crossings_sit_on_trails(self):
        lines = [LineString(f['geometry']['coordinates']) for f in features('trails')]
        crossings = features('crossings')
        self.assertGreaterEqual(len(crossings), 3)
        for crossing in crossings:
            self.assertLess(min(line.distance(Point(crossing['geometry']['coordinates'])) for line in lines), 1e-4)

    def test_distance_labels_match_their_trails(self):
        for label in self.layout['distances']:
            scale = math.cos(math.radians(label['line'][0][1]))
            meters = LineString([(x * 111320 * scale, y * 110574) for x, y in label['line']]).length
            self.assertAlmostEqual(float(label['text']), max(.1, meters / 1609.344), delta=.051)


if __name__ == '__main__':
    unittest.main()
