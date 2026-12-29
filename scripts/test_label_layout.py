from pathlib import Path
import copy
import tempfile
import unittest
from unittest.mock import patch
import sample_pack
import map_versions as versions
import smooth_trails
from label_layout import save_layout,LayoutConflict

class LabelLayoutTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        for name in ('data','scripts','sources/focused','review-map','reports'):(self.root/name).mkdir(parents=True,exist_ok=True)
        (self.root/'scripts/smooth_trails.py').write_text('test algorithm')
        (self.root/'sources/focused/test.kml').write_text('test source')
        for module in (versions,smooth_trails):
            p=patch.object(module,'ROOT',self.root);p.start();self.addCleanup(p.stop)
        self.raw={'type':'FeatureCollection','features':[{'type':'Feature','id':'meadow','properties':{'name':'Meadow','source_id':'meadow','category':'points','disposition':'keep'},'geometry':{'type':'Polygon','coordinates':[[[-92.13,36.78],[-92.129,36.78],[-92.129,36.781],[-92.13,36.781],[-92.13,36.78]]]}}]}
        versions.write(self.root/sample_pack.SEED,self.raw)
        versions.write(self.root/'data/hydro-reference.geojson',{'type':'FeatureCollection','features':[]})
        self.first=versions.save_revision(self.raw,'Baseline');versions.publish(self.first,'Reviewed')
    def test_positions_survive_revision_and_geometry_stays_unchanged(self):
        result=save_layout(self.first,{'meadow':[-92.128,36.7805]},builder=lambda:None)
        core=versions.read(versions.revision_dir(result['revision'])/'core.geojson')
        self.assertEqual(core['features'][0]['geometry'],self.raw['features'][0]['geometry'])
        p=core['features'][0]['properties'];self.assertEqual(p['label_position_coordinates'],[-92.128,36.7805]);self.assertTrue(p['label_pinned'])
        self.assertAlmostEqual(p['label_anchor_coordinates'][0],-92.1295,places=5)
        self.assertEqual(versions.read(versions.revision_dir(result['revision'])/'raw.geojson'),self.raw)
    def test_stale_layout_cannot_overwrite_a_newer_map(self):
        new=save_layout(self.first,{'meadow':[-92.128,36.7805]},builder=lambda:None)
        with self.assertRaises(LayoutConflict):save_layout(self.first,{'meadow':[-92.127,36.7805]},builder=lambda:None)
        self.assertEqual(versions.current()['revision'],new['revision'])
    def test_distance_label_can_be_saved_on_a_trail(self):
        core=copy.deepcopy(self.raw);f=core['features'][0]
        f['geometry']={'type':'LineString','coordinates':[[-92.13,36.78],[-92.129,36.781]]}
        f['properties'].update(category='existing',distance_label_visible=True,distance_label_text='0.1')
        base=versions.save_revision(core,'Trail annotation');versions.publish(base,'Reviewed')
        result=save_layout(base,{'meadow':[-92.128,36.7805]},builder=lambda:None)
        saved=versions.read(versions.revision_dir(result['revision'])/'core.geojson')['features'][0]
        self.assertEqual(saved['properties']['distance_label_text'],'0.1')
        self.assertTrue(saved['properties']['label_pinned'])
    def test_invalid_coordinates_and_feature_ids_are_rejected(self):
        for positions in ({'meadow':[float('nan'),36.78]},{'unknown':[-92.13,36.78]},{'meadow':[300,36.78]}):
            with self.assertRaises(ValueError):save_layout(self.first,positions,builder=lambda:None)
        self.assertEqual(versions.current()['revision'],self.first)

if __name__=='__main__':unittest.main()
