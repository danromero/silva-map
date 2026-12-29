"""Exercise draft isolation, rollback, integrity and corrected junction smoothing."""
import copy
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from shapely.geometry import shape, Point
import sample_pack
import map_versions as versions
import smooth_trails


def feature(uid, coordinates):
    return {'type': 'Feature', 'id': uid,
            'properties': {'source_id': uid, 'name': uid, 'category': 'existing', 'disposition': 'keep'},
            'geometry': {'type': 'LineString', 'coordinates': coordinates}}


class VersionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for path in ('data', 'scripts', 'sources/focused', 'review-map', 'reports'):
            (self.root / path).mkdir(parents=True, exist_ok=True)
        (self.root / 'scripts/smooth_trails.py').write_text('test algorithm identity')
        (self.root / 'sources/focused/test.kml').write_text('retained source')
        self.raw = {'type': 'FeatureCollection', 'features': [
            feature('main', [[-92.13, 36.78], [-92.1298, 36.78], [-92.1296, 36.78]]),
            feature('branch', [[-92.1298, 36.7802], [-92.1298, 36.78001]])]}
        versions.write(self.root / sample_pack.SEED, self.raw)
        versions.write(self.root / 'data/hydro-reference.geojson', {'type': 'FeatureCollection', 'features': []})
        for module in (versions, smooth_trails):
            p = patch.object(module, 'ROOT', self.root)
            p.start()
            self.addCleanup(p.stop)

    def test_draft_publish_rollback_and_raw_retention(self):
        first = versions.save_revision(self.raw, 'Baseline')
        versions.publish(first, 'Baseline review')
        checksum = versions.digest(versions.revision_dir(first) / 'core.geojson')
        cleaned = copy.deepcopy(self.raw)
        cleaned['features'][1]['geometry']['coordinates'][-1] = [-92.1298, 36.78]
        second = versions.save_revision(cleaned, 'Connect branch junction')
        self.assertEqual(versions.current()['revision'], first)
        self.assertEqual(versions.read(self.root / 'data/map-cleaned.geojson'), self.raw)
        versions.publish(second, 'Reviewed junction')
        self.assertEqual(versions.read(self.root / 'data/map-cleaned.geojson'), cleaned)
        display = versions.read(self.root / 'data/map-display.geojson')
        main, branch = [shape(f['geometry']) for f in display['features']]
        self.assertLess(main.distance(Point(branch.coords[-1])), 1e-12)
        self.assertEqual(versions.read(versions.revision_dir(second) / 'raw.geojson'), self.raw)
        versions.publish(first, 'Roll back test')
        self.assertEqual(versions.read(self.root / 'data/map-cleaned.geojson'), self.raw)
        self.assertEqual(versions.digest(versions.revision_dir(first) / 'core.geojson'), checksum)
        self.assertEqual(len(versions.read(self.root / 'data/map-publications.json')), 3)

    def test_publish_refuses_a_draft_saved_before_the_current_map(self):
        # The November 10 audit: a draft saved before one of Dan's hosted edits would undo it when published.
        first = versions.save_revision(self.raw, 'Baseline')
        versions.publish(first, 'Baseline review')
        cleaned = copy.deepcopy(self.raw)
        cleaned['features'][1]['geometry']['coordinates'][-1] = [-92.1298, 36.78]
        stale = versions.save_revision(cleaned, 'Draft from the baseline')
        hosted = versions.save_revision(self.raw, 'A hosted edit, also from the baseline')
        versions.publish(hosted, 'Published from the hosted map')
        with self.assertRaisesRegex(ValueError, f'{stale} was saved from {first}, but {hosted} is published now'):
            versions.publish(stale, 'Would drop the hosted edit')
        self.assertEqual(versions.current()['revision'], hosted)
        self.assertEqual(len(versions.read(self.root / 'data/map-publications.json')), 2)
        versions.publish(first, 'Rolling back to a map published before is still allowed')
        self.assertEqual(versions.current()['revision'], first)
        versions.publish(stale, 'Its parent is current again')
        self.assertEqual(versions.current()['revision'], stale)

    def test_save_refuses_a_revision_number_github_already_has(self):
        def git(cwd, *args):
            subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args], cwd=cwd, check=True, capture_output=True)
        remote, other = self.root / 'remote.git', self.root.parent / (self.root.name + '-other')
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        git(self.root, 'init', '-q', '--bare', '-b', 'main', str(remote))
        git(self.root.parent, 'clone', '-q', str(remote), str(other))
        git(other, 'checkout', '-q', '-b', 'main')
        (other / 'data/map-versions/v0001').mkdir(parents=True)
        (other / 'data/map-versions/v0001/manifest.json').write_text('{}')
        git(other, 'add', '.')
        git(other, 'commit', '-qm', 'Saved on the other machine')
        git(other, 'push', '-q', 'origin', 'main')
        git(self.root, 'init', '-q', '-b', 'main')
        git(self.root, 'remote', 'add', 'origin', str(remote))
        with self.assertRaisesRegex(ValueError, 'GitHub already has map revision v0001'):
            versions.save_revision(self.raw, 'Would reuse v0001')
        self.assertFalse((self.root / 'data/map-versions/v0001').exists())
        git(self.root, 'remote', 'set-url', 'origin', str(self.root / 'missing.git'))
        git(self.root, 'update-ref', '-d', 'refs/remotes/origin/main')
        self.assertEqual(versions.save_revision(self.raw, 'Offline save still works'), 'v0001')

    def test_tampering_is_rejected(self):
        revision = versions.save_revision(self.raw, 'Baseline')
        path = versions.revision_dir(revision) / 'core.geojson'
        path.write_text(path.read_text() + ' ')
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            versions.publish(revision, 'Must fail')
        self.assertIsNone(versions.current())

    def test_new_sources_are_hashed_with_explicit_raw_import(self):
        source = self.root / 'sources/municipal-parcels/parcels.json'
        source.parent.mkdir()
        source.write_text('retained municipal vectors')
        revision = versions.save_revision(self.raw, 'Adopt new municipal source', raw=self.raw)
        manifest = versions.load_revision(revision)
        self.assertEqual(manifest['source_files']['sources/municipal-parcels/parcels.json'], versions.digest(source))

    def test_boundary_reference_retained_without_trail_smoothing(self):
        raw = copy.deepcopy(self.raw)
        boundary = feature('boundary', [[-92.13,36.78],[-92.1299,36.7801],[-92.1298,36.78]])
        boundary['properties'].update(category='boundary', disposition='review', boundary_authority='unverified')
        raw['features'].append(boundary)
        revision = versions.save_revision(raw, 'Retain partial boundary reference', raw=raw)
        versions.publish(revision, 'Reviewed source geometry')
        display = versions.read(self.root / 'data/map-display.geojson')
        self.assertEqual(display['features'][-1], boundary)
        trails = versions.read(self.root / 'data/trails-display.geojson')
        self.assertNotIn('boundary', {f['id'] for f in trails['features']})
        before, _ = smooth_trails.build_display(self.raw)
        self.assertEqual(trails['features'], before['features'])
        self.assertEqual(versions.read(versions.revision_dir(revision) / 'raw.geojson'), raw)

    def test_invalid_features_and_unknown_provenance_are_rejected(self):
        duplicate = copy.deepcopy(self.raw)
        duplicate['features'].append(copy.deepcopy(duplicate['features'][0]))
        with self.assertRaisesRegex(ValueError, 'unique'):
            versions.save_revision(duplicate, 'Invalid duplicate')
        unknown = copy.deepcopy(self.raw)
        unknown['features'][0]['properties']['source_id'] = 'missing'
        with self.assertRaisesRegex(ValueError, 'source_ids'):
            versions.save_revision(unknown, 'Invalid provenance')

    def test_property_polygon_does_not_disable_trail_smoothing(self):
        source = copy.deepcopy(self.raw)
        source['features'] = source['features'][:1]
        source['features'][0]['geometry']['coordinates'][1][1] += .00001
        expected, report = smooth_trails.build_display(source)
        boundary = {'type':'Feature', 'id':'property',
                    'properties':{'name':'Property', 'category':'boundary', 'disposition':'review'},
                    'geometry':{'type':'Polygon', 'coordinates':[[[-92.14,36.77],[-92.12,36.77],[-92.12,36.79],[-92.14,36.79],[-92.14,36.77]]]}}
        source['features'].append(boundary)
        actual, actual_report = smooth_trails.build_display(source)
        self.assertEqual(actual, expected)
        self.assertEqual(actual_report, report)
        self.assertGreater(report['maximum_checked_deviation_m'], .01)

    def test_structure_replacement_keeps_waypoint_smoothing_anchor(self):
        source = copy.deepcopy(self.raw)
        waypoint = {'type':'Feature', 'id':'house',
                    'properties':{'name':'House', 'category':'points', 'disposition':'keep'},
                    'geometry':{'type':'Point', 'coordinates':[-92.1298,36.78]}}
        source['features'].append(waypoint)
        expected, expected_report = smooth_trails.build_display(source)
        waypoint['properties'].update(place_role='structure', source_waypoint_coordinates=waypoint['geometry']['coordinates'])
        waypoint['geometry'] = {'type':'Polygon', 'coordinates':[[[-92.131,36.779],[-92.129,36.779],[-92.129,36.781],[-92.131,36.781],[-92.131,36.779]]]}
        actual, actual_report = smooth_trails.build_display(source)
        self.assertEqual(actual, expected)
        self.assertEqual(actual_report, expected_report)

    def test_structure_sources_are_hashed_in_explicit_raw_revision(self):
        directory = self.root / 'sources/structures'
        directory.mkdir()
        path = directory / 'structure.kml'
        path.write_text('owner structure source')
        revision = versions.save_revision(self.raw, 'Add structure sources', raw=self.raw)
        manifest = versions.load_revision(revision)
        self.assertEqual(manifest['source_files']['sources/structures/structure.kml'], versions.digest(path))

    def crossing(self, coordinates, **properties):
        return {'type': 'Feature', 'id': 'crossing',
                'properties': {'source_id': 'main', 'name': 'Crossing', 'category': 'points', 'disposition': 'keep',
                               'marker_style': 'crossing-bars', **properties},
                'geometry': {'type': 'Point', 'coordinates': coordinates}}

    def on_trail_m(self, trail, coordinates):
        project = lambda geometry: smooth_trails.transform(smooth_trails.to_m, geometry)
        return project(shape(trail['geometry'])).distance(project(Point(coordinates[:2])))

    def test_save_moves_a_crossing_onto_its_trail_and_keeps_owner_label_data(self):
        old, pinned = [-92.1299, 36.78002], [-92.12, 36.79]
        core = copy.deepcopy(self.raw)
        core['features'].append(self.crossing(old, label_anchor_coordinates=old, label_position_coordinates=pinned, label_pinned=True))
        directory = versions.revision_dir(versions.save_revision(core, 'Snap'))
        saved = versions.read(directory / 'core.geojson')
        by_id = {f['id']: f for f in saved['features']}
        moved = by_id['crossing']
        self.assertLess(self.on_trail_m(by_id['main'], moved['geometry']['coordinates']), .001)
        self.assertEqual(moved['properties']['snapped_from_coordinates'], old)
        self.assertEqual(moved['properties']['label_anchor_coordinates'], moved['geometry']['coordinates'][:2])
        self.assertEqual(moved['properties']['label_position_coordinates'], pinned)
        self.assertTrue(moved['properties']['label_pinned'])
        self.assertEqual(by_id['main'], next(f for f in core['features'] if f['id'] == 'main'), 'Trails do not move')
        self.assertEqual([s['action'] for s in versions.read(directory / 'manifest.json')['crossing_snaps']], ['snapped'])
        self.assertEqual(core['features'][-1]['geometry']['coordinates'], old, 'The caller keeps its input')
        trails = {f['id']: f for f in versions.read(directory / 'display.geojson')['features']}
        self.assertLess(self.on_trail_m(trails['main'], moved['geometry']['coordinates']), .001, 'Also on the drawn trail')

    def test_snap_prefers_a_nearby_vertex_and_a_second_save_changes_nothing(self):
        core = copy.deepcopy(self.raw)
        core['features'].append(self.crossing([-92.129602, 36.78001]))
        snapped, report = versions.snap_crossings(core)
        moved = snapped['features'][-1]
        self.assertEqual(moved['geometry']['coordinates'], [-92.1296, 36.78])
        self.assertEqual(len(report), 1)
        self.assertEqual(versions.snap_crossings(snapped), (snapped, []))

    def test_snap_keeps_a_far_crossing_for_review_and_ignores_hidden_trails(self):
        core = copy.deepcopy(self.raw)
        far = [-92.1298, 36.79]
        core['features'].append(self.crossing(far))
        snapped, report = versions.snap_crossings(core)
        self.assertEqual(snapped['features'][-1]['geometry']['coordinates'], far)
        self.assertEqual(report[0]['action'], 'needs review')
        near = copy.deepcopy(self.raw)
        near['features'][0]['properties']['render_on_map'] = False
        near['features'][1]['properties']['render_on_map'] = False
        near['features'].append(self.crossing([-92.1298, 36.78001]))
        self.assertEqual(versions.snap_crossings(near)[1][0]['action'], 'needs review')


if __name__ == '__main__':
    unittest.main()
