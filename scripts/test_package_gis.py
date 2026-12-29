"""Saved contours are reused while they fit the terrain, and rebuilt once the crop has changed."""
from pathlib import Path
from unittest.mock import patch
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sample_pack  # noqa: F401
import package_gis  # noqa: E402

TERRAIN = (577000.0, 4067000.0, 579600.0, 4070300.0)


class ContoursReachTerrain(unittest.TestCase):
    def test_a_small_gap_at_the_edge_is_normal(self):
        contours = (577000.5, 4067001.5, 579598.5, 4070299.5)
        self.assertTrue(package_gis.contours_reach_terrain(contours, TERRAIN))

    def test_a_wider_crop_is_noticed_on_any_side(self):
        for side in range(4):
            wider = list(TERRAIN)
            wider[side] += 100 if side > 1 else -100
            self.assertFalse(package_gis.contours_reach_terrain(TERRAIN, tuple(wider)), side)

    def test_a_narrower_crop_is_noticed(self):
        narrower = (TERRAIN[0] + 100, *TERRAIN[1:])
        self.assertFalse(package_gis.contours_reach_terrain(TERRAIN, narrower))

    def test_contours_for_another_crop_are_rebuilt(self):
        with (
            patch.object(package_gis, "contours", return_value="rebuilt"),
            patch.object(package_gis, "contours_reach_terrain", return_value=False),
        ):
            self.assertEqual(package_gis.current_contours(), "rebuilt")


if __name__ == "__main__":
    unittest.main()
