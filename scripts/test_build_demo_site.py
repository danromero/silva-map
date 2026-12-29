"""scripts/build_demo_site.cjs, as far as it goes without a built map: which properties it takes, and the headers it writes.
The site itself is checked in a browser before it's uploaded."""
import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parent.parent


def node(code):
    done = subprocess.run(['node', '-e', f"const demo = require('./scripts/build_demo_site.cjs');\n{code}"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


class DemoSite(unittest.TestCase):
    def test_it_takes_only_a_demo(self):
        said = node("""const ask = (...args) => { try { return demo.options(args); } catch (error) { return error.message; } };
console.log(JSON.stringify([ask(), ask('--property', '.'), ask('--property', 'examples/sample-property'), ask('--property', '--serve'), ask('--sideways'),
  ask('--property', 'examples/demo-property', '--serve', '9000')]));""")
        self.assertIn('Which property?', said[0])
        self.assertIn("won't take the property at the top", said[1])
        self.assertIn("isn't a demo", said[2])
        self.assertIn('needs a folder', said[3])
        self.assertIn('Unknown argument --sideways', said[4])
        self.assertEqual(said[5]['port'], 9000)
        self.assertTrue(said[5]['out'].endswith('examples/demo-property/build/demo-site'))

    def test_the_page_can_reach_only_itself_and_the_public_backgrounds(self):
        policy = next(line for line in node('console.log(JSON.stringify(demo.HEADERS))').splitlines() if 'Content-Security-Policy' in line)
        self.assertLess(len(policy), 2000)  # Cloudflare's limit for a line.
        connect = next(part for part in policy.split(';') if 'connect-src' in part).split()
        self.assertEqual(connect, ['connect-src', "'self'", 'https://basemap.nationalmap.gov'])
        self.assertNotIn("'unsafe-eval'", policy)

    def test_cloudflare_is_told_not_to_add_its_analytics_script(self):
        headers = node('console.log(JSON.stringify(demo.HEADERS))')
        self.assertRegex(headers, r'(?m)^/\n  Cache-Control: .*no-transform$')


if __name__ == '__main__':
    unittest.main()
