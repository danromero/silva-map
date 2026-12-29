"""Produce a bounded display-only trail layer; never modify recorded geometry."""
from pathlib import Path
import json, math
from shapely.geometry import shape, mapping, Point, LineString
from shapely.ops import transform
from shapely import hausdorff_distance, force_2d
from pyproj import Transformer
import property_config

CONFIG=property_config.load()
#: The pack: every file this reads and writes is in it.
ROOT=CONFIG.pack_root
#: The property's metric CRS ([area] local_crs), in which every script here measures distances and shapes.
LOCAL_CRS=CONFIG.area.local_crs
to_m=Transformer.from_crs('EPSG:4326',LOCAL_CRS,always_xy=True).transform
to_geo=Transformer.from_crs(LOCAL_CRS,'EPSG:4326',always_xy=True).transform

def water_features(root=None):
    """The pack's streams (data/hydro-reference.geojson, from the water module), or none when it has no such file: water is
    off, or not fetched yet, as for a pack `build_property.py init` has just made."""
    path=Path(root or ROOT)/'data/hydro-reference.geojson'
    return json.loads(path.read_text())['features'] if path.exists() else []

def points_of_intersection(g):
    if g.is_empty:return []
    if g.geom_type=='Point':return [g]
    if g.geom_type=='LineString':return [Point(g.coords[0]),Point(g.coords[-1])]
    return [p for part in getattr(g,'geoms',[]) for p in points_of_intersection(part)]

def round_corners(coords,radius):
    if len(coords)<3:return list(coords)
    out=[coords[0]]
    for i in range(1,len(coords)-1):
        a,b,c=coords[i-1],coords[i],coords[i+1]
        left=math.dist(a,b);right=math.dist(b,c)
        if min(left,right)<.05:out.append(b);continue
        # Preserve acute turns rather than clipping a hairpin.
        cosine=((a[0]-b[0])*(c[0]-b[0])+(a[1]-b[1])*(c[1]-b[1]))/(left*right)
        if cosine>math.cos(math.radians(65)):out.append(b);continue
        distance=min(radius,.22*left,.22*right)
        before=(b[0]+(a[0]-b[0])*distance/left,b[1]+(a[1]-b[1])*distance/left)
        after=(b[0]+(c[0]-b[0])*distance/right,b[1]+(c[1]-b[1])*distance/right)
        out.append(before)
        for t in [.25,.5,.75,1]:
            out.append(((1-t)**2*before[0]+2*(1-t)*t*b[0]+t*t*after[0],(1-t)**2*before[1]+2*(1-t)*t*b[1]+t*t*after[1]))
    out.append(coords[-1]);return out

def build_display(source):
    trails=[f for f in source['features'] if f['geometry']['type']=='LineString' and f['properties']['category'] in ('existing','potential')]
    lines=[transform(to_m,force_2d(shape(f['geometry']))) for f in trails]
    landmarks=[transform(to_m,force_2d(shape(f['geometry']))) for f in source['features'] if f['geometry']['type']=='Point']
    # Structure polygons replace place markers, retaining their original anchors.
    landmarks.extend(transform(to_m,Point(f['properties']['source_waypoint_coordinates'][:2])) for f in source['features'] if f['properties'].get('place_role')=='structure' and f['properties'].get('source_waypoint_coordinates'))
    areas=[transform(to_m,force_2d(shape(f['geometry']))) for f in source['features'] if f['geometry']['type']=='Polygon' and f['properties']['category']=='points' and f['properties'].get('place_role') not in ('structure','neighbor field')]
    water=[transform(to_m,shape(f['geometry'])) for f in water_features()]
    output=[];report=[]
    for idx,(f,line) in enumerate(zip(trails,lines)):
        if f['properties'].get('display_smoothing') is False:
            output.append({'type':'Feature','id':f['id'],'properties':{**f['properties'],'geometry_role':'display — smoothing disabled','smoothing_max_shift_m':0},'geometry':{'type':'LineString','coordinates':[list(c[:2]) for c in f['geometry']['coordinates']]}})
            report.append({'id':f['id'],'name':f['properties']['name'],'source_vertices':len(line.coords),'display_vertices':len(line.coords),'protected_vertices':len(line.coords),'maximum_checked_deviation_m':0})
            continue
        coords=list(line.coords); protected={0,len(coords)-1}
        junctions=[]
        for j,other in enumerate(lines):
            if idx==j:continue
            junctions.extend(points_of_intersection(line.intersection(other)))
            junctions.extend(Point(c) for c in [other.coords[0],other.coords[-1]] if line.distance(Point(c))<=5)
        for brook in water:junctions.extend(points_of_intersection(line.intersection(brook)))
        for area in areas:junctions.extend(points_of_intersection(line.intersection(area.boundary)))
        junctions.extend(p for p in landmarks if line.distance(p)<=10)
        # Preserve full source segments around each junction/crossing anchor.
        for p in junctions:
            position=line.project(p);along=0
            for i,(a,b) in enumerate(zip(coords,coords[1:])):
                length=math.dist(a,b)
                if along-4<=position<=along+length+4:protected.update([i,i+1])
                along+=length
        result=[];anchors=sorted(protected)
        for start,end in zip(anchors,anchors[1:]):
            part=LineString(coords[start:end+1])
            simplified=list(part.simplify(1.0,preserve_topology=True).coords)
            radius=3.0
            while True:
                candidate=LineString(round_corners(simplified,radius))
                deviation=float(hausdorff_distance(part,candidate,densify=.25))
                # Preserve line simplicity, and keep the display within 2 meters.
                if deviation<=2.0 and (not part.is_simple or candidate.is_simple):break
                radius*=.5
                if radius<.05:
                    candidate=part;deviation=0;break
            piece=list(candidate.coords);result.extend(piece if not result else piece[1:])
        display=LineString(result)
        # Display rounding must not put trail linework back inside a meadow.
        if any(display.intersection(area.buffer(-.02)).length>.02 for area in areas):
            display=line
            result=list(line.coords)
        max_shift=float(hausdorff_distance(line,display,densify=.25))
        assert max_shift<=2.00001
        assert tuple(display.coords[0])==tuple(line.coords[0]) and tuple(display.coords[-1])==tuple(line.coords[-1])
        geo=mapping(transform(to_geo,display))
        # Exact original geographic endpoints avoid round-trip coordinate noise.
        geo['coordinates']=[list(c) for c in geo['coordinates']]
        geo['coordinates'][0]=f['geometry']['coordinates'][0][:2]
        geo['coordinates'][-1]=f['geometry']['coordinates'][-1][:2]
        output.append({'type':'Feature','id':f['id'],'properties':{**f['properties'],'geometry_role':'display only — lightly smoothed','smoothing_max_shift_m':max_shift},'geometry':geo})
        report.append({'id':f['id'],'name':f['properties']['name'],'source_vertices':len(coords),'display_vertices':len(result),'protected_vertices':len(protected),'maximum_checked_deviation_m':max_shift})
    fc={'type':'FeatureCollection','name':'Existing trails — display geometry','features':output}
    info={'purpose':'Visitor display derived from maintained core geometry; raw recordings remain unchanged.','method':'1 m simplification plus short quadratic corner rounding, reduced as necessary to keep checked deviation <=2 m.','protection':'Original endpoints and line segments near mapped line intersections, other trail endpoints, USGS water intersections and nearby retained waypoints are preserved. Acute hairpins retained.','verification':f'Discrete symmetric Hausdorff distance with segment densification 0.25 in {LOCAL_CRS}; not a positional accuracy estimate.','maximum_checked_deviation_m':max((r['maximum_checked_deviation_m'] for r in report), default=0),'trails':report}
    return fc, info

def main():
    if (ROOT/'data/map-current.json').exists():
        from map_versions import materialize
        materialize()
        return
    source=json.loads((ROOT/CONFIG.paths.seed).read_text())
    fc,info=build_display(source)
    (ROOT/'data/trails-display.geojson').write_text(json.dumps(fc,indent=2))
    (ROOT/'review-map/smoothed.js').write_text('window.SMOOTHED_TRAILS = '+json.dumps(fc)+';\n')
    (ROOT/'reports/smoothing-validation.json').write_text(json.dumps(info,indent=2))
    print(json.dumps({k:v for k,v in info.items() if k!='trails'},indent=2))
if __name__=='__main__':main()
