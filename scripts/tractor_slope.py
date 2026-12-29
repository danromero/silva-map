"""Equipment slopes: how steep the ground is across the owner's land, for the slope switch on the hosted map and the phone.

The switch's name, the machine its notes name and its tiers come from property.toml's [modules.equipment_slope] table, read
here (label, machine, tiers); the defaults are DEFAULT_TIERS below. The owner asked on November 9, after a meadow check in
reports/meadow-tractor-slope/, for a map switch to use while driving the tractor, to stop and check whether a spot is safe.
The map package gets three files:

- native/tractor_slope.json: the grid's west, south, east and north, rows and columns, and how to read it.
- native/tractor_slope.bin: rows from the north, two bytes a cell. The first is slope in quarter degrees, 0-254, or
  255 where there's no reading, outside the owner's land. The second is the downhill compass bearing, in 256ths of a turn.
- native/tractor_slope.png: the same cells colored by tier, clear in the first tier, for drawing over the map, in full RGBA.

Slope comes from the USGS 1 m bare-earth DEM ([terrain] dem_file), smoothed with a 1.5 m Gaussian so it reads at about a
tractor's size, then gathered into 2 m cells by taking the steepest meter in each. A check therefore errs steep.
The tiers are rules of thumb, not the manufacturer's: the owner's tractor manual gives no numeric limit. The DEM is a
snapshot from the year it was flown and can't see later grading, rocks, holes or soft ground. The hosted map and the phone
read the same files and share the wording in TIERS, so a check says the same thing on both.
"""
import json
import math
import re

import numpy as np
import rasterio
from PIL import Image
from pyproj import Transformer
from rasterio.features import geometry_mask
from rasterio.transform import from_bounds
from rasterio.warp import Resampling, reproject
from scipy import ndimage
from shapely import transform
from shapely.geometry import mapping
from shapely.ops import unary_union

import property_config

CELL_M = 2.0
SMOOTH_SIGMA_M = 1.5
#: Ground just outside the line still matters at its edge: a bank can start a few meters over it.
MARGIN_M = 10.0
SCALE = 4          # quarter degrees
NONE = 255
#: Lower bound in degrees, headline, and overlay color with its opacity out of 255, unless property.toml's
#: [[modules.equipment_slope.tiers]] says otherwise. The hosted map and the phone read the tiers from tractor_slope.json,
#: so wording and colors live in the config and here only.
DEFAULT_TIERS = [
    (0, 'Gentle ground', None),
    (10, 'Drive straight up or down', ('#f0cd46', 120)),
    (15, "Steep: don't cross or turn", ('#eb8228', 175)),
    (20, 'Too steep: stay off', ('#c81e1e', 215)),
]
DEFAULT_LABEL = 'Equipment slopes'
SETTING_KEYS = ('label', 'machine', 'tiers')


def settings(table):
    """The switch's label, the machine its notes name ('' for none) and its tiers, from a [modules.equipment_slope] table."""
    def fail(message):
        raise property_config.ConfigError(f'[modules.equipment_slope] {message}')

    unknown = sorted(set(table) - set(SETTING_KEYS))
    if unknown:
        fail(f'has unknown keys {unknown}. Keys are {", ".join(SETTING_KEYS)}.')
    label, machine = table.get('label', DEFAULT_LABEL), table.get('machine', '')
    for key, value in (('label', label), ('machine', machine)):
        if not isinstance(value, str):
            fail(f'{key} must be a string, not {value!r}.')
    if 'tiers' not in table:
        return label, machine, list(DEFAULT_TIERS)
    raw = table['tiers']
    if not isinstance(raw, list) or not raw:
        fail('tiers must be one or more [[modules.equipment_slope.tiers]] tables.')
    tiers = []
    for i, item in enumerate(raw):
        where = f'tiers[{i}]'
        if not isinstance(item, dict) or set(item) - {'from', 'text', 'color', 'opacity'}:
            fail(f'{where} must be a table of from, text, color and opacity, not {item!r}.')
        low, text = item.get('from'), item.get('text')
        if not isinstance(low, (int, float)) or isinstance(low, bool) or not math.isfinite(low) or low < 0:
            fail(f'{where} from must be a number of degrees, 0 or more, not {low!r}.')
        if not isinstance(text, str) or not text:
            fail(f'{where} text must be a string, not {text!r}.')
        if tiers and low <= tiers[-1][0]:
            fail(f'{where} from must be above the tier before it, {tiers[-1][0]}, not {low!r}.')
        color, opacity = item.get('color'), item.get('opacity', 255)
        if i == 0:
            if low != 0 or color is not None:
                fail(f'{where} is the clear tier: from must be 0, with no color.')
            tiers.append((low, text, None))
            continue
        if not isinstance(color, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
            fail(f'{where} color must be "#rrggbb", not {color!r}.')
        if not isinstance(opacity, int) or isinstance(opacity, bool) or not 0 <= opacity <= 255:
            fail(f'{where} opacity must be a whole number from 0 to 255, not {opacity!r}.')
        tiers.append((low, text, (color, opacity)))
    return label, machine, tiers


#: The switch's name in Layers, the owner's machine ('' for none) and the tiers, from property.toml.
LABEL, MACHINE, TIERS = settings(property_config.load().modules.settings.get('equipment_slope', {}))


def tier(degrees):
    return max(i for i, (low, _, _) in enumerate(TIERS) if degrees >= low)


def encode(slope_deg, downhill_deg, inside):
    """The two bytes a cell, rows from the north, and the tier of each cell (-1 outside)."""
    known = inside & np.isfinite(slope_deg) & np.isfinite(downhill_deg)
    slope = np.where(known, np.clip(np.round(slope_deg * SCALE), 0, NONE - 1), NONE).astype('u1')
    bearing = np.where(known, np.round(np.nan_to_num(downhill_deg) % 360 / 360 * 256) % 256, 0).astype('u1')
    # From the stored quarter degrees, so the drawing and a check never disagree about a cell.
    stored = slope.astype(float) / SCALE
    tiers = np.full(slope.shape, -1, dtype='i1')
    for i, (low, _, _) in enumerate(TIERS):
        tiers[known & (stored >= low)] = i
    return np.stack([slope, bearing], axis=-1), tiers


def write(native, west, south, east, north, slope_deg, downhill_deg, inside, source, cell_m=CELL_M):
    """The three package files from north-first grids of slope and downhill bearing in degrees."""
    cells, tiers = encode(slope_deg, downhill_deg, inside)
    rows, cols = slope_deg.shape
    (native / 'tractor_slope.bin').write_bytes(cells.tobytes())
    # Full RGBA, not a palette: MapLibre Native on iOS applies a palette's partial alpha twice, so until December 1, 2026 phones
    # drew these tiers heavier than the hosted map.
    table = np.zeros((len(TIERS), 4), dtype='u1')
    for i, (_, _, color) in enumerate(TIERS[1:], start=1):
        table[i] = [*(int(color[0][j:j + 2], 16) for j in (1, 3, 5)), color[1]]
    Image.fromarray(table[np.where(tiers > 0, tiers, 0)], 'RGBA').save(native / 'tractor_slope.png', optimize=True)
    known = tiers >= 0
    info = {
        'west': west, 'south': south, 'east': east, 'north': north, 'rows': rows, 'cols': cols,
        'cell_m': round(cell_m, 2), 'scale': SCALE, 'none': NONE,
        'tiers': [{'from': low, 'text': text, 'color': color[0] if color else None} for low, text, color in TIERS],
        'source': source,
        'cells': {'known': int(known.sum()), **{f'tier_{i}': int((tiers == i).sum()) for i in range(len(TIERS))}},
    }
    (native / 'tractor_slope.json').write_text(json.dumps(info, separators=(',', ':')))
    return info


def from_dem(native, outlines, dem_path):
    """The owner's land: slope from the 1 m DEM inside the outline, gathered into 2 m cells in longitude and latitude."""
    with rasterio.open(dem_path) as dem:
        to_dem = Transformer.from_crs('EPSG:4326', dem.crs, always_xy=True)
        to_geo = Transformer.from_crs(dem.crs, 'EPSG:4326', always_xy=True)
        land = unary_union(list(outlines))
        land_m = transform(land, lambda c: np.column_stack(to_dem.transform(c[:, 0], c[:, 1]))).buffer(MARGIN_M)
        window = rasterio.windows.from_bounds(*land_m.buffer(20).bounds, transform=dem.transform).round_offsets().round_lengths()
        heights = dem.read(1, window=window, masked=True).filled(np.nan).astype(float)
        dem_transform, crs = dem.window_transform(window), dem.crs
    assert np.isfinite(heights).mean() > 0.99, 'The DEM does not cover the property.'
    smooth = ndimage.gaussian_filter(heights, SMOOTH_SIGMA_M / abs(dem_transform.a))
    rise_south, rise_east = np.gradient(smooth, abs(dem_transform.e), dem_transform.a)
    rise_north = -rise_south
    slope = np.degrees(np.arctan(np.hypot(rise_east, rise_north)))
    land_geo = transform(land_m, lambda c: np.column_stack(to_geo.transform(c[:, 0], c[:, 1])))
    west, south, east, north = land_geo.bounds
    middle = math.radians((south + north) / 2)
    rows = math.ceil((north - south) * 110574 / CELL_M)
    cols = math.ceil((east - west) * 111320 * math.cos(middle) / CELL_M)
    grid = from_bounds(west, south, east, north, cols, rows)
    out = lambda values, how: _warp(values, dem_transform, crs, grid, rows, cols, how)
    steepest = out(slope, Resampling.max)
    east_avg, north_avg = out(rise_east, Resampling.average), out(rise_north, Resampling.average)
    downhill = (np.degrees(np.arctan2(-east_avg, -north_avg)) + 360) % 360
    inside = ~geometry_mask([mapping(land_geo)], (rows, cols), grid)
    return write(native, west, south, east, north, steepest, downhill, inside, dem_source())


def dem_source(cfg=None):
    """The source note: the DEM, with its year when [terrain] dem_project names one."""
    year = (cfg or property_config.load()).terrain.dem_year
    return f'USGS 3DEP 1 m bare-earth DEM{f", {year}" if year else ""}; 1.5 m smoothing; steepest meter in each 2 m cell'


def _warp(values, src_transform, src_crs, grid, rows, cols, how):
    dest = np.full((rows, cols), np.nan, dtype='float32')
    reproject(values.astype('float32'), dest, src_transform=src_transform, src_crs=src_crs, dst_transform=grid,
              dst_crs='EPSG:4326', src_nodata=np.nan, dst_nodata=np.nan, resampling=how)
    return dest


def from_heights(native, west, south, east, north, north_first_m, inside, pool=1):
    """The sample map: slope from made-up heights already on a longitude and latitude grid, gathered into blocks of
    pool by pool cells the way the home map gathers meters into 2 m cells."""
    rows, cols = north_first_m.shape
    middle = math.radians((south + north) / 2)
    cell_y = (north - south) * 110574 / rows
    cell_x = (east - west) * 111320 * math.cos(middle) / cols
    smooth = ndimage.gaussian_filter(north_first_m, SMOOTH_SIGMA_M / min(cell_x, cell_y))
    rise_south, rise_east = np.gradient(smooth, cell_y, cell_x)
    rise_north = -rise_south
    slope = np.degrees(np.arctan(np.hypot(rise_east, rise_north)))
    blocks = lambda grid: grid.reshape(rows // pool, pool, cols // pool, pool)
    steepest = blocks(slope).max(axis=(1, 3))
    east_avg, north_avg = blocks(rise_east).mean(axis=(1, 3)), blocks(rise_north).mean(axis=(1, 3))
    downhill = (np.degrees(np.arctan2(-east_avg, -north_avg)) + 360) % 360
    return write(native, west, south, east, north, steepest, downhill, blocks(inside).any(axis=(1, 3)),
                 'Made-up terrain for the sample map', cell_m=min(cell_x, cell_y) * pool)
