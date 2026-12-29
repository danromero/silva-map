"""property_config.py: the pack's settings, their defaults and the errors that name a bad key."""
import argparse
import dataclasses
import os
from pathlib import Path
import re
import tempfile
import tomllib
import unittest
from unittest import mock

import property_config

ROOT = Path(__file__).resolve().parents[1]


class Pack:
    """A scratch pack folder holding the given property.toml text."""

    def __init__(self, text):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        (self.root / 'property.toml').write_text(text)

    def __enter__(self):
        return self.root

    def __exit__(self, *_):
        self.folder.cleanup()


def area(bbox):
    return f'[area]\nbbox = {list(bbox)}\n'


class AutoCrsTest(unittest.TestCase):
    def crs(self, bbox):
        with Pack(area(bbox)) as root:
            return property_config.load(root).area.local_crs

    def test_the_utm_zone_of_the_bbox_centre(self):
        self.assertEqual(self.crs([-76.9, 40.2, -76.8, 40.3]), 'EPSG:26918')     # Pennsylvania
        self.assertEqual(self.crs([-122.1, 44.0, -122.0, 44.1]), 'EPSG:26910')   # Oregon
        self.assertEqual(self.crs([-82.8, 35.3, -82.7, 35.4]), 'EPSG:26917')     # North Carolina
        # The edge between zones 15 and 16 is at -90.
        self.assertEqual(self.crs([-89.95, 36.68, -89.90, 36.78]), 'EPSG:26916')

    def test_outside_nad83_utm_raises_naming_the_bbox(self):
        with self.assertRaisesRegex(ValueError, r'150\.0, -30\.0, 150\.1, -29\.9'):
            self.crs([150.0, -30.0, 150.1, -29.9])
        with self.assertRaises(ValueError):   # north of the equator, but zone 56
            self.crs([150.0, 30.0, 150.1, 30.1])

    def test_a_set_crs_is_kept_and_gives_its_zone(self):
        with Pack(area([-76.9, 40.2, -76.8, 40.3]) + 'local_crs = "EPSG:32618"\n') as root:
            cfg = property_config.load(root)
        self.assertEqual((cfg.area.local_crs, cfg.area.utm_zone), ('EPSG:32618', 18))


class ErrorTest(unittest.TestCase):
    def assertErrorNames(self, text, *words):
        with Pack(text) as root, self.assertRaises(property_config.ConfigError) as caught:
            property_config.load(root)
        for word in words:
            self.assertIn(word, str(caught.exception))

    def test_an_unknown_key_raises_naming_it(self):
        self.assertErrorNames(area([-92.13, 36.68, -92.03, 36.78]) + 'bboxx = 1\n', 'bboxx', '[area]')
        self.assertErrorNames(area([-92.13, 36.68, -92.03, 36.78]) + '[colors]\nink = "#000000"\n', 'colors')
        self.assertErrorNames(area([-92.13, 36.68, -92.03, 36.78]) + '[modules]\nturned_on = []\n', 'turned_on', '[modules]')

    def test_a_missing_file_source_raises_naming_the_key(self):
        self.assertErrorNames(area([-92.13, 36.68, -92.03, 36.78]) + '[sources]\nwetlands = "file:sources/nope.geojson"\n',
                              '[sources] wetlands', 'nope.geojson')

    def test_a_file_source_that_exists_loads(self):
        with Pack(area([-92.13, 36.68, -92.03, 36.78]) + '[sources]\nwetlands = "file:sources/w.geojson"\n') as root:
            (root / 'sources').mkdir()
            (root / 'sources/w.geojson').write_text('{}')
            cfg = property_config.load(root)
            self.assertEqual(cfg.source_file('wetlands'), root.resolve() / 'sources/w.geojson')
            self.assertIsNone(cfg.source_file('water'))

    def test_a_wrong_type_or_value_raises_naming_the_key(self):
        bbox = area([-92.13, 36.68, -92.03, 36.78])
        self.assertErrorNames(bbox + '[terrain]\ncanopy_cap_m = "tall"\n', '[terrain] canopy_cap_m')
        self.assertErrorNames(bbox + '[sources]\nroads = "osm"\n', '[sources] roads', 'tiger')
        self.assertErrorNames(bbox + '[property]\nunits = "furlongs"\n', '[property] units')
        self.assertErrorNames(bbox + '[basemaps]\nimagery = "google"\n', '[basemaps] imagery')
        self.assertErrorNames(bbox + '[features.label_directions]\nBarn = "up"\n', '[features] label_directions', "'center'")
        self.assertErrorNames(bbox + '[features]\nlabel_directions = ["left"]\n', '[features] label_directions')
        self.assertErrorNames(area([-92.03, 36.68, -92.13, 36.78]), '[area] bbox')
        for flown in ('["2017-10-20"]', '["2017-11-20", "2017-10-20"]', '["2017-10-20", "2017-13-01"]', '["Mar 2", "Apr 1"]'):
            self.assertErrorNames(bbox + f'[terrain]\nlidar_flown = {flown}\n', '[terrain] lidar_flown')

    def test_bbox_is_required_and_init_writes_it(self):
        self.assertErrorNames('[property]\nname = "Test"\n', '[area] bbox', 'init')

    def test_no_file_says_where_it_looked(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(property_config.ConfigError) as caught:
            property_config.load(folder)
        self.assertIn('property.toml', str(caught.exception))


class DefaultsTest(unittest.TestCase):
    def test_center_lat_defaults_to_the_bbox_centre(self):
        with Pack(area([-82.8, 35.3, -82.7, 35.4])) as root:
            self.assertAlmostEqual(property_config.load(root).area.center_lat, 35.35)
        with Pack(area([-82.8, 35.3, -82.7, 35.4]) + 'center_lat = 35.31\n') as root:
            self.assertEqual(property_config.load(root).area.center_lat, 35.31)

    def test_a_minimal_pack_gets_every_default(self):
        with Pack('[property]\nname = "Pine Ridge Farm"\n' + area([-82.8, 35.3, -82.7, 35.4])) as root:
            cfg = property_config.load(root)
            self.assertEqual(cfg.pack_root, root.resolve())
        self.assertEqual(cfg.property.slug, 'pine-ridge-farm')
        self.assertEqual(cfg.property.units, 'imperial')
        self.assertEqual(cfg.paths.package, 'build/package')
        self.assertEqual(cfg.paths.database, 'data/.application/silva.sqlite3')
        self.assertEqual(cfg.features.label_directions, {})
        self.assertEqual(cfg.sources.water, 'nhd')
        self.assertEqual(cfg.basemaps.imagery, 'usgs')
        self.assertEqual(cfg.modules.enabled, property_config.DEFAULT_MODULES)
        self.assertNotIn('parcels', cfg.modules.enabled)
        self.assertEqual(cfg.modules.settings, {})
        self.assertEqual(cfg.ios.dev_name, 'Silva Dev')
        self.assertFalse(cfg.deploy.is_set)

    def test_lidar_dates_give_the_year_and_the_words(self):
        with Pack(area([-82.8, 35.3, -82.7, 35.4]) + '[terrain]\ndem_project = "NC Phase5 2017"\n'
                  'lidar_flown = ["2017-12-28", "2018-01-09"]\n') as root:
            terrain = property_config.load(root).terrain
        self.assertEqual((terrain.lidar_year, terrain.dem_year), (2017, 2017))
        self.assertEqual(terrain.flown_text(), 'December 28, 2017 to January 9, 2018')
        self.assertEqual(terrain.flown_text(short=True), 'Dec 28 2017 to Jan 9 2018')
        self.assertEqual(terrain.lidar_source, 'Lidar, 2017 to 2018')
        for flown, line in ((('2017-10-20', '2017-11-20'), 'Lidar, fall 2017'), (('2016-03-02', '2016-04-01'), 'Lidar, spring 2016'),
                            (('2016-04-20', '2016-06-02'), 'Lidar, 2016'), (('2016-01-02', '2016-12-20'), 'Lidar, 2016')):
            self.assertEqual(dataclasses.replace(terrain, lidar_flown=flown).lidar_source, line)
        unknown = property_config.Terrain()
        self.assertEqual((unknown.lidar_year, unknown.dem_year, unknown.flown_text()), (None, None, ''))

    def test_module_tables_pass_through_as_dicts(self):
        text = area([-82.8, 35.3, -82.7, 35.4]) + '[modules]\nenabled = ["terrain"]\n[modules.equipment_slope]\nlabel = "Mower slopes"\n'
        with Pack(text) as root:
            cfg = property_config.load(root)
        self.assertEqual(cfg.modules.enabled, ('terrain',))
        self.assertEqual(cfg.modules.settings, {'equipment_slope': {'label': 'Mower slopes'}})

    def test_the_stands_credit_is_a_sentence_and_optional(self):
        """[modules.stands] source, the plan's credit on each stand's card: none by default, and a string when set."""
        from modules import stands
        with Pack(area([-82.8, 35.3, -82.7, 35.4])) as root:
            self.assertIsNone(stands.source(property_config.load(root)))
        text = area([-82.8, 35.3, -82.7, 35.4]) + '[modules.stands]\nsource = "From the county forester."\n'
        with Pack(text) as root:
            cfg = property_config.load(root)
        self.assertEqual(stands.source(cfg), 'From the county forester.')
        stands.check_settings({'plan': 'stands.geojson', 'source': 'From the county forester.'})
        self.assertEqual((stands.scene_stands(cfg), stands.meters_per_pixel(cfg)), ((None, None), None))
        with self.assertRaisesRegex(property_config.ConfigError, 'evergreen_stand'):
            stands.sorting_stands(cfg)
        for wrong in ({'owl_stand': 2}, {'meters_per_pixel': [1.0]}, {'meters_per_pixel': [1.0, 0]}):
            with self.assertRaisesRegex(property_config.ConfigError, next(iter(wrong))):
                stands.check_settings(wrong)
        with self.assertRaisesRegex(property_config.ConfigError, r'\[modules\.stands\] source'):
            stands.check_settings({'source': 3})

    def test_the_example_lists_every_key_with_its_default(self):
        """Uncommenting every key in examples/property.example.toml gives exactly the defaults."""
        text = (ROOT / 'examples/property.example.toml').read_text()
        lines = '\n'.join(line[2:] if re.match(r'# [a-z0-9_]+ = ', line) else line for line in text.splitlines())
        example = tomllib.loads(lines)
        for name, cls in property_config.TABLES.items():
            keys = {f.name for f in dataclasses.fields(cls)} - {'settings'}
            self.assertEqual(set(example[name]), keys, name)
        with Pack(lines) as root:
            cfg = property_config.load(root)
        derived = {'property': {'slug': 'my-property'}, 'ios': {'dev_name': 'Silva Dev'},
                   'area': {'bbox': (-82.8, 35.3, -82.7, 35.4), 'local_crs': 'EPSG:26917', 'center_lat': 35.35}}
        for name, cls in property_config.TABLES.items():
            self.assertEqual(getattr(cfg, name), cls(**derived.get(name, {})), name)


class PackRootTest(unittest.TestCase):
    def test_argument_then_environment_then_this_repository(self):
        with Pack(area([-82.8, 35.3, -82.7, 35.4])) as root:
            parser = property_config.add_argument(argparse.ArgumentParser())
            self.assertEqual(property_config.from_args(parser.parse_args(['--property', str(root)])).pack_root, root.resolve())
            with mock.patch.dict(os.environ, {'SILVA_PROPERTY': str(root)}):
                self.assertEqual(property_config.load().pack_root, root.resolve())
                self.assertEqual(property_config.from_args(parser.parse_args([])).pack_root, root.resolve())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(property_config.pack_root(), ROOT)


if __name__ == '__main__':
    unittest.main()
