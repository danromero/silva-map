"""The PDF layer options: what each one leaves out, and that the maintained PDF stays as it is."""
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).parent))

import sample_pack  # noqa: F401
import export_pdf  # noqa: E402
from serve_map import MapServer  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class LayerOptionTests(unittest.TestCase):
    def test_unknown_layers_are_refused(self):
        with patch('sys.argv', ['export_pdf.py', '--hide=nope', '--output', 'x.pdf', '--report', 'x.json']):
            with self.assertRaises(SystemExit):
                export_pdf.main()

    def test_a_partial_map_cannot_replace_the_maintained_pdf(self):
        before = export_pdf.OUTPUT.read_bytes() if export_pdf.OUTPUT.exists() else None
        with patch('sys.argv', ['export_pdf.py', '--hide=distances']), self.assertRaises(SystemExit):
            export_pdf.main()
        self.assertEqual(export_pdf.OUTPUT.read_bytes() if export_pdf.OUTPUT.exists() else None, before)

    def test_the_page_offers_every_layer(self):
        page = (ROOT / 'review-map/pdf.html').read_text()
        self.assertCountEqual(re.findall(r'type="checkbox" name="(\w+)"', page), export_pdf.LAYERS)


class CustomPdfEndpointTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.server = MapServer(('127.0.0.1', 0), Path(self.folder.name) / 'routes.json')
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.folder.cleanup()

    def test_it_refuses_an_unknown_layer(self):
        with self.assertRaises(HTTPError) as caught:
            urlopen(f'{self.base}/map-custom.pdf?hide=nope')
        self.assertEqual(caught.exception.code, 400)
        caught.exception.close()


class DrawnKindTests(unittest.TestCase):
    """The export stops on a kind of feature it doesn't print, before drawing anything, so a new one can't vanish quietly."""

    def test_an_unknown_kind_stops_the_export(self):
        original = export_pdf.read

        def with_bogs(path):
            value = original(path)
            if Path(path).name == 'display.geojson':
                value['features'].append({'id': 'bog', 'properties': {'feature_type': 'reference', 'reference_layer': 'bogs'},
                                          'geometry': {'type': 'Polygon', 'coordinates': []}})
            return value

        with tempfile.TemporaryDirectory() as folder, patch.object(export_pdf, 'read', with_bogs), \
             patch.object(export_pdf, 'new_canvas', lambda *a: self.fail('drew a page')), \
             patch('sys.argv', ['export_pdf.py', '--output', str(Path(folder) / 'map.pdf'), '--report', str(Path(folder) / 'map.json')]):
            with self.assertRaisesRegex(SystemExit, "PDF doesn't draw 1 reference:bogs"):
                export_pdf.main()

    def test_kinds_left_out_on_purpose_say_why(self):
        self.assertTrue(all(reason.strip() for reason in export_pdf.LEAVES_OUT.values()))
        self.assertFalse(set(export_pdf.LEAVES_OUT) & set(export_pdf.DRAWS))


if __name__ == '__main__':
    unittest.main()
