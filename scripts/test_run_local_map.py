"""scripts/run_local_map.cjs, as far as it goes without a built map: its options, and the Worker's migrations cut into statements.
The map itself is checked by opening it: examples/demo-property/README.md."""
import json
from pathlib import Path
import sqlite3
import subprocess
import unittest

ROOT = Path(__file__).resolve().parent.parent


def node(code):
    done = subprocess.run(['node', '-e', f"const local = require('./scripts/run_local_map.cjs');\n{code}"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


class LocalMap(unittest.TestCase):
    def test_every_migration_runs_one_statement_at_a_time(self):
        files = node("""const fs = require('node:fs');
console.log(JSON.stringify(fs.readdirSync('cloud/migrations').filter((f) => f.endsWith('.sql')).sort().map((f) => [f, local.statements(fs.readFileSync(`cloud/migrations/${f}`, 'utf8'))])));""")
        self.assertTrue(files)
        cut, whole = sqlite3.connect(':memory:'), sqlite3.connect(':memory:')
        for name, statements in files:
            for statement in statements:
                with self.subTest(name, statement=statement[:60]):
                    cut.execute(statement)  # Refuses two statements at once.
            whole.executescript((ROOT / 'cloud/migrations' / name).read_text())
        made = lambda db: db.execute('SELECT type, name FROM sqlite_master ORDER BY type, name').fetchall()
        self.assertEqual(made(cut), made(whole))

    def test_it_asks_which_property(self):
        said = node("""delete process.env.SILVA_PROPERTY;
const ask = (...args) => { try { return local.options(args); } catch (error) { return error.message; } };
console.log(JSON.stringify([ask(), ask('--property'), ask('--sideways'), ask('--property', 'a/pack', '9000', '--fresh')]));""")
        self.assertIn('Which property?', said[0])
        self.assertIn('needs a folder', said[1])
        self.assertIn('Unknown argument --sideways', said[2])
        self.assertEqual(said[3], {'port': 9000, 'fresh': True})


if __name__ == '__main__':
    unittest.main()
