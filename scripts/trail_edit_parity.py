"""The hosted map's trail edits against the publisher's: what test_trail_edit_parity.py and test_shared_rules.py share.

cloud/src/trail-edits.ts ports the rules in import_publication.py and label_layout.py, so an edit applied live does what a
publish did (plans/live-trails-plan.md). Each case is built from the revision's own trails, applied by both, and compared:
the same refusals word for word, and otherwise the same trails, lines to a ten-thousandth of a millimeter in degrees and
numbers to nine places. The hosted side also has to keep each smoothed line's ends on the maintained line's ends.
"""
import copy
import itertools
import json
import math
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import import_publication as publication  # noqa: E402
from label_layout import place_labels  # noqa: E402
from shapely.geometry import LineString, Point, shape  # noqa: E402
from shapely.ops import transform  # noqa: E402
from smooth_trails import to_geo, to_m  # noqa: E402

JOINABLE = ('existing', 'potential')
DEGREES = 1e-9
NUMBERS = 1e-9


def trails_of(core):
    return [f for f in core['features'] if f['properties'].get('category') in JOINABLE and f['geometry']['type'] == 'LineString']


def load(revision, root=ROOT):
    """The revision's core, and the live trails document made from it, in the same order."""
    folder = root / 'data/map-versions' / revision
    core = json.loads((folder / 'core.geojson').read_text())
    display = {f['id']: f['geometry'] for f in json.loads((folder / 'display.geojson').read_text())['features']}
    return core, document(core, display, revision)


def document(core, display, revision):
    features = []
    for f in trails_of(core):
        live = {'id': f['id'], 'kind': 'trail' if f['properties']['category'] == 'existing' else 'potential',
                'properties': f['properties'], 'core': f['geometry'], 'display': display.get(f['id'], f['geometry'])}
        if live['kind'] == 'trail':
            live['length_m'] = round(meters(f).length, 1)  # As the package's native/trails.geojson carries it.
        features.append(live)
    return {'revision': revision, 'features': features}


def neighbor_of(core, f):
    """A trail sharing one of this one's ends exactly, so the two can be combined: `chain` looks only at the trails chosen."""
    trails = [g for g in trails_of(core) if g['properties']['category'] == f['properties']['category']]
    for end in (f['geometry']['coordinates'][0], f['geometry']['coordinates'][-1]):
        touching = [g for g in trails if g is not f and end[:2] in (g['geometry']['coordinates'][0][:2], g['geometry']['coordinates'][-1][:2])]
        if touching:
            return touching[0]
    return None


def pinned_input(core, base, revision):
    """The map with the longest trail's distance label moved a third of the way along, as Dan does, so the rules
    for a moved label run: it stays with the piece it sits on, and its trail keeps its ID when combined."""
    core = copy.deepcopy(core)
    display = {f['id']: f['display'] for f in base['features']}
    longest = max((f for f in trails_of(core) if f['properties'].get('distance_label_visible')), key=lambda f: meters(f).length)
    spot = list(to_geo(*meters(longest).interpolate(0.3, normalized=True).coords[0]))
    place_labels(core, {longest['id']: shifted(spot, north=8)})
    line = meters(longest)
    at = lambda share: list(to_geo(*line.interpolate(share, normalized=True).coords[0]))
    found = [('cut a trail with a moved label', {'kind': 'cut', 'feature_id': longest['id'], 'cuts': [at(0.55)]}),
             ('cut it twice', {'kind': 'cut', 'feature_id': longest['id'], 'cuts': [at(0.2), at(0.6)]})]
    other = neighbor_of(core, longest)
    if other:
        found.append(('combine the moved label\'s trail', {'kind': 'combine', 'feature_ids': [other['id'], longest['id']]}))
    return core, document(core, display, revision), found


def parts_input(core, base):
    """A combined trail combined again with a neighbor, so stored parts carry over and flip with it."""
    combined = next(f for f in trails_of(core) if f['properties'].get('parts'))
    other = neighbor_of(core, combined)
    found = [(f"combine {combined['properties']['name']} with {other['properties']['name']}", {'kind': 'combine', 'feature_ids': [other['id'], combined['id']]}),
             ('the same the other way', {'kind': 'combine', 'feature_ids': [combined['id'], other['id']], 'name': 'Long Test'})] if other else []
    return core, base, found


def meters(f):
    return transform(to_m, shape(f['geometry']))


def shifted(point, east=0.0, north=0.0):
    x, y = to_m(*point[:2])
    return list(to_geo(x + east, y + north))


def cases(core):
    """Edits that reach every rule, chosen from this revision's trails."""
    trails = trails_of(core)
    existing = [f for f in trails if f['properties']['category'] == 'existing']
    potential = [f for f in trails if f['properties']['category'] == 'potential']
    ends = {}
    for f in existing:
        for c in (f['geometry']['coordinates'][0], f['geometry']['coordinates'][-1]):
            ends.setdefault(tuple(c[:2]), []).append(f['id'])
    pairs = [ids for ids in ends.values() if len(ids) == 2 and ids[0] != ids[1]]
    found = []
    add = lambda name, edit: found.append((name, edit))
    add('remove one', {'kind': 'remove', 'feature_ids': [existing[0]['id']]})
    add('remove two, one of them twice', {'kind': 'remove', 'feature_ids': [existing[1]['id'], existing[2]['id'], existing[1]['id']]})
    add('remove every trail', {'kind': 'remove', 'feature_ids': [f['id'] for f in existing]})
    add('remove something not there', {'kind': 'remove', 'feature_ids': ['nothing-here']})
    add('remove nothing', {'kind': 'remove', 'feature_ids': []})
    if potential:
        add('clear a potential trail', {'kind': 'cleared', 'feature_id': potential[0]['id']})
    add('clear a trail', {'kind': 'cleared', 'feature_id': existing[0]['id']})
    for i, pair in enumerate(pairs[:3]):
        add(f'combine pair {i}', {'kind': 'combine', 'feature_ids': pair})
    add('combine and rename', {'kind': 'combine', 'feature_ids': pairs[0][::-1], 'name': '  Joined Test '})
    add('combine and keep the name', {'kind': 'combine', 'feature_ids': pairs[0], 'name': next(f for f in existing if f['id'] == pairs[0][0])['properties']['name']})
    chains = []
    for a, b in pairs:
        for ids in pairs:
            if b in ids and a not in ids:
                c = ids[0] if ids[1] == b else ids[1]
                if c not in (a, b):
                    chains.append((a, b, c))
    if chains:
        add('combine three', {'kind': 'combine', 'feature_ids': list(chains[0])})
    # Ends equal to the eye but not to the last digit, as where Cedar Path meets Possum Path.
    near = [(a, b) for (pa, a_ids), (pb, b_ids) in itertools.combinations(ends.items(), 2)
            if pa != pb and all(abs(x - y) <= 1e-9 for x, y in zip(pa, pb)) for a in a_ids for b in b_ids if a != b]
    if near:
        add('combine ends a hair apart', {'kind': 'combine', 'feature_ids': list(near[0])})
    touching = {uid for ids in ends.values() for uid in ids if existing[0]['id'] in ids}
    apart = next(f['id'] for f in existing if f['id'] not in touching)
    add('combine trails apart', {'kind': 'combine', 'feature_ids': [existing[0]['id'], apart]})
    add('combine one trail', {'kind': 'combine', 'feature_ids': [existing[0]['id'], existing[0]['id']]})
    add('combine with a blank name', {'kind': 'combine', 'feature_ids': pairs[0], 'name': '   '})
    if potential:
        add('combine a trail and a potential one', {'kind': 'combine', 'feature_ids': [existing[0]['id'], potential[0]['id']]})
    for f in trails:
        if f['properties'].get('parts'):
            add(f"break {f['properties']['name']}", {'kind': 'split', 'feature_id': f['id']})
    add('break every combined trail', {'kind': 'split_all'})
    add('break a plain trail', {'kind': 'split', 'feature_id': existing[0]['id']})
    add('break a combined pair', {'kind': 'split', 'feature_id': pairs[0][0]})

    longest = max(existing, key=lambda f: meters(f).length)
    coords, line = longest['geometry']['coordinates'], meters(longest)
    xy = list(line.coords)
    span = max(range(len(xy) - 1), key=lambda i: math.dist(xy[i], xy[i + 1]))
    middle = list(to_geo((xy[span][0] + xy[span + 1][0]) / 2, (xy[span][1] + xy[span + 1][1]) / 2))
    at = lambda share: list(to_geo(*line.interpolate(share, normalized=True).coords[0]))
    uid = longest['id']
    add('cut mid-segment', {'kind': 'cut', 'feature_id': uid, 'cuts': [middle]})
    add('cut a little off the line', {'kind': 'cut', 'feature_id': uid, 'cuts': [shifted(middle, north=6)]})
    add('cut by a vertex', {'kind': 'cut', 'feature_id': uid, 'cuts': [shifted(coords[len(coords) // 2], east=0.4)]})
    add('cut twice, naming the pieces', {'kind': 'cut', 'feature_id': uid, 'cuts': [at(0.7), at(0.3)], 'keep': 1,
                                          'names': ['North Test', ' Middle Test ', 'South Test']})
    add('cut three times', {'kind': 'cut', 'feature_id': uid, 'cuts': [at(0.15), at(0.5), at(0.8)]})
    add('cut too near an end', {'kind': 'cut', 'feature_id': uid, 'cuts': [at(0.001)]})
    add('cut too far from the line', {'kind': 'cut', 'feature_id': uid, 'cuts': [shifted(middle, north=20)]})
    add('cut with names that repeat', {'kind': 'cut', 'feature_id': uid, 'cuts': [middle], 'names': ['Same', 'Same']})
    add('cut with too few names', {'kind': 'cut', 'feature_id': uid, 'cuts': [middle], 'names': ['Only']})
    add('cut keeping a piece that isn\'t there', {'kind': 'cut', 'feature_id': uid, 'cuts': [middle], 'keep': 2})
    add('cut nowhere', {'kind': 'cut', 'feature_id': uid, 'cuts': []})
    # Where another trail ends part way along one, which is where a split is most often wanted.
    junctions = []
    for f in existing:
        fline = meters(f)
        for g in existing:
            if g is f:
                continue
            for c in (g['geometry']['coordinates'][0], g['geometry']['coordinates'][-1]):
                p = Point(to_m(*c[:2]))
                if fline.distance(p) <= 0.5 and 10 < fline.project(p) < fline.length - 10:
                    gap = min(math.dist(to_m(*v[:2]), to_m(*c[:2])) for v in f['geometry']['coordinates'])
                    # An end a hair off a vertex, as where Brown Bear Way meets Sycamore Way, puts that vertex on either
                    # side by rounding alone, in Python as here: TODO.md's "ends that differ only in the last digits".
                    if 0 < gap < 0.01:
                        continue
                    junctions.append((f, c, gap == 0))
    for vertex in (True, False):
        match = next(((f, c) for f, c, on in junctions if on is vertex), None)
        if match:
            add(f"cut near a junction {'on' if vertex else 'between'} vertices", {'kind': 'cut', 'feature_id': match[0]['id'], 'cuts': [shifted(match[1], east=2, north=1)]})
    pinned = next((f for f in existing if f['properties'].get('label_pinned') and f['properties'].get('label_position_coordinates')), None)
    if pinned:
        pline = meters(pinned)
        add('cut a trail with a moved label', {'kind': 'cut', 'feature_id': pinned['id'], 'cuts': [list(to_geo(*pline.interpolate(0.5, normalized=True).coords[0]))]})
    labeled = [f for f in existing if f['properties'].get('distance_label_visible') and f['properties'].get('render_on_map') is not False]
    anchor = labeled[0]['properties'].get('label_anchor_coordinates') or coords[0]
    add('move a label', {'kind': 'labels', 'positions': {labeled[0]['id']: [anchor[0] + 0.0002, anchor[1] - 0.0001]}})
    add('move two labels', {'kind': 'labels', 'positions': {f['id']: [f['geometry']['coordinates'][0][0], f['geometry']['coordinates'][0][1]] for f in labeled[1:3]}})
    if potential:
        add('move a potential trail\'s label', {'kind': 'labels', 'positions': {potential[0]['id']: anchor[:2]}})
    add('move a label off the map', {'kind': 'labels', 'positions': {labeled[0]['id']: [anchor[0], 89.0]}})
    add('move no labels', {'kind': 'labels', 'positions': {}})
    return found


def python(core, edit):
    """The publisher's own rules, as each queued edit runs them, on a copy."""
    core = copy.deepcopy(core)
    kind = edit['kind']
    if kind == 'remove':
        names, removed = publication._remove(core, edit['feature_ids'])
    elif kind == 'cleared':
        name, removed = publication._mark_cleared(core, edit['feature_id'])
        names = [name]
    elif kind == 'combine':
        ids = edit['feature_ids']
        if not isinstance(ids, list) or not 2 <= len(set(ids)) <= 20 or not all(isinstance(uid, str) for uid in ids):
            raise ValueError('Choose at least two trails to combine.')
        name = publication.clean_name(edit['name']) if edit.get('name') is not None else None
        names, removed = publication._combine(core, ids, name)
    elif kind == 'split':
        names, removed = publication._split(core, edit['feature_id'])
    elif kind == 'split_all':
        names, removed = publication._split_all(core)
    elif kind == 'cut':
        given = {key: edit[key] for key in ('keep', 'names') if key in edit}
        names, removed = publication._cut(core, edit['feature_id'], edit['cuts'], **given)
    elif kind == 'labels':
        by_id = place_labels(core, edit['positions'])
        names, removed = [by_id[uid]['properties']['name'] for uid in edit['positions']], set()
    return core, names, removed


def hosted(document, edits):
    run = subprocess.run(['node', str(ROOT / 'scripts/trail_edits_runner.cjs')], input=json.dumps({'document': document, 'edits': edits}),
                         capture_output=True, text=True, cwd=ROOT, check=True)
    return json.loads(run.stdout)


def differences(a, b, where='', found=None):
    """Where two values differ beyond the tolerances, as paths."""
    found = [] if found is None else found
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    if number(a) and number(b):
        if not math.isclose(a, b, rel_tol=NUMBERS, abs_tol=NUMBERS):
            found.append(f'{where}: {a!r} != {b!r}')
    elif isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                found.append(f'{where}.{key}: only in {"Python" if key in a else "TypeScript"}')
            else:
                differences(a[key], b[key], f'{where}.{key}', found)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            differences(x, y, f'{where}[{i}]', found)
    elif a != b:
        found.append(f'{where}: {str(a)[:80]} != {str(b)[:80]}')
    return found


def close_line(a, b):
    return len(a) == len(b) and all(math.isclose(x, y, abs_tol=DEGREES) for p, q in zip(a, b) for x, y in zip(p, q))


class ParityChecks(unittest.TestCase):
    """Each input's edits by both. A subclass gives the inputs and the rules they have to reach."""

    def check(self, inputs):
        reached = set()
        for revision, core, document, chosen in inputs:
            results = hosted(document, [edit for _, edit in chosen])
            reached |= {name for name, _ in chosen}
            for (name, edit), result in zip(chosen, results):
                with self.subTest(revision=revision, case=name):
                    self.assertNotIn('error', result, result.get('error'))
                    try:
                        expected, names, removed = python(core, edit)
                    except (ValueError, publication.ImportConflict) as refusal:
                        self.assertFalse(result['ok'], f'Python refused: {refusal}')
                        self.assertEqual(result['refused'], str(refusal))
                        continue
                    self.assertTrue(result['ok'], f"TypeScript refused: {result.get('refused')}")
                    self.assertEqual(result['names'], names)
                    self.assertEqual(sorted(result['removed']), sorted(removed))
                    wanted = trails_of(expected)
                    got = result['features']
                    self.assertEqual(len(got), len(wanted))
                    for f, g in zip(wanted, got):
                        if f['id'] != g['id']:
                            # A piece cut at a point between vertices is named from that point's coordinates, which the two
                            # projections give a few bits apart. Its line still has to match.
                            self.assertTrue(f['id'].startswith('split-') and g['id'].startswith('split-'), f"{g['id']} for {f['id']}")
                            self.assertEqual(edit['kind'], 'cut')
                        self.assertTrue(close_line(f['geometry']['coordinates'], g['core']['coordinates']), f"{f['id']}'s line")
                        self.assertEqual(differences(f['properties'], g['properties'], f['id']), [])
                        self.assertEqual(g['kind'], 'trail' if f['properties']['category'] == 'existing' else 'potential')
                        if g['kind'] == 'trail':
                            # A tenth of a meter, as the package rounds it.
                            self.assertLessEqual(abs(g['length_m'] - meters(f).length), 0.05 + 1e-9, f"{f['id']}'s length")
                        self.assert_display_follows(g)
        return reached

    def assert_display_follows(self, f):
        """The smoothed line ends exactly where the maintained one does, and stays within smoothing's reach of it."""
        core, display = f['core']['coordinates'], f['display']['coordinates']
        self.assertEqual((display[0], display[-1]), (core[0], core[-1]), f"{f['id']}'s smoothed ends")
        line = transform(to_m, LineString([c[:2] for c in core]))
        reach = max(line.distance(Point(to_m(*c[:2]))) for c in display)
        self.assertLess(reach, 3.0, f"{f['id']}'s smoothed line strays {reach:.2f} m")
