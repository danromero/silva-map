"""scripts/trees_3d.py reads its settings from any pack. test_trees_3d_land.py checks the files one property's own trees made."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import sample_pack  # noqa: F401
import property_config
import trees_3d


class ReadsTheConfig(unittest.TestCase):
    """trees_3d.py takes its CRSs, eave heights and measured treetops from property.toml."""

    def test_another_packs_values_come_through(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'property.toml').write_text(
                '[area]\nbbox = [-122.1, 44.0, -122.0, 44.1]\nsurvey_crs = "EPSG:2992"\n'
                '[features.eaves]\nCabin = 3.0\nShed = 2.4\n'
                '[modules.trees_3d]\nmeasured = "data/trees.json"\n')
            crs, survey, eaves, measured = trees_3d.settings(property_config.load(folder))
        self.assertEqual((crs, survey, eaves, measured), ('EPSG:26910', 'EPSG:2992', {'Cabin': 3.0, 'Shed': 2.4}, 'data/trees.json'))
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'property.toml').write_text('[area]\nbbox = [-122.1, 44.0, -122.0, 44.1]\n')
            self.assertEqual(trees_3d.settings(property_config.load(folder))[2:], ({}, None))
            self.assertEqual(trees_3d.survey(property_config.load(folder)), (None, None, trees_3d.LIDAR_SOURCE))
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'property.toml').write_text(
                '[area]\nbbox = [-122.1, 44.0, -122.0, 44.1]\n'
                '[modules.trees_3d]\ngrids = "tmp/drone"\ncanopy = "data/chm.tif"\nsource = "A drone flight; lidar"\n')
            self.assertEqual(trees_3d.survey(property_config.load(folder)), ('tmp/drone', 'data/chm.tif', 'A drone flight; lidar'))
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'property.toml').write_text('[area]\nbbox = [-122.1, 44.0, -122.0, 44.1]\n[modules.trees_3d]\ngrids = "tmp/drone"\n')
            self.assertEqual(trees_3d.survey(property_config.load(folder)), ('tmp/drone', None, trees_3d.SOURCE))


class DrawsCrownsWithoutASurvey(unittest.TestCase):
    def test_every_group_gets_its_templates_and_no_tree_is_measured(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(trees_3d, 'OUT', Path(folder)):
            measured, templates, _available = trees_3d.drawn_crowns()
            self.assertEqual((Path(folder) / 'measured.bin').read_bytes(), b'')
            again = (Path(folder) / 'templates.bin').read_bytes()
            trees_3d.drawn_crowns()
            self.assertEqual((Path(folder) / 'templates.bin').read_bytes(), again, 'The same crowns on every build')
        self.assertEqual(measured['trees'], 0)
        self.assertEqual({group: sum(t['group'] == group for t in templates) for group in trees_3d.GROUPS},
                         {group: trees_3d.PER_GROUP for group in trees_3d.GROUPS})
        for template in templates:
            self.assertGreater(template['lumps'], 0)
            self.assertTrue(0 < template['radius'] < 0.5 and 0 <= template['base'] < 0.8, template)


if __name__ == '__main__':
    unittest.main()
