"""The privacy gate finds names, IDs, coordinates, emails and big binaries, and its report never prints the private values.

Every fixture here is made up. IDs, hex strings and outside emails are put together at run time, so this file has nothing
the gate itself would flag when it scans the export.
"""
from pathlib import Path
import contextlib
import gzip
import io
import json
import math
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import privacy_gate as gate  # noqa: E402
import publish_engine  # noqa: E402

FAR = (10.0, 20.0)  # A fixture centre nowhere near anyone's land
UUID = '-'.join(['1a2b3c4d', '5e6f', '4a1b', '8c2d', '0123456789ab'])
ISSUER = UUID.replace('1a2b3c4d', '4d3c2b1a')
HEX32 = 'ab12' * 8
HEX64 = 'cd34' * 16
TEAM = 'Q1W2E3' + 'R4T5'
OUTSIDE = 'someone' + '@' + 'elsewhere.test'


def rules(terms=None, exact=None, centre=FAR):
    return gate.Rules({gate.normalise(term): category for term, category in (terms or {}).items()}, exact or {}, centre)


def categories(text, **kwargs):
    return [finding.category for finding in gate.scan_text('f.txt', text, rules(**kwargs))]


def write(root, path, text):
    path = Path(root) / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def private_pack(root):
    """The private files the gate takes its terms from, for a made-up property at 10, 20. Without them it refuses to vouch."""
    write(root, 'property.toml', '[area]\nbbox = [20.0, 10.0, 20.2, 10.4]\n')
    write(root, 'publish/private-terms.txt', '[place name]\nQuillfeather\n')
    write(root, 'publish/generic-words.txt', '# words\nHouse\n')
    write(root, 'release.json', json.dumps({'asc': {'appId': '1234509876', 'issuerId': ISSUER, 'betaGroup': 'Testers'}}))
    write(root, 'data/map-current.json', json.dumps({'revision': 'v0001'}))
    write(root, 'data/map-versions/v0001/core.geojson', json.dumps({'features': []}))
    write(root, 'ios/HomeMap/native/names.json', json.dumps({'labels': []}))


class TermsTest(unittest.TestCase):
    def test_whole_words_any_case(self):
        terms = {'Quillfeather': 'place name'}
        self.assertEqual(categories('the QUILLFEATHER map, quillfeather-files', terms=terms), ['place name', 'place name'])
        self.assertEqual(categories('Quillfeathers and unquillfeather', terms=terms), [])

    def test_a_camel_case_join_is_a_word_break(self):
        terms = {'Quillfeather': 'place name'}
        self.assertEqual(categories('QuillfeatherTests and MyQuillfeather', terms=terms), ['place name', 'place name'])
        self.assertEqual(categories('quillfeathertests', terms=terms), [])

    def test_phrases_match_across_any_whitespace_and_the_longest_wins(self):
        terms = {'Marrow Lane': 'place name', 'Marrow Lane East': 'feature name'}
        self.assertEqual(categories('on marrow\n  lane today', terms=terms), ['place name'])
        self.assertEqual(categories('Marrow Lane East', terms=terms), ['feature name'])

    def test_a_name_is_found_however_its_words_are_joined(self):
        terms = {'Marrow Lane': 'place name'}
        for joined in ('marrow-lane', 'marrow_lane', 'marrowlane', 'MarrowLane', 'MARROW%20LANE', 'reference:marrow-lane.json'):
            self.assertEqual(categories(joined, terms=terms), ['place name'], joined)
        self.assertEqual(categories('marrow, lane; marrowlanes', terms=terms), [])

    def test_the_public_repository_is_public_and_the_private_one_is_not(self):
        terms = {'danromero' + '/silva': 'app id'}
        self.assertEqual(categories('github.com/danromero/silva-map.git', terms=terms), [])
        self.assertEqual(categories('github.com/' + 'danromero' + '/silva.git', terms=terms), ['app id'])

    def test_exact_values_match_only_as_written(self):
        exact = {'acme-worker': 'deploy id'}
        self.assertEqual(categories('name: "acme-worker"', exact=exact), ['deploy id'])
        self.assertEqual(categories('name: "ACME-WORKER"', exact=exact), [])

    def test_the_hand_terms_file_has_categories(self):
        with tempfile.TemporaryDirectory() as folder:
            path = write(folder, 'terms.txt', '# a comment\n\n[place name]\nQuillfeather\nMarrow  Lane\n[email]\nx' + '@' + 'y.test\n')
            self.assertEqual(gate.read_terms(path), {'quillfeather': 'place name', 'marrow lane': 'place name',
                                                     'x' + '@' + 'y.test': 'email'})
            self.assertEqual(gate.read_terms(Path(folder) / 'missing.txt'), {})


class DerivedTermsTest(unittest.TestCase):
    def pack(self, folder):
        write(folder, 'data/map-current.json', json.dumps({'revision': 'v0009'}))
        features = [
            {'properties': {'name': 'Quillfeather Path', 'municipality': 'Townsville', 'parcel_id': '07-123-01'}},
            {'properties': {'name': 'House', 'neighbor_name': 'Cooper', 'owner_of_record': 'PLUMWOOD, ANNA'}},
            {'properties': {'name': 'Stand Q', 'neighbor_name': 'Zed', 'source_id': 'ignored-field'}},
        ]
        write(folder, 'data/map-versions/v0009/core.geojson', json.dumps({'type': 'FeatureCollection', 'features': features}))
        write(folder, 'ios/HomeMap/native/names.json', json.dumps({'labels': [{'text': 'Marrow Brook'}, {'text': 'Brook'}]}))
        write(folder, 'publish/generic-words.txt', '# everyday words\nhouse\nCooper\nbrook\n')

    def test_names_come_from_the_current_revision_and_the_phone_without_generic_words(self):
        with tempfile.TemporaryDirectory() as folder:
            self.pack(folder)
            terms, notes = gate.derived_terms(folder)
            self.assertEqual(terms, {'quillfeather path': 'feature name', 'townsville': 'town', '07-123-01': 'parcel id',
                                     'plumwood, anna': 'neighbor name', 'plumwood': 'neighbor name', 'marrow brook': 'place name'})
            # A name of two or three letters is looked for as written, so "Zed" doesn't flag every "zed".
            short = {}
            gate.derived_terms(folder, short)
            self.assertEqual(short, {'Zed': 'neighbor name'})
            self.assertIn('core.geojson of revision v0009', notes)

    def test_a_surname_without_its_suffix_and_none_for_a_company(self):
        self.assertEqual([gate.surname(owner) for owner in ('PLUMWOOD JR, ADAM', 'PLUMWOOD III, ADAM', 'PLUMWOOD HOLDINGS LLC')],
                         ['PLUMWOOD', 'PLUMWOOD', None])

    def test_a_missing_pack_gives_no_terms_and_says_so(self):
        with tempfile.TemporaryDirectory() as folder:
            terms, notes = gate.derived_terms(folder)
            self.assertEqual(terms, {})
            self.assertIn('no data/map-current.json', notes)


class PropertyTest(unittest.TestCase):
    def test_every_deploy_and_ios_value_but_the_public_name(self):
        config = {'deploy': {'worker': 'acme', 'hosts': ['a.example.net', 'b.example.net']},
                  'ios': {'app_name': 'Silva', 'dev_name': 'Silva Dev', 'bundle_id': 'com.someone.acme', 'build': 3},
                  'property': {'name': 'Not an ID'}}
        self.assertEqual(gate.property_terms(config), {'acme': 'deploy id', 'a.example.net': 'deploy id',
                                                       'b.example.net': 'deploy id', 'com.someone.acme': 'ios id'})
        self.assertEqual(gate.property_terms(None), {})

    def test_its_places_and_elevation_surveys_say_where_it_is(self):
        config = {'property': {'name': 'Marrow Farm'},
                  'terrain': {'dem_project': 'XX River 2001', 'dem_tiles': ['x11y222'], 'lidar_collection': 'auto', 'lidar_flown': ['2001-02-03']},
                  'sources': {'main_stream': 'Marrow Brook', 'folders': ['marrow-lane'], 'roads': 'tiger'},
                  'features': {'rock_markers': ['Zephyr Rock'], 'label_directions': {'House': 'left', 'Zephyr Barn': 'top'}}}
        terms = gate.place_terms(config, frozenset({'house'}))
        self.assertEqual(terms, {'marrow farm': 'place name', 'xx river 2001': 'elevation survey', 'x11y222': 'elevation survey',
                                 **{form: 'elevation survey' for form in ('2001-02-03', 'february 3, 2001', 'february 3 2001', 'feb 3, 2001', 'feb 3 2001',
                                                                         'february 3 to february 3', 'feb 3 to feb 3')}, 'marrow brook': 'place name', 'marrow-lane': 'place name',
                                 'zephyr rock': 'place name', 'zephyr barn': 'place name'})
        self.assertEqual(categories('XX_River_2001/x11y222.tif, marrow_lane', terms=terms), ['elevation survey', 'elevation survey', 'place name'])
        self.assertEqual(gate.place_terms(None), {})

    def test_every_elevation_project_listed_for_the_land_is_private(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(gate.catalog_terms(folder), {})
            write(folder, 'reports/dem-catalog.json', json.dumps({'items': [
                {'title': 'USGS 1 Meter 60 x11y222 XX_Statewide_B01', 'downloadURL': 'https://example.com/1m/Projects/XX_Hills_P2_2001/TIFF/a.tif'},
                {'title': 'USGS one meter x11y223 XX River 2001'}]}))
            terms = gate.catalog_terms(folder)
            self.assertEqual(set(terms), {'x11y222', 'x11y223', 'xx_statewide_b01', 'xx_hills_p2_2001', 'xx river 2001'})
            self.assertEqual(categories('such as "XX_Statewide_B01" or XX_River_2001', terms=terms), ['elevation survey'] * 2)
            self.assertEqual(categories('"YY_Statewide_B01"', terms=terms), [])

    def test_the_centre_comes_from_the_config_bbox_else_terrain(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, 'scripts/terrain.py', 'import rasterio\nBBOX=(20.0,10.0,20.2,10.4)\n')
            self.assertEqual(gate.property_centre(folder), (10.2, 20.1))
            self.assertEqual(gate.property_centre(folder, {'area': {'bbox': [0.0, 0.0, 2.0, 4.0]}}), (2.0, 1.0))

    def test_load_rules_reads_property_toml_when_there_is_one(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, 'scripts/terrain.py', 'BBOX=(20.0,10.0,20.2,10.4)\n')
            loaded, notes = gate.load_rules(folder)
            self.assertEqual(loaded.exact, {})
            self.assertIn('no property.toml yet, so no [deploy] or [ios] values', notes)
            write(folder, 'property.toml', '[area]\nbbox = [0.0, 0.0, 2.0, 4.0]\n[deploy]\nworker = "acme"\n')
            loaded, notes = gate.load_rules(folder)
            self.assertEqual((loaded.exact, loaded.centre), ({'acme': 'deploy id'}, (2.0, 1.0)))


class DetailsTest(unittest.TestCase):
    """What a copy gives away without a name. The made-up land here is at latitude 10, longitude 20."""

    def found(self, text, path='engine/a.py', **details):
        loaded = gate.Rules({}, {}, (10.0, 20.0), details=gate.Details(**details))
        return [category for *_, category in gate.find_details(path, text, loaded)]

    def test_numbers_that_only_work_out_at_its_latitude(self):
        scale = 40075016.686 * math.cos(math.radians(10)) / (512 * 2 ** 15)
        for written in (f'{scale:.4f}', f'{111320 * math.cos(math.radians(10)):_.0f}', f'{math.cos(math.radians(10)):.5f}'):
            self.assertEqual(self.found(f'x = east / {written}'), ['number from its latitude'], written)
        self.assertEqual(self.found(f'x = {scale:.4f}', path='data/a.json'), [], 'A data file is full of measurements')
        self.assertEqual(self.found('x = 111_320 * math.cos(lat), 2.35, 1024, 40_075_016.686'), [])

    def test_a_rounded_map_scale_that_its_latitude_gives(self):
        for written in ('4.7 m a pixel', '4.7 meters per pixel', 'metersPerPixel: 4.7', '110 m per column', '1.18 m a point'):
            self.assertEqual(self.found(f'// Close in, {written}.'), ['map scale from its latitude'], written)
        for written in ('4.1 m a pixel', 'a few meters a pixel', '1 m per column', '4.7 m a second', '4.7 meters', '111 m per column'):
            self.assertEqual(self.found(f'// Close in, {written}.'), [], written)

    def test_a_named_latitude_and_longitude_in_whole_degrees(self):
        self.assertEqual(self.found('Coordinate(latitude: 10, longitude: 20)'), ['coordinate'])
        self.assertEqual(self.found('{"latitude":10,"longitude":20}'), ['coordinate'])
        self.assertEqual(self.found('Coordinate(latitude: 40, longitude: 20)'), [])

    def test_coordinates_copied_from_the_map_and_moved(self):
        points = frozenset({gate.within_shift(20.1234567, 10.7654321)})
        self.assertEqual(self.found('[-3.5634567, 47.0154321]', points=points), ['shifted coordinate'])
        self.assertEqual(self.found('[47.0154321, -3.5634567]', points=points), ['shifted coordinate'])
        self.assertEqual(self.found('[-3.5634999, 47.0154321]', points=points), [])
        self.assertEqual(self.found('[-3.5634567, 47.0154321]', path='examples/a.json', points=points), [], 'Other real places')

    def test_two_figures_of_one_record_together(self):
        figures = (gate.figures_of({'acres': 71.3, 'trees': 648, 'year': 2001, 'rank': 7}), frozenset({555.0, 777.0}))
        self.assertEqual(self.found('acres: 71.3, trees: 648', figures=figures), ['figures from the map'])
        self.assertEqual(self.found('acres: 71.3, trees: 555, year: 2001', figures=figures), [], 'One from each, and a year')
        self.assertEqual(self.found('71.3' + ' ' * 300 + '648', figures=figures), [])

    def test_the_size_of_the_land_and_numbers_fitted_to_it(self):
        self.assertEqual(self.found('acres: 71.3; about 71 acres', acres=(71.31,)), ['size of the land'] * 2)
        self.assertEqual(self.found('acres: 80; 71.3 m; 7 acres', acres=(71.31,)), [])
        self.assertEqual(gate.fitted_numbers({'a': {'b': 612.34, 'c': 5, 'd': 0.5}, 'e': ['x']}), frozenset({612.34}))
        self.assertEqual(self.found('"scale": 612.34', path='styles/a.json', numbers=frozenset({612.34})), ['number fitted to the land'])
        square = {'lines': [{'coords': [[20, 0], [20.01, 0], [20.01, 0.01]]}, {'coords': [[20, 0], [20, 0.01], [20.01, 0.01]]}],
                  'zones': [{'ring': [0, ~1]}]}
        self.assertAlmostEqual(gate.zone_acres(square, 0), 1113.2 * 1111.32 / 4046.8564, places=3)

    def test_a_feature_id_whole_or_cut_short(self):
        ids = ('feature-aa11bb22cc33', 'zz98yy76-1234')
        for text in ('feature-aa11bb22cc33', '"feature-aa11"', 'zz98yy76'):
            self.assertEqual(self.found(text, ids=ids), ['feature id'], text)
        self.assertEqual(self.found('feature-a1 feature-bb11 zz98', ids=ids), [])

    def test_an_everyday_surname_only_where_a_test_quotes_it(self):
        surnames = frozenset({'cooper'})
        self.assertEqual(self.found('name: "Cooper"', path='app/test/a.ts', surnames=surnames), ['neighbor name'])
        self.assertEqual(self.found('// a cooper, "coopers"', path='app/test/a.ts', surnames=surnames), [])
        self.assertEqual(self.found('name: "Cooper"', path='app/src/a.ts', surnames=surnames), [])

    def test_a_couple_by_their_first_names(self):
        self.assertEqual(gate.couple('PLUMWOOD, ANNABEL M & BENEDICT'), ('ann', 'ben'))
        self.assertIsNone(gate.couple('PLUMWOOD, ANNABEL'))
        couples = frozenset({('ann', 'ben')})
        self.assertEqual(self.found('"Ben and Annie"', couples=couples), ['neighbor name'])
        self.assertEqual(self.found('Ben and Carol', couples=couples), [])

    def test_the_year_of_the_survey_beside_a_word_for_it(self):
        years = frozenset({'2001'})
        self.assertEqual(self.found('the 2001 lidar; canopy-height-2001', lidar_years=years), ['elevation survey'] * 2)
        self.assertEqual(self.found('in 2001 we met; the 2002 lidar', lidar_years=years), [])

    def test_streets_come_from_the_neighbours_addresses(self):
        self.assertEqual(gate.street('12 MARROW LN'), ['MARROW LN', 'marrow lane'])
        self.assertEqual(gate.street('MARROW'), [])

    def test_the_details_come_from_the_current_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, 'data/map-current.json', json.dumps({'revision': 'v0009'}))
            write(folder, 'publish/generic-words.txt', 'cooper\n')
            write(folder, 'data/map-versions/v0009/core.geojson', json.dumps({'features': [
                {'id': 'feature-aa11bb22cc33', 'geometry': {'type': 'LineString', 'coordinates': [[20.1234567, 10.7654321], [20.2, 10.8]]},
                 'properties': {'owner_of_record': 'COOPER, ANNABEL & BENEDICT'}}]}))
            details = gate.map_details(folder, {'terrain': {'lidar_flown': ['2001-02-03']}})
            self.assertEqual((details.ids, details.surnames, details.couples, details.lidar_years),
                             (('feature-aa11bb22cc33',), frozenset({'cooper'}), frozenset({('ann', 'ben')}), frozenset({'2001'})))
            self.assertIn(gate.within_shift(20.1234567, 10.7654321), details.points)


class PatternsTest(unittest.TestCase):
    def test_coordinate_pairs_near_the_centre_in_either_order(self):
        self.assertEqual(categories('[20.0512, 10.0311]'), ['coordinate'])
        self.assertEqual(categories('latitude: 10.0311, longitude: 20.0512'), ['coordinate'])
        self.assertEqual(categories('[\n  20.0512,\n  10.0311\n]'), ['coordinate'])

    def test_far_or_lone_numbers_are_fine(self):
        self.assertEqual(categories('[-20.0000, -10.0000] and 10.0311 alone and version 10.03.2'), [])
        self.assertEqual(categories('[20.9, 10.9]'), [])  # About 140 km away

    def test_projected_coordinates_near_the_centre(self):
        centres = gate.projected_centres(FAR, gate.RADIUS_KM, 'EPSG:32633')
        near = [(round(x + 1000, 1), round(y - 1000, 1)) for x, y, _ in centres]
        self.assertEqual(len(centres), 2)
        for x, y in near:
            self.assertEqual([found[2] for found in gate.find_projected(f'[{x}, {y}] and "north": {y}, "east": {x}', centres)], ['coordinate'] * 2)
        self.assertEqual(gate.find_projected(f'[{near[0][0]}, {near[0][1] + 90000}] and {near[0][0]} alone', centres), [])

    def test_map_tiles_near_the_centre(self):
        # Zoom 14's tile over 10, 20, written both ways, then one far away and three small numbers.
        self.assertEqual(categories('[14, 9102, 7734] and tiles/14/7734/9102.png'), ['map tile'] * 2)
        self.assertEqual(categories('[14, 3999, 6394], 1/2/3 and 2026/12/27'), [])

    def test_a_ring_counts_each_pair_once(self):
        self.assertEqual(categories('[20.01,10.01],[20.02,10.02],[20.03,10.03]'), ['coordinate'] * 3)

    def test_emails_outside_the_example_domains(self):
        self.assertEqual(categories(f'mail {OUTSIDE}'), ['email'])
        allowed = ['owner@example.com', 'a@mail.example.org', 'noreply@elsewhere.test', '1+x@users.noreply.github.com',
                   'icon@2x.png']
        self.assertEqual(categories(' '.join(allowed)), [])

    def test_uuids_hex_and_team_ids(self):
        self.assertEqual(categories(f'id = "{UUID}"'), ['uuid'])
        self.assertEqual(categories(f'{HEX32} {HEX64}'), ['hex id', 'hex id'])
        self.assertEqual(categories('x' + HEX32 + ' ' + HEX32[:-1]), [])  # Not alone, or too short
        self.assertEqual(categories(f'DEVELOPMENT_TEAM = {TEAM};'), ['team id'])
        self.assertEqual(categories(f'code = {TEAM}'), [])
        self.assertEqual(categories('the team of ABCDEFGHIJ'), [])  # No digit, so a word

    def test_an_id_right_after_a_hyphen_is_found_unless_the_hyphen_joins_it_to_a_longer_one(self):
        for text in (f'"${{NAME:-{UUID}}}"', f'--{UUID}', f'{UUID}-', f'-{UUID}'):
            self.assertEqual(categories(text), ['uuid'], text)
        self.assertEqual(categories(f'x-{UUID} {UUID}-2'), [])

    def test_the_app_store_ids_are_private_however_they_are_written(self):
        with tempfile.TemporaryDirectory() as folder:
            private_pack(folder)
            terms = gate.release_terms(folder)
            self.assertEqual(terms, {'1234509876': 'app store id', ISSUER: 'app store id'})  # Not the group's name, a word
            self.assertEqual(categories(f'x-{ISSUER} app/id1234509876 app 1234509876', exact=terms), ['app store id'] * 2)
            (Path(folder) / 'release.json').unlink()
            self.assertIn('release.json', gate.missing_sources(folder))

    def test_made_up_ids_and_the_engines_own_are_not_findings_but_one_beside_them_is(self):
        made_up = '00000000-0000-4000-8000-abcdef003301'
        engine = next(iter(gate.ENGINE_IDS))
        self.assertEqual(categories(f'{made_up} {made_up.upper()} {engine} {"a" * 64} {"0" * 32}'), [])
        self.assertEqual(categories(f'{made_up.replace("8000", "8001")} {"a" * 63}b'), ['hex id', 'uuid'])

    def test_an_exempt_shape_is_still_a_finding_when_it_is_one_of_dans(self):
        made_up, engine = '00000000-0000-4000-8000-abcdef003301', next(iter(gate.ENGINE_IDS))
        for value in (made_up, engine, 'a' * 32):
            self.assertEqual(categories(value, exact={value: 'deploy id'}), ['deploy id'])
            self.assertEqual(categories(value, terms={value: 'deploy id'}), ['deploy id'])

    def test_the_sample_pack_may_hold_public_uuids_and_checksums_but_not_the_rest(self):
        text = f'{UUID} {HEX64} {OUTSIDE} DEVELOPMENT_TEAM = {TEAM};'
        elsewhere = [f.category for f in gate.scan_text('scripts/x.py', text, rules())]
        sample = [f.category for f in gate.scan_text('examples/sample-property/data/x.json', text, rules())]
        self.assertEqual(sorted(elsewhere), ['email', 'hex id', 'team id', 'uuid'])
        self.assertEqual(sorted(sample), ['email', 'team id'])

    def test_one_finding_per_span_and_the_line_number(self):
        found = gate.scan_text('f.txt', f'one\ntwo {UUID}\n', rules(terms={UUID: 'deploy id'}))
        self.assertEqual([(finding.line, finding.category) for finding in found], [(2, 'deploy id')])


class FilesTest(unittest.TestCase):
    def test_the_allowlist_includes_and_excludes(self):
        with tempfile.TemporaryDirectory() as folder:
            run = lambda *args: subprocess.run(['git', *args], cwd=folder, check=True, capture_output=True)
            run('init', '-q')
            for path in ('engine/a.py', 'engine/private.py', 'engine/out/big.json', 'data/secret.json', 'publish/terms.txt',
                         'ignored/x.txt'):
                write(folder, path, 'x\n')
            write(folder, '.gitignore', 'ignored/\n')
            run('add', 'engine/a.py')
            paths = write(folder, 'publish/paths.txt', '# comment\nengine/\nignored/\n\n:!engine/private.py\n:!engine/out\n')
            self.assertEqual(gate.read_pathspecs(paths), (['engine/', 'ignored/'], ['engine/private.py', 'engine/out']))
            # Tracked and new files both count; ignored ones never do.
            self.assertEqual(gate.public_files(folder, paths), ['engine/a.py'])
            write(folder, 'engine/b.py', 'x\n')
            self.assertEqual(gate.public_files(folder, paths), ['engine/a.py', 'engine/b.py'])

    @unittest.skipUnless((gate.ROOT / gate.PATHS_FILE).exists(), 'only the private repository has the allowlist')
    def test_the_repo_allowlist_never_exports_itself_or_the_terms(self):
        includes, excludes = gate.read_pathspecs(gate.ROOT / gate.PATHS_FILE)
        self.assertIn('publish/root/', includes)
        self.assertNotIn('publish/', includes)
        for path in ('publish/public-paths.txt', 'publish/private-terms.txt', 'ios/HomeMap', 'cloud/public/map'):
            self.assertIn(path, excludes)

    def test_big_binaries_outside_the_sample_packs(self):
        with tempfile.TemporaryDirectory() as folder:
            blob = b'\0' * (gate.BINARY_LIMIT + 1)
            for path in ('cloud/big.bin', 'examples/sample-property/dem.tif', 'cloud/small.bin'):
                (Path(folder) / path).parent.mkdir(parents=True, exist_ok=True)
                (Path(folder) / path).write_bytes(blob if 'small' not in path else b'\0' * 10)
            found = gate.scan(folder, ['cloud/big.bin', 'examples/sample-property/dem.tif', 'cloud/small.bin'], rules())
            self.assertEqual([(finding.path, finding.category) for finding in found], [('cloud/big.bin', 'binary over 1 MB')])


    def test_what_is_inside_a_binary_a_packed_file_and_a_file_name(self):
        from PIL import Image
        terms = {'Quillfeather': 'place name'}
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'raw.bin').write_bytes(b'\0\1 by Quillfeather\0')
            (folder / 'clean.bin').write_bytes(b'\0\1 nothing here\0')
            (folder / 'packed.csv.gz').write_bytes(gzip.compress(b'name\nQuillfeather\n'))
            (folder / 'broken.gz').write_bytes(b'\x1f\x8b broken')
            (folder / 'files.zip').write_bytes(b'PK\x03\x04 anything')
            (folder / 'quillfeather-map.txt').write_text('hello')
            (folder / 'link').symlink_to('clean.bin')
            exif = Image.Exif()
            exif.get_ifd(0x8825)[1] = 'N'
            Image.new('RGB', (8, 8)).save(folder / 'here.jpg', exif=exif)
            Image.new('RGB', (8, 8)).save(folder / 'plain.jpg')
            found = {(finding.path, finding.category) for finding in gate.scan(folder, gate.tree_files(folder), rules(terms))}
        self.assertEqual(found, {('raw.bin', 'place name'), ('packed.csv.gz', 'place name'), ('broken.gz', 'archive it cannot read'),
                                 ('files.zip', 'archive it cannot read'), ('quillfeather-map.txt', 'place name in the file name'),
                                 ('link', 'link'), ('here.jpg', 'photo location')})


class ReportTest(unittest.TestCase):
    def pack(self, folder):
        private_pack(folder)
        write(folder, 'publish/public-paths.txt', 'engine/\n')
        write(folder, 'engine/a.py', f'# Quillfeather\nPOINT = [20.0512, 10.0311]\nID = "{UUID}"\n')
        write(folder, 'engine/clean.py', 'print("hello")\n')
        subprocess.run(['git', 'init', '-q'], cwd=folder, check=True)

    def test_report_counts_per_file_without_the_values(self):
        with tempfile.TemporaryDirectory() as folder:
            self.pack(folder)
            out = Path(folder) / 'reports/baseline.md'
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(gate.main(['--report', '--out', str(out)], root=folder), 0)
            text = out.read_text()
            self.assertIn('**3 findings in 1 of 2 exported files.**', text)
            self.assertIn('| `engine/a.py` | 3 |', text)
            for category in ('place name', 'coordinate', 'uuid'):
                self.assertIn(category, text)
            for value in ('Quillfeather', '20.0512', UUID):
                self.assertNotIn(value, text)

    def test_enforce_fails_on_a_finding_and_passes_a_clean_tree(self):
        with tempfile.TemporaryDirectory() as folder:
            self.pack(folder)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(gate.main(['--enforce'], root=folder), 1)
                self.assertEqual(gate.main(['--enforce', '--tree', str(Path(folder) / 'engine')], root=folder), 1)
            self.assertIn('engine/a.py:1: place name', errors.getvalue())
            self.assertNotIn('Quillfeather', errors.getvalue())
            (Path(folder) / 'engine/a.py').unlink()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(gate.main(['--enforce'], root=folder), 0)


    def test_enforce_refuses_without_the_private_files_it_reads(self):
        with tempfile.TemporaryDirectory() as folder:
            self.pack(folder)
            (Path(folder) / 'engine/a.py').unlink()
            for path in ('publish/private-terms.txt', 'publish/generic-words.txt', 'data/map-versions/v0001/core.geojson', 'property.toml',
                         'release.json'):
                kept = (Path(folder) / path).read_text()
                (Path(folder) / path).unlink()
                with contextlib.redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(gate.main(['--enforce'], root=folder), 2, path)
                self.assertIn(path, errors.getvalue())
                write(folder, path, kept)


class ExportTest(unittest.TestCase):
    """publish_engine.py: the committed, allowed files only, laid out as the public repository, and committed in a checkout of it."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root, self.out = Path(scratch.name) / 'private', Path(scratch.name) / 'public'
        write(self.root, 'publish/public-paths.txt', 'scripts/\npublish/root/\n:!scripts/secret.py\n')
        private_pack(self.root)
        write(self.root, 'publish/root/README.md', 'public readme')
        write(self.root, 'publish/root/.github/workflows/ci.yml', 'name: CI')
        write(self.root, 'README.md', 'private readme')
        write(self.root, 'scripts/tool.py', 'print(1)')
        write(self.root, 'scripts/secret.py', 'print(2)')
        self.git('init', '-q')
        self.commit()

    def git(self, *args):
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args], cwd=self.root, check=True, capture_output=True)

    def commit(self):
        self.git('add', '.')
        self.git('commit', '-qm', 'x')

    def run_export(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return publish_engine.main(['--dry-run', '--no-checks', '--out', str(self.out), *args], root=self.root), out.getvalue()

    def publish(self, *args, passes=True):
        """--target, with the public checks replaced by an answer and a note of where they ran."""
        out, ran = io.StringIO(), []
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            status = publish_engine.main(['--target', str(self.target), *args], root=self.root, checks=lambda folder: ran.append(folder) or passes)
        self.ran = ran
        return status, out.getvalue()

    def public_checkout(self):
        """An empty checkout whose origin is a bare repository beside it, standing in for the public one."""
        self.target, self.remote = self.out.parent / 'checkout', self.out.parent / 'remote.git'
        subprocess.run(['git', 'init', '-q', '--bare', str(self.remote)], check=True)
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(self.target)], check=True)
        self.there('remote', 'add', 'origin', str(self.remote))
        # Someone else's identity, which must not reach a public commit.
        self.there('config', 'user.email', 'private' + '@' + 'elsewhere.test')

    def there(self, *args):
        return subprocess.run(['git', *args], cwd=self.target, check=True, capture_output=True, text=True).stdout.strip()

    def test_a_target_gets_exactly_the_export_in_one_commit_by_the_public_address(self):
        self.public_checkout()
        write(self.root, 'publish/root/.gitignore', '*.log\n')
        write(self.root, 'scripts/kept.log', 'an exported file the public .gitignore names')
        self.git('add', '-f', 'scripts/kept.log')
        self.commit()
        status, printed = self.publish()
        self.assertEqual(status, 0, printed)
        self.assertEqual(self.there('ls-files').splitlines(), ['.github/workflows/ci.yml', '.gitignore', 'README.md', 'scripts/kept.log', 'scripts/tool.py'])
        self.assertEqual(self.there('log', '--format=%an|%ae|%cn|%ce'), 'Dan Romero|86492+danromero@users.noreply.github.com|Dan Romero|86492+danromero@users.noreply.github.com')
        self.assertRegex(self.there('log', '--format=%B'), r'^Sync from private [0-9a-f]{7,}$')
        self.assertIn('Nothing was pushed', printed)
        self.assertEqual(subprocess.run(['git', 'branch', '-a'], cwd=self.remote, capture_output=True, text=True).stdout, '')

    def test_the_next_export_removes_what_left_and_an_unchanged_one_commits_nothing(self):
        self.public_checkout()
        self.publish()
        self.assertIn('Nothing new to commit', self.publish()[1])
        self.git('mv', 'scripts/tool.py', 'scripts/renamed.py')
        self.commit()
        write(self.target, '.git/info/exclude', 'built/\n')
        write(self.target, 'built/mine.txt', 'ignored there, so left alone')
        self.assertEqual(self.publish()[0], 0)
        self.assertEqual(self.there('ls-files').splitlines(), ['.github/workflows/ci.yml', 'README.md', 'scripts/renamed.py'])
        self.assertEqual(self.there('rev-list', '--count', 'HEAD'), '2')
        self.assertTrue((self.target / 'built/mine.txt').exists())

    def test_a_finding_or_a_failed_check_commits_nothing(self):
        self.public_checkout()
        status, printed = self.publish(passes=False)
        self.assertEqual((status, len(self.ran)), (1, 1))
        self.assertIn('FAILED', printed)
        write(self.root, 'scripts/tool.py', '# the Quillfeather map')
        self.commit()
        self.assertEqual((self.publish()[0], self.ran), (1, []))
        self.assertEqual(self.there('status', '--porcelain'), '')
        self.assertEqual(self.there('ls-files'), '')

    def test_push_goes_only_to_the_public_repository(self):
        self.public_checkout()
        status, printed = self.publish('--push')
        self.assertEqual((status, self.ran), (2, []))
        self.assertIn('origin is not the public repository', printed)
        with unittest.mock.patch.object(publish_engine, 'PUBLIC_URLS', frozenset({str(self.remote).removesuffix('.git')})):
            status, printed = self.publish('--push')
        self.assertEqual(status, 0, printed)
        self.assertEqual(self.there('ls-remote', 'origin', 'refs/heads/main').split()[0], self.there('rev-parse', 'HEAD'))

    def test_a_target_with_work_of_its_own_or_the_private_repository_is_refused(self):
        self.public_checkout()
        write(self.target, 'mine.txt', 'x')
        self.assertIn('uncommitted', self.publish()[1])
        self.there('add', 'mine.txt')
        self.there('-c', 'user.name=t', 'commit', '-qm', 'A merged pull request')
        status, printed = self.publish()
        self.assertEqual(status, 2)
        self.assertIn('did not make, first "A merged pull request"', printed)
        self.target = self.root
        self.assertIn('private repository', self.publish()[1])
        self.target = self.root / 'scripts'
        self.assertIn('not the top of a Git checkout', self.publish()[1])

    def test_an_export_without_the_private_files_is_refused(self):
        (self.root / 'publish/generic-words.txt').unlink()
        self.assertEqual(self.run_export()[0], 2)

    def test_only_allowed_files_with_the_public_ones_at_the_root(self):
        status, _ = self.run_export()
        self.assertEqual(status, 0)
        self.assertEqual(gate.tree_files(self.out), ['.github/workflows/ci.yml', 'README.md', 'scripts/tool.py'])
        self.assertEqual((self.out / 'README.md').read_text(), 'public readme')

    def test_uncommitted_work_stays_out_even_a_wider_allowlist(self):
        write(self.root, 'scripts/tool.py', 'print(3)')
        write(self.root, 'scripts/new.py', 'print(4)')
        write(self.root, 'publish/public-paths.txt', 'scripts/\npublish/root/\nproperty.toml\n')
        self.run_export()
        self.assertEqual((self.out / 'scripts/tool.py').read_text(), 'print(1)')
        self.assertFalse((self.out / 'scripts/new.py').exists() or (self.out / 'property.toml').exists() or (self.out / 'scripts/secret.py').exists())

    def test_a_private_name_fails_it_without_being_printed(self):
        write(self.root, 'scripts/tool.py', '# the Quillfeather map')
        self.commit()
        status, printed = self.run_export()
        self.assertEqual(status, 1)
        self.assertIn('scripts/tool.py: place name 1', printed)
        self.assertNotIn('Quillfeather', printed)

    def test_a_folder_with_something_in_it_is_left_alone(self):
        write(self.out, 'mine.txt', 'keep')
        status, printed = self.run_export()
        self.assertEqual((status, gate.tree_files(self.out)), (2, ['mine.txt']))
        self.assertIn('not empty', printed)

    def test_it_needs_one_of_dry_run_and_target(self):
        for args in ([], ['--dry-run', '--target', 'x'], ['--dry-run', '--push'], ['--target', 'x', '--no-checks']):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                publish_engine.main(args, root=self.root)


if __name__ == '__main__':
    unittest.main()
