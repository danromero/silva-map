"""Annotate maintained trail segments with plain tenth-mile distance labels."""
from pathlib import Path
import copy
import math
from shapely.geometry import shape
from shapely.ops import transform
from smooth_trails import to_m,to_geo

METERS_PER_MILE=1609.344


def distance_text(length_m):
    tenths=math.floor(length_m/METERS_PER_MILE*10+.5+1e-10)
    return f'{tenths/10:.1f}' if tenths else None


def annotate(core):
    result=copy.deepcopy(core);report=[]
    for f in result['features']:
        if f['properties'].get('category')!='existing' or f['geometry']['type']!='LineString':continue
        line=transform(to_m,shape(f['geometry']));text=distance_text(line.length)
        p=f['properties'];p.update(segment_length_m=line.length,segment_length_miles=line.length/METERS_PER_MILE,
            distance_label_text=text,distance_label_visible=bool(text),distance_label_precision_miles=.1)
        if text:
            p.update(label_role='segment-distance',label_anchor_coordinates=list(transform(to_geo,line.interpolate(.5,normalized=True)).coords[0])[:2])
            p.setdefault('label_direction','top');p.setdefault('label_min_distance_px',3);p.setdefault('label_priority',-10)
        report.append({'id':f['id'],'length_miles':line.length/METERS_PER_MILE,'label':text})
    return result,report


if __name__=='__main__':
    import map_versions as versions
    root=Path(__file__).resolve().parents[1];parent=versions.current()['revision']
    core,report=annotate(versions.read(versions.revision_dir(parent)/'core.geojson'))
    revision=versions.save_revision(core,'Add subtle segment distances in miles, rounded to tenths without suffixes; omit zero-rounded connectors.')
    versions.write(root/'reports/segment-distances.json',{'revision':revision,'parent':parent,'units':'miles','precision':.1,'labeled':sum(bool(r['label']) for r in report),'omitted':sum(not r['label'] for r in report),'segments':report})
    print(revision)
