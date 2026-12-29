"""Made-up trails and GPX files for the trail tests, and a working copy of this repository for the desktop map's browser checks."""
from pathlib import Path
import os
import shutil

PROJECT = Path(__file__).resolve().parents[1]


def feature(uid, coords):
    return {'type':'Feature','id':uid,'properties':{'source_id':uid,'source_ids':[uid],'name':uid,
            'category':'existing','disposition':'keep'},'geometry':{'type':'LineString','coordinates':coords}}


def gpx(coords, name='New branch', segments=None, metadata=''):
    groups = segments or [coords]
    return ('<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>'+name+'</name><desc>'+metadata+'</desc>'+''.join('<trkseg>'+''.join(f'<trkpt lat="{y}" lon="{x}"><ele>125</ele></trkpt>' for x,y in part)+'</trkseg>' for part in groups)+'</trk></gpx>').encode()


def copy_project(target):
    """Small working project for real browser/publication QA, without personal state."""
    for directory in ('scripts','review-map','styles'):
        shutil.copytree(PROJECT/directory, target/directory,ignore=shutil.ignore_patterns('__pycache__'))
    # The property's settings, which every script reads from the project root.
    shutil.copy2(PROJECT/'property.toml',target/'property.toml')
    # And its private modules, which those settings turn on by name.
    if (PROJECT/'modules').exists():shutil.copytree(PROJECT/'modules',target/'modules',ignore=shutil.ignore_patterns('__pycache__'))
    (target/'data').mkdir();(target/'reports').mkdir();(target/'sources').mkdir()
    shutil.copytree(PROJECT/'data/map-versions', target/'data/map-versions')
    for p in (PROJECT/'data').iterdir():
        if p.is_file() and not p.name.startswith('.') and p.name!='saved-routes.json':
            if p.suffix=='.tif':os.link(p,target/'data'/p.name)
            else:shutil.copy2(p,target/'data'/p.name)
    shutil.copy2(PROJECT/'reports/terrain-inventory.json',target/'reports/terrain-inventory.json')
    # The phone package carries the tractor trail study, as the publisher's stage does.
    (target/'reports/tractor-routes').mkdir()
    shutil.copy2(PROJECT/'reports/tractor-routes/web.geojson',target/'reports/tractor-routes/web.geojson')
    (target/'ios/HomeMap').mkdir(parents=True)
    # And the 3D view's trees, read-only, as the publisher's stage has them.
    (target/'cloud/public').mkdir(parents=True)
    (target/'cloud/public/trees3d').symlink_to(PROJECT/'cloud/public/trees3d',target_is_directory=True)
    # Manifests hash source paths; retained old exports are read-only QA inputs.
    for p in (PROJECT/'sources').iterdir():
        if p.name=='imports':shutil.copytree(p,target/'sources'/p.name)
        else:(target/'sources'/p.name).symlink_to(p,target_is_directory=p.is_dir())
