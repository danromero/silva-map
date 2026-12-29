"""The app reuses illustration geography/style while preserving maintained data."""
from pathlib import Path
import json
import re
import unittest
import sample_pack

ROOT=Path(__file__).resolve().parents[1]


class IOSMapStyleTests(unittest.TestCase):
    def test_earlier_names_each_once_and_not_the_name_now(self):
        # cloud/test/trails.test.ts checks the Worker's earlierNames against the same rule.
        from build_ios_map import earlier_names
        self.assertEqual(earlier_names({'name':'Marten Path','previous_name':'Creek trails · 01','former_species_name':' ',
                                        'merged_old_names':['Foxglove Path','Marten Path','Creek trails · 01']}),['Creek trails · 01','Foxglove Path'])
        self.assertEqual(earlier_names({'name':'Bison Way'}),[])


class NativeMapPackageTests(unittest.TestCase):
    def test_a_stream_stops_at_a_ponds_shore(self):
        from shapely.geometry import box
        from build_ios_map import off_ponds
        line=lambda ftype,*points:{'type':'Feature','properties':{'ftype':ftype},'geometry':{'type':'LineString','coordinates':points}}
        through,stream,under=line(558,[0,0],[10,0]),line(460,[0,0],[10,0]),line(558,[4,0],[6,0])
        kept=off_ponds([through,stream,under],[box(3,-1,7,1)])
        self.assertEqual([f['geometry']['type'] for f in kept],['MultiLineString','LineString'])
        self.assertEqual(kept[0]['geometry']['coordinates'],[[[0,0],[3,0]],[[7,0],[10,0]]])
        self.assertIs(kept[1],stream)
        self.assertEqual(off_ponds([through],[]),[through])

    def test_rounding_keeps_the_site_exact(self):
        import tempfile
        from build_ios_map import round_package
        with tempfile.TemporaryDirectory() as folder:
            native=Path(folder)
            (native/'layout.json').write_text(json.dumps({'site':{'center_lat':12.3456789012},'terrain':[1.23456789]}))
            (native/'names.json').write_text('{}')
            round_package(native)
            layout=json.loads((native/'layout.json').read_text())
        self.assertEqual(layout['site']['center_lat'],12.3456789012)
        self.assertEqual(layout['terrain'],[1.234568])


class OverlayTests(unittest.TestCase):
    """Layers the hosted map and the phone both switch from layout.json's list, drawn by the package's own style."""

    def test_feature_notes_are_checked_and_optional(self):
        import dataclasses, tempfile
        import property_config
        from build_ios_map import feature_notes, noted
        cfg=property_config.load()
        with tempfile.TemporaryDirectory() as folder:
            pack=dataclasses.replace(cfg,pack_root=Path(folder))
            self.assertEqual(feature_notes(pack),{},'A pack without the file has no notes')
            file=Path(folder)/cfg.features.notes
            file.parent.mkdir()
            for bad in ('[]','{"A":"words"}','{"A":{}}','{"A":{"wher":"by the oak"}}','{"A":{"note":3}}'):
                file.write_text(bad)
                with self.assertRaises(property_config.ConfigError,msg=bad):feature_notes(pack)
            file.write_text('{"A":{"where":"by the oak"}}')
            notes=feature_notes(pack)
        feature=lambda **p:{'type':'Feature','geometry':None,'properties':p}
        collection={'type':'FeatureCollection','features':[feature(id='A',kind='crossing'),feature(kind='trail')]}
        self.assertEqual([f['properties'] for f in noted(collection,notes)['features']],[{'id':'A','kind':'crossing','where':'by the oak'},{'kind':'trail'}])


class MapFormatTests(unittest.TestCase):
    def test_the_service_serves_the_format_this_build_reads(self):
        served=re.search(r'export const MAP_FORMAT = (\d+);',(ROOT/'cloud/src/map-manifest.ts').read_text())
        readable=re.search(r'static let readableFormat = (\d+)',(ROOT/'ios/Silva/MapStore.swift').read_text())
        self.assertEqual(int(served[1]),int(readable[1]),'Raise both together. Phones on older builds then keep their map until updated.')


class DrawnKindTests(unittest.TestCase):
    """The package stops on a kind of feature it doesn't draw, so a new one can't vanish as v0041's wetlands did."""
    @classmethod
    def setUpClass(cls):
        import sys
        sys.path.insert(0,str(ROOT/'scripts'))
        import build_ios_map,drawn_kinds
        cls.build,cls.kinds=build_ios_map,drawn_kinds
        cls.catalog=json.loads((sample_pack.ROOT/'data/map-catalog.json').read_text())

    def feature(self,**properties):
        return {'id':'x','properties':properties,'geometry':{'type':'Polygon','coordinates':[]}}

    def refuse(self,features):
        self.kinds.refuse_unhandled(features,self.catalog,self.build.DRAWS,self.build.LEAVES_OUT,'The phone package')

    def test_a_new_reference_layer_stops_the_build(self):
        with self.assertRaisesRegex(SystemExit,'phone package doesn.t draw 1 reference:bogs'):
            self.refuse([self.feature(feature_type='reference',reference_layer='bogs')])

    def test_hidden_features_and_kinds_left_out_on_purpose_do_not(self):
        self.refuse([self.feature(feature_type='reference',reference_layer='bogs',render_on_map=False),
                     self.feature(feature_type='reference',reference_layer='bogs',disposition='exclude'),
                     self.feature(feature_type='reference',reference_layer='wetlands')])


class LabelStyleTests(unittest.TestCase):
    """A small property names its places on the opening view; a larger one keeps the overview margin."""

    def test_overview_margin_by_property_size(self):
        import build_ios_map
        labels={'size':11,'overview_margin':0.35}
        small=[-92.1428,36.7487,-92.1328,36.7567]   # about 900 m across
        large=[-105.3000,40.0000,-105.2830,40.0100]   # about 1.4 km across
        self.assertEqual(build_ios_map.label_style(labels,small),{'size':11,'overview_margin':0})
        self.assertEqual(build_ios_map.label_style(labels,large),labels)
        self.assertEqual(labels['overview_margin'],0.35)


if __name__=='__main__':unittest.main()
