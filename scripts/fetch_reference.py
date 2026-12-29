"""Download documented USGS reference data around the property: property.toml's [area] bbox, with a small margin."""
from datetime import date
from pathlib import Path
import urllib.parse, json, sys
from shapely.geometry import shape, mapping, box
import property_config
import usgs_3dep
CONFIG=property_config.load()
#: The pack: every file this reads and writes is in it.
ROOT=CONFIG.pack_root
CROP=CONFIG.area.bbox
BBOX=','.join(str(round(v,3)) for v in (CROP[0]-.002,CROP[1]-.0015,CROP[2]+.002,CROP[3]+.0015))
def get(base,params):
    url=base+'?'+urllib.parse.urlencode(params)
    # Asked again while USGS is busy: a 504, or an "error" sent as a success.
    data=usgs_3dep._get_json(url,complete=lambda answer:'error' not in answer)
    if 'error' in data:raise RuntimeError(data['error'])
    return data
def apply_corrections(hydro):
    """Local corrections to NHD flowlines, by permanent identifier, from data/hydro-corrections.geojson. Idempotent."""
    path=ROOT/'data/hydro-corrections.geojson'
    if not path.exists():return hydro
    fixes={str(f['properties']['permanent_identifier']):f for f in json.loads(path.read_text())['features']}
    for f in hydro['features']:
        fix=fixes.get(str(f['properties'].get('permanent_identifier')))
        if fix:
            f['geometry']=fix['geometry'];f['properties'].update({k:v for k,v in fix['properties'].items() if k!='permanent_identifier'})
    return hydro
def write(hydro):
    hydro=apply_corrections(hydro)
    for folder in ('data','review-map'):(ROOT/folder).mkdir(parents=True,exist_ok=True)
    (ROOT/'data/hydro-reference.geojson').write_text(json.dumps(hydro,indent=2))
    (ROOT/'review-map/hydro.js').write_text('window.HYDRO_DATA = '+json.dumps(hydro)+';\n')
def main():
    if '--apply-corrections' in sys.argv:
        write(json.loads((ROOT/'data/hydro-reference.geojson').read_text()));print('Applied hydro corrections.');return
    base='https://hydro.nationalmap.gov/arcgis/rest/services/nhd/MapServer/6/query'
    hydro=get(base,{'where':'1=1','geometry':BBOX,'geometryType':'esriGeometryEnvelope','inSR':4326,'spatialRel':'esriSpatialRelIntersects','outFields':'*','outSR':4326,'returnGeometry':'true','f':'geojson'})
    assert not hydro.get('exceededTransferLimit'), 'Hydrography query requires pagination'
    (ROOT/'data').mkdir(parents=True,exist_ok=True)
    (ROOT/'data/hydro-usgs.geojson').write_text(json.dumps(hydro))
    cropped=[]
    for f in hydro['features']:
        geom=shape(f['geometry']).intersection(box(*CROP))
        if geom.is_empty:continue
        f['geometry']=mapping(geom)
        f['properties'].update(source='USGS NHD large-scale flowline',source_url=base.removesuffix('/query'),accuracy='Regional reference; not field surveyed',retrieved=date.today().isoformat())
        cropped.append(f)
    hydro['features']=cropped
    write(hydro)
    catalog=get('https://tnmaccess.nationalmap.gov/api/v1/products',{'datasets':'Digital Elevation Model (DEM) 1 meter','bbox':BBOX,'max':30,'outputFormat':'JSON'})
    assert catalog.get('total',0)<=len(catalog.get('items',[])), 'DEM catalog requires pagination'
    (ROOT/'reports').mkdir(exist_ok=True)
    (ROOT/'reports/dem_products-catalog.json').write_text(json.dumps(catalog,indent=2))
    print('Saved',len(cropped),'flowlines and',len(catalog['items']),'terrain catalog entries.')
if __name__=='__main__':main()
