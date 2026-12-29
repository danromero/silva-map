"""The canopy switches, from property.toml's [terrain] canopy_file (scripts/canopy_height.py): Treetops for the hosted map and phones,
Tree height and Openings for phones only.

- native/treetops.png: the canopy's own relief, lit from the northwest, as shadow only: black with alpha, covering exactly the
  terrain image. Every crown, gap, wall line and skid road, in gray, with no color for height (Dan chose it December 1, 2026,
  from the mockup in prototypes/canopy-layer/).
- native/tree-height-<theme>.png and openings-<theme>.png: the mockup's other two treatments, which Dan asked for on the phone
  on December 1, over the same box. Tree height is four green bands; Openings is one sunlit tint where the canopy is under 6 ft.
  Each theme's style names its own image, since the night ramp runs the other way.
- native/canopy_height.json and .bin: the tallest return in each 2 m cell of Dan's land, in longitude and latitude, for the
  hosted map's card. Rows from the north, one byte a cell: half metres, or 255 off his land.

Apps from before Treetops never read these files; the style draws the image, so a map download brings the switch.
"""
from pathlib import Path
import json, math
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.transform import from_bounds
from rasterio.warp import reproject, transform_bounds, Resampling
from pyproj import Transformer
from shapely import transform
from shapely.geometry import mapping
from shapely.ops import unary_union

import property_config

CFG = property_config.load()
#: The pack: every file this reads is in it.
ROOT = CFG.pack_root
RASTER = CFG.path(CFG.terrain.canopy_file)
#: The card's cells, as Tractor Slopes' are.
CELL_M = 2.0
#: Heights stored in half metres, so 0 to 127 m in a byte; 255 is off Dan's land.
STEP = 0.5
NONE = 255
#: How far past his outline the card still reads, in meters, as Tractor Slopes' grid does.
MARGIN_M = 10.0
#: The darkest shadow, and the step its alpha is kept in: 32 halves the file against full alpha and looks the same.
SHADOW = 0.6
ALPHA_STEP = 32
#: Lit from the northwest, 45 degrees up, as the hillshade is; crowns are steeper than ground, so their slope is exaggerated.
SUN_AZIMUTH, SUN_ALTITUDE, EXAGGERATION = 315, 45, 1.6
#: Tree height's bands in feet, as the mockup drew them: under 6 ft is open, then young growth, poles, mature, and the tallest
#: hemlock and pine. One hue in steps, checked with the dataviz validator (--ordinal) against each theme's map paper. At night
#: the ramp is muted and taller is lighter, drawn less strongly, so the moonlit map stays dark.
EDGES_FT = (6, 25, 50, 75)
HEIGHT_COLORS = {'light': ('#86a952', '#5a9042', '#346f33', '#174a26'), 'dark': ('#506f3e', '#6a8f4e', '#8aaf62', '#b2cf85')}
HEIGHT_ALPHA = {'light': 225, 'dark': 190}
#: Openings' one tint and its alpha, where the canopy is under the first edge.
OPENING = {'light': ('#f4cf5d', 199), 'dark': ('#d6b04a', 158)}
FOOT = 0.3048
SOURCE = (f"USGS 3DEP lidar{', flown ' + CFG.terrain.flown_text() if CFG.terrain.lidar_flown else ''}: "
          'the tallest return in each cell, minus the bare-earth DEM')


def read_canopy():
    with rasterio.open(RASTER) as src:
        stored = src.read(1)
        metres = np.where(stored == src.nodata, np.nan, stored * src.scales[0]).astype('float32')
        return metres, src.transform, src.crs


def shadows(metres, pixel_m):
    """Alpha, 0 to 255, of the canopy's shadow: none on flat ground or a flat crown, up to SHADOW on a face turned from the sun."""
    surface = np.nan_to_num(metres, nan=0.0)
    dy, dx = np.gradient(surface, pixel_m)
    slope = np.arctan(np.hypot(dx, dy) * EXAGGERATION)
    aspect = np.arctan2(-dx, dy)
    azimuth, altitude = np.radians(SUN_AZIMUTH), np.radians(SUN_ALTITUDE)
    shade = np.sin(altitude) * np.cos(slope) + np.cos(altitude) * np.sin(slope) * np.cos(azimuth - aspect)
    dark = np.clip((np.sin(altitude) - shade) / np.sin(altitude), 0, 1)
    return np.clip(np.round(dark * SHADOW * 255 / ALPHA_STEP) * ALPHA_STEP, 0, 255).astype('uint8')


def canopy_over(bounds):
    """The canopy over exactly the terrain image's box, in 2 m Web Mercator pixels like the hillshade's, and a pixel's size on
    the ground in meters."""
    (south, west), (north, east) = bounds
    mx0, my0, mx1, my1 = transform_bounds('EPSG:4326', 'EPSG:3857', west, south, east, north)
    width, height = round((mx1 - mx0) / 2), round((my1 - my0) / 2)
    metres, src_transform, crs = read_canopy()
    grid = np.full((height, width), np.nan, dtype='float32')
    # The tallest return under each pixel, so single crowns survive.
    reproject(metres, grid, src_transform=src_transform, src_crs=crs, dst_transform=from_bounds(mx0, my0, mx1, my1, width, height),
              dst_crs='EPSG:3857', src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.max)
    return grid, 2 * math.cos(math.radians((south + north) / 2))


def write_treetops(native, grid, pixel_m):
    from PIL import Image
    alpha = shadows(grid, pixel_m)
    Image.fromarray(np.stack([np.zeros_like(alpha), alpha], axis=-1), 'LA').save(native / 'treetops.png', optimize=True)


def rgba(hex_color, alpha):
    return [int(hex_color[i:i + 2], 16) for i in (1, 3, 5)] + [alpha]


def save_washed(path, index, colors):
    """`index` picks a color from `colors` for each pixel, 0 for clear. Saved as full RGBA, not a palette: MapLibre Native on iOS
    applies a palette's partial alpha twice, which drew Openings' yellow as ochre in the simulator on December 1, 2026."""
    from PIL import Image
    table = np.array([[0, 0, 0, 0], *colors], dtype='uint8')
    Image.fromarray(table[index.astype('uint8')], 'RGBA').save(path, optimize=True)


def bands(grid):
    """0 where there's no canopy data or it's open, then 1 to 4 for Tree height's bands."""
    return np.where(np.isfinite(grid), np.digitize(np.nan_to_num(grid), np.array(EDGES_FT) * FOOT), 0)


def write_washes(native, grid):
    band = bands(grid)
    for theme in ('light', 'dark'):
        save_washed(native / f'tree-height-{theme}.png', band, [rgba(color, HEIGHT_ALPHA[theme]) for color in HEIGHT_COLORS[theme]])
        save_washed(native / f'openings-{theme}.png', np.isfinite(grid) & (band == 0), [rgba(*OPENING[theme])])


def legends():
    """Each phone switch's key, as `layout.json` carries it: the swatch in each theme and its words."""
    edges = EDGES_FT
    words = [f'{a}–{b}' for a, b in zip(edges, edges[1:])] + [f'{edges[-1]}+ ft']
    return {'treeHeight': [{'text': text, 'light': light, 'dark': dark} for text, light, dark in zip(words, *HEIGHT_COLORS.values())],
            'openings': [{'text': f'Under {edges[0]} ft', 'light': OPENING['light'][0], 'dark': OPENING['dark'][0]}]}


def encode(metres, inside):
    known = inside & np.isfinite(metres)
    return np.where(known, np.clip(np.round(metres / STEP), 0, NONE - 1), NONE).astype('u1')


def write_grid(native, west, south, east, north, cells, cell_m=CELL_M, source=SOURCE):
    rows, cols = cells.shape
    (native / 'canopy_height.bin').write_bytes(cells.tobytes())
    info = {'west': west, 'south': south, 'east': east, 'north': north, 'rows': rows, 'cols': cols, 'cell_m': cell_m,
            'step_m': STEP, 'none': NONE, 'source': source}
    (native / 'canopy_height.json').write_text(json.dumps(info, separators=(',', ':')))


def write_heights(native, outlines):
    """Dan's land: the tallest return in each 2 m cell inside his outline, plus a margin."""
    metres, src_transform, crs = read_canopy()
    to_m = Transformer.from_crs('EPSG:4326', crs, always_xy=True)
    to_geo = Transformer.from_crs(crs, 'EPSG:4326', always_xy=True)
    land_m = transform(unary_union(list(outlines)), lambda c: np.column_stack(to_m.transform(c[:, 0], c[:, 1]))).buffer(MARGIN_M)
    land = transform(land_m, lambda c: np.column_stack(to_geo.transform(c[:, 0], c[:, 1])))
    west, south, east, north = land.bounds
    rows = math.ceil((north - south) * 110574 / CELL_M)
    cols = math.ceil((east - west) * 111320 * math.cos(math.radians((south + north) / 2)) / CELL_M)
    grid_transform = from_bounds(west, south, east, north, cols, rows)
    grid = np.full((rows, cols), np.nan, dtype='float32')
    reproject(metres, grid, src_transform=src_transform, src_crs=crs, dst_transform=grid_transform, dst_crs='EPSG:4326',
              src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.max)
    inside = ~geometry_mask([mapping(land)], (rows, cols), grid_transform)
    write_grid(native, west, south, east, north, encode(grid, inside))


def write(native, outlines, bounds):
    grid, pixel_m = canopy_over(bounds)
    write_treetops(native, grid, pixel_m)
    write_washes(native, grid)
    write_heights(native, outlines)


def write_sample(native, west, south, east, north):
    """The stand-in package, which has no lidar: no shadows or washes, and open ground everywhere on its land."""
    from PIL import Image
    Image.new('LA', (4, 4), (0, 0)).save(native / 'treetops.png', optimize=True)
    for name in ('tree-height', 'openings'):
        for theme in ('light', 'dark'):
            Image.new('LA', (4, 4), (0, 0)).save(native / f'{name}-{theme}.png', optimize=True)
    rows = max(1, math.ceil((north - south) * 110574 / CELL_M))
    cols = max(1, math.ceil((east - west) * 111320 * math.cos(math.radians((south + north) / 2)) / CELL_M))
    write_grid(native, west, south, east, north, np.zeros((rows, cols), dtype='u1'), source='Made up: open ground everywhere')
