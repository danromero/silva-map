"""Shared geographic appearance and DEM images for web and iPhone maps."""
import json
from pathlib import Path
import numpy as np
import rasterio
from PIL import Image
from rasterio.transform import from_bounds
from rasterio.warp import reproject,Resampling
from scipy.ndimage import gaussian_filter
from render_illustrated_map import PROJECT


#: A pack's own additions to the engine's styles, optional: {"illustrated": {...}, "mobile": {...}}, laid over
#: styles/illustrated.json and styles/mobile-map.json. The illustrated map's frame, title and labels are here.
OVERRIDES='data/style-overrides.json'


def merged(base,extra):
    """`extra` laid over `base`: tables merge key by key, and anything else replaces."""
    if not (isinstance(base,dict) and isinstance(extra,dict)):return extra
    return {**base,**{key:merged(base.get(key),value) for key,value in extra.items()}}


def style_overrides(pack_root):
    path=Path(pack_root)/OVERRIDES
    return json.loads(path.read_text()) if path.exists() else {}


def load_styles(root,cfg=None):
    """The shared and mobile styles from `root`'s styles/. With a pack's settings, `cfg`, the pack's own additions (OVERRIDES) are
    laid over them, and the terrain the reliefs read is the pack's DEM, [terrain] dem_file."""
    mobile=json.loads((root/'styles/mobile-map.json').read_text())
    if mobile.get('schema_version')!=1:raise ValueError('Unsupported map style')
    shared=json.loads((root/mobile['inherits']).read_text())
    if cfg is not None:
        own=style_overrides(cfg.pack_root)
        mobile,shared=merged(mobile,own.get('mobile',{})),merged(shared,own.get('illustrated',{}))
        shared['reference_files']={**shared['reference_files'],'terrain':cfg.terrain.dem_file}
    light={**shared['palette'],'map':'#'+''.join(f'{v:02x}' for v in shared['terrain']['base_rgb']),**mobile['light']}
    style={**mobile,'light':light,'dark':{**light,**mobile['dark']},'crossing':shared['crossing']}
    return shared,mobile,style


def tint_scale(smoothed,settings):
    """The elevation the tint is neutral at and the range it spans, in meters: a pack's own variation_center_m and variation_range_m
    (OVERRIDES), which keep its colors the same wherever the crop is, else the middle and span of the elevations here."""
    center,span=settings.get('variation_center_m'),settings.get('variation_range_m')
    if center is None:center=float(np.mean(smoothed))
    if span is None:span=max(float(np.ptp(smoothed)),1.0)
    return center,span


def relief(root,bounds,width,height,shared,settings):
    """The light on each slope, -1 to 1, lit from the upper left; the elevation's variation on `tint_scale`; and the share
    of the image the elevation covers. The woodland and the enchanted ground (scenery.py) both start from these."""
    elevation=np.full((height,width),np.nan,dtype=np.float32)
    with rasterio.open(root/shared['reference_files']['terrain']) as source:
        reproject(source=rasterio.band(source,1),destination=elevation,src_transform=source.transform,src_crs=source.crs,
                  dst_transform=from_bounds(*bounds,width,height),dst_crs='EPSG:3857',
                  src_nodata=source.nodata,dst_nodata=np.nan,resampling=Resampling.bilinear)
    valid=np.isfinite(elevation)
    if not valid.all():elevation[~valid]=np.nanmedian(elevation)
    gy,gx=np.gradient(gaussian_filter(elevation,5))
    light=np.clip((gx-gy)*2,-1,1)
    smoothed=gaussian_filter(elevation,32)
    center,span=tint_scale(smoothed,settings)
    variation=(smoothed-center)/span
    return light,variation,float(valid.mean())


def terrain(root,bounds,width,height,shared,settings):
    """Relief as drawn by the illustrated map, with its tint on `tint_scale`."""
    light,variation,coverage=relief(root,bounds,width,height,shared,settings)
    colors=shared['terrain']
    pixels=np.array(colors['base_rgb'],dtype=float)[None,None,:]+light[:,:,None]*np.array(colors['light_rgb'])+variation[:,:,None]*np.array(colors['variation_rgb'])
    return Image.fromarray(np.clip(pixels,0,255).astype(np.uint8)),coverage


def save_unless_unchanged(image, path):
    """Leaves an image file alone when its pixels are the same. A Mac and a Linux runner compress identical pixels to different
    PNG bytes, so rewriting it would change the file and the hashes recorded for it on every switch. Returns whether it wrote."""
    if path.exists():
        try:
            with Image.open(path) as existing:
                if existing.mode == image.mode and existing.size == image.size and existing.tobytes() == image.tobytes():
                    return False
        except OSError:
            pass
    image.save(path)
    return True


def write_terrain(root, output, shared, mobile, style):
    reference=json.loads((root/'reports/terrain-inventory.json').read_text())
    south_west,north_east=reference['display_layers']['hillshade']['bounds']
    west,south=south_west[1],south_west[0];east,north=north_east[1],north_east[0]
    x0,y0=PROJECT(west,south);x1,y1=PROJECT(east,north)
    width=mobile['terrain']['width_px'];height=round(width*(y1-y0)/(x1-x0))
    image,coverage=terrain(root,(x0,y0,x1,y1),width,height,shared,mobile['terrain'])
    pixels=np.asarray(image,dtype=float)
    source_rgb=np.array(shared['terrain']['base_rgb'],dtype=float)
    light_rgb=np.array([int(style['light']['map'][i:i+2],16) for i in (1,3,5)],dtype=float)
    dark_rgb=np.array([int(style['dark']['map'][i:i+2],16) for i in (1,3,5)],dtype=float)
    yy,xx=np.indices((height,width));edge=np.minimum.reduce([xx,yy,width-1-xx,height-1-yy])
    blend=np.clip(edge/mobile['terrain']['edge_blend_px'],0,1)
    if mobile['terrain'].get('edge_blend_smooth'):blend=blend*blend*(3-2*blend)
    blend=blend[:,:,None]
    day=light_rgb+(pixels-source_rgb)*blend
    night=dark_rgb+(pixels-source_rgb)*mobile['terrain']['dark_tint_strength']*blend
    output.mkdir(parents=True,exist_ok=True)
    for name,pixels in [('woodland.png',day),('woodland-dark.png',night)]:
        save_unless_unchanged(Image.fromarray(np.clip(pixels,0,255).astype(np.uint8)),output/name)
    style['terrain']['bounds']=[south_west,north_east]
    style['terrain']['url']='woodland.png';style['terrain']['dark_url']='woodland-dark.png'
    return coverage
