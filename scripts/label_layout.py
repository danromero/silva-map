"""Persist geographic label positions in an immutable map revision."""
from pathlib import Path
import math
import subprocess
import sys
from shapely.geometry import shape
from shapely.ops import transform
from smooth_trails import to_m,to_geo
import map_versions as versions
ROOT=Path(__file__).resolve().parents[1]

class LayoutConflict(ValueError):pass

def anchor_coordinates(feature):
    geometry=shape(feature['geometry'])
    if geometry.geom_type=='Point':return list(geometry.coords[0])[:2]
    projected=transform(to_m,geometry);center=projected.centroid
    if geometry.geom_type=='LineString':center=projected.interpolate(.5,normalized=True)
    elif not projected.covers(center):center=projected.representative_point()
    return list(transform(to_geo,center).coords[0])[:2]

def place_labels(core,positions):
    """Pin each label in `core` where it was put. Returns the features by ID. The hosted map's Worker ports this for trails
    (cloud/src/trail-edits.ts), and scripts/test_trail_edit_parity.py keeps the two in step."""
    if not isinstance(positions,dict) or not positions or len(positions)>200:raise ValueError('Expected label positions keyed by feature ID.')
    by_id={f['id']:f for f in core['features']}
    for uid,coords in positions.items():
        f=by_id.get(uid)
        if not f or f['properties'].get('render_on_map') is False or not (f['properties'].get('category')=='points' or (f['properties'].get('category')=='existing' and f['properties'].get('distance_label_visible'))):raise ValueError('A label refers to a feature that is not displayed.')
        if not isinstance(coords,list) or len(coords)!=2 or not all(type(v) in (int,float) and math.isfinite(v) for v in coords):raise ValueError('Label coordinates must be finite longitude and latitude.')
        if not (-180<=coords[0]<=180 and -85<=coords[1]<=85):raise ValueError('Label coordinates are outside the map coordinate range.')
        f['properties'].update(label_position_coordinates=coords,label_anchor_coordinates=anchor_coordinates(f),label_pinned=True,label_leader=True)
    return by_id

@versions.locked
def save_layout(base_revision,positions,builder=None,background=False):
    if versions.current()['revision']!=base_revision:
        raise LayoutConflict('The map changed. Reload to save your label positions; your draft is retained.')
    core=versions.read(versions.revision_dir(base_revision)/'core.geojson');by_id=place_labels(core,positions)
    revision=versions.save_revision(core,'Save manually placed labels: '+', '.join(by_id[uid]['properties']['name'] for uid in positions))
    if versions.current()['revision']!=base_revision:raise LayoutConflict('The map changed while saving. Reload; your label draft is retained.')
    versions.publish(revision,'Label positions saved from the local map editor',materialize_outputs=not background,queue=background)
    warning='Labels saved. Exports are building.' if background else None
    try:
        if builder:builder()
        elif not background:
            for script in ('rebuild_map.py','export_pdf.py'):subprocess.run([sys.executable,str(ROOT/'scripts'/script)],check=True,capture_output=True,text=True)
    except (OSError,subprocess.CalledProcessError):warning='Labels saved. A map or PDF output could not refresh; rebuild the outputs to retry.'
    return {'revision':revision,'labels':{uid:{k:by_id[uid]['properties'][k] for k in ('label_position_coordinates','label_anchor_coordinates','label_pinned','label_leader')} for uid in positions},'warning':warning}
