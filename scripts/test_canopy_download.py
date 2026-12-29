"""canopy_height.py's download and read of USGS point-cloud tiles from The National Map: the LAZ tiles of a project where
Planetary Computer has none. USGS's own LAZ come in state plane feet with the CRS at the file's end, from a slow host that
rate-limits, so these check the resumed download, the backoff, the CRS and unit reading, and the dates read from the points.
Offline: the network is replaced, and the tiles are written small with laspy."""
import datetime
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import urllib.error
import urllib.request

import laspy
from laspy.header import GpsTimeType
from laspy.vlrs.known import WktCoordinateSystemVlr
from laspy.vlrs.vlrlist import VLRList
import numpy as np
from pyproj import CRS

import canopy_height as c
import usgs_3dep

#: North Carolina state plane in US survey feet, with NAVD88 in feet: the CRS of USGS's NC_Phase5_2018_A18 tiles.
NC_FEET = CRS.from_user_input('EPSG:6543+6360')
#: Noon on June 15, 2017, as adjusted standard GPS time: seconds since 1980-01-06 less 1e9.
FLOWN_START = (datetime.datetime(2017, 6, 15, 12) - datetime.datetime(1980, 1, 6)).total_seconds() - 1e9


class Response(io.BytesIO):
    """What urlopen returns: a body, a status and headers."""

    def __init__(self, body, status=200, headers=None):
        super().__init__(body)
        self.status = status
        self.headers = headers or {'Content-Length': str(len(body))}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def http_error(code, retry_after=None):
    headers = {'Retry-After': str(retry_after)} if retry_after is not None else {}
    return urllib.error.HTTPError('https://example.com/tile.laz', code, 'x', headers, None)


def write_tile(path, evlr=True, standard_time=True):
    header = laspy.LasHeader(version='1.4', point_format=6)
    header.scales, header.offsets = [0.01] * 3, [0, 0, 0]
    header.global_encoding.wkt = True
    if standard_time:
        header.global_encoding.gps_time_type = GpsTimeType.STANDARD
    las = laspy.LasData(header)
    las.x, las.y, las.z = np.array([875010.0, 875020.0]), np.array([599000.0, 599010.0]), np.array([3000.0, 3100.0])
    las.classification = np.array([2, 1], dtype='uint8')
    las.gps_time = np.array([FLOWN_START, FLOWN_START + 86400 * 2.5])
    if evlr:
        las.evlrs = VLRList()
        las.evlrs.append(WktCoordinateSystemVlr(NC_FEET.to_wkt()))
    las.write(str(path))


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / 'tile.part'
        self.addCleanup(self.folder.cleanup)
        self.waits = []

    def fetch(self, responses):
        with mock.patch.object(urllib.request, 'urlopen', side_effect=responses) as opened:
            c.fetch('https://example.com/tile.laz', self.path, pause=self.waits.append)
        return opened

    def test_downloads_a_whole_tile(self):
        self.fetch([Response(b'abcdef')])
        self.assertEqual(self.path.read_bytes(), b'abcdef')

    def test_resumes_a_partial_tile_with_a_range_request(self):
        self.path.write_bytes(b'abc')
        opened = self.fetch([Response(b'def', status=206)])
        self.assertEqual(self.path.read_bytes(), b'abcdef')
        self.assertEqual(opened.call_args.args[0].get_header('Range'), 'bytes=3-')

    def test_a_server_that_ignores_the_range_starts_over(self):
        self.path.write_bytes(b'abc')
        self.fetch([Response(b'abcdef', status=200)])
        self.assertEqual(self.path.read_bytes(), b'abcdef')

    def test_a_short_read_is_retried_from_where_it_stopped(self):
        short = Response(b'abc', headers={'Content-Length': '6'})
        self.fetch([short, Response(b'def', status=206)])
        self.assertEqual(self.path.read_bytes(), b'abcdef')
        self.assertEqual(self.waits, [10])

    def test_a_429_waits_for_retry_after_then_tries_again(self):
        self.fetch([http_error(429, retry_after=120), http_error(503), Response(b'xy')])
        self.assertEqual(self.path.read_bytes(), b'xy')
        self.assertEqual(self.waits, [120, 2 * c.BACKOFF_S])

    def test_a_complete_file_answers_416_and_is_kept(self):
        self.path.write_bytes(b'abcdef')
        self.fetch([http_error(416)])
        self.assertEqual(self.path.read_bytes(), b'abcdef')

    def test_gives_up_after_the_attempts(self):
        with mock.patch.object(urllib.request, 'urlopen', side_effect=[http_error(429)] * 3):
            with self.assertRaises(urllib.error.HTTPError):
                c.fetch('https://example.com/tile.laz', self.path, attempts=3, pause=self.waits.append)
        self.assertEqual(len(self.waits), 2)


class TileTest(unittest.TestCase):
    def test_the_crs_comes_from_the_end_of_the_file_and_the_unit_is_feet(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'tile.laz'
            write_tile(path)
            with laspy.open(path) as reader:
                crs = c.read_crs(reader)
        self.assertTrue(crs.is_compound)
        self.assertEqual(crs.sub_crs_list[0].to_epsg(), 6543)
        self.assertAlmostEqual(c.metres_per_unit(crs), 0.3048006096, places=9)

    def test_a_file_with_no_crs_is_an_error_not_a_guess(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'tile.laz'
            write_tile(path, evlr=False)
            with laspy.open(path) as reader, self.assertRaisesRegex(ValueError, 'no coordinate system'):
                c.read_crs(reader)

    def test_metres_per_unit_is_one_in_metres(self):
        self.assertEqual(c.metres_per_unit(CRS.from_epsg(26915)), 1.0)
        self.assertEqual(c.metres_per_unit(CRS.from_user_input('EPSG:26915+5703')), 1.0)

    def test_state_plane_feet_land_on_the_utm_grid(self):
        """A point's feet in EPSG:6543 and its metres in UTM 17N are the same place."""
        from pyproj import Transformer
        lon, lat = -82.76, 35.33
        feet = Transformer.from_crs('EPSG:4269', 'EPSG:6543', always_xy=True).transform(lon, lat)
        move = Transformer.from_crs(NC_FEET.sub_crs_list[0], CRS.from_epsg(26917), always_xy=True)
        east, north = move.transform(*feet)
        want = Transformer.from_crs('EPSG:4269', 'EPSG:26917', always_xy=True).transform(lon, lat)
        self.assertAlmostEqual(east, want[0], delta=2.0)   # NAD83(2011) against NAD83: about a metre
        self.assertAlmostEqual(north, want[1], delta=2.0)

    def test_the_dates_flown_come_from_adjusted_standard_gps_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'tile.laz'
            write_tile(path)
            with laspy.open(path) as reader:
                found = c.gps_days(reader, next(reader.chunk_iterator(10)))
            write_tile(path, standard_time=False)
            with laspy.open(path) as reader:
                week_time = c.gps_days(reader, next(reader.chunk_iterator(10)))
        self.assertEqual(found, ('2017-06-15', '2017-06-18'))
        self.assertIsNone(week_time)


class FindTilesTest(unittest.TestCase):
    def test_national_map_tiles_become_tiles_with_the_laz_urls_and_no_dates(self):
        items = [{'title': 'USGS Lidar Point Cloud NC_Phase5_2018_A18 LA_37_00856807_', 'sizeInBytes': 208969330,
                  'publicationDate': '2021-11-29', 'downloadLazURL': 'https://rockyweb.usgs.gov/x/LAZ/USGS_LPC_A_LA_37_00856807_.laz'}]
        chosen = {'usgs_id': 'NC_Phase5_2018_A18', 'matches_dem': True, 'tiles': ['t'], 'megabytes': 209, 'items': items}
        with mock.patch.object(usgs_3dep, 'choose_lidar_tnm', return_value=chosen) as search, mock.patch('builtins.print'):
            tiles = c.find_tiles_tnm([-82.8, 35.3, -82.78, 35.32], 'NC_Phase5_2018_A18')
        self.assertEqual(search.call_args.args, ((-82.8, 35.3, -82.78, 35.32), 'NC_Phase5_2018_A18'))
        self.assertEqual(tiles, [{'id': 'USGS_LPC_A_LA_37_00856807_', 'href': 'https://rockyweb.usgs.gov/x/LAZ/USGS_LPC_A_LA_37_00856807_.laz',
                                  'usgs_project': 'NC_Phase5_2018_A18', 'source': 'tnm', 'flown': [], 'points': None,
                                  'bytes': 208969330, 'published': '2021-11-29'}])

    def test_no_point_cloud_anywhere_stops_with_a_reason(self):
        with mock.patch.object(usgs_3dep, 'choose_lidar_tnm', return_value=None):
            with self.assertRaisesRegex(AssertionError, "3dep-lidar-copc or The National Map's LPC"):
                c.find_tiles_tnm([0, 0, 1, 1], None)


if __name__ == '__main__':
    unittest.main()
