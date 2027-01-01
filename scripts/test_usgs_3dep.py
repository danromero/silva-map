"""usgs_3dep.py: which USGS DEM and lidar point cloud "auto" chooses for a bbox, on search responses recorded on December 20,
2026 in scripts/fixtures/3dep/ (trimmed to the fields the choice reads), so these run offline. The places are public and
unrelated to any pack: Pisgah National Forest, North Carolina (one 1 m project, no point cloud); Boulder, Colorado (five
projects, two of them partial, and a point cloud from an older flight); Fairbanks, Alaska (no 1 m DEM, so the 1/3 arc-second
one); and Puerto Rico (one project's tiles in UTM zones 19 and 20)."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import urllib.error
from unittest import mock

import numpy as np
import rasterio
import rasterio.warp
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

import build_property
import modules
import property_config
import usgs_3dep as u

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / '3dep'


def place(name):
    return json.loads((FIXTURES / f'{name}.json').read_text())


def searches(data):
    """The fixture as search functions, and the datasets each was asked for."""
    asked = []

    def search(dataset, bbox):
        asked.append(dataset)
        return data.get(dataset, [])

    return search, asked


class Pack:
    """A scratch pack with the place's bbox, the given property.toml text, and any files, by pack-relative path."""

    def __init__(self, bbox, text='', files=None):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        (self.root / 'property.toml').write_text(f'[area]\nbbox = {json.dumps(bbox)}\n' + text)
        for relative, content in (files or {}).items():
            (self.root / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.root / relative).write_text(content)

    def __enter__(self):
        u._SURVEYED.clear()
        return self.root

    def __exit__(self, *_):
        u._SURVEYED.clear()
        self.folder.cleanup()


class NamesTest(unittest.TestCase):
    def test_project_years(self):
        self.assertEqual(u.project_year('CO_DRCOG_2020_B20'), 2020)
        self.assertEqual(u.project_year('CO_ArapahoRooseveltPikeNF_D23'), 2023)
        self.assertEqual(u.project_year('CO SoPlatteRiver-Lot5 2013'), 2013)
        self.assertEqual(u.project_year('Somewhere'), 0)

    def test_project_of_reads_both_title_styles(self):
        self.assertEqual(u.project_of('USGS 1 Meter 13 x47y443 CO_DRCOG_2020_B20'), 'CO_DRCOG_2020_B20')
        self.assertEqual(u.project_of('USGS one meter x47y443 CO SoPlatteRiver-Lot5 2013'), 'CO SoPlatteRiver-Lot5 2013')

    def test_tile_zone_from_the_title_or_the_easting(self):
        zones = {item['title']: u.tile_zone(item) for item in place('puerto-rico')[u.DEM_1M]}
        self.assertEqual(zones, {'USGS 1 Meter 19 x76y202 PR_PuertoRicoUSVI_D24': 19,
                                 'USGS 1 Meter 20 x13y202 PR_PuertoRicoUSVI_D24': 20,
                                 # Older titles name no zone: x13 is 130 km east in zone 20, x76 760 km in zone 19.
                                 'USGS one meter x13y202 PR PRVI D 2018': 20,
                                 'USGS one meter x76y202 PR PRVI D 2018': 19})


class DemChoiceTest(unittest.TestCase):
    def test_one_project_covering_the_bbox(self):
        data = place('pisgah-nc')
        search, asked = searches(data)
        chosen = u.choose_dem(data['bbox'], 'EPSG:26917', search)
        self.assertEqual((chosen['project'], chosen['tiles'], chosen['zones']), ('NC_Phase5_2018_A18', ['x33y391', 'x33y392'], [17]))
        self.assertEqual((chosen['coverage'], chosen['lidar'], chosen['resolution_m']), (1.0, True, 1.0))
        self.assertEqual(asked, [u.DEM_1M])  # 1 m covers it, so the 1/3 arc-second search never runs

    def test_newest_covering_project_wins_and_partial_ones_are_listed(self):
        data = place('boulder-co')
        chosen = u.choose_dem_from(data[u.DEM_1M], data['bbox'], 'EPSG:26913')
        self.assertEqual(chosen['project'], 'CO_ArapahoRooseveltPikeNF_D23')
        considered = {o['project']: o['coverage'] for o in chosen['others']}
        self.assertEqual(list(considered), ['CO_ArapahoRooseveltPikeNF_D23', 'CO_DRCOG_2020_B20', 'CO SoPlatteRiver-Lot2a 2013',
                                            'CO SoPlatteRiver-Lot2b 2013', 'CO SoPlatteRiver-Lot5 2013'])
        self.assertLess(considered['CO SoPlatteRiver-Lot2a 2013'], u.MIN_COVERAGE)
        # Without the newer projects, the newest that still covers the bbox: Lot5, not the partial Lot2a and Lot2b.
        older = [i for i in data[u.DEM_1M] if '2013' in i['title']]
        self.assertEqual(u.choose_dem_from(older, data['bbox'], 'EPSG:26913')['project'], 'CO SoPlatteRiver-Lot5 2013')

    def test_a_project_s_part_of_the_same_date_follows_it(self):
        data = place('pisgah-nc')
        part = [{**i, 'title': i['title'].replace('NC_Phase5_2018_A18', 'NC_Phase5_P2_2018_A18')} for i in data[u.DEM_1M]]
        for items in (data[u.DEM_1M] + part, part + data[u.DEM_1M]):
            self.assertEqual(u.choose_dem_from(items, data['bbox'], 'EPSG:26917')['project'], 'NC_Phase5_2018_A18')

    def test_tiles_in_the_local_zone_alone_when_they_cover_it(self):
        data = place('puerto-rico')
        own = u.choose_dem_from(data[u.DEM_1M], data['bbox'], 'EPSG:26919')
        self.assertEqual((own['project'], own['tiles'], own['zones']), ('PR_PuertoRicoUSVI_D24', ['x76y202'], [19]))
        # Zone 20's tile stops short of the bbox's west edge, so both zones' tiles are used, for terrain.py to reproject,
        # the local zone's first.
        mixed = u.choose_dem_from(data[u.DEM_1M], data['bbox'], 'EPSG:26920')
        self.assertEqual((mixed['tiles'], mixed['zones'], mixed['coverage']), (['x13y202', 'x76y202'], [19, 20], 1.0))

    def test_only_one_third_arc_second_turns_lidar_off(self):
        data = place('fairbanks-ak')
        search, asked = searches(data)
        chosen = u.choose_dem(data['bbox'], 'EPSG:26906', search)
        self.assertEqual(asked, [u.DEM_1M, u.NED_13])
        self.assertEqual((chosen['dataset'], chosen['tiles'], chosen['lidar'], chosen['resolution_m']),
                         (u.NED_13, ['n65w148'], False, 10.0))
        # The newest publication of the cell.
        self.assertEqual([i['publicationDate'] for i in chosen['items']], ['2018-11-07'])

    def test_no_dem_covering_the_bbox_raises(self):
        data = place('boulder-co')
        partial = [i for i in data[u.DEM_1M] if 'Lot2' in i['title']]
        with self.assertRaisesRegex(LookupError, 'No USGS DEM covers 99%'):
            u.choose_dem_from(partial, data['bbox'], 'EPSG:26913', items_13=[])

    def test_record_is_what_the_inventory_stores(self):
        data = place('pisgah-nc')
        recorded = u.record(u.choose_dem_from(data[u.DEM_1M], data['bbox'], 'EPSG:26917'), data['bbox'])
        json.dumps(recorded)  # no tile items, only names
        self.assertEqual({k: recorded[k] for k in ('project', 'tiles', 'coverage', 'lidar', 'year')},
                         {'project': 'NC_Phase5_2018_A18', 'tiles': ['x33y391', 'x33y392'], 'coverage': 1.0, 'lidar': True,
                          'year': 2018})


class LidarChoiceTest(unittest.TestCase):
    def test_no_point_cloud(self):
        self.assertIsNone(u.choose_lidar_from(place('pisgah-nc')[u.COPC], 'NC_Phase5_2018_A18'))

    def test_the_dem_project_s_flight_wins(self):
        features = place('boulder-co')[u.COPC]
        matched = u.choose_lidar_from(features, 'CO SoPlatteRiver-Lot5 2013')
        self.assertEqual((matched['usgs_id'], matched['matches_dem']), ('USGS_LPC_CO_SoPlatteRiver_Lot5_2013_LAS_2015', True))
        self.assertEqual(matched['flown'], ['2013-10-25', '2014-05-31'])

    def test_else_the_most_recently_flown(self):
        features = place('boulder-co')[u.COPC]
        newest = u.choose_lidar_from(features, 'CO_ArapahoRooseveltPikeNF_D23')
        self.assertEqual((newest['usgs_id'], newest['matches_dem']), ('USGS_LPC_CO_SoPlatteRiver_Lot5_2013_LAS_2015', False))
        self.assertEqual(newest['others'], ['CA_AlamedaCo_2006', 'USGS_LPC_CO_SoPlatteRiver_Lot5_2013_LAS_2015'])

    def test_matching_needs_the_year_and_two_words(self):
        self.assertTrue(u.matches('USGS_LPC_PR_PRVI_D_2018', 'PR PRVI D 2018'))
        self.assertFalse(u.matches('USGS_LPC_PR_PuertoRico_2015_LAS_2018', 'PR PRVI D 2018'))
        self.assertFalse(u.matches('USGS_LPC_CO_SoPlatteRiver_Lot5_2013_LAS_2015', 'CO_DRCOG_2020_B20'))


class NationalMapPointCloudTest(unittest.TestCase):
    """The fallback where Planetary Computer has no point cloud: The National Map's LPC dataset."""

    def setUp(self):
        self.data = place('pisgah-nc')
        self.bbox = self.data['bbox']
        self.items = self.data[u.LPC]

    def test_the_dem_project_s_tiles_are_chosen_over_the_older_flight(self):
        chosen = u.choose_lidar_tnm_from(self.items, self.bbox, 'NC_Phase5_2018_A18')
        self.assertEqual((chosen['usgs_id'], chosen['matches_dem'], chosen['source']), ('NC_Phase5_2018_A18', True, 'tnm'))
        self.assertEqual(chosen['others'], ['NC_PHASE3_2005', 'NC_Phase5_2018_A18'])
        self.assertEqual(len(chosen['tiles']), 16)
        self.assertTrue(all('LA_37_' in title for title in chosen['tiles']))
        self.assertEqual(chosen['megabytes'], 3339)
        self.assertGreater(chosen['coverage'], 0.5)

    def test_without_a_matching_flight_the_newest_project_wins(self):
        chosen = u.choose_lidar_tnm_from(self.items, self.bbox, 'Some Other 2010')
        self.assertEqual((chosen['usgs_id'], chosen['matches_dem']), ('NC_Phase5_2018_A18', False))
        old = [i for i in self.items if 'legacy' in i['downloadLazURL']]
        self.assertEqual(u.choose_lidar_tnm_from(old, self.bbox, 'Some Other 2010')['usgs_id'], 'NC_PHASE3_2005')

    def test_only_tiles_over_the_bbox_with_a_laz_count(self):
        far = {**self.items[-1], 'title': 'USGS Lidar Point Cloud NC_Phase5_2018_A18 far',
               'boundingBox': {'minX': -81.0, 'maxX': -80.9, 'minY': 36.0, 'maxY': 36.1}}
        no_laz = {**self.items[-1], 'title': 'USGS Lidar Point Cloud NC_Phase5_2018_A18 ascii', 'downloadLazURL': None,
                  'urls': {}}
        chosen = u.choose_lidar_tnm_from(self.items + [far, no_laz], self.bbox, 'NC_Phase5_2018_A18')
        self.assertEqual(len(chosen['tiles']), 16)
        self.assertIsNone(u.choose_lidar_tnm_from([far], self.bbox))
        self.assertIsNone(u.choose_lidar_tnm_from([], self.bbox))

    def test_the_project_is_the_folder_under_projects(self):
        self.assertEqual(u.lpc_project({'downloadLazURL': 'https://x/LPC/Projects/legacy/NC_PHASE3_2005/LAZ/a.laz', 'title': 't'}),
                         'NC_PHASE3_2005')
        self.assertEqual(u.lpc_project({'downloadLazURL': 'https://x/LPC/Projects/P_2018/County_2017/LAZ/a.laz', 'title': 't'}),
                         'P_2018')
        self.assertEqual(u.lpc_project({'title': 'USGS Lidar Point Cloud AK_Fairbanks_2019 000123'}), 'AK_Fairbanks_2019')

    def test_planetary_computer_comes_first(self):
        boulder = place('boulder-co')
        calls = []
        chosen = u.choose_lidar(boulder['bbox'], 'CO SoPlatteRiver-Lot5 2013', lambda url, body: {'features': boulder[u.COPC]},
                                lambda *a: calls.append(a) or [])
        self.assertEqual((chosen['source'], chosen['matches_dem']), ('planetary-computer', True))
        self.assertEqual(calls, [])

    def test_the_dems_own_flight_comes_before_planetary_computers_newest(self):
        """Planetary Computer has a point cloud here, but another flight's: The National Map's from the DEM's flight wins."""
        other = {'features': place('boulder-co')[u.COPC]}
        dem = 'NC_Phase5_2018_A18'
        chosen = u.choose_lidar(self.bbox, dem, lambda url, body: other, lambda *a: self.items)
        self.assertEqual((chosen['usgs_id'], chosen['source'], chosen['matches_dem']), (dem, 'tnm', True))

        def down(*a):
            raise OSError('no answer')

        # No match in The National Map either, tiles over only part of the land, or no answer: Planetary Computer's newest.
        for search in (lambda *a: [], lambda *a: self.items[:1], down):
            chosen = u.choose_lidar(self.bbox, dem, lambda url, body: other, search)
            self.assertEqual((chosen['source'], chosen['matches_dem']), ('planetary-computer', False))

    def test_the_search_asks_the_lpc_dataset_by_bbox(self):
        urls = []

        def get(url):
            urls.append(url)
            return {'total': len(self.items), 'items': self.items, 'errors': []}

        chosen = u.choose_lidar_tnm(self.bbox, 'NC_Phase5_2018_A18', lambda dataset, bbox: u.tnm_search(dataset, bbox, get))
        self.assertEqual(chosen['usgs_id'], 'NC_Phase5_2018_A18')
        self.assertIn('datasets=Lidar+Point+Cloud+%28LPC%29', urls[0])


class SearchTest(unittest.TestCase):
    def test_tnm_search_pages_until_the_total(self):
        items = place('boulder-co')[u.DEM_1M]
        urls = []

        def get(url):
            urls.append(url)
            offset = int(url.split('offset=')[1].split('&')[0])
            return {'total': len(items), 'items': items[offset:offset + 3], 'errors': []}

        with mock.patch.object(u, 'PAGE', 3):
            self.assertEqual(u.tnm_search(u.DEM_1M, [-105.3, 40.0, -105.28, 40.02], get), items)
        self.assertEqual(len(urls), 3)
        self.assertIn('datasets=Digital+Elevation+Model+%28DEM%29+1+meter', urls[0])
        self.assertIn('bbox=-105.3%2C40.0%2C-105.28%2C40.02', urls[0])

    def test_tnm_errors_raise(self):
        with self.assertRaisesRegex(RuntimeError, 'The National Map'):
            u.tnm_search(u.DEM_1M, [0, 0, 1, 1], lambda url: {'errors': ['bad bbox'], 'items': []})

    def test_stac_search_follows_next_links(self):
        features = place('boulder-co')[u.COPC]
        calls = []

        def post(url, body):
            calls.append((url, body))
            if len(calls) == 1:
                return {'features': features[:5], 'links': [{'rel': 'next', 'href': u.STAC, 'body': {**body, 'token': 'next:5'}}]}
            return {'features': features[5:], 'links': []}

        self.assertEqual(u.stac_search([-105.3, 40.0, -105.28, 40.02], post), features)
        self.assertEqual(calls[0][1], {'collections': [u.COPC], 'limit': u.PAGE, 'bbox': [-105.3, 40.0, -105.28, 40.02]})
        self.assertEqual(calls[1][1]['token'], 'next:5')


class ValidCellsTest(unittest.TestCase):
    """A project's tile boxes can cover the bbox while its cells there are no-data (Mark Twain National Forest's
    MO_7County_D23 does): the choice reads the cells' coverage before accepting a project."""

    def test_a_newer_project_with_no_elevations_is_skipped(self):
        data = place('mark-twain-mo')
        asked = []

        def valid(items, bbox):
            asked.append(project_name(items[0]))
            return 0.0 if 'MO_7County_D23' in items[0]['title'] else 1.0

        chosen = u.choose_dem_from(data[u.DEM_1M], data['bbox'], 'EPSG:26915', valid=valid)
        self.assertEqual(chosen['project'], 'MO FEMAR7 North A3 2017')
        self.assertEqual((chosen['valid_share'], asked), (1.0, ['MO_7County_D23', 'MO FEMAR7 North A3 2017']))
        shares = {o['project']: o.get('valid_share') for o in chosen['others']}
        self.assertEqual(shares, {'MO_7County_D23': 0.0, 'MO FEMAR7 North A3 2017': 1.0})
        self.assertEqual(u.record(chosen, data['bbox'])['valid_share'], 1.0)

    def test_the_search_stops_at_the_first_project_that_passes(self):
        data = place('mark-twain-mo')
        asked = []
        chosen = u.choose_dem_from(data[u.DEM_1M], data['bbox'], 'EPSG:26915', valid=lambda i, b: asked.append(1) or 0.95)
        self.assertEqual((chosen['project'], len(asked)), ('MO_7County_D23', 1))

    def test_without_a_check_the_newest_covering_project_wins_as_before(self):
        data = place('mark-twain-mo')
        search, asked = searches(data)
        with mock.patch.object(u, 'valid_share', side_effect=AssertionError('read cells')):
            chosen = u.choose_dem(data['bbox'], 'EPSG:26915', search)  # a search of your own is offline
        self.assertEqual((chosen['project'], chosen['valid_share']), ('MO_7County_D23', None))

    def test_the_live_search_checks_the_cells(self):
        data = place('mark-twain-mo')
        with mock.patch.object(u, 'tnm_search', side_effect=lambda dataset, bbox: data.get(dataset, [])), \
                mock.patch.object(u, 'valid_share', side_effect=lambda items, bbox: 0.0 if 'D23' in items[0]['title'] else 1.0) as read:
            chosen = u.choose_dem(tuple(data['bbox']), 'EPSG:26915')
        self.assertEqual((chosen['project'], read.call_count), ('MO FEMAR7 North A3 2017', 2))

    def test_when_no_project_has_elevations_the_one_third_arc_second_cells_are_used(self):
        data = place('mark-twain-mo')
        west, south, east, north = data['bbox']
        cell = {'title': 'USGS 1/3 Arc Second n38w092 20220101', 'publicationDate': '2022-01-01',
                'boundingBox': {'minX': west - 1, 'maxX': east + 1, 'minY': south - 1, 'maxY': north + 1}, 'downloadURL': 'x.tif'}
        calls = []

        def valid(items, bbox):
            calls.append(items[0]['title'])
            return 0.02

        chosen = u.choose_dem(tuple(data['bbox']), 'EPSG:26915', lambda dataset, bbox: [cell] if dataset == u.NED_13 else data[u.DEM_1M], valid)
        self.assertEqual((chosen['dataset'], chosen['lidar'], len(calls)), (u.NED_13, False, 2))  # each project read once
        self.assertEqual([o.get('valid_share') for o in chosen['others']], [0.02, 0.02])

    def test_a_valid_share_below_the_minimum_fails_the_project(self):
        data = place('mark-twain-mo')
        none = u.choose_dem_from(data[u.DEM_1M], data['bbox'], 'EPSG:26915', valid=lambda i, b: u.MIN_VALID - 0.01)
        self.assertIsNone(none)

    def test_an_unreadable_project_is_let_through_unchecked(self):
        data = place('mark-twain-mo')
        chosen = u.choose_dem_from(data[u.DEM_1M], data['bbox'], 'EPSG:26915', valid=lambda i, b: None)
        self.assertEqual((chosen['project'], chosen['valid_share']), ('MO_7County_D23', None))

    def test_doctor_names_the_project_skipped_for_no_elevations(self):
        data = place('mark-twain-mo')
        search, _ = searches(data)
        with Pack(data['bbox'], '[area]\nlocal_crs = "EPSG:26915"\n'.replace('[area]\n', '')) as root:
            cfg = property_config.load(root)
            found = u.survey(cfg, search, valid=lambda items, bbox: 0.0 if 'D23' in items[0]['title'] else 1.0)
            lines = u.coverage_lines(cfg, found)
        self.assertIn('auto picks MO FEMAR7 North A3 2017', lines[0])
        self.assertIn('100.0% of it with elevations', lines[0])
        self.assertIn('MO_7County_D23 100.0% (elevations over 0%, too little)', lines[1])

    def test_valid_share_reads_the_tiles_cells(self):
        bbox = (-92.0, 37.0, -91.98, 37.02)
        with tempfile.TemporaryDirectory() as folder:
            half = write_tile(Path(folder) / 'half.tif', bbox, lambda cols: cols < 0.5)
            full = write_tile(Path(folder) / 'full.tif', bbox, lambda cols: cols < 2)
            empty = write_tile(Path(folder) / 'empty.tif', bbox, lambda cols: cols < 0)
            self.assertAlmostEqual(u.valid_share([item(half)], bbox), 0.5, delta=0.05)
            self.assertEqual(u.valid_share([item(full)], bbox), 1.0)
            self.assertEqual(u.valid_share([item(empty)], bbox), 0.0)
            # Tiles together: a point counts when any tile has a cell there.
            self.assertEqual(u.valid_share([item(empty), item(full)], bbox), 1.0)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertIsNone(u.valid_share([item(Path(folder) / 'missing.tif')], bbox))


def project_name(item):
    return u.project_of(item['title'])


def item(path):
    return {'title': 'USGS 1 Meter 15 x1y1 P 2020', 'downloadURL': str(path)}


def write_tile(path, bbox, keep):
    """A 1000 x 1000 cloud-optimized-style GeoTIFF in UTM 15 over the bbox with overviews, whose cells hold an elevation where
    keep(share across, 0 to 1) and no-data elsewhere."""
    from rasterio.enums import Resampling
    from rasterio.warp import transform_bounds
    west, south, east, north = transform_bounds('EPSG:4326', 'EPSG:26915', *bbox)
    size = 1000
    cols = np.tile(np.linspace(-0.2, 1.2, size, dtype='float32'), (size, 1))
    data = np.where(keep(cols), 300.0 + cols * 10, -999999.0).astype('float32')
    profile = dict(driver='GTiff', width=size, height=size, count=1, dtype='float32', crs='EPSG:26915', nodata=-999999.0,
                   transform=from_origin(west - (east - west) * 0.2, north + (north - south) * 0.2, (east - west) * 1.4 / size,
                                         (north - south) * 1.4 / size))
    with rasterio.open(path, 'w', **profile) as dst:
        dst.write(data, 1)
        dst.build_overviews([2, 4, 8], Resampling.nearest)
    return path


class RegistryTest(unittest.TestCase):
    """What the module registry and doctor make of the choice."""

    def setUp(self):
        # The fixtures' tile URLs are real; reading their cells would go to the network. ValidCellsTest covers the check.
        patch = mock.patch.object(u, 'valid_share', return_value=None)
        patch.start()
        self.addCleanup(patch.stop)

    def test_pinned_values_never_search(self):
        text = '[terrain]\ndem_project = "Some Project 2019"\nlidar_collection = "USGS_LPC_Some_Project_2019"\n'
        with Pack([-82.80, 35.30, -82.78, 35.32], text) as root, \
                mock.patch.object(u, 'tnm_search', side_effect=AssertionError('searched')), \
                mock.patch.object(u, 'stac_search', side_effect=AssertionError('searched')):
            cfg = property_config.load(root)
            self.assertEqual(build_property.survey(cfg), (None, None))
            self.assertIsNone(u.current(cfg))
            self.assertIsNone(u.lidar_missing(cfg))
            lines = u.coverage_lines(cfg)
        self.assertEqual(lines, ['DEM: Some Project 2019 (pinned)', 'lidar: USGS_LPC_Some_Project_2019 (pinned)'])

    def test_a_recorded_one_third_arc_second_dem_turns_the_lidar_modules_off(self):
        data = place('fairbanks-ak')
        recorded = u.record(u.choose_dem_from([], data['bbox'], 'EPSG:26906', data[u.NED_13]), data['bbox'])
        files = {u.INVENTORY: json.dumps({'auto': recorded})}
        with Pack(data['bbox'], '', files) as root:
            built = modules.load(property_config.load(root))
            for name in u.LIDAR_MODULES:
                self.assertEqual(built.status(name), (False, u.NO_LIDAR), name)
            self.assertEqual(built.status('terrain'), (False, 'missing data/terrain-1m.tif ([terrain] dem_file)'))
        # A choice recorded for another bbox isn't this pack's.
        with Pack([-82.80, 35.30, -82.78, 35.32], '', files) as root:
            built = modules.load(property_config.load(root))
            self.assertEqual(built.status('canopy'), (False, 'needs terrain, which is off'))

    def test_doctor_searches_for_auto_and_shows_coverage(self):
        data = place('fairbanks-ak')
        search, _ = searches(data)
        with Pack(data['bbox']) as root, mock.patch.dict(os.environ), \
                mock.patch.object(u, 'tnm_search', side_effect=lambda dataset, bbox: search(dataset, bbox)), \
                mock.patch.object(u, 'stac_search', side_effect=AssertionError('no lidar search without 1 m lidar')), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(build_property.main(['doctor', '--property', str(root)]), 0)
        text = out.getvalue()
        self.assertIn(f'DEM: auto picks {u.NED_13} ({u.NED_13}), tiles n65w148; covers 100.0% of the bbox (searched now)', text)
        self.assertIn(f'lidar: none ({u.NO_LIDAR})', text)
        for name in u.LIDAR_MODULES:
            self.assertRegex(text, rf'off  {name} +{u.NO_LIDAR}')

    def test_doctor_without_a_point_cloud_turns_canopy_off(self):
        data = place('pisgah-nc')
        data[u.LPC] = []   # neither Planetary Computer nor The National Map has one
        search, _ = searches(data)
        with Pack(data['bbox']) as root, mock.patch.dict(os.environ), \
                mock.patch.object(u, 'tnm_search', side_effect=lambda dataset, bbox: search(dataset, bbox)), \
                mock.patch.object(u, 'stac_search', return_value=data[u.COPC]), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(build_property.main(['doctor', '--property', str(root)]), 0)
        text = out.getvalue()
        self.assertIn('DEM: auto picks NC_Phase5_2018_A18', text)
        self.assertIn('lidar: auto finds no point cloud over the bbox (3dep-lidar-copc or The National Map\'s LPC); canopy off', text)
        self.assertRegex(text, r'off  canopy +no lidar point cloud covers the bbox')
        self.assertRegex(text, r'off  trees_3d +no lidar point cloud covers the bbox')
        self.assertRegex(text, r'off  equipment_slope +needs terrain, boundary, which are off')

    def test_doctor_falls_back_to_the_national_map_s_point_cloud(self):
        data = place('pisgah-nc')
        search, asked = searches(data)
        with Pack(data['bbox']) as root, mock.patch.dict(os.environ), \
                mock.patch.object(u, 'tnm_search', side_effect=lambda dataset, bbox: search(dataset, bbox)), \
                mock.patch.object(u, 'stac_search', return_value=data[u.COPC]), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(build_property.main(['doctor', '--property', str(root)]), 0)
        text = out.getvalue()
        self.assertIn(u.LPC, asked)
        self.assertIn('lidar: auto picks NC_Phase5_2018_A18 from The National Map\'s LPC (no 3dep-lidar-copc here), '
                      '16 LAZ tiles, 3339 MB to download (matches the DEM project)', text)
        self.assertNotIn(u.NO_POINT_CLOUD, text)

    def test_pinned_lidar_never_asks_the_national_map(self):
        text = '[terrain]\nlidar_collection = "USGS_LPC_Some_Project_2019"\n'
        data = place('pisgah-nc')
        search, asked = searches(data)
        with Pack(data['bbox'], text) as root, \
                mock.patch.object(u, 'stac_search', side_effect=AssertionError('searched')):
            cfg = property_config.load(root)
            found = u.survey(cfg, search)
        self.assertEqual(list(found), ['dem'])
        self.assertNotIn(u.LPC, asked)

    def test_doctor_names_the_matching_flight(self):
        data = place('boulder-co')
        search, _ = searches(data)
        with Pack(data['bbox']) as root, \
                mock.patch.object(u, 'tnm_search', side_effect=lambda dataset, bbox: search(dataset, bbox)), \
                mock.patch.object(u, 'stac_search', return_value=data[u.COPC]):
            cfg = property_config.load(root)
            surveyed = u.survey(cfg)
            lines = u.coverage_lines(cfg, surveyed)
        self.assertEqual(lines[0], 'DEM: auto picks CO_ArapahoRooseveltPikeNF_D23 (Digital Elevation Model (DEM) 1 meter), '
                                   'tiles x47y443, x47y444; covers 100.0% of the bbox (searched now)')
        self.assertIn('CO SoPlatteRiver-Lot2a 2013 1.9%', lines[1])
        self.assertEqual(lines[2], 'lidar: auto picks USGS_LPC_CO_SoPlatteRiver_Lot5_2013_LAS_2015, flown 2013-10-25 to '
                                   '2014-05-31, 6 tiles (the newest; none matches the DEM project)')


class ReprojectTest(unittest.TestCase):
    """terrain.py's merge of "auto" tiles from two UTM zones into local_crs."""

    def test_two_zones_meet_on_one_grid(self):
        import terrain
        bbox = (-78.012, 40.000, -77.988, 40.008)   # across the line between zones 17 and 18
        files, clips = [], []
        for crs, value, west_of in (('EPSG:26917', 100.0, True), ('EPSG:26918', 200.0, False)):
            left, bottom, right, top = rasterio.warp.transform_bounds('EPSG:4326', crs, *bbox, densify_pts=21)
            transform = from_origin(left - 10, top + 10, 1, 1)
            width, height = int(right - left) + 20, int(top - bottom) + 20
            cols = np.arange(width)
            xs = left - 10 + cols + 0.5
            lons, _ = rasterio.warp.transform(crs, 'EPSG:4326', xs, np.full(width, (top + bottom) / 2))
            # Real tiles from two zones overlap; these by about 40 m across the zone line.
            lons = np.asarray(lons)
            row = np.where(lons < -77.9995 if west_of else lons > -78.0005, value, -9999.0).astype('float32')
            mem = MemoryFile()
            clip = mem.open(driver='GTiff', width=width, height=height, count=1, dtype='float32', crs=crs, transform=transform,
                            nodata=-9999.0)
            clip.write(np.tile(row, (height, 1)), 1)
            files.append(mem)
            clips.append(clip)
        with mock.patch.object(terrain, 'BBOX', bbox):
            dem, transform = terrain.reproject_clips(clips, 'EPSG:26917', 1.0)
        for clip in clips:
            clip.close()
        for mem in files:
            mem.close()
        middle = dem[0][dem.shape[1] // 2]
        self.assertEqual(transform.a, 1.0)
        self.assertFalse((middle[5:-5] == -9999.0).any())   # no gap along the zone line
        self.assertEqual(float(middle[5]), 100.0)           # zone 17's tile in the west
        self.assertEqual(float(middle[-5]), 200.0)          # zone 18's in the east
        line = int(np.argmax(middle == 200.0))
        self.assertTrue((middle[5:line] == 100.0).all() and (middle[line:-5] == 200.0).all())  # the first listed wins


class SearchRetryTest(unittest.TestCase):
    """The National Map's search answers 504 now and then, and the same search works a moment later."""

    def ask(self, *answers):
        replies = [urllib.error.HTTPError('https://example.com', a, 'x', {}, None) if isinstance(a, int) else io.BytesIO(a) for a in answers]
        with mock.patch.object(u.urllib.request, 'urlopen', side_effect=replies) as opened, \
             mock.patch.object(u.time, 'sleep'), contextlib.redirect_stderr(io.StringIO()):
            try:
                return u._get_json('https://example.com'), opened.call_count
            except urllib.error.HTTPError as error:
                return error.code, opened.call_count

    def test_a_busy_server_is_asked_again(self):
        self.assertEqual(self.ask(504, 429, b'{"total": 1}'), ({'total': 1}, 3))

    def test_an_error_sent_as_success_is_never_no_data(self):
        broken = b'{"error": "Expecting value", "toastType": "warning"}'
        for answers, found in (((broken, b'{"total": 0, "items": []}'), []), ((broken,) * u.TRIES, None)):
            with mock.patch.object(u.urllib.request, 'urlopen', side_effect=[io.BytesIO(a) for a in answers]), \
                 mock.patch.object(u.time, 'sleep'), contextlib.redirect_stderr(io.StringIO()):
                if found is None:
                    with self.assertRaisesRegex(RuntimeError, 'Expecting value'):
                        u.tnm_search(u.DEM_1M, (-92.2, 36.7, -92.1, 36.8))
                else:
                    self.assertEqual(u.tnm_search(u.DEM_1M, (-92.2, 36.7, -92.1, 36.8)), found)

    def test_it_gives_up_with_the_servers_own_error(self):
        self.assertEqual(self.ask(*[504] * u.TRIES), (504, u.TRIES))

    def test_a_refused_search_is_not_repeated(self):
        self.assertEqual(self.ask(400), (400, 1))


if __name__ == '__main__':
    unittest.main()
