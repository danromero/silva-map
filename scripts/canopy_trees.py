"""Every tree the lidar finds on Dan's land, for the enchanted base map's glyphs (scenery.py), as data in Git.

A tree is a treetop: a local peak of the canopy height ([terrain] canopy_file, scripts/canopy_height.py) in a window
that widens with height, as crowns do. Evergreen or not comes from a leaf-off flight ([terrain] lidar_flown):
pulses pass bare hardwoods to the ground and stop in hemlock and pine, so the share of returns that reach the ground, under the
tree, sorts them. The line between is set where the evergreen and the hardwood stands overlap least.

The point cloud is too big for Git, so this runs by hand and its output is committed; every package build reads
data/canopy-trees-<year>.json without the tiles. Run it again if Dan's stands or the canopy raster change:

    .venv/bin/python scripts/canopy_height.py download
    .venv/bin/python scripts/canopy_trees.py
"""
from pathlib import Path
import json
import numpy as np
import rasterio
import rasterio.features
from scipy import ndimage
from shapely import transform
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

import property_config
from modules import stands as stands_module
from canopy_height import REPORT, TILES
from smooth_trails import to_m

CFG = property_config.load()
#: The pack: every file this reads and writes is in it.
ROOT = CFG.pack_root
RASTER = CFG.path(CFG.terrain.canopy_file)
YEAR = f'-{CFG.terrain.lidar_year}' if CFG.terrain.lidar_year else ''
OUT = CFG.path(f'data/canopy-trees{YEAR}.json')
TREES_REPORT = REPORT / 'trees.json'
#: A treetop under this is brush.
MIN_TREE_M = 5.0
#: Crown windows by height, in 1 m pixels: a 25 m tree's crown is about 11 m across.
WINDOWS = ((MIN_TREE_M, 10, 5), (10, 18, 7), (18, 25, 9), (25, 99, 11))
#: How far past Dan's stands trees are kept, so a small change to his outline needs no new run.
MARGIN_M = 30.0
#: Penetration is counted in cells this big and smoothed over about 5 m.
CELL_M = 2


def stands():
    pointer = json.loads((ROOT / 'data/map-current.json').read_text())
    core = json.loads((ROOT / 'data/map-versions' / pointer['revision'] / 'core.geojson').read_text())
    return [f for f in core['features'] if stands_module.is_stand(f)]


def canopy():
    with rasterio.open(RASTER) as src:
        stored = src.read(1)
        return np.where(stored == src.nodata, 0, stored * src.scales[0]).astype('float32'), src.transform


def treetops(metres, grid):
    smooth = ndimage.gaussian_filter(metres, 0.8)
    peak = np.zeros(smooth.shape, bool)
    for low, high, size in WINDOWS:
        band = (smooth >= low) & (smooth < high)
        peak |= band & (smooth == ndimage.maximum_filter(smooth, size=size))
    rows, cols = np.nonzero(peak)
    xs, ys = rasterio.transform.xy(grid, rows, cols)
    return np.array(xs), np.array(ys), smooth[rows, cols]


def penetration(grid, shape_):
    """Share of returns that reached the ground in CELL_M cells, smoothed; NaN where there's no point cloud."""
    import laspy
    rows, cols = shape_[0] // CELL_M, shape_[1] // CELL_M
    total = np.zeros(rows * cols)
    ground = np.zeros(rows * cols)
    tiles = sorted(TILES.glob('*.copc.laz'))
    if not tiles:
        raise SystemExit(f'No lidar tiles in {TILES.relative_to(ROOT)}: run scripts/canopy_height.py download first.')
    for path in tiles:
        with laspy.open(path) as reader:
            for points in reader.chunk_iterator(5_000_000):
                cls = np.asarray(points.classification)
                keep = ~np.isin(cls, [7, 18])
                col = np.floor((np.asarray(points.x)[keep] - grid.c) / CELL_M).astype(np.int64)
                row = np.floor((grid.f - np.asarray(points.y)[keep]) / CELL_M).astype(np.int64)
                inside = (col >= 0) & (col < cols) & (row >= 0) & (row < rows)
                cell = row[inside] * cols + col[inside]
                total += np.bincount(cell, minlength=rows * cols)
                ground += np.bincount(cell, weights=(cls[keep][inside] == 2).astype(float), minlength=rows * cols)
    total, ground = total.reshape(rows, cols), ground.reshape(rows, cols)
    smooth_total = ndimage.gaussian_filter(total, 1.2)
    return np.where(smooth_total > 0.5, ndimage.gaussian_filter(ground, 1.2) / np.maximum(smooth_total, 1e-6), np.nan)


def main():
    features = stands()
    metric = lambda g: transform(g, lambda c: np.column_stack(to_m(c[:, 0], c[:, 1])))
    land = unary_union([metric(shape(f['geometry'])) for f in features])
    metres, grid = canopy()
    pen = penetration(grid, metres.shape)
    coarse = grid * grid.scale(CELL_M)

    def tall_values(geometry):
        mask = rasterio.features.geometry_mask([mapping(geometry)], pen.shape, coarse, invert=True)
        tall = metres[:pen.shape[0] * CELL_M:CELL_M, :pen.shape[1] * CELL_M:CELL_M] > 10
        values = pen[mask & tall]
        return values[np.isfinite(values)]
    by_stand = {}
    for letter in sorted({f['properties']['stand_id'] for f in features if f['properties'].get('stand_id')}):
        values = tall_values(unary_union([metric(shape(f['geometry'])) for f in features if f['properties'].get('stand_id') == letter]))
        if not len(values):   # A field or a house lot
            continue
        by_stand[letter] = {'median': round(float(np.median(values)), 3), 'p25': round(float(np.percentile(values, 25)), 3),
                            'p75': round(float(np.percentile(values, 75)), 3)}
    hemlock, hardwood = (tall_values(unary_union([metric(shape(f['geometry'])) for f in features if f['properties'].get('stand_id') == s]))
                         for s in stands_module.sorting_stands(CFG))
    candidates = np.linspace(0.02, 0.5, 97)
    threshold = float(candidates[int(np.argmin([(hemlock >= t).mean() + (hardwood < t).mean() for t in candidates]))])

    xs, ys, hs = treetops(metres, grid)
    region = land.buffer(MARGIN_M)
    keep = rasterio.features.geometry_mask([mapping(region)], metres.shape, grid, invert=True)
    rows, cols = rasterio.transform.rowcol(grid, xs, ys)
    rows, cols = np.asarray(rows), np.asarray(cols)
    inside = keep[rows, cols]
    trees = []
    for x, y, h in zip(xs[inside], ys[inside], hs[inside]):
        r, c = int((grid.f - y) // CELL_M), int((x - grid.c) // CELL_M)
        value = pen[r, c] if 0 <= r < pen.shape[0] and 0 <= c < pen.shape[1] else np.nan
        trees.append([round(float(x), 1), round(float(y), 1), round(float(h), 1), int(np.isfinite(value) and value < threshold)])
    OUT.write_text(json.dumps({
        'schema_version': 1, 'crs': CFG.area.local_crs, 'fields': ['x', 'y', 'height_m', 'evergreen'],
        'source': f"USGS 3DEP lidar{', flown ' + CFG.terrain.flown_text() if CFG.terrain.lidar_flown else ''} (leaf-off); "
                  'see scripts/canopy_trees.py',
        'evergreen_threshold': round(threshold, 3), 'trees': trees}, separators=(',', ':')))
    summary = {'trees': len(trees), 'evergreen_share': round(sum(t[3] for t in trees) / len(trees), 3), 'evergreen_threshold': round(threshold, 3),
               'ground_return_share_under_trees_over_10m_by_stand': by_stand, 'min_tree_m': MIN_TREE_M, 'margin_m': MARGIN_M}
    TREES_REPORT.parent.mkdir(parents=True, exist_ok=True)
    TREES_REPORT.write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
