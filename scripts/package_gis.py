"""Create 10-foot contours and an interoperable, reviewed GeoPackage snapshot."""
from pathlib import Path
from collections import defaultdict
import json, math, sqlite3
import contourpy
import numpy as np
import rasterio
import fiona
from pyproj import Transformer
from shapely.geometry import shape, mapping, LineString
from shapely.ops import transform as transform_geometry

import property_config

CFG=property_config.load()
#: The pack: every file this reads and writes is in it.
ROOT=CFG.pack_root
DEM=CFG.path(CFG.terrain.dem_file)

def dem_name():
    """The DEM as contour notes name it: its USGS project, when property.toml names one."""
    return 'USGS '+(CFG.terrain.dem_project if CFG.terrain.dem_project!='auto' else '3DEP 1 m')+' bare-earth DEM'

def contours():
    with rasterio.open(DEM) as src:
        a=src.read(1,masked=True)[::2,::2]
        xs=src.transform.c+(np.arange(a.shape[1])*2+.5)*src.transform.a
        ys=src.transform.f+(np.arange(a.shape[0])*2+.5)*src.transform.e
        generator=contourpy.contour_generator(x=xs,y=ys,z=a,line_type='Separate')
        project=Transformer.from_crs(src.crs,'EPSG:4326',always_xy=True).transform
        minimum,maximum=float(a.min()),float(a.max()); features=[]
        for ft in range(math.ceil(minimum/0.3048/10)*10,math.floor(maximum/0.3048/10)*10+1,10):
            for i,line in enumerate(generator.lines(ft*.3048)):
                geom=LineString(line).simplify(1.0,preserve_topology=False)
                if geom.length<15:continue
                features.append({'type':'Feature','id':f'{ft}-{i}','properties':{'elevation_ft':ft,'index':ft%50==0,'source':'Derived from '+dem_name(),'derivation':'10 ft interval, 2 m sampled grid, 1 m horizontal simplification'},'geometry':mapping(transform_geometry(project,geom))})
        result={'type':'FeatureCollection','features':features}
        for folder in ('data','review-map'):(ROOT/folder).mkdir(parents=True,exist_ok=True)
        (ROOT/'data/contours-10ft.geojson').write_text(json.dumps(result))
        (ROOT/'review-map/contours.js').write_text('window.CONTOUR_DATA = '+json.dumps(result)+';\n')
        print('CONTOUR_SEGMENTS',len(features))
        return result

def gpkg(contour_data):
    revision=None
    if (ROOT/'data/map-current.json').exists():
        from map_versions import materialize
        revision=materialize()['revision']
        input_path=ROOT/'data/map-cleaned.geojson'
    else:
        input_path=CFG.path(CFG.paths.seed)
    if not input_path.exists():input_path=ROOT/'data/onx-all.geojson'
    data=json.loads(input_path.read_text()); final=CFG.path(CFG.paths.gpkg); output=final.with_name(final.stem+'.build.gpkg')
    output.parent.mkdir(parents=True,exist_ok=True)
    if output.exists():output.unlink()
    groups=defaultdict(list)
    for f in data['features']:groups[(f['properties']['category'],f['geometry']['type'])].append(f)
    fields={'feature_id':'str','source_id':'str','source_ids':'str','name':'str','source_name':'str','surface_status':'str','category':'str','disposition':'str','acquisition':'str','accuracy':'str','source_file':'str','companion_file':'str','color':'str','style':'str','source_notes':'str','review_note':'str','vehicle_access':'str','classification_basis':'str','timestamp_start':'str','timestamp_end':'str','map_revision':'str','geometry_role':'str'}
    def properties(f):
        result={k:f['properties'].get(k) for k in fields}
        result.update(feature_id=f['id'],map_revision=revision,geometry_role=f['properties'].get('geometry_role','maintained core' if revision else 'source'),
                      source_ids=json.dumps(f['properties'].get('source_ids',[f['properties'].get('source_id',f['id'])])))
        for key in ('label_position_coordinates','label_anchor_coordinates','marker_coordinates','species','treatments'):
            if isinstance(result.get(key),list):result[key]=json.dumps(result[key])
        if result['reported_acres'] is not None:
            result['reported_acres'] = float(result['reported_acres'])
        return result
    fields.update(place_role='str',perimeter_basis='str',boundary_smoothing_max_shift_m='float',
                  derivation='str',contributor_source_count='int',show_label='int',
                  boundary_authority='str',boundary_completeness='str',
                  municipality='str',parcel_id='str',parcel_role='str',reference_layer='str',site_kind='str',surface='str',
                  structure_type='str')
    # The forest plan's stands. Species and treatments are JSON lists.
    fields.update(stand_id='str',stand_piece='str',stand_cover='str',plan_acres='float',area_acres='float',mapped_acres='float',
                  current_use_type='str',land_use='str',management_priorities='str',size_class='str',basal_area='float',
                  trees_per_acre='float',stand_summary='str',species='str',treatments='str')
    fields.update(label_position_coordinates='str',label_anchor_coordinates='str',label_pinned='int',
                  render_on_map='int',exclude_from_fit='int',marker_style='str',marker_angle_deg='float',marker_coordinates='str')
    fields.update(segment_length_m='float',segment_length_miles='float',distance_label_text='str',
                  distance_label_visible='int',label_role='str')
    fields.update(site_address='str',reported_acres='float',zoning_code='str',land_use_code='str',
                  building_footprint_count='int',parcel_feature_id='str',municipal_id='str',
                  municipal_detail_source='str')
    # Layers are replaced deterministically by GDAL; source files remain immutable.
    for (cat,geomtype),features in groups.items():
        layer=cat+'_'+{'Point':'points','LineString':'lines','Polygon':'areas',
                       'MultiLineString':'multilines','MultiPolygon':'multiareas'}[geomtype]
        schema={'geometry':geomtype,'properties':fields}
        with fiona.open(output,'w',driver='GPKG',layer=layer,schema=schema,crs='EPSG:4326') as dst:
            for f in features:
                # GIS working layers use 2D coordinates. Original Z is preserved in onx-all.geojson and GPX samples.
                geom=transform_geometry(lambda x,y,z=None:(x,y),shape(f['geometry']))
                assert geom.is_valid and not geom.is_empty
                dst.write({'geometry':mapping(geom),'properties':properties(f)})
    from smooth_trails import water_features
    hydro={'features':water_features(ROOT)}
    with fiona.open(output,'w',driver='GPKG',layer='usgs_water_reference',schema={'geometry':'Unknown','properties':{'name':'str','source':'str','accuracy':'str'}},crs='EPSG:4326') as dst:
        for f in hydro['features']:dst.write({'geometry':f['geometry'],'properties':{'name':f['properties'].get('gnis_name'),'source':'USGS NHD large-scale flowline','accuracy':'Regional reference; field verification needed'}})
    with fiona.open(output,'w',driver='GPKG',layer='terrain_contours_10ft',schema={'geometry':'LineString','properties':{'elevation_ft':'int','index':'int','source':'str'}},crs='EPSG:4326') as dst:
        for f in contour_data['features']:dst.write({'geometry':f['geometry'],'properties':{k:int(v) if k=='index' else v for k,v in f['properties'].items() if k!='derivation'}})
    readback={}
    source_ids=[]
    for layer in fiona.listlayers(output):
        with fiona.open(output,layer=layer) as src:
            readback[layer]={'count':len(src),'crs':str(src.crs),'geometry':src.schema['geometry']}
            if 'feature_id' in src.schema['properties']:source_ids.extend(f['properties']['feature_id'] for f in src)
    assert len(source_ids)==len(data['features']) and set(source_ids)=={f['id'] for f in data['features']}
    with sqlite3.connect(output) as con:assert con.execute('pragma integrity_check').fetchone()[0]=='ok'
    output.replace(final)
    report={'source_data':str(input_path.relative_to(ROOT)),'map_revision':revision,'gpkg_layers':readback,'source_feature_count':len(source_ids),'feature_id_readback_matches':True,'geometry_validity':f'all {len(source_ids)} core geometries valid under Shapely','gpkg_geometry_dimensions':'2D working layers; original elevations remain in source GeoJSON and GPX samples','qgis_application_tested':False}
    (ROOT/'reports').mkdir(exist_ok=True)
    (ROOT/'reports/gis-validation.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))

def contours_reach_terrain(contour_bounds,terrain_bounds,tolerance=10):
    """Whether contours run out to every side of the terrain, within metres. A changed crop moves those sides."""
    return all(abs(a-b)<=tolerance for a,b in zip(contour_bounds,terrain_bounds))

def current_contours():
    path=ROOT/'data/contours-10ft.geojson'
    if not path.exists():return contours()
    document=json.loads(path.read_text())
    with rasterio.open(DEM) as src:
        project=Transformer.from_crs('EPSG:4326',src.crs,always_xy=True).transform;terrain=tuple(src.bounds)
    points=[project(*point[:2]) for feature in document['features'] for point in feature['geometry']['coordinates']]
    extent=(min(x for x,_ in points),min(y for _,y in points),max(x for x,_ in points),max(y for _,y in points))
    if contours_reach_terrain(extent,terrain):return document
    print('CONTOURS_STALE regenerating: they stop short of the terrain, or run past it')
    return contours()

if __name__=='__main__':
    import sys
    # --contours: only the contours, for the terrain module (scripts/modules/terrain.py); the GeoPackage is the gpkg module's.
    if sys.argv[1:]==['--contours']:current_contours()
    else:gpkg(current_contours())
