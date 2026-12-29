"""Trail removal revisions and catalog crossings. All geographic writes are isolated."""
from pathlib import Path
import copy
import tempfile
import unittest
from unittest.mock import patch
import sample_pack
import map_versions as versions
import smooth_trails
import import_publication as publication
from illustrated_model import typed_inputs
from trail_import import ImportConflict, fc


def trail(uid, coords, **properties):
    return {'type':'Feature','id':uid,'properties':{'source_id':uid,'source_ids':[uid],'name':uid,'category':'existing','disposition':'keep',**properties},
            'geometry':{'type':'LineString','coordinates':coords}}


class RemovalTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        for name in ('data','scripts','sources/focused','review-map','reports'):(self.root/name).mkdir(parents=True,exist_ok=True)
        (self.root/'scripts/smooth_trails.py').write_text('test algorithm')
        (self.root/'sources/focused/test.kml').write_text('retained source')
        for module in (versions,smooth_trails):
            p=patch.object(module,'ROOT',self.root);p.start();self.addCleanup(p.stop)
        self.place={'type':'Feature','id':'place','properties':{'name':'Owner place','source_id':'place','category':'points','disposition':'keep',
                    'label_position_coordinates':[-92.1298,36.7803],'label_pinned':True},'geometry':{'type':'Point','coordinates':[-92.1298,36.7802]}}
        self.raw=fc([trail('west',[[-92.13,36.78],[-92.129,36.78]]),trail('east',[[-92.129,36.78],[-92.128,36.78]]),self.place])
        versions.write(self.root/sample_pack.SEED,self.raw)
        versions.write(self.root/'data/hydro-reference.geojson',fc([]))
        self.base=versions.save_revision(self.raw,'Baseline');versions.publish(self.base,'Reviewed')

    def remove(self,*ids,base=None):
        return publication.remove_trails({'base_revision':base or versions.current()['revision'],'feature_ids':list(ids)})

    def snapshot(self,revision,name='core.geojson'):
        return {f['id']:f for f in versions.read(versions.revision_dir(revision)/name)['features']}

    def test_removal_publishes_revision_and_preserves_everything_else(self):
        result=self.remove('east')
        self.assertEqual(versions.current()['revision'],result['revision'])
        for name in ('core.geojson','display.geojson'):
            self.assertEqual(set(self.snapshot(result['revision'],name)),{'west','place'})
        self.assertEqual(self.snapshot(result['revision'])['place'],self.place)
        self.assertEqual(self.snapshot(result['revision'])['west']['geometry'],self.raw['features'][0]['geometry'])
        # The archive and the raw recording both keep the removed trail.
        self.assertIn('east',self.snapshot(self.base))
        self.assertIn('east',self.snapshot(result['revision'],'raw.geojson'))
        self.assertEqual(versions.load_revision(result['revision'])['removed_ids'],['east'])
        self.assertEqual(result['removed_names'],['east'])

    def test_undo_restores_the_previous_revision_once(self):
        result=self.remove('east');latest=publication.last_import()
        self.assertEqual(latest['kind'],'removal');self.assertTrue(latest['can_undo'])
        publication.undo_import({'job_id':latest['id'],'base_revision':result['revision']},background=True)
        self.assertEqual(versions.current()['revision'],self.base)
        self.assertFalse(publication.last_import()['can_undo'])

    def test_rejected_requests_leave_the_map_unchanged(self):
        count=len(list((self.root/'data/map-versions').glob('v*')))
        with self.assertRaises(ImportConflict):self.remove('east',base='v9999')
        for ids in ([],['missing'],['place'],['west','east']):
            with self.assertRaises(ValueError):self.remove(*ids)
        self.assertEqual(versions.current()['revision'],self.base)
        self.assertEqual(len(list((self.root/'data/map-versions').glob('v*'))),count)


class CatalogCrossingTests(unittest.TestCase):
    crossing=[-92.129,36.78]
    catalog={'derived_features':[{'id':'crossing','feature_type':'crossing','name':'Crossing','provenance':'test','coordinates':crossing,
             'anchor':{'feature_id':'gone-a','endpoint':'end','shared_with':{'feature_id':'gone-b','endpoint':'start'}}}]}

    def typed(self,features,catalog=None):
        data=fc(features);return typed_inputs(data,copy.deepcopy(data),catalog or self.catalog)[0]['features']

    def test_crossing_survives_a_split_that_retires_its_anchors(self):
        features=self.typed([trail('a/1',[[-92.13,36.78],self.crossing]),trail('b/1',[self.crossing,[-92.128,36.78]])])
        self.assertEqual(next(f for f in features if f['id']=='crossing')['geometry']['coordinates'],self.crossing)

    def test_crossing_survives_a_merge_that_runs_a_trail_through_it(self):
        features=self.typed([trail('merged',[[-92.13,36.78],self.crossing,[-92.128,36.78]])])
        self.assertEqual(next(f for f in features if f['id']=='crossing')['geometry']['coordinates'],self.crossing)

    def test_crossing_is_dropped_when_no_trail_reaches_it(self):
        features=self.typed([trail('elsewhere',[[-92.13,36.79],[-92.128,36.79]])])
        self.assertNotIn('crossing',{f['id'] for f in features})

    def test_a_catalog_entry_without_coordinates_still_fails_loudly(self):
        spec={k:v for k,v in self.catalog['derived_features'][0].items() if k!='coordinates'}
        with self.assertRaisesRegex(ValueError,'Unresolved catalog endpoint'):
            self.typed([trail('elsewhere',[[-92.13,36.79],[-92.128,36.79]])],{'derived_features':[spec]})


if __name__=='__main__':unittest.main()
