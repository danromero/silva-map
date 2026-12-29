"""Clip published USGS 3DEP 1 m DEMs using HTTP range reads; derive terrain views.

The area is property.toml's [area] bbox, and the DEM is [terrain] dem_project's tiles, or dem_tiles of them, from
reports/dem_products-catalog.json (scripts/fetch_reference.py). A dem_project of "auto" searches by the bbox instead
(scripts/usgs_3dep.py): the newest 1 m project covering it, else the 1/3 arc-second DEM, with tiles from more than one UTM
zone, or geographic ones, reprojected into [area] local_crs; the choice is recorded under `auto` in the inventory. The display
images cover exactly the bbox.
"""
from pathlib import Path
import json, math, re, urllib.request
import numpy as np
import rasterio
from rasterio.windows import from_bounds, Window
from rasterio.warp import transform_bounds, reproject, Resampling
from rasterio.merge import merge
from rasterio.io import MemoryFile
from pyproj import Transformer
from PIL import Image
import property_config
import terrain_views
import usgs_3dep

CFG=property_config.load()
#: The pack: every file this reads and writes is in it.
ROOT=CFG.pack_root
#: West, south, east and north in degrees, around the property with room for the terrain to fill the screen.
BBOX=CFG.area.bbox

project_of=usgs_3dep.project_of

def covers(item,bbox):
    box=item.get('boundingBox') or {}
    west,south,east,north=bbox
    return bool(box) and box['minX']<east and box['maxX']>west and box['minY']<north and box['maxY']>south

def select(items,project,tiles,bbox):
    """The catalog items to clip for a pinned project: its named tiles, or every one of its tiles covering the bbox. A
    project of "auto" is chosen from the items by usgs_3dep.choose_dem_from's rule, offline."""
    if project=='auto':
        chosen=usgs_3dep.choose_dem_from(items,bbox,CFG.area.local_crs)
        assert chosen,f'No 1 m DEM project in the catalog covers {usgs_3dep.MIN_COVERAGE:.0%} of {list(bbox)}.'
        return chosen['project'],chosen['items']
    if tiles:
        selected=[p for p in items if project in p['title'] and any(tile in p['title'] for tile in tiles)]
        assert len(selected)==len(tiles),f'Expected {len(tiles)} tiles of {project!r} ({", ".join(tiles)}), found {len(selected)}.'
    else:
        selected=[p for p in items if project in p['title'] and covers(p,bbox)]
        assert selected,f'No tile of {project!r} covers {list(bbox)}.'
    return project,selected

def reproject_clips(clips,crs,resolution):
    """The clips on one grid in crs over the bbox, for "auto" tiles from two UTM zones or the geographic 1/3 arc-second DEM.
    Bilinear; where clips overlap, the first listed wins, as merge(method='first') does."""
    west,south,east,north=transform_bounds('EPSG:4326',crs,*BBOX,densify_pts=21)
    west,south=math.floor(west/resolution)*resolution,math.floor(south/resolution)*resolution
    east,north=math.ceil(east/resolution)*resolution,math.ceil(north/resolution)*resolution
    width,height=round((east-west)/resolution),round((north-south)/resolution)
    trans=rasterio.transform.from_origin(west,north,resolution,resolution)
    dem=np.full((height,width),-9999.0,dtype='float32')
    for clip in clips:
        part=np.full((height,width),-9999.0,dtype='float32')
        reproject(clip.read(1),part,src_transform=clip.transform,src_crs=clip.crs,src_nodata=-9999.0,dst_transform=trans,dst_crs=crs,dst_nodata=-9999.0,resampling=Resampling.bilinear)
        empty=dem==-9999.0
        dem[empty]=part[empty]
    return dem[None],trans

def main():
    auto=CFG.terrain.dem_project=='auto'
    if auto:
        choice=usgs_3dep.choose_dem(BBOX,CFG.area.local_crs)
        project,selected=choice['project'],choice['items']
        print(f'dem_project "auto": {project}, tiles {", ".join(choice["tiles"])}, covering {choice["coverage"]:.1%} of the bbox',flush=True)
    else:
        catalog=json.loads((ROOT/'reports/dem_products-catalog.json').read_text())
        project,selected=select(catalog['items'],CFG.terrain.dem_project,CFG.terrain.dem_tiles,BBOX)
    years=re.findall(r'(?<!\d)(?:19|20)\d\d(?!\d)',project)
    acquired=int(years[-1]) if years else None
    if auto:acquired=choice['year'] or None
    # Tiles that will be reprojected are read with a margin, so the rotated grid's corners have data. About 100 m.
    clip_box=(BBOX[0]-.001,BBOX[1]-.001,BBOX[2]+.001,BBOX[3]+.001) if auto and (len(choice['zones'])>1 or choice['dataset']==usgs_3dep.NED_13) else BBOX
    clips=[]; files=[]; evidence=[]
    for item in selected:
        print('READING',item['title'],flush=True)
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',CPL_VSIL_CURL_ALLOWED_EXTENSIONS='.tif',GDAL_HTTP_TIMEOUT='40'):
            with rasterio.open(item['downloadURL']) as src:
                bounds=transform_bounds('EPSG:4326',src.crs,*clip_box,densify_pts=21)
                win=from_bounds(*bounds,transform=src.transform).round_offsets().round_lengths()
                win=win.intersection(Window(0,0,src.width,src.height))
                arr=src.read(1,window=win,masked=True).filled(np.float32(-9999.0))
                profile=src.profile.copy();profile.update(width=arr.shape[1],height=arr.shape[0],transform=src.window_transform(win),compress='deflate',nodata=-9999.0)
                mem=MemoryFile();dst=mem.open(**profile);dst.write(arr,1);clips.append(dst);files.append(mem)
                evidence.append({'title':item['title'],'download_url':item['downloadURL'],'metadata_url':item.get('metaUrl'),'publication_date':item.get('publicationDate'),'source_crs':str(src.crs),'native_pixel_size_m':list(src.res),'raster_tags':src.tags(),'acquisition_year_from_project_name':acquired})
    resolution=list(clips[0].res)
    # Tiles from two UTM zones, or the geographic 1/3 arc-second DEM, go onto one grid in local_crs: "auto" only.
    mixed=auto and (len({str(c.crs) for c in clips})>1 or not clips[0].crs.is_projected)
    if mixed:
        print(f'REPROJECTING {len(clips)} tiles into {CFG.area.local_crs} at {choice["resolution_m"]:g} m',flush=True)
        dem,trans=reproject_clips(clips,CFG.area.local_crs,choice['resolution_m']);resolution=[choice['resolution_m']]*2
    else:
        dem,trans=merge(clips,nodata=-9999.0,method='first')
    a=dem[0]
    valid=np.isfinite(a)&(a!=-9999.0)
    assert valid.any() and float(a[valid].max()-a[valid].min())>1, 'Terrain failed elevation-range validation'
    for folder in ('reports','review-map',Path(CFG.terrain.dem_file).parent,Path(CFG.terrain.slope_file).parent):(ROOT/folder).mkdir(parents=True,exist_ok=True)
    profile=clips[0].profile.copy();profile.update(width=a.shape[1],height=a.shape[0],transform=trans,nodata=-9999.0,compress='deflate',driver='GTiff')
    if mixed:profile.update(crs=rasterio.crs.CRS.from_user_input(CFG.area.local_crs),dtype='float32')
    with rasterio.open(CFG.path(CFG.terrain.dem_file),'w',**profile) as dst:dst.write(a,1)
    # Gradient in horizontal meters; slope output is percent, not degrees.
    work=np.where(valid,a,np.nan)
    dy,dx=terrain_views.gradients(work,abs(trans.e),abs(trans.a))
    slope=terrain_views.slope_percent(dx,dy)
    shade=terrain_views.shade(dx,dy)
    slope_profile=profile.copy()
    with rasterio.open(CFG.path(CFG.terrain.slope_file),'w',**slope_profile) as dst:dst.write(np.where(np.isfinite(slope),slope,-9999.0).astype('float32'),1)
    # Reproject only display images to Web Mercator, avoiding warped geographic overlays.
    # The DEM is a rectangle in UTM, which sits rotated in Web Mercator. Use the requested area rather than its
    # envelope, so the images have no empty corner wedges.
    mx0,my0,mx1,my1=transform_bounds('EPSG:4326','EPSG:3857',*BBOX)
    ww,wh=round((mx1-mx0)/2),round((my1-my0)/2);wt=rasterio.transform.from_bounds(mx0,my0,mx1,my1,ww,wh)
    layers={}
    for name,values in [('hillshade',shade),('slope',slope)]:
        dest=np.full((wh,ww),np.nan,dtype='float32')
        reproject(values.astype('float32'),dest,src_transform=trans,src_crs=profile['crs'],dst_transform=wt,dst_crs='EPSG:3857',src_nodata=np.nan,dst_nodata=np.nan,resampling=Resampling.bilinear)
        ok=np.isfinite(dest)
        if name=='hillshade':display_coverage=float(ok.mean())
        if name=='hillshade':
            gray=terrain_views.hillshade_gray(dest);rgba=np.stack([gray,gray,gray,ok.astype('uint8')*255],axis=-1)
        else:
            # Transparent low slopes, increasing amber and red for steep terrain.
            rgba=terrain_views.slope_rgba(dest,ok)
        Image.fromarray(rgba).save(ROOT/f'review-map/{name}.png')
        west,south,east,north=transform_bounds('EPSG:3857','EPSG:4326',*rasterio.transform.array_bounds(wh,ww,wt))
        layers[name]={'url':name+'.png','bounds':[[south,west],[north,east]]}
    published=', '.join(sorted({(item.get('publicationDate') or 'unknown')[:4] for item in selected}))
    report={'sources':evidence,'area_of_interest_bbox_wgs84':BBOX,'coverage_fraction_of_crop':float(valid.mean()),'display_coverage_fraction':display_coverage,'dem_crs':str(profile['crs']),'dem_resolution_m':resolution,'elevation_range_m':[float(a[valid].min()),float(a[valid].max())],'display_layers':layers,'slope_units':'percent rise/run','limitations':[f'{acquired or "Unknown"} acquisition inferred from USGS project name; publication is {published}.','Terrain slope describes the land surface, not the longitudinal grade of an unbuilt trail.','No vehicle capability, drainage design, or crossing design has been inferred.','Vertical datum must be confirmed from project metadata before combining with a survey.','Display images resampled to 2 m in Web Mercator; analysis raster retains native projected 1 m pixels.']}
    if auto:
        if resolution[0]!=1:report['limitations'][-1]=f'Display images resampled to 2 m in Web Mercator; analysis raster is {resolution[0]:g} m pixels in {profile["crs"]}.'
        report['auto']=usgs_3dep.record(choice,BBOX)
    (ROOT/'reports/terrain-inventory.json').write_text(json.dumps(report,indent=2))
    (ROOT/'review-map/terrain.js').write_text('window.TERRAIN = '+json.dumps(report)+';\n')
    print(json.dumps({k:v for k,v in report.items() if k!='sources'},indent=2),flush=True)
    for c in clips:c.close()
    for f in files:f.close()

if __name__=='__main__':main()
