"""The shared cases in cloud/test/shared/, on this side: rules kept in step by hand, checked against one list of cases.

- Combine, cut and chain (trail-edits.json): the publisher's rules in import_publication.py and the Worker's port of them in
  cloud/src/trail-edits.ts, each against the expected answer and against each other, as test_trail_edit_parity does on real
  revisions. The page's own chain and split preview run the same cases in cloud/test/shared-rules.test.ts.
- Tractor slopes (tractor-slope.json): the tiers the hosted map and phone read are the ones tractor_slope.py writes, from
  property.toml's [modules.equipment_slope], and its `encode` stores degrees as listed. The checks themselves run on the hosted map and the phone.
- Task rules (task-rules.json): the hosted map checks' stand-in, scripts/hosted-map/stand-in.cjs, against the scenarios the
  Worker and the phone pass.
"""
import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import sample_pack  # noqa: E402
import import_publication as publication  # noqa: E402
import trail_edit_parity as parity  # noqa: E402
import tractor_slope  # noqa: E402

SHARED = ROOT / 'cloud/test/shared'


def fixture(name):
    return json.loads((SHARED / name).read_text())


def trail_core(trails):
    return {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'id': t['id'], 'geometry': {'type': 'LineString', 'coordinates': copy.deepcopy(t['coordinates'])},
         'properties': {'category': t['category'], 'name': t['name'], 'source_ids': [f"shared-{t['id']}"], 'render_on_map': True}}
        for t in trails]}


class TrailEdits(unittest.TestCase):
    """Each case by both, checked against what the case expects and against each other."""

    @classmethod
    def setUpClass(cls):
        cls.cases = fixture('trail-edits.json')
        cls.core = trail_core(cls.cases['trails'])
        cls.document = parity.document(cls.core, {}, 'shared')

    def run_both(self, cases, edit_of):
        edits = [edit_of(c) for c in cases]
        hosted = parity.hosted(self.document, edits)
        for c, edit, result in zip(cases, edits, hosted):
            with self.subTest(case=c['name']):
                self.assertNotIn('error', result, result.get('error'))
                try:
                    expected, names, removed = parity.python(self.core, edit)
                except (ValueError, publication.ImportConflict) as refusal:
                    self.assertEqual(str(refusal), c.get('refused'), 'Python')
                    self.assertEqual(result.get('refused'), c.get('refused'), 'TypeScript')
                    continue
                self.assertNotIn('refused', c, 'Python took an edit the case says is refused')
                self.assertTrue(result['ok'], f"TypeScript refused: {result.get('refused')}")
                self.assertEqual(names, c['names'], 'Python')
                self.assertEqual(result['names'], c['names'], 'TypeScript')
                self.assertEqual(sorted(removed), sorted(result['removed']))
                wanted, got = parity.trails_of(expected), result['features']
                self.assertEqual(len(wanted), len(got))
                for f, g in zip(wanted, got):
                    if f['id'] != g['id']:
                        self.assertTrue(f['id'].startswith('split-') and g['id'].startswith('split-'), f"{g['id']} for {f['id']}")
                    self.assertTrue(parity.close_line(f['geometry']['coordinates'], g['core']['coordinates']), f"{f['id']}'s line")
                    self.assertEqual(parity.differences(f['properties'], g['properties'], f['id']), [])
                yield c, wanted, got

    def test_combine(self):
        edit = lambda c: {'kind': 'combine', 'feature_ids': c['ids'], **({'name': c['new_name']} if 'new_name' in c else {})}
        for c, wanted, got in self.run_both(self.cases['combine'], edit):
            self.assertEqual(sorted(removed for removed in c['removed']), sorted(set(t['id'] for t in self.cases['trails']) - {f['id'] for f in wanted}))
            kept = next(f for f in wanted if f['id'] == c['kept'])
            self.assertEqual(len(kept['geometry']['coordinates']), c['vertices'])
        # The chain itself, which the page's preview runs too.
        trails = {f['id']: f for f in self.core['features']}
        for c in self.cases['combine']:
            if 'chain' not in c:
                continue
            with self.subTest(chain=c['name']):
                try:
                    order = [f['id'] for f in publication.chain([trails[uid] for uid in c['ids']])]
                except ValueError:
                    order = None
                self.assertEqual(order, c['chain'])

    def test_cut(self):
        def edit(c):
            given = {'keep': c['keep']} if 'keep' in c else {}
            if 'piece_names' in c:
                given['names'] = c['piece_names']
            return {'kind': 'cut', 'feature_id': c['id'], 'cuts': c['cuts'], **given}
        for c, wanted, got in self.run_both(self.cases['cut'], edit):
            pieces = [f for f in wanted if f['id'] == c['id'] or f['properties'].get('split_from_id') == c['id']]
            self.assertEqual(len(pieces), len(c['pieces']))
            for f, piece in zip(pieces, c['pieces']):
                self.assertEqual(f['properties']['name'], piece['name'])
                self.assertEqual(f['id'] != c['id'], piece['new'], f['properties']['name'])
                self.assertEqual(len(f['geometry']['coordinates']), piece['vertices'], f['properties']['name'])
                self.assertLessEqual(abs(parity.meters(f).length - piece['length_m']), 0.5, f['properties']['name'])

    def test_numbered_names(self):
        for c in self.cases['numbered_names']:
            self.assertEqual(publication.numbered_names(c['name'], c['count'], set(c['taken'])), c['names'], c['name'])


class TractorSlope(unittest.TestCase):
    def test_the_cases_use_the_tiers_the_package_carries(self):
        cases = fixture('tractor-slope.json')
        written = [{'from': low, 'text': text, 'color': color[0] if color else None} for low, text, color in tractor_slope.TIERS]
        self.assertEqual(cases['grid']['tiers'], written)
        self.assertEqual(json.loads((ROOT / 'ios/Silva/Resources/Sample/native/tractor_slope.json').read_text())['tiers'], written)
        self.assertEqual((cases['grid']['scale'], cases['grid']['none']), (tractor_slope.SCALE, tractor_slope.NONE))

    def test_encode_stores_degrees_as_the_checks_read_them(self):
        for c in fixture('tractor-slope.json')['encode']:
            slope = np.array([[np.nan if c['degrees'] is None else c['degrees']]])
            cells, tiers = tractor_slope.encode(slope, np.array([[c['downhill']]]), np.array([[True]]))
            self.assertEqual(cells[0, 0].tolist(), c['bytes'], c)
            self.assertEqual(int(tiers[0, 0]), c['tier'], c)
            if c['tier'] >= 0:
                self.assertEqual(tractor_slope.tier(c['bytes'][0] / tractor_slope.SCALE), c['tier'], c)

    def test_the_tiers_come_from_the_config_and_are_checked(self):
        self.assertEqual(tractor_slope.settings({}), ('Equipment slopes', '', tractor_slope.DEFAULT_TIERS))
        tiers = [{'from': 0, 'text': 'Fine'}, {'from': 12, 'text': 'Careful', 'color': '#f0cd46', 'opacity': 120}]
        self.assertEqual(tractor_slope.settings({'label': 'Mower slopes', 'tiers': tiers}),
                         ('Mower slopes', '', [(0, 'Fine', None), (12, 'Careful', ('#f0cd46', 120))]))
        for bad in ({'speed': 3}, {'tiers': []}, {'tiers': [{'from': 5, 'text': 'Fine'}]},
                    {'tiers': [tiers[0], {'from': 0, 'text': 'Again', 'color': '#f0cd46'}]},
                    {'tiers': [tiers[0], {'from': 12, 'text': 'Careful', 'color': 'yellow'}]},
                    {'tiers': [tiers[0], {'from': 12, 'text': 'Careful', 'color': '#f0cd46', 'opacity': 300}]}):
            with self.assertRaises(ValueError, msg=bad) as caught:
                tractor_slope.settings(bad)
            self.assertIn('[modules.equipment_slope]', str(caught.exception))


class StandInTaskRules(unittest.TestCase):
    """The stand-in the hosted map checks sign in against keeps tasks by the Worker's rules."""

    def test_scenarios(self):
        cases = fixture('task-rules.json')
        # The stand-in serves a built package: here, the phone app's made-up sample map.
        package = sample_pack.CONFIG.path(sample_pack.CONFIG.paths.package)
        package.mkdir(parents=True)
        (package / 'native').symlink_to(ROOT / 'ios/Silva/Resources/Sample/native', target_is_directory=True)
        (package / 'revision.txt').write_text('v0001\n')
        run = subprocess.run(['node', str(ROOT / 'scripts/shared_rules_runner.cjs')], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        for scenario, observed in zip(cases['scenarios'], json.loads(run.stdout)):
            for n, (step, seen) in enumerate(zip(scenario['steps'], observed['steps']), start=1):
                with self.subTest(scenario=scenario['name'], step=n):
                    if 'http' in step:
                        self.assertEqual(seen['http'], step['http'])
                        continue
                    self.assertEqual(seen['http'], 200)
                    self.assertEqual(seen['statuses'], step['statuses'])
                    for key, rows in (('tasks', seen['seen']['tasks']), ('completions', seen['seen']['completions'])):
                        for uid, want in step.get(key, {}).items():
                            row = next((r for r in rows if r['id'] == uid), None)
                            self.assertIsNotNone(row, f'{key} {uid}')
                            self.assertEqual({k: row.get(k) for k in want}, want, f'{key} {uid}')
            for who, want in scenario.get('views', {}).items():
                with self.subTest(scenario=scenario['name'], view=who):
                    seen = observed['views'][who]
                    ids = lambda rows: sorted(r['id'] for r in rows)
                    self.assertEqual({'tasks': ids(t for t in seen['tasks'] if not t.get('gone')), 'gone': ids(t for t in seen['tasks'] if t.get('gone')),
                                      'completions': ids(seen['completions'])}, want)


if __name__ == '__main__':
    unittest.main()
