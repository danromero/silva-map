"""The hosted map's 3D trees, by the owner's direction on December 2, 2026 (prototypes/3d-trees, rounds 2 and 3): trees drawn as
trees, pleasing first and close to the data second. Where a drone survey's photo cloud measured them, each crown
keeps its own shape and color as a few soft lumps; everywhere else in the terrain's box, the owner's land and the neighbors', a
generic tree at each lidar treetop borrows the lumps of a real crown from the measured side. Hardwoods are lumps where their
points cluster; conifers are clean cones of tiers, as wide at the foot as their points reach. Buildings get squared walls and a
hipped roof from their own points, and treetops on a building are dropped as chimneys.

Writes cloud/public/trees3d/, which the Worker serves and cloud/src/client/trees3d.ts draws:

- index.json: the local origin, the files and what's in them.
- measured.bin: each measured tree, a 16-byte header then its lumps, 16 bytes each, the big ones first ("majors", all a far view
  draws). Header: east and north in the box (uint16 over the span), height and trunk top over the lidar's ground (cm, uint16), trunk
  radius (cm), lump count, majors, conifer (uint8 each), 4 spare. Lump: east and north (uint16 over the span), center over the
  lidar's ground there (cm, uint16), radii east, north and up (5 cm, uint8 each), turn, red, green, blue, kind (0 a hardwood lump,
  1 a conifer tier, 2 a conifer's tip), height within the crown (0 bottom to 255 top), 1 spare.
- templates.bin: 64 real crowns as lumps, 16 each of conifers and of red, orange-yellow and green hardwoods (the lidar's evergreen call
  and their color on the survey's day), majors first. Lump: east, up and south of the treetop over its height times 10,000 (int16), radii
  over the height times 500 (uint8), then as a measured lump.
- generic.bin: one tree in 9 bytes: east and north in the box (uint16, 5 cm), height in quarter meters, crown radius in tenths,
  template, turn and tint (uint8 each). Species from the tree's forest-plan stand mix, constrained by the lidar's evergreen call,
  heights grown by up to GROWTH_M since the lidar, crown widths from spacing.
- walls.geojson: each building's outline from its own points, squared to its axes, up to the eave, in the color the cloud saw.
- roofs.bin: the named buildings' ([features] eaves) walls and hipped roofs, from the eave to the height their points reach, on a 0.25 m
  grid square to each building; then every other building in the package's structures, roughly, two stories (other_buildings()):
  vertices of 20 bytes (east and north in the box, height over the lidar's ground at the building's middle, float32 each; normal,
  int8 each, and a spare; red, green, blue and a spare), then triangles as uint32 vertex numbers.

Without a drone survey (no [modules.trees_3d] grids), which is most properties, the lidar alone makes the scene: every tree is a
generic one, its place, height and spacing from the lidar's treetops, its crown one of 64 drawn from made-up points
(drawn_crowns()), and every building stands on its mapped footprint, to its [features] eaves height when it has one. measured.bin
is then empty. The `trees_3d` module's build runs this for such a pack.

With one, it needs the drone survey's cloud in GRIDS ([modules.trees_3d] grids, made by the survey module's cloud script), its measured
canopy grid ([modules.trees_3d] canopy) and its treetops ([modules.trees_3d] measured). Positions are in [area] local_crs; the
survey's own points are in [area] survey_crs. index.json's `source` is [modules.trees_3d] source, else a generic credit. A
surveyed property's is run by hand when the data changes, and its output is committed.

    .venv/bin/python scripts/trees_3d.py
"""
from pathlib import Path
import json, math, shutil
import numpy as np
import rasterio
from rasterio.features import shapes
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from scipy import ndimage
from scipy.spatial import cKDTree
from pyproj import Transformer
from shapely import contains_xy
from shapely.geometry import Point, mapping, shape
from shapely.ops import transform, unary_union
from canopy_trees import treetops
import property_config
from modules import stands as stands_module

#: index.json's `source` when [modules.trees_3d] source is unset.
SOURCE = "A drone survey's photo point cloud, the USGS lidar's ground and treetops, the stands' species mixes; scripts/trees_3d.py"

#: The same for a pack without a survey.
LIDAR_SOURCE = "The USGS lidar's ground and treetops, with drawn crowns; scripts/trees_3d.py"


def scenery_trees():
    """The lidar's treetops, canopy_trees.py's file, as the scenery reads it."""
    from scenery import TREES
    return TREES


def settings(config):
    """What this module reads from a property's settings: the local CRS, the survey's CRS, the eave heights of the buildings
    drawn with walls, in the order they're built, and the measured treetops' file, pack-relative (None when unset)."""
    own = config.modules.settings.get('trees_3d', {})
    return config.area.local_crs, config.area.survey_crs, dict(config.features.eaves), own.get('measured') or None


def survey(config):
    """The survey's files and the credit index.json names: the folder of its cloud's grids (sample.laz, highest.tif, clips/)
    and its measured canopy grid, pack-relative (None when unset), and the `source` text."""
    own = config.modules.settings.get('trees_3d', {})
    return own.get('grids') or None, own.get('canopy') or None, own.get('source') or (SOURCE if own.get('grids') else LIDAR_SOURCE)


CONFIG = property_config.load()
#: The pack: every file this reads and writes is in it. The trees go to the hosted map's copy, `<[paths] hosted>/trees3d`.
ROOT = CONFIG.pack_root
OUT = CONFIG.path(CONFIG.paths.hosted) / 'trees3d'
CRS, SURVEY_CRS, EAVES, MEASURED = settings(CONFIG)
GRIDS_PATH, CANOPY, SOURCE_TEXT = survey(CONFIG)
#: The survey cloud's grids, outside Git; None when the pack names none.
GRIDS = ROOT / GRIDS_PATH if GRIDS_PATH else None
#: Whether a drone survey measured part of the property. Without one, the lidar makes every tree.
SURVEYED = GRIDS is not None
FOOT = 0.3048006096012192
PER_GROUP = 16
TEMPLATE_LUMPS = 10
GROUPS = ['conifer', 'red', 'warm', 'green']
GROWTH_M = 4.2
SEAM_M = 3
SPREAD = 0.74
SPECIES = ['hemlock', 'white pine', 'sugar maple', 'red maple', 'red oak', 'birch', 'ash', 'aspen']
CONIFERS = {0, 1}
PLAN_NAMES = {'Hemlock': 0, 'White pine': 1, 'Sugar maple': 2, 'Red maple': 3, 'Red oak': 4, 'White birch': 5, 'Yellow birch': 5,
              'White ash': 6, 'Aspen': 7, 'Black cherry': 3}
DEFAULT_MIX = {1: 30, 3: 22, 2: 16, 0: 14, 4: 10, 5: 8}
#: Which crowns a species borrows in early fall: conifers for hemlock and pine; for hardwoods the color they most likely show.
GROUP_ODDS = {0: {'conifer': 1}, 1: {'conifer': 1}, 2: {'warm': .45, 'green': .55}, 3: {'red': .55, 'green': .45}, 4: {'green': .85, 'warm': .15},
              5: {'warm': .6, 'green': .4}, 6: {'warm': .6, 'green': .4}, 7: {'warm': .6, 'green': .4}}
#: Without a survey nobody has photographed the leaves, so the hardwoods are in summer green, a few of them lighter.
LIDAR_GROUP_ODDS = {k: odds if k in CONIFERS else {'green': .88, 'warm': .12} for k, odds in GROUP_ODDS.items()}
#: The drawn crowns' leaf colors, picked by eye: dull, because trees3d.ts makes every crown lusher.
DRAWN_COLORS = {'conifer': (62, 82, 56), 'red': (138, 84, 62), 'warm': (128, 128, 66), 'green': (88, 112, 58)}
STRUCTURES = CONFIG.path(CONFIG.paths.package) / 'native/structures.geojson'
# Every other building, roughly, by the owner's direction on December 2: two stories to the eave, a shed under 30 m² one; a hip at a
# common pitch; a few muted wall and roof tones, so the neighbors sit back from the named ones.
STORY_EAVES, SHED_M2, ROOF_PITCH, ROOF_RISE_MAX = (2.9, 5.8), 30, 0.55, 4.5
WALL_TONES = [(232, 228, 218), (222, 212, 190), (192, 189, 181), (206, 200, 188)]
ROOF_TONES = [(84, 87, 90), (96, 86, 78), (78, 89, 97), (106, 101, 96)]
TREE_DT = np.dtype([('e', '<u2'), ('n', '<u2'), ('h', '<u2'), ('trunk_top', '<u2'), ('trunk_r', 'u1'), ('lumps', 'u1'), ('majors', 'u1'),
                    ('conifer', 'u1'), ('pad', 'u1', (4,))])
LUMP_TAIL = [('turn', 'u1'), ('r', 'u1'), ('g', 'u1'), ('b', 'u1'), ('kind', 'u1'), ('ao', 'u1'), ('pad', 'u1')]
LUMP_DT = np.dtype([('e', '<u2'), ('n', '<u2'), ('h', '<u2'), ('rx', 'u1'), ('ry', 'u1'), ('rz', 'u1'), *LUMP_TAIL])
TEMPLATE_DT = np.dtype([('e', '<i2'), ('u', '<i2'), ('s', '<i2'), ('rx', 'u1'), ('ry', 'u1'), ('rz', 'u1'), *LUMP_TAIL])
ROOF_DT = np.dtype([('e', '<f4'), ('n', '<f4'), ('h', '<f4'), ('nx', 'i1'), ('ny', 'i1'), ('nz', 'i1'), ('pad', 'i1'), ('r', 'u1'), ('g', 'u1'),
                    ('b', 'u1'), ('pad2', 'u1')])


def grids():
    """The lidar's ground and canopy and the surveyed area, all on one 1 m grid."""
    with rasterio.open(ROOT / CONFIG.terrain.dem_file) as src:
        dem = src.read(1).astype('f8')
        tr = src.transform
    with rasterio.open(ROOT / CONFIG.terrain.canopy_file) as src:
        stored = src.read(1)
        lidar_canopy = np.where(stored == src.nodata, 0, stored * src.scales[0]).astype('f4')
    if not SURVEYED:
        measured = np.zeros(lidar_canopy.shape, bool)
    elif not CANOPY:
        raise SystemExit('trees_3d needs [modules.trees_3d] canopy, the survey\'s measured canopy grid, in property.toml.')
    else:
        with rasterio.open(ROOT / CANOPY) as src:
            measured = src.read(1) != src.nodata
    def ground(x, y):
        return ndimage.map_coordinates(dem, [(tr.f - np.asarray(y, 'f8')) / -tr.e - 0.5, (np.asarray(x, 'f8') - tr.c) / tr.a - 0.5], order=1, mode='nearest')
    return tr, ground, lidar_canopy, measured


def sample(classes):
    import laspy
    las = laspy.read(GRIDS / 'sample.laz')
    keep = np.isin(np.asarray(las.classification), classes)
    to_utm = Transformer.from_crs(SURVEY_CRS, CRS, always_xy=True)
    x, y = to_utm.transform(np.asarray(las.x)[keep], np.asarray(las.y)[keep])
    z = np.asarray(las.z)[keep] * FOOT
    rgb = np.stack([np.asarray(las.red)[keep], np.asarray(las.green)[keep], np.asarray(las.blue)[keep]], 1) // 256
    return x, y, z, rgb.astype('f4'), np.asarray(las.classification)[keep]


def stand_mixes():
    to_m = Transformer.from_crs('EPSG:4326', CRS, always_xy=True)
    pointer = json.loads((ROOT / 'data/map-current.json').read_text())
    core = json.loads((ROOT / 'data/map-versions' / pointer['revision'] / 'core.geojson').read_text())['features']
    geoms = {}
    for f in core:
        if stands_module.is_stand(f):
            geoms.setdefault(f['properties']['name'], []).append(transform(to_m.transform, shape(f['geometry'])))
    plan = {f['properties']['name']: f['properties'].get('species') or []
            for f in stands_module.plan_stands(CONFIG)}
    out = []
    for name, parts in geoms.items():
        mix = {}
        for s in plan.get(name, []):
            k = PLAN_NAMES.get(s['species'], 2)
            mix[k] = mix.get(k, 0) + s['percent']
        if mix:
            out.append((unary_union(parts), mix))
    return out


def hardwood_lumps(p, col, g, h, area, rng):
    """A hardwood as lumps where its points cluster, each as wide as they spread and reaching up to their top, over a darker body
    that fills the crown down to its base, which the photos rarely see."""
    from scipy.cluster.vq import kmeans2
    top = g + h
    base = min(float(np.percentile(p[:, 2], 5)), g + 0.45 * h)
    if len(p) > 5000:
        pick = rng.choice(len(p), 5000, replace=False)
        p, col = p[pick], col[pick]
    k = int(np.clip(area / 6, 4, 18))
    _, label = kmeans2(p, k, minit='++', seed=rng, iter=20)
    lumps = []
    for j in range(k):
        m = label == j
        if m.sum() < 10:
            continue
        q = p[m]
        rh = np.clip(q[:, :2].std(axis=0) * 2.1, 0.8, 5.5)
        rz = float(np.clip(max(q[:, 2].std() * 2.2, 0.7 * rh.mean()), 0.8, 5.0))
        cz = float(np.percentile(q[:, 2], 90)) - rz * 0.85
        lumps.append((*q[:, :2].mean(axis=0), cz, rh[0] * 1.1, rh[1] * 1.1, rz * 1.1, *col[m].mean(axis=0), 0))
    lumps.sort(key=lambda l: -l[3] * l[4] * l[5])
    cxy = p[:, :2].mean(axis=0)
    reach = float(np.percentile(np.hypot(p[:, 0] - cxy[0], p[:, 1] - cxy[1]), 80))
    upper = float(np.percentile(p[:, 2], 60))
    # The body takes the biggest lump's color, darker, so a red maple's insides aren't the olive average of its red and green points.
    body = (*cxy, (base + upper) / 2, reach * 0.75, reach * 0.75, max((upper - base) / 2, 1.0), *(np.array(lumps[0][6:9]) * 0.8 if lumps else col.mean(axis=0) * 0.72), 0)
    lumps = np.array([body, *lumps], 'f8')
    majors = min(4, len(lumps))
    return lumps, majors, base, top


def conifer_lumps(p, col, tx, ty, g, h):
    """A conifer as a cone of tiers, as wide at its foot as the crown's points reach there, and a tip."""
    top = g + h
    base = max(g + 1.0, min(float(np.percentile(p[:, 2], 5)), g + 0.35 * h))
    length = top - base
    n = int(np.clip(round(length / 2.2), 3, 9))
    tip = 0.16 * length
    edges = np.linspace(base, top - tip, n + 1)
    tall = edges[1] - edges[0]
    radial = np.hypot(p[:, 0] - tx, p[:, 1] - ty)
    band = np.clip(np.searchsorted(edges, p[:, 2]) - 1, 0, n - 1)
    width, color = np.full(n, np.nan), np.tile(col.mean(axis=0), (n, 1))
    for b in range(n):
        m = (band == b) & (p[:, 2] < top - tip)
        if m.sum() >= 6:
            width[b] = np.percentile(radial[m], 85)
            color[b] = col[m].mean(axis=0)
    known = ~np.isnan(width)
    width = np.interp(np.arange(n), np.flatnonzero(known), width[known]) if known.any() else h * 0.18 * np.linspace(1, 0.4, n)
    # Drawn as a clean cone, pleasing before exact: as wide at its foot as the points reach there, but no wider than a third of
    # the tree's height or half its crown's length, narrowing evenly toward the tip, each tier keeping a little of its own width.
    foot = float(np.clip(width[:2].max(), 0.8, min(0.3 * h, 0.5 * length)))
    cone = foot * (1 - 0.78 * np.arange(n) / max(n - 1, 1))
    width = np.clip(cone * np.clip(width / np.maximum(cone, 1e-6), 0.9, 1.1), 0.6, None)
    tiers = [(tx, ty, edges[b] + tall * 0.35, width[b], width[b], tall * 1.25, *(color[b] * (0.82 + 0.18 * b / max(n - 1, 1))), 1) for b in range(n)]
    spire = (tx, ty, top - tip * 0.55, max(0.35, width[-1] * 0.45), max(0.35, width[-1] * 0.45), tip * 0.6, *color[-1], 2)
    # A far view draws every other tier and the tip.
    order = [*range(0, n, 2), *range(1, n, 2)]
    lumps = np.array([tiers[order[0]], spire, *[tiers[i] for i in order[1:]]], 'f8')
    majors = 1 + 1 + len(range(2, n, 2))
    return lumps, majors, base, top


def crowns(box, ground, x, y, z, rgb, cls, avoid):
    """Every measured crown, cut by watershed from the measured side's 0.5 m surface, as lumps; and 64 of them, sorted into groups
    and kept relative to their treetops, as the generic trees' templates."""
    from skimage.segmentation import watershed
    if not MEASURED:
        raise SystemExit('trees_3d needs [modules.trees_3d] measured, a file of measured treetops, in property.toml.')
    trees = json.loads((ROOT / MEASURED).read_text())['trees']
    tx = np.array([t[0] for t in trees]); ty = np.array([t[1] for t in trees])
    cell = 0.5
    x0, y1 = tx.min() - 20, ty.max() + 20
    cols, rows = int((tx.max() + 20 - x0) / cell), int((y1 - (ty.min() - 20)) / cell)
    gtr = from_origin(x0, y1, cell, cell)
    with rasterio.open(GRIDS / 'highest.tif') as src:
        surface = np.full((rows, cols), np.nan, 'f4')
        reproject(src.read(1) * FOOT, surface, src_transform=src.transform, src_crs=src.crs, dst_transform=gtr, dst_crs=CRS,
                  src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.max)
    rr, cc = np.mgrid[0:rows, 0:cols]
    chm = np.nan_to_num(surface - ground(x0 + (cc.ravel() + 0.5) * cell, y1 - (rr.ravel() + 0.5) * cell).reshape(rows, cols))
    smooth = ndimage.gaussian_filter(chm, 1.0)
    markers = np.zeros((rows, cols), 'i4')
    for i, t in enumerate(trees, 1):
        markers[int((y1 - t[1]) / cell), int((t[0] - x0) / cell)] = i
    labels = watershed(-smooth, markers, mask=smooth > 2.0)
    leafy = np.isin(cls, (3, 4, 5))
    lx, ly, lz, lrgb = x[leafy], y[leafy], z[leafy], rgb[leafy]
    pr, pc = ((y1 - ly) / cell).astype(int), ((lx - x0) / cell).astype(int)
    ok = (pr >= 0) & (pr < rows) & (pc >= 0) & (pc < cols)
    owner = np.zeros(len(lx), 'i4')
    owner[ok] = labels[pr[ok], pc[ok]]
    order = np.argsort(owner, kind='stable')
    starts = np.searchsorted(owner[order], np.arange(len(trees) + 2))
    areas = np.bincount(labels.ravel(), minlength=len(trees) + 1) * cell * cell
    rng = np.random.default_rng(2286)
    west, south, span_e, span_n = box
    blocks, candidates, skipped = [], {g: [] for g in GROUPS}, 0
    for i, t in enumerate(trees, 1):
        idx = order[starts[i]:starts[i + 1]]
        cx_, cy_, h, evergreen = t[:4]
        if avoid.contains(Point(cx_, cy_)):
            skipped += 1
            continue
        g = float(ground([cx_], [cy_])[0])
        idx = idx[(lz[idx] - g) > 1.5]
        if len(idx) < 40 or h < 3:
            skipped += 1
            continue
        p = np.column_stack([lx[idx], ly[idx], lz[idx]])
        col = lrgb[idx]
        conifer = evergreen == 1
        if conifer:
            lumps, majors, base, top = conifer_lumps(p, col, cx_, cy_, g, h)
        else:
            lumps, majors, base, top = hardwood_lumps(p, col, g, h, max(areas[i], 4.0), rng)
        head = np.zeros(1, TREE_DT)
        head['e'], head['n'] = round((cx_ - west) / span_e * 65535), round((cy_ - south) / span_n * 65535)
        head['h'] = round(h * 100)
        head['trunk_top'] = round((base - g + 0.25 * (top - base)) * 100)
        head['trunk_r'] = round(float(np.clip(0.012 * h + 0.06, 0.1, 0.4)) * 100)
        head['lumps'], head['majors'], head['conifer'] = len(lumps), majors, int(conifer)
        rec = np.zeros(len(lumps), LUMP_DT)
        rec['e'] = np.round((lumps[:, 0] - west) / span_e * 65535).clip(0, 65535)
        rec['n'] = np.round((lumps[:, 1] - south) / span_n * 65535).clip(0, 65535)
        rec['h'] = np.round((lumps[:, 2] - ground(lumps[:, 0], lumps[:, 1])) * 100).clip(0, 65535)
        for k, name in enumerate(('rx', 'ry', 'rz')):
            rec[name] = np.round(lumps[:, 3 + k] / 0.05).clip(1, 255)
        rec['r'], rec['g'], rec['b'] = [np.round(lumps[:, 6 + k]).clip(0, 255) for k in range(3)]
        rec['kind'] = lumps[:, 9]
        rec['ao'] = np.round(np.clip((lumps[:, 2] - base) / max(top - base, 1), 0, 1) * 255)
        blocks.append(head.tobytes() + rec.tobytes())
        # Templates: full crowns of good size, grouped by their fall color.
        if h >= 12 and len(idx) >= 1500 and areas[i] >= 30:
            mean = col.mean(axis=0)
            group = 'conifer' if conifer else 'red' if mean[0] > 1.08 * mean[1] else 'warm' if mean[0] > 0.93 * mean[1] else 'green'
            candidates[group].append((lumps, majors, base, cx_, cy_, g, h))
    (OUT / 'measured.bin').write_bytes(b''.join(blocks))
    info = write_templates(candidates, rng)
    return {'trees': len(blocks), 'skipped': skipped, 'lumps': int(sum((len(b) - 16) // 16 for b in blocks))}, info, {g: len(c) for g, c in candidates.items()}


def write_templates(candidates, rng):
    """templates.bin, from up to PER_GROUP of each group's crowns, and index.json's list of them."""
    records, info = [], []
    for group in GROUPS:
        picks = candidates[group]
        rng.shuffle(picks)
        for lumps, majors, base, cx_, cy_, g, h in picks[:PER_GROUP]:
            # Every generic tree borrows these: the ten biggest lumps of each are most of its look.
            lumps = lumps[:TEMPLATE_LUMPS]
            rec = np.zeros(len(lumps), TEMPLATE_DT)
            rec['e'] = np.round((lumps[:, 0] - cx_) / h * 10000)
            rec['u'] = np.round((lumps[:, 2] - g) / h * 10000)
            rec['s'] = np.round(-(lumps[:, 1] - cy_) / h * 10000)
            for k, name in enumerate(('rx', 'ry', 'rz')):
                rec[name] = np.round(lumps[:, 3 + k] / h * 500).clip(1, 255)
            rec['r'], rec['g'], rec['b'] = [np.round(lumps[:, 6 + k]).clip(0, 255) for k in range(3)]
            rec['kind'] = lumps[:, 9]
            rec['ao'] = np.round(np.clip((lumps[:, 2] - base) / max(g + h - base, 1), 0, 1) * 255)
            records.append(rec.tobytes())
            reach = np.hypot(lumps[:, 0] - cx_, lumps[:, 1] - cy_) + np.maximum(lumps[:, 3], lumps[:, 4])
            info.append({'group': group, 'lumps': int(len(lumps)), 'majors': int(majors), 'radius': round(float(np.percentile(reach, 90)) / h, 3),
                         'base': round((base - g) / h, 3)})
    (OUT / 'templates.bin').write_bytes(b''.join(records))
    return info


def drawn_crowns():
    """Templates for a pack without a survey: PER_GROUP made-up crowns a group, each a cloud of made-up points on a crown's shape,
    put through the same lumps as a measured one. No property's survey is in them. Returns what crowns() does, with no
    measured trees."""
    rng = np.random.default_rng(64)
    candidates = {g: [] for g in GROUPS}
    for group in GROUPS:
        for _ in range(PER_GROUP):
            h = float(rng.uniform(16, 26))
            leaf = np.array(DRAWN_COLORS[group]) * rng.uniform(0.9, 1.1, 3)
            turn = rng.uniform(0, 2 * math.pi, 2400)
            if group == 'conifer':
                # A cone's outside: wide at the foot, more points low down, where there is more of it.
                foot, up = h * rng.uniform(0.15, 0.21), 1 - np.sqrt(rng.uniform(0, 1, 2400))
                z = h * (0.16 + 0.84 * up)
                reach = foot * (1 - up) * rng.uniform(0.75, 1.05, 2400)
                p = np.column_stack([reach * np.cos(turn), reach * np.sin(turn), z])
            else:
                # A rounded crown of boughs: a leader, and a ring of them lower down, each a ball of leaves.
                wide, boughs = h * rng.uniform(0.2, 0.27), int(rng.integers(6, 10))
                around = np.arange(boughs) * 2 * math.pi / boughs + rng.uniform(-0.3, 0.3, boughs)
                out = wide * rng.uniform(0.5, 0.75, boughs)
                middles = np.column_stack([out * np.cos(around), out * np.sin(around), h * rng.uniform(0.48, 0.76, boughs)])
                middles = np.vstack([[0, 0, h * 0.82], middles])
                size = np.append(h * 0.14, h * rng.uniform(0.1, 0.15, boughs))
                bough = rng.integers(0, boughs + 1, 2400)
                way = rng.normal(size=(2400, 3))
                way /= np.linalg.norm(way, axis=1)[:, None]
                p = middles[bough] + way * size[bough][:, None]
                p[:, 2] = np.minimum(p[:, 2], h)
            # Lighter toward the top, as the sun has it, and a little uneven.
            color = np.clip(leaf * (0.82 + 0.3 * p[:, 2:] / h) + rng.normal(0, 5, (2400, 1)), 0, 255)
            if group == 'conifer':
                lumps, majors, base, _top = conifer_lumps(p, color, 0.0, 0.0, 0.0, h)
            else:
                lumps, majors, base, _top = hardwood_lumps(p, color, 0.0, h, math.pi * wide ** 2, rng)
            candidates[group].append((lumps, majors, base, 0.0, 0.0, 0.0, h))
    (OUT / 'measured.bin').write_bytes(b'')
    return {'trees': 0, 'skipped': 0, 'lumps': 0}, write_templates(candidates, rng), {g: 0 for g in GROUPS}


def generic_trees(tr, ground, lidar_canopy, measured, template_info, avoid):
    xs, ys, hs = treetops(lidar_canopy, tr)
    keep_out = ~ndimage.binary_dilation(measured, iterations=SEAM_M)
    rows, cols = rasterio.transform.rowcol(tr, xs, ys)
    rows, cols = np.clip(np.asarray(rows), 0, lidar_canopy.shape[0] - 1), np.clip(np.asarray(cols), 0, lidar_canopy.shape[1] - 1)
    every = np.column_stack([xs, ys])
    sel = keep_out[rows, cols] & (hs >= 5) & ~contains_xy(avoid, xs, ys)
    gaps, _ = cKDTree(every).query(every[sel], k=4)
    xs, ys, hs = xs[sel], ys[sel], hs[sel]
    # canopy_trees.py tells evergreens from hardwoods, which takes a forest plan's stands: a pack without them has no such file.
    if SURVEYED or (ROOT / scenery_trees()).exists():
        placed = np.array(json.loads((ROOT / scenery_trees()).read_text())['trees'])
        dist, nearest = cKDTree(placed[:, :2]).query(np.column_stack([xs, ys]), distance_upper_bound=2.0)
        evergreen = np.where(np.isfinite(dist), placed[np.minimum(nearest, len(placed) - 1), 3], -1)
    else:
        evergreen = np.full(len(xs), -1)
    group_odds, growth = (GROUP_ODDS, GROWTH_M) if SURVEYED else (LIDAR_GROUP_ODDS, 0.0)
    mixes = stand_mixes()
    by_group = {g: [i for i, t in enumerate(template_info) if t['group'] == g] for g in GROUPS}
    rng = np.random.default_rng(2286)
    west, south = tr.c, tr.f + tr.e * lidar_canopy.shape[0]
    span_e, span_n = lidar_canopy.shape[1] * tr.a, lidar_canopy.shape[0] * -tr.e
    rec = np.zeros(len(xs), dtype=[('e', '<u2'), ('n', '<u2'), ('h', 'u1'), ('r', 'u1'), ('t', 'u1'), ('a', 'u1'), ('k', 'u1')])
    counts = {}
    for i, (x, y, h, e) in enumerate(zip(xs, ys, hs, evergreen)):
        mix = next((m for poly, m in mixes if poly.contains(Point(x, y))), None) or DEFAULT_MIX
        pool = {k: v for k, v in mix.items() if e < 0 or (k in CONIFERS) == (e == 1)} or ({0: 1, 1: 1} if e == 1 else {2: 1, 3: 1, 4: 1})
        keys = list(pool)
        p = np.array([pool[k] for k in keys], 'f8')
        species = int(rng.choice(keys, p=p / p.sum()))
        counts[SPECIES[species]] = counts.get(SPECIES[species], 0) + 1
        odds = group_odds[species]
        group = rng.choice(list(odds), p=np.array(list(odds.values())) / sum(odds.values()))
        pool_t = by_group.get(group) or by_group['green']
        grown = h + growth * min(1.0, h / 15)
        crown = float(np.clip(gaps[i, 1:].mean() * SPREAD, 0.12 * grown, 0.55 * grown))
        rec[i] = (round((x - west) / span_e * 65535), round((y - south) / span_n * 65535), min(255, round(grown * 4)), min(255, round(crown * 10)),
                  int(rng.choice(pool_t)), int(rng.integers(256)), int(rng.integers(256)))
    (OUT / 'generic.bin').write_bytes(rec.tobytes())
    return {'count': int(len(xs)), 'by_species': counts, 'span_m': [span_e, span_n], 'growth_m': growth}


def walls(ground, box):
    """Each building's walls (an outline from its own points, inset under the eaves, up to the eave) and a clean hipped roof over
    it, both squared to the building's own axes: pleasing before exact, by the owner's direction on December 2. The roof rises from the
    eave at the walls to the height the points reach, in the roof's own color. The walls are in the roofs' mesh, standing on the
    same ground, from below the lowest corner's drawn ground to the eave; walls.geojson keeps their outlines."""
    import laspy
    import shapely
    from shapely import affinity
    west, south = box[0], box[1]
    to_utm = Transformer.from_crs(SURVEY_CRS, CRS, always_xy=True)
    to_geo = Transformer.from_crs(CRS, 'EPSG:4326', always_xy=True)
    from shapely.geometry.polygon import orient
    features, verts, tris, roofs, footprints = [], [], [], [], []
    for name in EAVES:
        las = laspy.read(GRIDS / 'clips' / f'{name.lower()}.laz')
        cls = np.asarray(las.classification)
        x, y = to_utm.transform(np.asarray(las.x), np.asarray(las.y))
        z = np.asarray(las.z) * FOOT
        rgb = np.stack([np.asarray(las.red), np.asarray(las.green), np.asarray(las.blue)], 1) // 256
        bld = cls == 6
        # The building's own axes, from its points' smallest enclosing rectangle; everything below is squared to them.
        rect = shapely.MultiPoint(np.column_stack([x[bld], y[bld]])).minimum_rotated_rectangle
        ring = np.asarray(rect.exterior.coords)
        side = max(range(4), key=lambda i: np.hypot(*(ring[i + 1] - ring[i])))
        theta = math.degrees(math.atan2(*(ring[side + 1] - ring[side])[::-1]))
        origin = rect.centroid
        u, v = ((np.column_stack([x, y]) - [origin.x, origin.y]) @ np.array([[math.cos(math.radians(theta)), -math.sin(math.radians(theta))],
                                                                          [math.sin(math.radians(theta)), math.cos(math.radians(theta))]])).T
        cell = 0.25
        bu0, bv1 = u[bld].min() - 1, v[bld].max() + 1
        c_, r_ = ((u[bld] - bu0) / cell).astype(int), ((bv1 - v[bld]) / cell).astype(int)
        grid = np.zeros((r_.max() + 3, c_.max() + 3), bool)
        grid[r_, c_] = True
        grid = ndimage.binary_fill_holes(ndimage.binary_closing(grid, iterations=4))
        grid = ndimage.binary_opening(grid, iterations=2)
        labels, _ = ndimage.label(grid)
        biggest = labels == (np.argmax(np.bincount(labels.ravel())[1:]) + 1)
        outline = max((shape(g) for g, _v in shapes(biggest.astype('u1'), mask=biggest, transform=from_origin(bu0, bv1, cell, cell))), key=lambda g: g.area)
        outline = outline.simplify(0.3)
        back = lambda geom: affinity.translate(affinity.rotate(geom, theta, origin=(0, 0)), origin.x, origin.y)
        inset = outline.buffer(-0.4, join_style=2)
        if inset.geom_type != 'Polygon':
            inset = max(inset.geoms, key=lambda g: g.area)
        wall = back(inset)
        hag = z - ground(x, y)
        on_wall = bld & contains_xy(wall.exterior.buffer(0.7), x, y) & (hag > 0.6) & (hag < EAVES[name] - 0.3)
        color = [220, 216, 205]
        if on_wall.sum() > 50:
            median = np.median(rgb[on_wall], axis=0)
            saturated = (median.max() - median.min()) / max(median.max(), 1) > 0.3
            color = [int(c) for c in (median if saturated else np.percentile(rgb[on_wall], 70, axis=0))]
        geo = transform(to_geo.transform, wall)
        features.append({'type': 'Feature', 'properties': {'name': name, 'eave': EAVES[name], 'color': '#%02x%02x%02x' % tuple(color)},
                         'geometry': json.loads(json.dumps(mapping(geo)))})
        # The roof, over the ground at the walls' middle as MapLibre stands them: a hip from the eave at the walls, rising evenly
        # with the distance in from the outline to the 95th percentile of the roof's points, on a grid square to the building.
        mid = wall.centroid
        g0 = float(ground([mid.x], [mid.y])[0])
        eave = EAVES[name]
        sel = bld & (hag > eave * 0.6)
        ridge = max(float(np.percentile(z[sel] - g0, 95)), eave + 1.0)
        # Points along the outline every quarter meter and on a grid inside it, triangulated, so the roof's edge is the outline's.
        from scipy.spatial import Delaunay
        edge = np.asarray(shapely.segmentize(outline, cell).exterior.coords)[:-1]
        ou0, ov0, ou1, ov1 = outline.bounds
        U, V = np.meshgrid(np.arange(ou0 + cell / 2, ou1, cell), np.arange(ov0 + cell / 2, ov1, cell))
        inner = shapely.contains_xy(outline.buffer(-cell * 0.4, join_style=2), U, V)
        pts = np.vstack([edge, np.column_stack([U[inner], V[inner]])])
        simplices = Delaunay(pts).simplices
        middle_ = pts[simplices].mean(axis=1)
        simplices = simplices[shapely.contains_xy(outline, middle_[:, 0], middle_[:, 1])]
        depth = shapely.distance(outline.exterior, shapely.points(pts))
        slope = (ridge - eave) / max(float(depth.max()) - 0.4, 0.5)
        height = eave + slope * (depth - 0.4)
        roof_rgb = np.median(rgb[sel], axis=0) if sel.sum() > 20 else np.array([120, 116, 110])
        roof_rgb = roof_rgb * min(1.0, 0.7 * 255 / max(roof_rgb.max(), 1))
        X = origin.x + pts[:, 0] * math.cos(math.radians(theta)) - pts[:, 1] * math.sin(math.radians(theta))
        Y = origin.y + pts[:, 0] * math.sin(math.radians(theta)) + pts[:, 1] * math.cos(math.radians(theta))
        offset = sum(len(r) for r in verts)
        rec = np.zeros(len(pts), ROOF_DT)
        rec['e'], rec['n'], rec['h'] = X - west, Y - south, height
        rec['nz'] = 127  # Drawn flat-shaded from the facets themselves; the normal only says which way is out.
        for k, channel in enumerate(('r', 'g', 'b')):
            rec[channel] = int(round(roof_rgb[k]))
        t = simplices.astype('i8') + offset
        # The walls: a quad per side of the inset outline, from below the lowest corner's drawn ground (steepened as the map's) up
        # to the eave, facing out.
        ring = np.asarray(orient(wall, 1.0).exterior.coords)
        foot = float(((ground(ring[:, 0], ring[:, 1]) - g0) * 1.5).min()) - 0.5
        sides, quads = wall_quads(ring, foot, eave, color, west, south, offset + len(pts))
        rec = np.concatenate([rec, sides])
        t = np.concatenate([t, quads])
        footprints.append(back(outline).buffer(0.5))
        verts.append(rec)
        tris.append(t.astype('<u4'))
        roofs.append({'name': name, 'middle': [round(mid.x - west, 2), round(mid.y - south, 2)], 'vertices': int(len(rec)), 'triangles': int(len(t)),
                      'top_m': round(float(height.max()), 2)})
    (OUT / 'walls.geojson').write_text(json.dumps({'type': 'FeatureCollection', 'features': features}, separators=(',', ':')))
    return [f['properties'] for f in features], verts, tris, roofs, footprints


def wall_quads(ring, foot, eave, color, west, south, first):
    """A quad per side of a counterclockwise ring, from `foot` to `eave` over the building's middle, facing out: vertices and
    triangles numbered from `first`."""
    sides = np.zeros((len(ring) - 1) * 4, ROOF_DT)
    quads = []
    for j in range(len(ring) - 1):
        (ax, ay), (bx, by) = ring[j], ring[j + 1]
        out = np.array([by - ay, ax - bx]) / max(math.hypot(bx - ax, by - ay), 1e-6)
        for k, (px, py, ph) in enumerate(((ax, ay, foot), (bx, by, foot), (bx, by, eave), (ax, ay, eave))):
            v_ = sides[j * 4 + k]
            v_['e'], v_['n'], v_['h'] = px - west, py - south, ph
            v_['nx'], v_['ny'] = int(round(out[0] * 127)), int(round(out[1] * 127))
            v_['r'], v_['g'], v_['b'] = color
        o = first + j * 4
        quads += [(o, o + 1, o + 2), (o, o + 2, o + 3)]
    return sides, np.array(quads, 'i8')


def hip_roof(outline, eave):
    """A hipped roof over a counterclockwise outline: points and triangles. A near rectangle takes the exact hip, ridge along its
    long side; anything else rises with the distance in from the outline on a coarse grid."""
    import shapely
    from scipy.spatial import Delaunay
    ring = np.asarray(outline.exterior.coords)[:-1]
    if len(ring) == 4:
        a, b, c, d = ring
        if np.hypot(*(b - a)) < np.hypot(*(c - b)):
            a, b, c, d = b, c, d, a
        half = np.hypot(*(c - b)) / 2
        along = (b - a) / max(np.hypot(*(b - a)), 1e-6)
        rise = min(half * ROOF_PITCH, ROOF_RISE_MAX)
        r1, r2 = (a + d) / 2 + along * min(half, np.hypot(*(b - a)) / 2), (b + c) / 2 - along * min(half, np.hypot(*(b - a)) / 2)
        pts = np.array([a, b, c, d, r1, r2])
        heights = np.array([eave] * 4 + [eave + rise] * 2)
        return pts, heights, np.array([(0, 1, 5), (0, 5, 4), (1, 2, 5), (2, 3, 4), (2, 4, 5), (3, 0, 4)], 'i8')
    cell = float(np.clip(math.sqrt(outline.area) / 6, 1.0, 3.0))
    edge = np.asarray(shapely.segmentize(outline, cell).exterior.coords)[:-1]
    x0, y0, x1, y1 = outline.bounds
    X, Y = np.meshgrid(np.arange(x0 + cell / 2, x1, cell), np.arange(y0 + cell / 2, y1, cell))
    inner = shapely.contains_xy(outline.buffer(-cell * 0.4, join_style=2), X, Y)
    pts = np.vstack([edge, np.column_stack([X[inner], Y[inner]])])
    simplices = Delaunay(pts).simplices
    middle = pts[simplices].mean(axis=1)
    simplices = simplices[shapely.contains_xy(outline, middle[:, 0], middle[:, 1])]
    depth = shapely.distance(outline.exterior, shapely.points(pts))
    return pts, eave + np.minimum(depth * ROOF_PITCH, ROOF_RISE_MAX), simplices.astype('i8')


def other_buildings(ground, box, first):
    """Every structure in the map package whose footprint is inside the box, other than those in [features] eaves when a survey
    measured them (walls()), roughly: walls straight up from the footprint, simplified to 0.3 m
    and squared to its smallest rotated rectangle where it nearly fills one, and a hipped roof (STORY_EAVES and the tones above)."""
    import shapely
    import zlib
    from shapely.geometry.polygon import orient
    west, south = box[0], box[1]
    to_utm = Transformer.from_crs('EPSG:4326', CRS, always_xy=True)
    inside = shapely.box(west + 2, south + 2, west + box[2] - 2, south + box[3] - 2)
    verts, tris, roofs, footprints = [], [], [], []
    drawn = json.loads(STRUCTURES.read_text())['features']
    # Footprints added from a file (map_layers.py), but not one the map already draws as a named building.
    named = [shape(f['geometry']) for f in drawn]
    for path in sorted(STRUCTURES.parent.glob('layer_*.geojson')):
        drawn += [f for f in json.loads(path.read_text())['features'] if f['properties']['kind'] == 'buildings'
                  and not any(shape(f['geometry']).intersects(other) for other in named)]
    for feature in drawn:
        name = feature['properties']['name']
        if SURVEYED and name in EAVES:
            continue
        poly = transform(to_utm.transform, shape(feature['geometry']))
        if poly.geom_type != 'Polygon':
            poly = max(poly.geoms, key=lambda g: g.area)
        if not inside.contains(poly) or poly.area < 3:
            continue
        poly = poly.simplify(0.3)
        rect = poly.minimum_rotated_rectangle
        outline = orient(rect if poly.area / rect.area >= 0.85 else poly, 1.0)
        eave = EAVES.get(name) or (STORY_EAVES[0] if poly.area < SHED_M2 else STORY_EAVES[1])
        seed = zlib.crc32(feature['properties']['id'].encode())
        wall_rgb, roof_rgb = WALL_TONES[seed % 4], ROOF_TONES[(seed >> 4) % 4]
        mid = outline.centroid
        g0 = float(ground([mid.x], [mid.y])[0])
        pts, heights, faces = hip_roof(outline, eave)
        rec = np.zeros(len(pts), ROOF_DT)
        rec['e'], rec['n'], rec['h'], rec['nz'] = pts[:, 0] - west, pts[:, 1] - south, heights, 127
        rec['r'], rec['g'], rec['b'] = roof_rgb
        ring = np.asarray(outline.exterior.coords)
        foot = float(((ground(ring[:, 0], ring[:, 1]) - g0) * 1.5).min()) - 0.5
        sides, quads = wall_quads(ring, foot, eave, wall_rgb, west, south, first + len(pts))
        rec = np.concatenate([rec, sides])
        faces = np.concatenate([faces + first, quads])
        first += len(rec)
        verts.append(rec)
        tris.append(faces.astype('<u4'))
        footprints.append(outline.buffer(1.0))
        roofs.append({'name': name, 'middle': [round(mid.x - west, 2), round(mid.y - south, 2)], 'vertices': int(len(rec)),
                      'triangles': int(len(faces)), 'top_m': round(float(heights.max()), 2)})
    return verts, tris, roofs, footprints


def mercator_fit(west, south, span_e, span_n):
    """MapLibre's Web Mercator (0 to 1) as an affine function of east and north meters from the origin, fitted over the box: UTM's
    grid turns from Mercator's away from its zone's middle, which over the box can put trees tens of meters off."""
    to_geo = Transformer.from_crs(CRS, 'EPSG:4326', always_xy=True)
    e, n = np.meshgrid(np.linspace(0, span_e, 21), np.linspace(0, span_n, 21))
    lon, lat = to_geo.transform(west + e.ravel(), south + n.ravel())
    mx = (np.asarray(lon) + 180) / 360
    my = (180 - np.degrees(np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)))) / 360
    A = np.column_stack([np.ones(e.size), e.ravel(), n.ravel()])
    cx, *_ = np.linalg.lstsq(A, mx, rcond=None)
    cy, *_ = np.linalg.lstsq(A, my, rcond=None)
    lat_c = float(np.mean(lat))
    meter = 1 / (40075016.68557849 * math.cos(math.radians(lat_c)))
    error = float(np.max(np.hypot(A @ cx - mx, A @ cy - my)) / meter)
    return {'x': [float(v) for v in cx], 'y': [float(v) for v in cy], 'meter': meter, 'max_error_m': round(error, 3)}


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    tr, ground, lidar_canopy, measured = grids()
    west, south = tr.c, tr.f + tr.e * lidar_canopy.shape[0]
    box = (west, south, lidar_canopy.shape[1] * tr.a, lidar_canopy.shape[0] * -tr.e)
    if SURVEYED:
        x, y, z, rgb, cls = sample((3, 4, 5))
        buildings, verts, tris, roofs_list, footprints = walls(ground, box)
    else:
        buildings, verts, tris, roofs_list, footprints = [], [], [], [], []
        (OUT / 'walls.geojson').write_text('{"type":"FeatureCollection","features":[]}')
    more = other_buildings(ground, box, sum(len(v) for v in verts))
    verts, tris, roofs_list, footprints = verts + more[0], tris + more[1], roofs_list + more[2], unary_union(footprints + more[3])
    vertices = np.concatenate([np.zeros(0, ROOF_DT), *verts])
    (OUT / 'roofs.bin').write_bytes(vertices.tobytes() + b''.join(t.tobytes() for t in tris))
    roofs = {'file': 'roofs.bin', 'vertex_bytes': ROOF_DT.itemsize, 'vertices': int(len(vertices)), 'triangles': int(sum(len(t) for t in tris)),
             'buildings': roofs_list}
    measured_info, template_info, available = (crowns(box, ground, x, y, z, rgb, cls, footprints) if SURVEYED else drawn_crowns())
    generic = generic_trees(tr, ground, lidar_canopy, measured, template_info, footprints)
    assert generic['span_m'] == [box[2], box[3]]
    to_geo = Transformer.from_crs(CRS, 'EPSG:4326', always_xy=True)
    corners = {k: list(to_geo.transform(*v)) for k, v in {'southwest': (west, south), 'northeast': (west + box[2], south + box[3])}.items()}
    index = {
        'schema': 2, 'crs': CRS, 'origin_utm': [west, south], 'origin_lnglat': list(to_geo.transform(west, south)), 'corners_lnglat': corners,
        'mercator': mercator_fit(west, south, box[2], box[3]),
        'measured': {'file': 'measured.bin', 'tree_bytes': TREE_DT.itemsize, 'lump_bytes': LUMP_DT.itemsize, **measured_info},
        'templates': {'file': 'templates.bin', 'lump_bytes': TEMPLATE_DT.itemsize, 'scale': 10000, 'radius_scale': 500, 'list': template_info,
                      'measured_crowns_by_group': available},
        'generic': {'file': 'generic.bin', 'record_bytes': 9, **generic}, 'walls': {'file': 'walls.geojson', 'buildings': buildings},
        'roofs': roofs,
        'source': SOURCE_TEXT,
    }
    (OUT / 'index.json').write_text(json.dumps(index, separators=(',', ':')))
    sizes = {p.name: p.stat().st_size for p in OUT.rglob('*') if p.is_file()}
    print(json.dumps({'measured': measured_info, 'generic': generic['count'], 'by_species': generic['by_species'], 'templates': len(template_info),
                      'available': available, 'roofs': roofs['buildings'][:3], 'other_buildings': len(more[2]), 'sizes_kb': {k: round(v / 1e3) for k, v in sizes.items()}}, indent=1))


if __name__ == '__main__':
    main()
