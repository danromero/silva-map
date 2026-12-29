"""The canopy for the hosted map's 3D view, True to life: the lidar canopy's height over the same box as the package's
elevation grid, for the Aerial photo to stand on. The page adds it to the package's `native/elevation.bin`, the ground
that Diorama's 3D stands on (cloud/src/client/relief.ts).

    .venv/bin/python scripts/relief_canopy.py

Writes `<[paths] hosted>/terrain/canopy.bin` and `canopy.json` (`cloud/public/terrain/` for Dan): rows from the north, one byte a cell, the canopy in `step_m`
steps. The lidar is a snapshot ([terrain] canopy_file, flown on [terrain] lidar_flown), so this changes only if the map's
box does. Plan: plans/3d-property-plan.md, step 1.
"""
from pathlib import Path
import json, math
import numpy as np
import rasterio
from rasterio.transform import from_bounds
from rasterio.warp import reproject, Resampling
from scipy import ndimage

import property_config

#: The hosted map's copy, in the pack's [paths] hosted folder: cloud/public/terrain for Dan's own map.
CONFIG = property_config.load()
OUT = CONFIG.path(CONFIG.paths.hosted) / 'terrain'
CELL_M = 4.0        # finer than the ground's 5 m, so crowns read
STEP_M = 0.25


def source(cfg):
    flown = cfg.terrain.flown_text()
    return (f"USGS 3DEP lidar{', flown ' + flown if flown else ''}: the canopy's third quartile in each cell, "
            'lightly smoothed')


def main():
    cfg = CONFIG
    box = json.loads((cfg.path(cfg.paths.package) / 'native/elevation.json').read_text())
    west, south, east, north = box['west'], box['south'], box['east'], box['north']
    middle = math.radians((south + north) / 2)
    rows = round((north - south) * 111320 / CELL_M)
    cols = round((east - west) * 111320 * math.cos(middle) / CELL_M)
    with rasterio.open(cfg.path(cfg.terrain.canopy_file)) as src:
        stored = src.read(1)
        metres = np.where(stored == src.nodata, np.nan, stored * src.scales[0]).astype('float32')
        canopy = np.full((rows, cols), np.nan, dtype='float32')
        # The third quartile of each cell's metre cells: crowns keep their height without every cell taking its tallest twig.
        reproject(metres, canopy, src_transform=src.transform, src_crs=src.crs, dst_transform=from_bounds(west, south, east, north, cols, rows),
                  dst_crs='EPSG:4326', src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.q3)
    canopy = ndimage.gaussian_filter(np.nan_to_num(canopy, nan=0), 0.6)
    steps = np.clip(np.round(canopy / STEP_M), 0, 254).astype('uint8')
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'canopy.bin').write_bytes(steps.tobytes())
    (OUT / 'canopy.json').write_text(json.dumps({
        'west': west, 'south': south, 'east': east, 'north': north, 'rows': rows, 'cols': cols, 'cell_m': CELL_M, 'step_m': STEP_M,
        'source': source(cfg),
    }, separators=(',', ':')))
    print(f'{cols} x {rows} cells, {steps.nbytes / 1e6:.2f} MB, canopy up to {canopy.max():.1f} m')


if __name__ == '__main__':
    main()
