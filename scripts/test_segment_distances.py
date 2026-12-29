import unittest
import sample_pack  # noqa: F401
from shapely.geometry import LineString,Point
from shapely.ops import transform
from segment_distances import distance_text,METERS_PER_MILE,annotate
from label_layout import anchor_coordinates
from smooth_trails import to_m

class SegmentDistanceTests(unittest.TestCase):
    def test_rounding_and_no_zero_or_unit_suffix(self):
        for miles,expected in [(0.01,None),(.049,None),(.05,'0.1'),(.099,'0.1'),(.15,'0.2'),(1.,'1.0')]:
            self.assertEqual(distance_text(miles*METERS_PER_MILE),expected)
    def test_line_anchor_is_halfway_along_route(self):
        f={'geometry':{'type':'LineString','coordinates':[[-92.13,36.78],[-92.13,36.781],[-92.129,36.781]]}}
        line=transform(to_m,LineString(f['geometry']['coordinates']));anchor=transform(to_m,Point(anchor_coordinates(f)))
        self.assertLess(anchor.distance(line.interpolate(.5,normalized=True)),.001)
    def test_annotation_keeps_geometry_and_existing_saved_positions(self):
        f={'type':'Feature','id':'route','geometry':{'type':'LineString','coordinates':[[-92.13,36.78],[-92.125,36.78]]},'properties':{'category':'existing','label_position_coordinates':[-92.127,36.7801]}}
        core={'type':'FeatureCollection','features':[f]};result,report=annotate(core)
        self.assertEqual(result['features'][0]['geometry'],f['geometry'])
        self.assertEqual(result['features'][0]['properties']['label_position_coordinates'],[-92.127,36.7801])
        self.assertRegex(result['features'][0]['properties']['distance_label_text'],r'^\d+\.\d$')

if __name__=='__main__':unittest.main()
