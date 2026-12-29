"""The hosted map's trail edits against the publisher's, on made-up trails (cloud/test/shared/trail-edits.json).
test_trail_edit_parity_land.py runs the same comparison on this property's real revisions."""
import copy
import json
import unittest

import sample_pack
import import_publication as publication
import trail_edit_parity as parity


def made_up():
    """The shared trails as a map: distance labels on, one of them moved, and hair-apart ends."""
    trails = json.loads((sample_pack.REPO / 'cloud/test/shared/trail-edits.json').read_text())['trails']
    core = {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'id': t['id'], 'geometry': {'type': 'LineString', 'coordinates': copy.deepcopy(t['coordinates'])},
         'properties': {'category': t['category'], 'name': t['name'], 'source_ids': [f"shared-{t['id']}"], 'render_on_map': True,
                        **({'distance_label_visible': True, 'distance_label_text': '0.1'} if t['category'] == 'existing' else {})}}
        for t in trails]}
    return core, parity.document(core, {}, 'shared')


class MadeUpTrails(parity.ParityChecks):
    def inputs(self):
        core, document = made_up()
        yield 'made-up trails', core, document, parity.cases(core)
        # Without Bear Path only two trails meet at each junction, so three run in a row.
        row = {**core, 'features': [f for f in copy.deepcopy(core['features']) if f['id'] != 'bear']}
        document = parity.document(row, {}, 'shared')
        yield 'three in a row', row, document, parity.cases(row)
        document = parity.document(core, {}, 'shared')
        yield 'a moved label', *parity.pinned_input(core, document, 'shared')
        # Two of them combined, for breaking apart and combining again.
        combined = copy.deepcopy(core)
        publication._combine(combined, ['fox', 'owl'], 'Long Path')
        document = parity.document(combined, {}, 'shared')
        yield 'a combined trail', combined, document, parity.cases(combined)
        yield 'combined again', *parity.parts_input(combined, document)

    def test_each_edit_does_what_the_publisher_does(self):
        reached = self.check(self.inputs())
        for wanted in ('break Long Path', 'cut a trail with a moved label', 'combine Long Path with', 'cut near a junction on vertices',
                       'combine ends a hair apart', 'clear a potential trail', 'combine three'):
            self.assertTrue(any(name.startswith(wanted) for name in reached), f'No case reached "{wanted}"')


if __name__ == '__main__':
    unittest.main()
