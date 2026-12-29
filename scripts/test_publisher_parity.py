"""The parity check's comparisons: what counts as the same output on two machines. See publisher_parity.py."""
import json
import tempfile
import unittest
from pathlib import Path

import publisher_parity as parity

class CompareTests(unittest.TestCase):
    def compared(self, name, first, second):
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder, 'a', name), Path(folder, 'b', name)
            for path, text in ((a, first), (b, second)):
                path.parent.mkdir(parents=True)
                path.write_text(text)
            return parity.compare_files(a, b)

    def test_identical_bytes_are_the_same(self):
        self.assertEqual(self.compared('x.json', '{"a": 1}', '{"a": 1}')['result'], 'same')

    def test_formatting_alone_is_equivalent(self):
        self.assertEqual(self.compared('x.json', '{"a": 1}', '{ "a" : 1 }')['result'], 'equivalent')

    def test_a_coordinate_in_the_last_digits_is_counted_with_its_gap(self):
        found = self.compared('x.geojson', json.dumps({'c': [[-92.03, 36.78]]}), json.dumps({'c': [[-92.03, 36.78000000000001]]}))
        self.assertEqual((found['result'], found['numbers_differing'], found['largest_at']), ('different', 1, '/c/0/1'))
        self.assertLess(found['largest_gap'], 1e-12)

    def test_other_changes_are_named_by_where_they_are(self):
        found = self.compared('x.json', '{"path": "/Users/a", "n": [1, 2]}', '{"path": "/home/b", "n": [1]}')
        self.assertEqual(found['other'], ["/n: 2 items vs 1", "/path: '/Users/a' vs '/home/b'"])

    def test_a_js_file_is_compared_by_what_it_assigns(self):
        first = 'window.MAP_REVISION="v0039"; window.ONX_DATA={"a": [1.5]};'
        second = 'window.MAP_REVISION = "v0039";\nwindow.ONX_DATA = {"a": [1.25]};\n'
        found = self.compared('data.js', first, second)
        self.assertEqual((found['numbers_differing'], found['largest_at'], found['other']), (1, '/ONX_DATA/a/0', []))

    def test_a_missing_file_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'a').write_text('1')
            self.assertEqual(parity.compare_files(Path(folder, 'a'), Path(folder, 'b'))['result'], 'missing')

    def test_true_and_one_are_not_the_same_number(self):
        self.assertEqual(self.compared('x.json', '{"a": true}', '{"a": 1}')['result'], 'different')

class KeepImageTests(unittest.TestCase):
    """A Mac and a Linux runner compress the same woodland pixels differently, so the build leaves an unchanged image alone."""

    def test_an_image_with_the_same_pixels_is_left_alone_and_a_changed_one_is_written(self):
        from PIL import Image
        from map_style_assets import save_unless_unchanged
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'woodland.png')
            image = Image.new('RGB', (40, 30), (120, 140, 90))
            image.save(path, compress_level=1)  # Different bytes from a default save of the same pixels.
            before = path.read_bytes()
            self.assertFalse(save_unless_unchanged(image.copy(), path))
            self.assertEqual(path.read_bytes(), before)
            image.putpixel((3, 4), (0, 0, 0))
            self.assertTrue(save_unless_unchanged(image, path))
            with Image.open(path) as saved:
                self.assertEqual(saved.getpixel((3, 4)), (0, 0, 0))

if __name__ == '__main__':
    unittest.main()
