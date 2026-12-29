"""The module registry (scripts/modules/) and build_property.py: which modules are on and why, the switches they declare, and a
package built with two of them off. The package build runs in a copy of the tree, so this checkout's package is never touched."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import sample_pack  # noqa: F401
import build_property
import modules
import property_config
import usgs_3dep

ROOT = Path(__file__).resolve().parents[1]
#: Layers' switches today, in order: the registry must keep them so (build_ios_map.SWITCHES).
DAN_SWITCHES = ['hillshade', 'slope', 'treetops', 'tractor', 'fallLine', 'tractorTrails', 'potential', 'names', 'distances',
                'water', 'contours', 'walls', 'scenery', 'forest']


class Pack:
    """A scratch pack: property.toml with a bbox and the given text, and any files, by pack-relative path."""

    def __init__(self, text='', files=None):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        (self.root / 'property.toml').write_text('[area]\nbbox = [-82.8, 35.3, -82.7, 35.4]\n' + text)
        for relative, content in (files or {}).items():
            (self.root / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.root / relative).write_text(content)

    def __enter__(self):
        return self.root

    def __exit__(self, *_):
        self.folder.cleanup()


def registry(root):
    return modules.load(property_config.load(root))


class RulesTest(unittest.TestCase):
    """What a pack's settings can and can't ask of the registry."""

    def test_an_unknown_module_name_raises_naming_it(self):
        with Pack('[modules]\nenabled = ["trails", "lighthouse", "moat"]\n') as root:
            with self.assertRaisesRegex(property_config.ConfigError, r"'lighthouse', 'moat'.*aren't modules"):
                registry(root)

    def test_settings_for_an_unknown_module_raise(self):
        with Pack('[modules.lighthouse]\nheight = 3\n') as root:
            with self.assertRaisesRegex(property_config.ConfigError, r'\[modules\.lighthouse\]'):
                registry(root)

    def test_a_pack_without_modules_folder_has_engine_modules_only(self):
        with Pack() as root:
            built = registry(root)
            self.assertEqual(list(built.modules), list(property_config.ENGINE_MODULES))
            self.assertFalse(any(m.private for m in built.modules.values()))
        # Another pack's private modules aren't this one's: naming one in a pack without it is an unknown name.
        with Pack('[modules]\nenabled = ["lookouts"]\n') as root:
            with self.assertRaisesRegex(property_config.ConfigError, "'lookouts'"):
                registry(root)

    def test_a_pack_without_inputs_turns_modules_off_with_reasons(self):
        with Pack() as root:
            built = registry(root)
            self.assertEqual(built.active, [])
            self.assertEqual(built.status('terrain'), (False, 'missing data/terrain-1m.tif ([terrain] dem_file)'))
            self.assertEqual(built.status('canopy'), (False, 'needs terrain, which is off'))
            self.assertEqual(built.status('wetlands')[0], False)
            self.assertEqual(built.status('wetlands')[1], '[sources] wetlands is "nwi", and nothing is fetched yet: build_property.py fetch')
            self.assertEqual(built.status('stands'), (False, 'not in [modules] enabled'))
            self.assertEqual(built.status('hosted'), (False, 'needs package, which is off'))
            self.assertEqual(built.switches(), [])

    def test_inputs_and_requires_turn_modules_on(self):
        files = {'data/terrain-1m.tif': '', 'reports/terrain-inventory.json': '{}', 'review-map/hillshade.png': '',
                 'review-map/slope.png': '', 'data/map-current.json': '{}'}
        with Pack('[deploy]\nmap_host = "map.example.com"\n', files) as root:
            built = registry(root)
            for name in ('boundary', 'trails', 'terrain', 'equipment_slope', 'fall_line', 'gpkg', 'package', 'hosted'):
                self.assertTrue(built.on(name), (name, built.status(name)))
            self.assertEqual(built.status('hosted'), (True, 'deploys to map.example.com; map edits are off without [deploy] github_repo'))
            self.assertEqual([s['key'] for s in built.switches()],
                             ['hillshade', 'slope', 'tractor', 'fallLine', 'potential', 'distances', 'contours'])
            self.assertEqual(next(s for s in built.switches() if s['key'] == 'tractor')['title'], 'Equipment slopes')

    def test_a_private_module_loads_from_the_pack_and_places_its_switch(self):
        module = ('NAME = "lookouts"\nREQUIRES = ("terrain",)\nINPUTS = ("data/lookouts.json",)\n'
                  'SWITCHES = [{"key": "lookouts", "title": "Lookouts", "group": "Plans", "layers": ["lookouts"], "on": False, "order": 55}]\n')
        files = {'modules/lookouts.py': module, 'data/lookouts.json': '[]', 'data/terrain-1m.tif': '',
                 'reports/terrain-inventory.json': '{}', 'review-map/hillshade.png': '', 'review-map/slope.png': '',
                 'data/map-current.json': '{}'}
        with Pack('[modules]\nenabled = ["boundary", "terrain", "fall_line", "trails", "lookouts"]\n', files) as root:
            built = registry(root)
            self.assertTrue(built.modules['lookouts'].private)
            self.assertEqual(built.active, ['boundary', 'trails', 'terrain', 'fall_line', 'lookouts'])
            self.assertEqual([s['key'] for s in built.switches()],
                             ['hillshade', 'slope', 'fallLine', 'lookouts', 'potential', 'distances', 'contours'])

    def test_a_private_modules_scripts_are_run_not_loaded(self):
        files = {'modules/lookouts.py': 'NAME = "lookouts"\nWRAPS = ("count_lookouts.py",)\n',
                 'modules/count_lookouts.py': 'raise SystemExit("loaded, not run")\n'}
        with Pack('[modules]\nenabled = ["lookouts"]\n', files) as root:
            built = registry(root)
            self.assertEqual([m.name for m in built.modules.values() if m.private], ['lookouts'])
            self.assertEqual(built.context('lookouts').script_path('count_lookouts.py'), root.resolve() / 'modules/count_lookouts.py')
            self.assertEqual(built.context('lookouts').script_path('terrain.py'), modules.SCRIPTS / 'terrain.py')

    def test_a_file_in_modules_that_is_neither_module_nor_wrapped_raises(self):
        with Pack(files={'modules/lookouts.py': 'NAME = "lookouts"\n', 'modules/stray.py': 'print("hi")\n'}) as root:
            with self.assertRaisesRegex(property_config.ConfigError, 'stray.py declares no NAME'):
                registry(root)

    def test_a_private_module_cannot_take_an_engine_name(self):
        with Pack(files={'modules/water.py': 'NAME = "water"\n'}) as root:
            with self.assertRaisesRegex(property_config.ConfigError, 'more than one module is named water'):
                registry(root)

    def test_scripts_run_for_a_pack_anywhere(self):
        # Each wrapped script runs for the pack it's given, from the pack's root: test_build_property builds one end to end.
        files = {'data/terrain-1m.tif': '', 'reports/terrain-inventory.json': '{}', 'review-map/hillshade.png': '',
                 'review-map/slope.png': '', 'data/map-current.json': '{}'}
        with Pack('', files) as root, mock.patch.object(subprocess, 'run') as run:
            results = modules.build(property_config.load(root), only=['gpkg', 'package'], log=lambda _: None)
        self.assertEqual([status for _, status, _ in results], ['built', 'built'])
        self.assertEqual([Path(call.args[0][1]).name for call in run.call_args_list], ['package_gis.py', 'build_ios_map.py'])
        for call in run.call_args_list:
            self.assertEqual(Path(call.kwargs['cwd']), root.resolve())
            self.assertEqual(call.kwargs['env'][property_config.ENV], str(root.resolve()))

    def test_the_illustrated_build_skips_other_packs(self):
        with Pack('[modules]\nenabled = ["boundary", "trails", "terrain", "illustrated"]\n') as root:
            registry = modules.load(property_config.load(root))
            with self.assertRaisesRegex(modules.Skip, 'own folders'):
                registry.modules['illustrated'].code.build(registry.context('illustrated'))

    def test_trees_3d_needs_the_lidar_or_a_surveys_trees(self):
        with Pack('[paths]\nhosted = "site"\n') as root:
            pack = registry(root)
            self.assertEqual(pack.status('trees_3d'), (False, 'needs canopy, which is off'))
            trees, ctx = pack.modules['trees_3d'], pack.context('trees_3d')
            self.assertEqual(trees.value('INPUTS', ctx), ('[terrain] dem_file', '[terrain] canopy_file'))
            self.assertFalse(trees.value('ON_REQUEST', ctx, False), "The lidar's trees are made with every build")
        with Pack('[paths]\nhosted = "site"\n[modules.trees_3d]\ngrids = "tmp/drone"\n') as root:
            pack = registry(root)
            trees, ctx = pack.modules['trees_3d'], pack.context('trees_3d')
            self.assertEqual(trees.value('INPUTS', ctx), ('site/trees3d/index.json',))
            self.assertTrue(trees.value('ON_REQUEST', ctx, False), "A survey's trees are made by hand")

    def test_only_names_modules(self):
        with Pack() as root:
            with self.assertRaisesRegex(property_config.ConfigError, "--only names 'lighthouse'"):
                modules.build(property_config.load(root), only=['lighthouse'], log=lambda _: None)

    def test_build_property_doctor_runs_for_any_pack(self):
        # Offline: the "auto" terrain search fails, and doctor says so and goes on (test_usgs_3dep has the search).
        with Pack() as root, mock.patch.dict(os.environ), contextlib.redirect_stdout(io.StringIO()) as out, \
                mock.patch.object(usgs_3dep, 'survey', side_effect=OSError('offline')):
            self.assertEqual(build_property.main(['doctor', '--property', str(root)]), 0)
        self.assertIn('0 of 20 modules on', out.getvalue())
        self.assertIn('DEM: auto; the search failed (offline)', out.getvalue())
        with Pack('[modules]\nenabled = ["moat"]\n') as root, mock.patch.dict(os.environ), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(build_property.main(['doctor', '--property', str(root)]), 2)
        self.assertIn("'moat'", err.getvalue())


if __name__ == '__main__':
    unittest.main()
