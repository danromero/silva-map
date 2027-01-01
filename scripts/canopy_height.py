"""Canopy height from the USGS lidar point cloud, on the terrain raster's exact 1 m grid.

The terrain (property.toml's [terrain] dem_file) is the bare-earth DEM USGS made from the same flight, [terrain]
lidar_collection. Canopy height is the highest return in each 1 m cell minus that ground. The point cloud comes from
Microsoft Planetary Computer's 3dep-lidar-copc collection, the USGS tiles as cloud-optimized LAZ already in the DEM's UTM
zone, because rockyweb.usgs.gov, the USGS host, answered 429 and stalled on December 1, 2026. The tiles are about 75 MB each
and stay outside Git in tmp/; only the raster ([terrain] canopy_file), a preview and the report are kept.

Where Planetary Computer has no point cloud over the DEM (and lidar_collection is "auto"), the tiles are USGS's own LAZ from The
National Map's "Lidar Point Cloud (LPC)" dataset instead (usgs_3dep.choose_lidar_tnm). Those are 150 to 250 MB each, on
rockyweb.usgs.gov, and come in the project's state plane CRS, in feet, with the CRS in an end-of-file record: build() moves their
points into the DEM's grid and metres, and reads the dates flown from the points' GPS times. They download one at a time, wait
between tiles, back off on 429 and 5xx, and resume a partial tile, since the host is slow (about 100 KB/s when measured).

    .venv/bin/python scripts/canopy_height.py download   # tiles over the terrain grid, into tmp/lidar-<year>-copc/
    .venv/bin/python scripts/canopy_height.py build      # the canopy raster and reports/canopy-height-<year>/

<year> is the year of [terrain] lidar_flown; with no dates, the folders have no year.
"""
from pathlib import Path
import datetime, hashlib, json, shutil, sys, time, urllib.error, urllib.parse, urllib.request
import numpy as np
import rasterio
from rasterio.warp import transform_bounds
from pyproj import CRS, Transformer
from shapely.geometry import box, shape
from shapely.ops import transform as transform_geometry

import property_config
import usgs_3dep

CFG = property_config.load()
#: The pack: every file this reads and writes is in it.
ROOT = CFG.pack_root
DEM = CFG.path(CFG.terrain.dem_file)
YEAR = f'-{CFG.terrain.lidar_year}' if CFG.terrain.lidar_year else ''
TILES = CFG.path(f'tmp/lidar{YEAR}-copc')
OUT = CFG.path(CFG.terrain.canopy_file)
REPORT = CFG.path(f'reports/canopy-height{YEAR}')
STAC = 'https://planetarycomputer.microsoft.com/api/stac/v1/search'
SAS = 'https://planetarycomputer.microsoft.com/api/sas/v1/token/3dep-lidar-copc'
#: The USGS lidar project, the STAC items' 3dep:usgs_id. "auto" takes the one matching the DEM project, else the most
#: recently flown over the DEM (usgs_3dep.choose_lidar_from).
USGS_PROJECT = CFG.terrain.lidar_collection
NOISE = {7, 18}            # ASPRS low and high noise
STEP = 0.5                 # stored as whole half metres in a uint8, so 0 to 127 m. Quarter metres were mostly the
                           # lidar's per-cell scatter and made the file too big to commit.
NODATA = 255
MAX_HEIGHT = CFG.terrain.canopy_cap_m   # no tree on the property reaches this; a taller cell is a bird or a stray return


def dem_grid():
    with rasterio.open(DEM) as src:
        return src.read(1), src.profile.copy(), src.bounds, src.crs


def get_json(url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json', 'User-Agent': 'silva-canopy-height/1.0'})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def find_tiles_tnm(lonlat, dem_project, chosen=None):
    """The LAZ tiles of The National Map's LPC project for an "auto" lidar_collection, where 3dep-lidar-copc has nothing, or
    nothing from the DEM's flight."""
    chosen = chosen or usgs_3dep.choose_lidar_tnm(tuple(lonlat), dem_project)
    assert chosen, "No lidar project in 3dep-lidar-copc or The National Map's LPC covers the DEM."
    print(f'lidar_collection "auto": not in 3dep-lidar-copc; The National Map\'s LPC project {chosen["usgs_id"]}'
          + ('' if chosen['matches_dem'] else f' (none matches the DEM project, {dem_project})')
          + f': {len(chosen["tiles"])} LAZ tiles, {chosen["megabytes"]} MB', flush=True)
    return [{'id': Path(urllib.parse.urlparse(usgs_3dep.lpc_url(item)).path).stem, 'href': usgs_3dep.lpc_url(item),
             'usgs_project': chosen['usgs_id'], 'source': 'tnm', 'flown': [], 'points': None,
             'bytes': item.get('sizeInBytes'), 'published': item.get('publicationDate')} for item in chosen['items']]


def find_tiles():
    _, _, bounds, crs = dem_grid()
    grid, epsg = box(*bounds), CRS.from_user_input(crs.to_wkt()).to_epsg()
    lonlat = list(transform_bounds(crs, 'EPSG:4326', *bounds, densify_pts=21))
    found = get_json(STAC, {'collections': ['3dep-lidar-copc'], 'limit': 100, 'bbox': lonlat})
    project = USGS_PROJECT
    if project == 'auto':
        # The project matching the DEM's, else the most recently flown (usgs_3dep.py). An "auto" DEM's project is the one
        # terrain.py recorded.
        dem_project = CFG.terrain.dem_project if CFG.terrain.dem_project != 'auto' else (usgs_3dep.recorded(CFG) or {}).get('project')
        chosen = usgs_3dep.choose_lidar_sources(found['features'], tuple(lonlat), dem_project)
        if not chosen or chosen['source'] == 'tnm':
            return find_tiles_tnm(lonlat, dem_project, chosen)
        project = chosen['usgs_id']
        print(f'lidar_collection "auto": {project}' + ('' if chosen['matches_dem'] else f' (none matches the DEM project, {dem_project})'),
              flush=True)
    tiles = []
    for item in found['features']:
        p = item['properties']
        if p['3dep:usgs_id'] != project:
            continue
        footprint_epsg = CRS.from_json_dict(p['proj:projjson']).sub_crs_list[0].to_epsg()
        footprint = shape(p['proj:geometry'])
        if footprint_epsg != epsg:
            # A pinned project's tiles share the DEM's zone. An "auto" DEM reprojected into local_crs may not: compare the
            # footprint in the DEM's CRS; build() moves the points the same way.
            assert USGS_PROJECT == 'auto', f'{item["id"]} footprint is EPSG:{footprint_epsg}, not the DEM\'s EPSG:{epsg}'
            move = Transformer.from_crs(f'EPSG:{footprint_epsg}', f'EPSG:{epsg}', always_xy=True)
            footprint = transform_geometry(move.transform, footprint)
        overlap = footprint.intersection(grid).area
        if overlap > 0:
            tiles.append({'id': item['id'], 'href': item['assets']['data']['href'], 'usgs_project': p['3dep:usgs_id'],
                          'flown': [p['start_datetime'][:10], p['end_datetime'][:10]], 'points': p['pc:count'],
                          'overlap_m2': round(overlap)})
    return sorted(tiles, key=lambda t: t['id'])


#: Seconds to wait between The National Map's LAZ downloads, so a slow host that rate-limits (it answered 429 once) isn't hammered.
POLITE_PAUSE_S = 5
#: How long a 429 or 5xx waits at least, before the Retry-After the server names, if it names one.
BACKOFF_S = 30


def fetch(url, path, attempts=6, pause=time.sleep):
    """Downloads `url` to `path`, resuming what an earlier try left there (a Range request), and checking the length. A 429 or
    5xx waits for Retry-After, else BACKOFF_S doubled each try; other failures wait 10 s doubled."""
    for attempt in range(attempts):
        try:
            have = path.stat().st_size if path.exists() else 0
            headers = {'User-Agent': 'silva-canopy-height/1.0'}
            if have:
                headers['Range'] = f'bytes={have}-'
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as response:
                resumed = response.status == 206
                expected = response.headers.get('Content-Length')
                with path.open('ab' if resumed else 'wb') as out:
                    shutil.copyfileobj(response, out, 1 << 20)
            if expected and path.stat().st_size != (have if resumed else 0) + int(expected):
                raise OSError(f'{path.name}: {path.stat().st_size} bytes, {expected} more expected')
            return
        except urllib.error.HTTPError as error:
            if error.code == 416:   # asked for bytes past the end: the file was complete
                return
            if attempt == attempts - 1:
                raise
            if error.code == 429 or error.code >= 500:
                wait = max(BACKOFF_S * 2 ** attempt, int(error.headers.get('Retry-After') or 0) if error.headers else 0)
            else:
                wait = 10 * 2 ** attempt
            print(f'     HTTP {error.code}; waiting {wait} s', flush=True)
            pause(wait)
        except (urllib.error.URLError, OSError) as error:
            if attempt == attempts - 1:
                raise
            print(f'     {error}; retrying', flush=True)
            pause(10 * 2 ** attempt)


def tile_path(tile):
    return TILES / Path(urllib.parse.urlparse(tile['href']).path).name


def download():
    TILES.mkdir(parents=True, exist_ok=True)
    tiles = find_tiles()
    points = sum(t['points'] or 0 for t in tiles)
    print(f'{len(tiles)} tiles' + (f', {points / 1e6:.0f} million points' if points else ''), flush=True)
    token = get_json(SAS)['token'] if any(t.get('source') != 'tnm' for t in tiles) else None
    for number, tile in enumerate(tiles):
        path = tile_path(tile)
        if path.exists():
            print('HAVE', path.name, flush=True)
            continue
        print('GET ', path.name, f'({tile["bytes"] / 1e6:.0f} MB)' if tile.get('bytes') else '', flush=True)
        partial = path.with_suffix('.part')
        if tile.get('source') == 'tnm':
            fetch(tile['href'], partial)
            partial.rename(path)
            if number < len(tiles) - 1:
                time.sleep(POLITE_PAUSE_S)
        else:
            partial.unlink(missing_ok=True)
            fetch(f'{tile["href"]}?{token}', partial)
            partial.rename(path)
    (TILES / 'tiles.json').write_text(json.dumps(tiles, indent=2))


def read_crs(reader):
    """A LAZ file's CRS: the header's VLRs, else the end-of-file record (LAS 1.4's EVLRs) USGS's own LAZ keep it in.
    Raises when it names none: points in an unknown CRS can't be placed."""
    from laspy.vlrs.known import WktCoordinateSystemVlr
    crs = reader.header.parse_crs()
    if crs is None and reader.header.number_of_evlrs:
        for vlr in reader.read_evlrs() or []:
            if isinstance(vlr, WktCoordinateSystemVlr):
                crs = vlr.parse_crs()
    if crs is None:
        raise ValueError('the file names no coordinate system, in its header or at its end')
    return crs


def metres_per_unit(crs):
    """What one vertical unit of a compound CRS is in metres: 0.3048006096 for the "US survey foot" of USGS's state plane
    tiles, 1 for a CRS with no vertical part (a COPC tile in UTM is already in metres)."""
    if not crs.is_compound:
        return 1.0
    return float(crs.sub_crs_list[1].axis_info[0].unit_conversion_factor)


def gps_days(reader, points):
    """The first and last day (YYYY-MM-DD) of a chunk's returns by GPS time, or None when the file stores GPS week time
    (seconds in a week, which names no day). Adjusted standard GPS time counts seconds, less 1e9, from 1980-01-06."""
    from laspy.header import GpsTimeType
    if reader.header.global_encoding.gps_time_type != GpsTimeType.STANDARD or not hasattr(points, 'gps_time'):
        return None
    times = np.asarray(points.gps_time)
    if not len(times):
        return None
    start = datetime.datetime(1980, 1, 6, tzinfo=datetime.timezone.utc)
    day = lambda seconds: (start + datetime.timedelta(seconds=float(seconds) + 1e9)).date().isoformat()
    return day(times.min()), day(times.max())


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def build():
    import laspy
    from scipy import ndimage

    ground, profile, bounds, crs = dem_grid()
    grid_crs = CRS.from_user_input(crs.to_wkt())
    rows, cols = ground.shape
    has_ground = ground != profile['nodata']
    top = np.full(rows * cols, -np.inf, dtype='float64')
    returns = np.zeros(rows * cols, dtype='uint32')
    ground_sum = np.zeros(rows * cols, dtype='float64')
    ground_n = np.zeros(rows * cols, dtype='uint32')
    tiles = json.loads((TILES / 'tiles.json').read_text())
    project = ', '.join(sorted({tile['usgs_project'] for tile in tiles}))
    flown = CFG.terrain.flown_text(short=True)
    evidence, classes = [], {}
    for tile in tiles:
        path = tile_path(tile)
        days = []
        with laspy.open(path) as reader:
            tile_crs = read_crs(reader)
            horizontal, vertical = (tile_crs.sub_crs_list if tile_crs.is_compound else (tile_crs, None))
            to_grid = None if horizontal.to_epsg() == grid_crs.to_epsg() else Transformer.from_crs(horizontal, grid_crs, always_xy=True)
            to_metres = metres_per_unit(tile_crs)
            kept = 0
            for points in reader.chunk_iterator(5_000_000):
                cls = np.asarray(points.classification)
                for value, count in zip(*np.unique(cls, return_counts=True)):
                    classes[int(value)] = classes.get(int(value), 0) + int(count)
                keep = ~np.isin(cls, list(NOISE)) & ~np.asarray(points.withheld, dtype=bool)
                found = gps_days(reader, points)
                if found and keep.any():
                    days += list(found)
                x, y, z, cls = np.asarray(points.x)[keep], np.asarray(points.y)[keep], np.asarray(points.z)[keep] * to_metres, cls[keep]
                if to_grid:
                    x, y = to_grid.transform(x, y)
                col = np.floor(x - bounds.left).astype('int64')
                row = np.floor(bounds.top - y).astype('int64')
                inside = (col >= 0) & (col < cols) & (row >= 0) & (row < rows)
                cell, z, cls = row[inside] * cols + col[inside], z[inside], cls[inside]
                np.maximum.at(top, cell, z)
                np.add.at(returns, cell, 1)
                on_ground = cls == 2
                np.add.at(ground_sum, cell[on_ground], z[on_ground])
                np.add.at(ground_n, cell[on_ground], 1)
                kept += int(inside.sum())
        if not tile['flown'] and days:
            tile['flown'] = [min(days), max(days)]
        evidence.append({**tile, 'file': path.name, 'bytes': path.stat().st_size, 'sha256': sha256(path), 'crs': tile_crs.name,
                         'vertical_unit': vertical.axis_info[0].unit_name if vertical else None, 'points_in_grid': kept})
        print('READ', path.name, kept, flush=True)

    known = [tile['flown'] for tile in tiles if tile['flown']]
    if known:
        seen = [min(f[0] for f in known), max(f[1] for f in known)]
        if list(CFG.terrain.lidar_flown) != seen:
            print(f'NOTE the tiles were flown {seen[0]} to {seen[1]}; set [terrain] lidar_flown = {json.dumps(seen)} in property.toml',
                  flush=True)

    top, returns = top.reshape(rows, cols), returns.reshape(rows, cols)
    # Height above the DEM. Cells with no return borrow the highest of their neighbours, two cells out at most, since
    # quality-level-2 lidar leaves some 1 m cells empty; anything still empty stays no-data.
    height = np.where(np.isfinite(top) & has_ground, top - ground, np.nan)
    filled = height.copy()
    for _ in range(2):
        empty = np.isnan(filled)
        if not empty.any():
            break
        neighbours = ndimage.maximum_filter(np.nan_to_num(filled, nan=-np.inf), size=3)
        borrow = empty & np.isfinite(neighbours)
        filled[borrow] = neighbours[borrow]
    filled[~has_ground] = np.nan
    spikes = filled > MAX_HEIGHT
    filled[spikes] = ndimage.median_filter(np.nan_to_num(filled, nan=0), size=3)[spikes]
    filled = np.clip(filled, 0, None)
    stored = np.where(np.isnan(filled), NODATA, np.clip(np.round(filled / STEP), 0, NODATA - 1)).astype('uint8')
    out = profile.copy()
    out.update(dtype='uint8', nodata=NODATA, compress='deflate', predictor=1, zlevel=9, tiled=True, blockxsize=256, blockysize=256)
    with rasterio.open(OUT, 'w', **out) as dst:
        dst.write(stored, 1)
        dst.scales = (STEP,)
        dst.offsets = (0.0,)
        dst.units = ('metre',)
        dst.update_tags(1, DESCRIPTION=f'Canopy height above bare earth: stored value x {STEP} m. {NODATA} is no data.')
        dst.update_tags(SOURCE=f'USGS 3DEP lidar {project}{", flown " + flown if flown else ""}, highest non-noise return per '
                               f'cell, minus {CFG.terrain.dem_file}')

    # Ground returns against the DEM: the check that both share a vertical datum, units and grid.
    gn = ground_n.reshape(rows, cols)
    both = (gn > 0) & has_ground
    diff = (ground_sum.reshape(rows, cols)[both] / gn[both]) - ground[both]
    REPORT.mkdir(parents=True, exist_ok=True)
    summary = {
        'output': str(OUT.relative_to(ROOT)),
        'grid': {'crs': str(crs), 'bounds': list(bounds), 'width': cols, 'height': rows, 'pixel_m': 1.0, 'same_as': str(DEM.relative_to(ROOT))},
        'encoding': {'dtype': 'uint8', 'metres_per_step': STEP, 'nodata': NODATA},
        'sources': evidence, 'point_classes': dict(sorted(classes.items())),
        'cells_with_a_return': round(float((returns[has_ground] > 0).mean()), 4),
        'cells_filled_from_neighbours': round(float((np.isnan(height) & ~np.isnan(filled))[has_ground].mean()), 4),
        'cells_no_data': round(float(np.isnan(filled)[has_ground].mean()), 6),
        f'spikes_over_{MAX_HEIGHT:g}m_replaced': int(spikes.sum()),
        'returns_per_m2_median': float(np.median(returns[has_ground])),
        'ground_returns_minus_dem_m': {'cells': int(both.sum()), 'median': round(float(np.median(diff)), 3),
                                       'p05': round(float(np.percentile(diff, 5)), 3), 'p95': round(float(np.percentile(diff, 95)), 3)},
    }
    (REPORT / 'build.json').write_text(json.dumps(summary, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k != 'sources'}, indent=2), flush=True)


def current_core():
    pointer = json.loads((ROOT / 'data/map-current.json').read_text())
    return pointer['revision'], json.loads((ROOT / 'data/map-versions' / pointer['revision'] / 'core.geojson').read_text())


def check():
    """Canopy height inside the current map's meadows, buildings and forest stands, and a preview for review."""
    from rasterio.features import rasterize
    from PIL import Image, ImageDraw, ImageFont

    with rasterio.open(OUT) as src:
        stored, transform, crs = src.read(1), src.transform, src.crs
    height = np.where(stored == NODATA, np.nan, stored * STEP)
    to_grid = Transformer.from_crs('EPSG:4326', crs, always_xy=True).transform
    revision, core = current_core()
    from modules import stands as stands_module
    stand_info = {f['id']: f['properties'] for f in stands_module.plan_stands(CFG)}

    def in_grid(geometry):
        return shapely_transform(shape(geometry))

    def shapely_transform(geom):
        import shapely
        return shapely.transform(geom, lambda x, y: to_grid(x, y), interleaved=False)

    def stats(geoms):
        mask = rasterize([(g, 1) for g in geoms], out_shape=height.shape, transform=transform, fill=0, dtype='uint8').astype(bool)
        values = height[mask & np.isfinite(height)]
        if not values.size:
            return None
        return {'cells': int(values.size), 'median_m': round(float(np.median(values)), 1), 'p90_m': round(float(np.percentile(values, 90)), 1),
                'max_m': round(float(values.max()), 1), 'share_over_2m': round(float((values >= 2).mean()), 3),
                'share_over_5m': round(float((values >= 5).mean()), 3)}

    groups = {'meadows': {}, 'buildings': {}, 'stands': {}}
    stand_geoms, drawn = [], {'trails': [], 'meadows': [], 'stands': [], 'buildings': []}
    for feature in core['features']:
        g, p = feature.get('geometry'), feature['properties']
        if not g:
            continue
        basis = p.get('geometry_role') or ''
        if g['type'] in ('Polygon', 'MultiPolygon'):
            if 'meadow outline' in basis:
                groups['meadows'].setdefault(p.get('name') or feature['id'], []).append(in_grid(g)); drawn['meadows'].append(in_grid(g))
            elif basis == 'surveyed building outline':
                groups['buildings'].setdefault(p.get('name') or feature['id'], []).append(in_grid(g)); drawn['buildings'].append(in_grid(g))
            elif stands_module.is_stand(feature):
                info = stand_info.get(feature['id'], p)
                key = f"{p.get('name')} ({info.get('stand_cover')}, {info.get('size_class') or 'no size class'})"
                groups['stands'].setdefault(key, []).append(in_grid(g)); stand_geoms.append(in_grid(g)); drawn['stands'].append(in_grid(g))
        elif p.get('category') == 'existing':
            drawn['trails'].append(in_grid(g))
    result = {'revision': revision, 'raster': str(OUT.relative_to(ROOT)), 'whole_property_stands': stats(stand_geoms)}
    for name, members in groups.items():
        result[name] = {key: stats(geoms) for key, geoms in sorted(members.items())}
    tallest = np.unravel_index(np.nanargmax(height), height.shape)
    tx, ty = rasterio.transform.xy(transform, *tallest)
    lon, lat = Transformer.from_crs(crs, 'EPSG:4326', always_xy=True).transform(tx, ty)
    result['tallest_cell'] = {'height_m': float(height[tallest]), 'lon': round(lon, 6), 'lat': round(lat, 6)}
    REPORT.mkdir(parents=True, exist_ok=True)
    (REPORT / 'check.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2), flush=True)

    # Preview at 2 m: one green ramp, light for open ground to dark for the tallest trees, with stands (dark), meadows
    # (blue), trails (brown) and buildings (red) on top. A review image, not a map deliverable.
    ramp = np.array([[0xf3, 0xf1, 0xe7], [0xd9, 0xe8, 0xc4], [0xa9, 0xd0, 0x8e], [0x74, 0xb1, 0x5f], [0x45, 0x8d, 0x3e],
                     [0x24, 0x67, 0x2a], [0x10, 0x43, 0x1b]], dtype=float)
    stops = np.array([0, 2, 6, 12, 18, 24, 32], dtype=float)
    h = np.nan_to_num(height[::2, ::2], nan=0)
    rgb = np.stack([np.interp(h, stops, ramp[:, i]) for i in range(3)], axis=-1).astype('uint8')
    image = Image.fromarray(rgb)
    draw = ImageDraw.Draw(image)
    inverse = ~transform

    def pixels(coords):
        return [tuple(v / 2 for v in inverse * (x, y)) for x, y in coords]

    def rings(geom):
        for part in getattr(geom, 'geoms', [geom]):
            yield from [part.exterior, *part.interiors] if hasattr(part, 'exterior') else [part]

    for geom in drawn['stands']:
        for ring in rings(geom): draw.line(pixels(ring.coords), fill=(40, 40, 40), width=2)
    for geom in drawn['meadows']:
        for ring in rings(geom): draw.line(pixels(ring.coords), fill=(35, 80, 160), width=3)
    for geom in drawn['trails']:
        for ring in rings(geom): draw.line(pixels(ring.coords), fill=(140, 82, 38), width=2)
    for geom in drawn['buildings']:
        for ring in rings(geom): draw.polygon(pixels(ring.coords), outline=(178, 34, 34), width=2)
    font = ImageFont.load_default(size=14)
    x0, y0, w = 16, image.height - 56, 256
    draw.rectangle([x0 - 8, y0 - 24, x0 + w + 24, y0 + 40], fill=(255, 255, 255))
    draw.text((x0, y0 - 20), f'Canopy height, {CFG.terrain.lidar_label} (m)', fill=(30, 30, 30), font=font)
    for i in range(w):
        value = i / (w - 1) * stops[-1]
        draw.line([(x0 + i, y0), (x0 + i, y0 + 14)], fill=tuple(int(np.interp(value, stops, ramp[:, c])) for c in range(3)))
    for value in (0, 8, 16, 24, 32):
        x = x0 + value / stops[-1] * (w - 1)
        draw.text((x - 4, y0 + 18), str(value), fill=(30, 30, 30), font=font)
    image.save(REPORT / 'preview.jpg', quality=85, optimize=True)


if __name__ == '__main__':
    {'download': download, 'build': build, 'check': check}[sys.argv[1] if len(sys.argv) > 1 else 'build']()
