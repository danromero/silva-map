"""Zone sheets name the right trails and account for every foot of trail inside the zones."""
from pathlib import Path
import json
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sample_pack  # noqa: F401
import build_zone_sheets as sheets  # noqa: E402
import zone_layer as layer  # noqa: E402
from cloud_backup import BackupFailed  # noqa: E402
from shapely.geometry import LineString, Point, box  # noqa: E402
from shapely.ops import transform  # noqa: E402
from smooth_trails import to_m  # noqa: E402
from unittest.mock import patch  # noqa: E402

SQUARE = [[-92.13, 36.78], [-92.12, 36.78], [-92.12, 36.79], [-92.13, 36.79], [-92.13, 36.78]]
DOCUMENT = {"lines": [{"coords": SQUARE[:3]}, {"coords": list(reversed(SQUARE[2:]))}], "zones": [{"name": "1", "ring": [0, ~1]}]}


class ZoneModelTests(unittest.TestCase):
    def setUp(self):
        self.polygon = sheets.zone_polygon(DOCUMENT, DOCUMENT["zones"][0])

    def line(self, *coords):
        return {"name": "Trail", "line": transform(to_m, LineString(coords))}

    def test_a_ring_follows_its_lines_including_reversed_ones(self):
        self.assertEqual(sheets.ring_path(DOCUMENT, DOCUMENT["zones"][0]), SQUARE)
        self.assertTrue(self.polygon.is_valid)
        self.assertGreater(self.polygon.area, 0)

    def test_a_trail_is_whole_inside_or_marked_as_a_part(self):
        whole = sheets.trails_in(self.polygon, [self.line((-92.128, 36.782), (-92.125, 36.782))])
        self.assertTrue(whole[0]["whole"])
        half = sheets.trails_in(self.polygon, [self.line((-92.125, 36.785), (-92.115, 36.785))])
        self.assertFalse(half[0]["whole"])
        self.assertAlmostEqual(half[0]["length_m"], self.line((-92.125, 36.785), (-92.12, 36.785))["line"].length, delta=1)

    def test_a_trail_only_touching_the_edge_is_not_listed(self):
        self.assertEqual(sheets.trails_in(self.polygon, [self.line((-92.11995, 36.785), (-92.12005, 36.785))]), [])

    def test_landmarks_are_the_ones_inside(self):
        inside, outside = transform(to_m, Point(-92.125, 36.785)), transform(to_m, Point(-92.11, 36.785))
        self.assertEqual(sheets.landmarks_in(self.polygon, [{"name": "In", "point": inside}, {"name": "Out", "point": outside}]), ["In"])


class SavedZones:
    def __init__(self, rows):
        self.rows = rows

    def batch(self, statements):
        return [self.rows]


class ZoneLayerTests(unittest.TestCase):
    SAVED = {"lines": [{"coords": SQUARE[:3], "locked": True}, {"coords": list(reversed(SQUARE[2:]))}, {"coords": [[-92.23, 36.88], [-92.24, 36.88]]}],
             "zones": [{"name": "Edited", "ring": [0, ~1]}]}

    def test_the_map_shows_the_saved_zones_when_it_can_read_them(self):
        rows = [{"document": json.dumps(self.SAVED), "version": 7}]
        zones = layer.zones_now(lambda: SavedZones(rows))
        self.assertEqual((zones["source"], zones["version"], zones["zones"][0]["name"]), ("saved", 7, "Edited"))

    def test_the_map_falls_back_to_the_copy_in_git(self):
        def no_token():
            raise BackupFailed("No token")

        class Offline:
            def batch(self, statements):
                raise BackupFailed("offline")

        class Garbled:
            def batch(self, statements):
                raise ValueError("not JSON")

        copy = {**self.SAVED, "schema": 1, "source": "saved", "version": 6}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "zones.json"
            path.write_text(json.dumps(copy))
            with patch.object(sheets, "SNAPSHOT", path):
                for connect in (no_token, Offline, Garbled, lambda: SavedZones([])):
                    self.assertEqual(layer.zones_now(connect), copy)

    def test_each_line_is_drawn_once_and_parcel_edges_and_spare_lines_are_left_out(self):
        drawn = layer.map_layer({**self.SAVED, "source": "saved", "version": 7}, [])
        self.assertEqual(drawn["lines"], [list(reversed(SQUARE[2:]))])
        self.assertEqual([zone["name"] for zone in drawn["zones"]], ["Edited"])

    def test_a_name_sits_inside_its_zone_and_off_the_trail(self):
        ground = sheets.zone_polygon(DOCUMENT, DOCUMENT["zones"][0])
        left, bottom, right, top = ground.bounds
        trail = LineString([((left + right) / 2, bottom), ((left + right) / 2, top)]).buffer(6)
        x, y = layer.name_spot(ground, 90, 28, trail.intersects)
        label = box(x - 45, y - 14, x + 45, y + 14)
        self.assertTrue(ground.contains(label))
        self.assertFalse(trail.intersects(label))

    def test_a_name_with_nowhere_clear_is_not_placed(self):
        ground = sheets.zone_polygon(DOCUMENT, DOCUMENT["zones"][0])
        self.assertIsNone(layer.name_spot(ground, 90, 28, lambda label: True))

    def test_a_missing_or_damaged_copy_means_no_zones(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "zones.json"
            self.assertIsNone(layer.snapshot(path))
            path.write_text("{not json")
            self.assertIsNone(layer.snapshot(path))
            path.write_text(json.dumps({"lines": [], "zones": [{"name": "1", "ring": [4]}]}))
            self.assertIsNone(layer.snapshot(path))


if __name__ == "__main__":
    unittest.main()
