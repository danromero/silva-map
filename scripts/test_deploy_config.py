"""scripts/deploy_config.py, and the hosted map's settings for this repository's own pack.

The first test pins what the Worker and the cloud scripts were built with before December 20, 2026, when these values were
constants in cloud/ and scripts/ (open-source plan, step 12): the settings written from property.toml must be exactly those,
so the Worker deployed from main behaves as it did. It holds the pack's real identifiers, so it is private, like property.toml.
The rest use a made-up pack.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import deploy_config  # noqa: E402
import property_config  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


DEPLOY = '''
[area]
bbox = [-82.8, 35.3, -82.7, 35.4]

[deploy]
worker = "example-map"
d1_name = "example-map"
r2_bucket = "example-map-files"
map_host = "map.example.com"
access_team = "example-team"
access_aud = "example-audience"
editors = ["Owner@Example.com"]
'''


class MadeUpPack(unittest.TestCase):
    def pack(self, text=DEPLOY, files=()):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        (folder / 'property.toml').write_text(text)
        for name, content in files:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(content)
        return folder

    def test_writes_the_file_the_worker_reads(self):
        out = self.pack() / 'out/deploy.generated.json'
        deploy_config.write(property_config.load(out.parents[1]), out)
        written = json.loads(out.read_text())
        self.assertEqual(written['map_host'], 'map.example.com')
        self.assertEqual((written['home_host'], written['check_host'], written['github_repo']), ('', '', ''), 'Off unless set')
        self.assertEqual(written['access_team_domain'], 'https://example-team.cloudflareaccess.com')
        self.assertEqual(written['access_retired_issuers'], [])
        self.assertEqual(written['editors'], ['owner@example.com'], 'Lower case, as the Worker compares signed-in addresses')
        self.assertAlmostEqual(written['center_lat'], 35.35, msg='The bbox centre, without [area] center_lat')
        self.assertEqual(written['connect_scheme'], 'silva')
        self.assertIsNone(written['brand']['icon_svg'], "The engine's own mark")

    def test_every_key_matches_the_workers_fixture(self):
        fixture = json.loads((ROOT / 'cloud/test/deploy.fixture.json').read_text())
        self.assertEqual(set(deploy_config.build(property_config.load(self.pack()))), set(fixture))
        self.assertEqual(set(fixture['brand']), {'app_name', 'color', 'dark', 'shade', 'icon_svg'})

    def test_a_pack_that_isnt_hosted_is_refused_by_name(self):
        folder = self.pack('[area]\nbbox = [-82.8, 35.3, -82.7, 35.4]\n')
        with self.assertRaisesRegex(property_config.ConfigError, 'map_host, access_team, access_aud'):
            deploy_config.build(property_config.load(folder))
        done = subprocess.run([sys.executable, str(ROOT / 'scripts/deploy_config.py'), '--property', str(folder), '--out', str(folder / 'x.json')],
                              capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('the hosted map needs [deploy]', done.stderr)
        self.assertFalse((folder / 'x.json').exists())

    def test_a_brand_of_its_own(self):
        svg = '<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10"/></svg>\n'
        folder = self.pack(DEPLOY + '\n[brand]\napp_name = "Hilltop"\ncolor = "#336699"\nicon = "brand/mark.svg"\n', [('brand/mark.svg', svg)])
        brand = deploy_config.build(property_config.load(folder))['brand']
        self.assertEqual(brand['app_name'], 'Hilltop')
        self.assertEqual(brand['icon_svg'], svg.split('\n', 1)[1].strip(), 'The SVG itself, without its XML declaration')
        self.assertEqual(brand['color'], '#336699')
        self.assertRegex(brand['dark'], r'^#[0-9a-f]{6}$')
        self.assertNotIn(brand['dark'], ('#336699', '#1f6b47'))
        (folder / 'brand/mark.svg').write_text('not a picture')
        with self.assertRaisesRegex(property_config.ConfigError, 'must be an SVG'):
            deploy_config.build(property_config.load(folder))

    def test_the_engines_default_colour_keeps_its_own_shades(self):
        self.assertEqual(deploy_config.shades('#004225'), {'dark': '#1f6b47', 'shade': '#00301B'})


if __name__ == '__main__':
    unittest.main()
