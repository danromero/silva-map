"""The enchanted base map: the ground painted from the forest plan's stands, ink trees by species, a few true small things, and
the seasons. Dan asked for it on November 11, 2026 ("ship it" after the mockup); the plan is plans/enchanted-base-map-plan.md and the
mockup prototypes/enchanted-base-map/.

Everything here is ground: it draws under the trails, water and names, in the band today's woodland sits in, and Layers → Scenery
turns the drawn parts off. Colors and seasons come from styles/scenery.json.

The trees stand where the lidar found them (data/canopy-trees-<year>.json, scripts/canopy_trees.py):
one at each treetop, sized by its height, evergreen or not from the leaf-off flight, and Dan's meadows keep their real trees,
larger and darker with a soft shadow. Before, they stood on a jittered 6.5 m grid sized by their stand. Mockup:
prototypes/scenery-lidar/.

`write` puts these in the phone package, which the hosted map serves too:
  woodland-<season>.png, woodland-<season>-dark.png   the painted ground for each season, beside today's woodland.png
  native/scenery.geojson                               where each tree and small thing stands
  native/scenery-light.png, native/scenery-dark.png    every glyph and tile on one sheet, drawn at twice their size
  native/scenery.json                                  where each image is on the sheets
Each app slices the sheet and adds the images itself, as it adds `crossing` and `rock`. A style `sprite` would need an `@2x` file,
and the phone refuses a package path with `@` in it. An app from before this draws the painted ground and no glyphs.
"""
import hashlib
from pathlib import Path
import json
import math

import numpy as np
from PIL import Image, ImageDraw
from rasterio.features import rasterize
from rasterio.transform import from_bounds
from scipy.ndimage import distance_transform_edt, gaussian_filter
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import transform, unary_union

from map_style_assets import relief, save_unless_unchanged
from render_illustrated_map import PROJECT
from smooth_trails import to_m, to_geo
import property_config
from modules import stands as stands_module

#: The engine's styles: styles/scenery.json is the palette. Everything else scenery reads is the pack's, under the `root` it is given.
ENGINE = Path(__file__).resolve().parents[1]
CFG = property_config.load()

#: Bump when the drawing changes, so a build doesn't reuse grounds painted by older code.
VERSION = 1
SEED = 11
#: Glyphs are drawn at twice their size, for sharp phones and screens.
RATIO = 2
EVERGREEN = ('hemlock', 'pine', 'hemlock-blazed')
GLYPH = {'Hemlock': 'hemlock', 'White pine': 'pine', 'Red oak': 'oak', 'Red maple': 'maple', 'Sugar maple': 'maple',
         'White birch': 'birch', 'Yellow birch': 'birch', 'Aspen': 'aspen', 'Black cherry': 'cherry', 'White ash': 'ash'}
#: Each stand's size class, as a glyph's size, from big old trees down to saplings.
SIZE = {'Large sawlog': 1.0, 'Sawlog': .95, 'Pole sawlog': .85, 'Sapling pole': .72}
INK = {'light': (53, 46, 39), 'dark': (232, 233, 217)}
PAPER = {'light': (255, 254, 249), 'dark': (48, 55, 43)}
#: The layers the Scenery switch shows and hides.
LAYERS = ['scenery-paper', 'scenery-grass', 'scenery-stones', 'scenery-shadows', 'scenery-crowns', 'scenery-trees', 'scenery-marks']
#: Every tree the lidar finds on Dan's land: where, how tall, evergreen or not (scripts/canopy_trees.py). Dan said build it
#: on December 1, 2026, from prototypes/scenery-lidar/.
TREES = f"data/canopy-trees{f'-{CFG.terrain.lidar_year}' if CFG.terrain.lidar_year else ''}.json"   # canopy_trees.OUT
#: Bump when the trees' placing changes, so a build doesn't reuse places made by older code.
PLACES_VERSION = 2
#: An open-grown tree, in a meadow, a field or a house lot, is drawn only if it's a real tree, and 30% larger, since its crown
#: spreads where nothing crowds it; capped so none leads the map.
OPEN_MIN_M = 6.0
OPEN_GROWTH = 1.3
#: The canopy height, so the painted ground follows the real canopy edge: cleared where the lidar finds no trees, with the
#: darker fringe along every real woods edge, not only the drawn meadows'. Dan said do it on December 1, 2026.
CANOPY = CFG.terrain.canopy_file
#: A 1 m cell counts as canopy at this height or more.
CANOPY_M = 3.0


def meters_per_pixel(config):
    """Meters per pixel of the map at zoom 15 and 20 (512 px tiles), for drawing a crown at its real size: [modules.stands]
    meters_per_pixel, else worked out from [area] center_lat."""
    pinned = stands_module.meters_per_pixel(config)
    if pinned:
        return dict(zip((15, 20), pinned))
    around = 2 * math.pi * 6378137 * math.cos(math.radians(config.area.center_lat))
    return {zoom: round(around / (512 * 2 ** zoom), 4) for zoom in (15, 20)}


M_PER_PX = meters_per_pixel(CFG)


def load_palette(root=None):
    """The scenery's colors and seasons, from the engine's styles/scenery.json; `root`, once the folder holding it, is unused."""
    loaded = json.loads((ENGINE / 'styles/scenery.json').read_text())
    if loaded.get('schema_version') != 1:
        raise ValueError('Unsupported scenery palette')
    return loaded


def rgb(hex_color):
    return np.array([int(hex_color[i:i + 2], 16) for i in (1, 3, 5)], float)


def seasons(palette):
    return [entry['season'] for entry in palette['seasons']]


def ground_name(season, theme):
    return f'woodland-{season}{"-dark" if theme == "dark" else ""}.png'


# --- The painted ground ----------------------------------------------------------------------------------------------------
def burn(geometries, bounds, width, height):
    shapes = [(transform(lambda x, y, z=None: PROJECT(x, y), g), 1) for g in geometries if not g.is_empty]
    if not shapes:
        return np.zeros((height, width), bool)
    return rasterize(shapes, out_shape=(height, width), transform=from_bounds(*bounds, width, height), fill=0, dtype='uint8').astype(bool)


def species_weights(names, stands, bounds, width, height, px_m):
    """Each species' share of the canopy at every pixel. The stand lines are a rough cut, so they blend over about 40 m."""
    missing = sorted({s['species'] for stand in stands for s in stand['properties'].get('species') or []} - set(names))
    if missing:
        raise ValueError(f'No scenery colors for {", ".join(missing)}: add each to `species` in styles/scenery.json')
    weights = np.zeros((len(names), height, width), np.float32)
    covered = np.zeros((height, width), np.float32)
    for stand in stands:
        mask = gaussian_filter(burn([shape(stand['geometry'])], bounds, width, height).astype(np.float32), 15 / px_m)
        covered += mask
        mix = stand['properties'].get('species') or []
        if not mix:
            weights[names.index('open')] += mask
            continue
        total = sum(s['percent'] for s in mix)
        for s in mix:
            weights[names.index(s['species'])] += mask * s['percent'] / total
    # Beyond Dan's line nobody has cruised the woods, so it stays a quiet mixed ground.
    weights[names.index('unknown')] += np.clip(1 - covered, 0, 1)
    return weights / np.maximum(weights.sum(0), 1e-6)


def patches(weights, px_m):
    """How much each species shows at each pixel, in soft patches of crowns 10 to 15 m across, each about as common as its
    share; and which shows most, for the glyph standing there."""
    rng = np.random.default_rng(SEED)
    scores = []
    for i in range(len(weights)):
        noise = gaussian_filter(rng.standard_normal(weights.shape[1:]).astype(np.float32), 4 / px_m)
        noise /= noise.std() + 1e-9
        scores.append(np.log(weights[i] + 1e-4) + 0.9 * noise)
    scores = np.stack(scores)
    soft = np.exp((scores - scores.max(0)) / 0.45)
    return soft / soft.sum(0), np.argmax(scores, 0)


def canopy_cover(root, bounds, width, height):
    """The share of each ground pixel the canopy covers, 0 to 1, softened over about 3 m so a single gap between crowns
    doesn't speckle the paint and edges read as watercolor."""
    import rasterio
    from rasterio.warp import reproject, Resampling
    with rasterio.open(root / CANOPY) as src:
        stored = src.read(1)
        canopy = ((stored != src.nodata) & (stored * src.scales[0] >= CANOPY_M)).astype(np.float32)
        cover = np.full((height, width), np.nan, np.float32)
        reproject(canopy, cover, src_transform=src.transform, src_crs=src.crs, dst_transform=from_bounds(*bounds, width, height),
                  dst_crs='EPSG:3857', dst_nodata=np.nan, resampling=Resampling.average)
    # Where there's no lidar, the stands' painting stands as it was.
    return gaussian_filter(np.nan_to_num(cover, nan=1.0), 1.3)


def cleared(fields, cover, px_m):
    """Open ground: the drawn meadows and fields, and every opening the lidar finds wider than about 8 m."""
    from scipy.ndimage import binary_opening
    reach = max(1, round(4 / px_m))
    opened = binary_opening(cover < .3, structure=np.ones((2 * reach + 1, 2 * reach + 1), bool))
    # Rounded, so the darker fringe follows a painted edge, not the lidar's jagged one.
    return fields | (gaussian_filter(opened.astype(np.float32), 4 / px_m) > .5)


def common_ground(light, variation, fields, px_m, cover=None):
    """What every season's ground shares in both themes, worked out once for all ten instead of in each: a full paint went from
    about 18 seconds to 3 (code audit pass 5, December 1, 2026), with the same pixels."""
    # Where the lidar finds no trees, the woods' paint gives way to open ground, softly over the last half of the cover.
    opening = None if cover is None else np.clip((.6 - cover) / .5, 0, 1)[..., None]
    if cover is not None:
        fields = cleared(fields, cover, px_m)
    # Warm light from the upper left and cool shade, instead of gray relief.
    lit, shade = np.clip(light, 0, 1)[..., None], np.clip(-light, 0, 1)[..., None]
    shading = lit * np.array([8, 6, -2]) + shade * np.array([-7, -4, 3]) + variation[..., None] * np.array([4, 3, 5])
    # A darker, cooler fringe where woods meet a meadow, the way a painted canopy edge reads.
    fringe = np.clip(1 - distance_transform_edt(~fields) * px_m / 9, 0, 1) ** 1.6
    fringe[fields] = 0
    # Slow watercolor blooms. The paper's fine grain is a tile on the sheet, which costs no download.
    bloom = gaussian_filter(np.random.default_rng(SEED + 1).standard_normal(light.shape).astype(np.float32), 60 / px_m)
    h, w = light.shape
    yy, xx = np.indices((h, w))
    return {'opening': opening, 'shading': shading, 'fringe': fringe[..., None] * np.array([-9, -7, -6]),
            'bloom': (bloom / (bloom.std() + 1e-9) * 1.3)[..., None],
            'blend': np.clip(np.minimum.reduce([xx, yy, w - 1 - xx, h - 1 - yy]) / 48, 0, 1)[..., None]}


def paint(palette, names, weights, soft, season, common, light_base, dark_base):
    """One season's ground, light and dark, from `common_ground`. Dark is the light ground moonlit, so it's mixed once."""
    colors = np.stack([rgb(palette['species'][n][season]) for n in names])
    mean = np.tensordot(weights.transpose(1, 2, 0), colors, axes=([2], [0]))
    mottled = np.tensordot(soft.transpose(1, 2, 0), colors, axes=([2], [0]))
    mottle = palette['mottle'][season]
    ground = (1 - mottle) * mean + mottle * mottled
    opening = common['opening']
    if opening is not None:
        ground = ground * (1 - opening) + rgb(palette['species']['open'][season]) * opening
    # Added one at a time, in this order, so the sums and the pixels match the paint before December 1's change exactly.
    ground += common['shading']
    ground += common['fringe']
    ground += common['bloom']
    # Moonlit: the same order of values, pulled down and cooled.
    dark = dark_base + (ground - light_base) * palette['dark_strength'] + np.array([-2, 0, 5])
    blend = common['blend']
    return {theme: np.clip(np.rint(base + (g - base) * blend), 0, 255).astype(np.uint8)
            for theme, g, base in (('light', ground, light_base), ('dark', dark, dark_base))}


# --- Glyphs ----------------------------------------------------------------------------------------------------------------
SS = 8  # supersampling, for smooth ink


def _canvas(w, h):
    return Image.new('RGBA', (w * RATIO * SS, h * RATIO * SS), (0, 0, 0, 0))


def _finish(image, w, h):
    return image.resize((w * RATIO, h * RATIO), Image.LANCZOS)


def _at(points, k):
    return [(x * k, y * k) for x, y in points]


def _outline(draw, geometry, k, ink, fill, width):
    for polygon in (geometry.geoms if geometry.geom_type == 'MultiPolygon' else [geometry]):
        points = _at(polygon.exterior.coords, k)
        draw.polygon(points, fill=fill)
        draw.line(points + [points[0]], fill=ink, width=width, joint='curve')


def tree_image(kind, theme, bare=False, blaze=False):
    """A tree in a few strokes of ink, about 16 points tall at full size, in each kind's own silhouette."""
    w, h = (12, 18) if kind in ('hemlock', 'pine', 'aspen') else (16, 16)
    k = RATIO * SS
    image = _canvas(w, h)
    draw = ImageDraw.Draw(image)
    ink = INK[theme] + (255,)
    fill = PAPER[theme] + (150 if theme == 'light' else 120,)
    line = max(1, round(0.85 * k))
    cx, bottom = w / 2, h - 0.6
    if kind == 'hemlock':
        # A spire of drooping tiers, its leader nodding over at the top, as hemlocks do.
        tiers = [Polygon([(cx - half, y), (cx, y - 4.4), (cx + half, y), (cx + half * .5, y - .7), (cx, y - .2), (cx - half * .5, y - .7)])
                 for y, half in ((15.2, 5.2), (12.0, 4.3), (9.0, 3.4), (6.2, 2.4))]
        body = unary_union(tiers + [Polygon([(cx - 1.3, 6.2), (cx, 2.2), (cx + 1.3, 6.2)])])
        draw.line(_at([(cx, bottom), (cx, 15)], k), fill=ink, width=line)
        _outline(draw, body, k, ink, fill, line)
        draw.line(_at([(cx, 2.4), (cx + .9, 1.3), (cx + 1.9, 1.5)], k), fill=ink, width=line, joint='curve')
        if blaze:
            draw.rectangle(_at([(cx - .9, 15.6), (cx + .9, 17.2)], k), fill=(214, 110, 40, 255))
    elif kind == 'pine':
        # Tufted, uneven tiers reaching sideways: a white pine's windswept look.
        draw.line(_at([(cx, bottom), (cx, 3)], k), fill=ink, width=line)
        tufts = [((cx - 3.4, 13.8), (cx + 1, 13.8), 1.7), ((cx - .5, 11.2), (cx + 3.6, 11.2), 1.6), ((cx - 3.2, 8.5), (cx + .8, 8.5), 1.5),
                 ((cx - .4, 6), (cx + 3, 6), 1.4), ((cx - 1.6, 3.4), (cx + 1.4, 3.4), 1.4)]
        _outline(draw, unary_union([LineString([a, b]).buffer(r, cap_style=1) for a, b, r in tufts]), k, ink, fill, line)
    elif kind == 'aspen':
        draw.line(_at([(cx, bottom), (cx, 9)], k), fill=ink, width=line)
        if bare:
            for x0, y0, x1, y1 in ((cx, 11, cx - 2.6, 5), (cx, 10, cx + 2.4, 4.4), (cx, 9, cx, 2.4)):
                draw.line(_at([(x0, y0), (x1, y1)], k), fill=ink, width=line)
        else:
            _outline(draw, affinity.scale(Point(cx, 7).buffer(1, 32), 2.5, 5.2), k, ink, fill, line)
    else:
        # Broadleaves: a scalloped crown, wide and lumpy for oak, round for maple, small for cherry and ash, airy for birch.
        crowns = {'oak': [(8, 7.2, 3.8), (4.4, 8.4, 3), (11.6, 8.4, 3), (6, 5, 2.8), (10.2, 4.8, 2.8)],
                  'maple': [(8, 6.6, 4.4), (5.2, 8, 2.6), (10.8, 8, 2.6)],
                  'cherry': [(8, 7.4, 3.4), (6, 8.6, 2.2), (10, 8.6, 2.2)],
                  'ash': [(8, 6.8, 3.6), (5.6, 8.8, 2.2), (10.4, 8.8, 2.2), (8, 4, 2.4)],
                  'birch': [(7, 6.4, 2.4), (9.6, 5.2, 2.2), (8.4, 8.4, 2.2)]}[kind]
        top = min(y - r for _, y, r in crowns)
        if kind == 'birch':
            trunk = [(cx - .9, bottom), (cx - .5, top + 3), (cx + .5, top + 3), (cx + .9, bottom)]
            bark = (255, 255, 255, 255) if theme == 'light' else (226, 226, 218, 255)
            draw.polygon(_at(trunk, k), fill=bark, outline=ink, width=max(1, line - 1))
            for y in (13.2, 11, 9):
                draw.line(_at([(cx - .7, y), (cx + .2, y)], k), fill=ink, width=line)
        else:
            draw.line(_at([(cx, bottom), (cx, 9.5)], k), fill=ink, width=round(line * 1.2))
        if bare:
            def branch(x, y, angle, length, depth):
                x1, y1 = x + math.cos(angle) * length, y - math.sin(angle) * length
                draw.line(_at([(x, y), (x1, y1)], k), fill=ink, width=max(1, round(line * (0.5 + depth * .25))))
                if depth:
                    for turn in (-.45, .45):
                        branch(x1, y1, angle + turn, length * .62, depth - 1)
            spread = 1.2 if kind == 'oak' else 1
            for angle in (math.pi / 2 - .7 * spread, math.pi / 2, math.pi / 2 + .7 * spread):
                branch(cx, 10.5, angle, 3.6, 2)
        else:
            _outline(draw, unary_union([Point(x, y).buffer(r, 24) for x, y, r in crowns]), k, ink, fill, line)
    return _finish(image, w, h)


def mark_image(kind, theme):
    """The small true things: a barred owl, a deer's print, a sap bucket, the cascade below its crossing."""
    ink = INK[theme] + (255,)
    water = (54, 185, 220, 255) if theme == 'light' else (113, 189, 209, 255)
    if kind == 'owl':
        w, h = 16, 19  # drawn on a 12 by 14 grid
        image, k = _canvas(w, h), RATIO * SS * 4 / 3
        d = ImageDraw.Draw(image)
        _outline(d, Point(6, 8.6).buffer(4.2, 32).union(Point(6, 4.6).buffer(3.4, 32)), k, ink, PAPER[theme] + (230,), round(.9 * k))
        for x in (4.6, 7.4):  # the barred owl's dark eyes
            d.ellipse(_at([(x - .9, 3.7), (x + .9, 5.5)], k), fill=ink)
        d.polygon(_at([(5.6, 6), (6.4, 6), (6, 7)], k), fill=(196, 150, 60, 255))
        for y in (9, 10.6, 12.2):  # the bars down its chest
            d.line(_at([(4.6, y), (5.4, y + .5)], k), fill=ink, width=round(.6 * k))
            d.line(_at([(7.4, y), (6.6, y + .5)], k), fill=ink, width=round(.6 * k))
    elif kind == 'print':
        w, h = 6, 6
        image, k = _canvas(w, h), RATIO * SS
        d = ImageDraw.Draw(image)
        hoof = (128, 100, 72, 255) if theme == 'light' else (196, 170, 140, 255)  # earth brown, so a run never reads as a dashed trail
        for x0 in (1.6, 3.2):  # a deer's cloven hoof, pointing up the image
            d.polygon(_at([(x0, 4.6), (x0 + .15, 1.8), (x0 + 1.1, 1.2), (x0 + 1.1, 4.6)], k), fill=hoof)
    elif kind == 'bucket':
        w, h = 11, 11  # drawn on an 8 by 8 grid
        image, k = _canvas(w, h), RATIO * SS * 11 / 8
        d = ImageDraw.Draw(image)
        # A galvanized pail on its spile, the bail arching over it.
        d.arc(_at([(1.9, .9), (6.1, 5.1)], k), 180, 360, fill=ink, width=round(.5 * k))
        d.polygon(_at([(1.5, 3), (6.5, 3), (5.9, 7.4), (2.1, 7.4)], k), fill=(176, 182, 188, 255), outline=ink, width=round(.7 * k))
        d.line(_at([(2.2, 4.6), (5.8, 4.6)], k), fill=(120, 126, 132, 255), width=round(.4 * k))
        d.line(_at([(.2, 2.4), (1.8, 3.1)], k), fill=ink, width=round(.6 * k))
    elif kind == 'falls':
        # A little cascade seen from the side: water over a rock lip, pouring down, foaming into the pool. The rock is a line of
        # ink, not a filled block, which read as a building on the brook.
        w, h = 18, 16
        image, k = _canvas(w, h), RATIO * SS
        d = ImageDraw.Draw(image)
        d.line(_at([(3.2, 5.6), (6, 4.9), (9.6, 5.4), (10.2, 7.2)], k), fill=ink, width=round(1.1 * k), joint='curve')
        d.line(_at([(3, 4.2), (8.2, 3.9), (9.9, 4.6), (10.9, 8.2), (11.2, 12.8)], k), fill=water, width=round(1.4 * k), joint='curve')
        d.line(_at([(8.6, 4.9), (10.6, 6.2), (12, 9.2), (12.6, 12.8)], k), fill=water, width=round(.8 * k), joint='curve')
        d.line(_at([(9.8, 14.6), (17, 14.6)], k), fill=water, width=round(1 * k))
        for x, y, r in ((11.2, 13.4, 1.2), (13.1, 13.8, 1.3), (15, 13.6, 1)):
            d.ellipse(_at([(x - r, y - r), (x + r, y + r)], k), fill=(255, 255, 255, 250), outline=water, width=round(.5 * k))
    else:
        raise ValueError(kind)
    return _finish(image, w, h)


def stones_image(theme):
    """Fieldstones laid along a wall, for a line pattern: rounded, uneven, a little shadow on one side."""
    w, h = 20, 7
    image, k = _canvas(w, h), RATIO * SS
    d = ImageDraw.Draw(image)
    stone = (176, 170, 158) if theme == 'light' else (150, 148, 134)
    shadow = (120, 112, 100) if theme == 'light' else (30, 34, 28)
    for x, y, rx, ry, tone in ((2.4, 3.6, 2.2, 1.9, 0), (6.6, 3.2, 1.9, 1.6, 12), (10.6, 3.8, 2.4, 2.0, -8), (14.8, 3.3, 1.8, 1.5, 6), (18.2, 3.7, 1.7, 1.8, -4)):
        body = affinity.scale(Point(x, y).buffer(1, 12), rx, ry)
        d.polygon(_at(affinity.translate(body, .35, .45).exterior.coords, k), fill=shadow + (150,))
        d.polygon(_at(body.exterior.coords, k), fill=tuple(min(255, max(0, c + tone)) for c in stone) + (255,))
    return _finish(image, w, h)


def grass_image(kind, theme, season, palette):
    """Tufts of grass over a meadow, close in, with a daisy and an aster in Dan's own meadows in summer."""
    w = h = 56
    image, k = _canvas(w, h), RATIO * SS
    d = ImageDraw.Draw(image)
    rng = np.random.default_rng(5 if kind == 'meadow' else 6)
    blade = tuple(int(v) for v in rgb(palette['grass'][season]))
    if theme == 'dark':
        blade = tuple(min(255, int(c * 1.25 + 30)) for c in blade)
    snowy = season == 'winter'
    alpha = 100 if snowy else 120
    placed = []
    while len(placed) < (4 if snowy else 7):
        x, y = rng.uniform(4, w - 4), rng.uniform(6, h - 3)
        if all((x - a) ** 2 + (y - b) ** 2 > 140 for a, b in placed):
            placed.append((x, y))
    for x, y in placed:  # a tuft: three or four blades fanning up
        for lean, tall in ((-1.6, 3.4), (-.5, 4.6), (.6, 4.2), (1.7, 3.2))[:rng.integers(3, 5)]:
            d.line(_at([(x + lean * .25, y), (x + lean, y - tall)], k), fill=blade + (alpha,), width=round(.6 * k))
    if season == 'summer' and kind == 'meadow':
        for color in ((255, 255, 255), (168, 132, 206)):
            x, y = rng.uniform(4, w - 4), rng.uniform(4, h - 4)
            d.ellipse(_at([(x - 1, y - 1), (x + 1, y + 1)], k), fill=color + (220,))
    return _finish(image, w, h)


def grain_image(theme):
    """Paper grain: a tile of faint light and dark specks over the whole ground."""
    size = 48 * RATIO
    noise = gaussian_filter(np.random.default_rng(9).standard_normal((size, size)), 0.5 * RATIO, mode='wrap')
    noise /= noise.std()
    alpha = np.clip(np.abs(noise) * (9 if theme == 'light' else 11), 0, 40).astype(np.uint8)
    tone = np.where(noise > 0, 255, 0).astype(np.uint8)
    return Image.fromarray(np.dstack([tone, tone, tone, alpha]), 'RGBA')


def images(theme, palette):
    """Every image the scenery layers name, by name."""
    out = {}
    def stamps(name, image):
        # a: as drawn; b: mirrored; c: mirrored, narrower. Three stamps per tree keep the woods from repeating.
        out[f'{name}-a'] = image
        out[f'{name}-b'] = image.transpose(Image.FLIP_LEFT_RIGHT)
        out[f'{name}-c'] = image.transpose(Image.FLIP_LEFT_RIGHT).resize((round(image.width * .84), image.height), Image.LANCZOS)
    for kind in ('hemlock', 'pine', 'oak', 'maple', 'birch', 'aspen', 'cherry', 'ash'):
        stamps(f'tree-{kind}', tree_image(kind, theme))
        if kind not in ('hemlock', 'pine'):
            stamps(f'tree-{kind}-bare', tree_image(kind, theme, bare=True))
    out['tree-hemlock-blazed-a'] = tree_image('hemlock', theme, blaze=True)
    for kind in ('owl', 'print', 'bucket', 'falls'):
        out[kind] = mark_image(kind, theme)
    out['stones'] = stones_image(theme)
    out['grain'] = grain_image(theme)
    for season in seasons(palette):
        for kind in ('meadow', 'neighbor'):
            out[f'grass-{kind}-{season}'] = grass_image(kind, theme, season, palette)
    return out


def sheets(native, palette):
    """Both themes' images on one sheet each, in the same places, and the index the apps slice them by."""
    index, made = {}, {}
    for theme in ('light', 'dark'):
        drawn = images(theme, palette)
        width = sum(i.width for i in drawn.values()) + 2 * len(drawn)
        sheet = Image.new('RGBA', (width, max(i.height for i in drawn.values())), (0, 0, 0, 0))
        x = 0
        for name, image in drawn.items():
            sheet.paste(image, (x, 0))
            index[name] = {'x': x, 'y': 0, 'width': image.width, 'height': image.height}
            x += image.width + 2
        made[theme] = sheet
        save_unless_unchanged(sheet, native / f'scenery-{theme}.png')
    (native / 'scenery.json').write_text(json.dumps({'pixelRatio': RATIO, 'images': index}, separators=(',', ':')))


# --- Where glyphs stand ----------------------------------------------------------------------------------------------------
def _metric(g):
    return transform(lambda x, y, z=None: to_m(x, y), g)


def _geo(g):
    return transform(lambda x, y, z=None: to_geo(x, y), g)


def tree_size(height_m, open_grown):
    """A glyph's size from its tree's height: 0.65 for a 4 m sapling up to 1.3 at 30 m, and more for an open-grown crown."""
    return round(min(float(np.clip(.55 + .025 * height_m, .65, 1.3)) * (OPEN_GROWTH if open_grown else 1), 1.6), 2)


#: A tree's species and stand in `picks`' code: one character each, from these.
_SPECIES = list(GLYPH)
_CODE = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'


def picks(root, names, weights, stands, fields_doc, bounds, width, height):
    """What each lidar treetop is, from all that doesn't move when a trail does: whether it's on Dan's land in a stand, which
    stand, whether it grows in the open, and its species. Two characters a treetop, in the lidar's order: the species (upper
    case when open-grown) and the stand's place in `stands`, or '..' where no tree stands. A trail-only
    publish reuses the last build's string instead of the species weights' 6 seconds (December 2, 2026)."""
    from shapely import prepared
    if len(stands) > len(_CODE):
        raise ValueError(f'{len(stands)} stands: the tree picks code has room for {len(_CODE)}')
    owner = unary_union([_metric(shape(f['geometry'])) for f in stands])
    meadows = unary_union([_metric(shape(f['geometry'])) for f in fields_doc if f['properties'].get('kind') == 'meadow'])
    land, open_land = prepared.prep(owner), prepared.prep(meadows)
    pieces = [(prepared.prep(_metric(shape(f['geometry']))), f['properties']) for f in stands]
    evergreen_names = [n for n in names if GLYPH.get(n) in EVERGREEN]
    x0, y0, x1, y1 = bounds
    code = []
    for x, y, metres, evergreen in json.loads((root / TREES).read_text())['trees']:
        at = Point(x, y)
        if not land.contains(at):
            code.append('..')
            continue
        k, p = next(((k, props) for k, (piece, props) in enumerate(pieces) if piece.contains(at)), (None, None))
        if p is None:
            code.append('..')
            continue
        open_grown = open_land.contains(at) or not p.get('species')
        if open_grown and metres < OPEN_MIN_M:
            code.append('..')
            continue
        lon, lat = to_geo(x, y)
        mx, my = PROJECT(lon, lat)
        col = min(max(int((mx - x0) / (x1 - x0) * width), 0), width - 1)
        row = min(max(int((y1 - my) / (y1 - y0) * height), 0), height - 1)
        if open_grown:
            # Nobody cruised the open ground: a pine if the lidar says evergreen, else a maple.
            species = 'White pine' if evergreen else 'Sugar maple'
        else:
            kind = [(weights[i, row, col], n) for i, n in enumerate(names) if n in GLYPH and (n in evergreen_names) == bool(evergreen)]
            best = max(kind) if kind else (0, None)
            species = best[1] if best[0] > .02 else ('White pine' if evergreen else 'Red maple')
        letter = chr(ord('a') + _SPECIES.index(species))
        code.append((letter.upper() if open_grown else letter) + _CODE[k])
    return ''.join(code)


def place(root, picked, stands, native, waterfall):
    """A tree at each lidar treetop on Dan's land, kept clear of everything that's read: in the woods, the stand's likeliest
    species of its kind, evergreen or not as the leaf-off flight says; in the open, a pine or a maple, drawn larger. Then the
    small true things. `picked` is `picks`' string. Returns the features.

    Every treetop is tested against the trails and the rest kept clear, in order, so each tree's variant draws from the one
    seeded sequence exactly as before: what's made again on a trail change is only that test and what follows, and gives what a
    full build would (`test_scenery_places`)."""
    from shapely import prepared
    load = lambda name: [shape(f['geometry']) for f in json.loads((native / f'{name}.geojson').read_text())['features']]
    fields_doc = json.loads((native / 'fields.geojson').read_text())['features']
    owner = unary_union([_metric(shape(f['geometry'])) for f in stands])
    trails = unary_union([_metric(g) for g in load('trails')])
    water = unary_union([_metric(g) for g in load('water')])
    # Dan's own meadows keep their real trees; the neighbors' fields are off his land anyway.
    keep_out = unary_union([trails.buffer(9), water.buffer(6)]
                           + [_metric(shape(f['geometry'])).buffer(4) for f in fields_doc if f['properties'].get('kind') != 'meadow']
                           + [_metric(g).buffer(8) for g in load('structures')]
                           + [_metric(g).buffer(4) for g in load('site')] + [_metric(g).buffer(15) for g in load('crossings')]
                           + [_metric(g).buffer(18) for g in load('landmarks')] + [owner.boundary.buffer(6)])
    out = prepared.prep(keep_out)
    rng = np.random.default_rng(SEED + 2)
    trees = []
    for n, (x, y, metres, evergreen) in enumerate(json.loads((root / TREES).read_text())['trees']):
        letter, stand_at = picked[2 * n], picked[2 * n + 1]
        if letter == '.' or out.contains(Point(x, y)):
            continue
        open_grown = letter.isupper()
        species = _SPECIES[ord(letter.lower()) - ord('a')]
        p = stands[_CODE.index(stand_at)]['properties']
        trees.append({'at': (x, y), 'h': metres, 'g': GLYPH[species], 'v': 'abc'[int(rng.integers(3))], 's': tree_size(metres, open_grown),
                      'open': open_grown, 'stand': p.get('stand_id'), 'species': species, 'r': round(float(np.clip(.28 * metres, 2.5, 7)), 1)})
    # Tallest first: each zoom step adds the next share by height, so the overview shows the big trees.
    woods = sorted((t for t in trees if not t['open']), key=lambda t: -t['h'])
    edges = np.cumsum([.22, .26, .26, .26]) * len(woods)
    for i, tree in enumerate(woods):
        tree['t'] = int(np.searchsorted(edges, i, side='right'))
    for tree in trees:
        if tree['open']:
            tree['t'] = 0 if tree['h'] >= 15 else 1
    marks = []
    stand = lambda letter: unary_union([_metric(shape(f['geometry'])) for f in stands if f['properties']['stand_id'] == letter])

    def beside_trail(candidates, low, high):
        best = None
        for tree in candidates:
            d = trails.distance(Point(tree['at']))
            if low <= d <= high and (best is None or abs(d - (low + high) / 2) < best[0]):
                best = (abs(d - (low + high) / 2), tree)
        return best[1] if best else None

    # The stands these stand in are the pack's: [modules.stands] bucket_stand and owl_stand. None means none of them.
    bucket_stand, owl_stand = stands_module.scene_stands(CFG)
    # The sap bucket hangs on an old sugar maple a short way off a trail.
    maple = beside_trail([t for t in trees if bucket_stand and t['stand'] == bucket_stand and t['species'] == 'Sugar maple'], 14, 24)
    if maple:
        maple.update(t=0, s=1.08)
        marks.append({'at': maple['at'], 'mark': 'bucket', 'offset': [3.2, -2.6]})
    # A faded blaze on an old hemlock beside a trail.
    blazed = beside_trail([t for t in trees if owl_stand and t['stand'] == owl_stand and t['g'] == 'hemlock'], 12, 18)
    if blazed:
        blazed.update(g='hemlock-blazed', v='a', t=0, s=1.05)
    owl_woods = stand(owl_stand) if owl_stand else Polygon()
    if not owl_woods.is_empty:
        # An owl, deep in the woods, at least 35 m from any trail.
        quiet = owl_woods.difference(keep_out).difference(trails.buffer(35))
        if not quiet.is_empty:
            owl = max(getattr(quiet, 'geoms', [quiet]), key=lambda g: g.area).representative_point()
            marks.append({'at': (owl.x, owl.y), 'mark': 'owl'})
            # Two short runs of deer prints, away from the trails and from each other.
            ground = owl_woods.difference(trails.buffer(10)).difference(keep_out.buffer(2))
            random = np.random.default_rng(SEED + 3)
            starts = []
            for _ in range(400):
                if len(starts) == 2:
                    break
                heading = random.uniform(0, 2 * math.pi)
                x, y = owl.x + random.uniform(-70, 70), owl.y + random.uniform(-45, 45)
                path = []
                for step in range(9):
                    heading += random.uniform(-.3, .3)
                    x, y = x + math.cos(heading) * 3.6, y + math.sin(heading) * 3.6
                    side = .55 if step % 2 else -.55
                    path.append((x - math.sin(heading) * side, y + math.cos(heading) * side, heading))
                first = Point(path[0][:2])
                if (owl.distance(first) > 25 and all(first.distance(s) > 60 for s in starts)
                        and all(ground.contains(Point(px, py)) for px, py, _ in path)):
                    starts.append(first)
                    marks += [{'at': (px, py), 'mark': 'print', 'rotate': round(90 - math.degrees(h), 1)} for px, py, h in path]
    if waterfall:
        # The cascade, just downstream of its crossing ([features] cascade) on the brook.
        here = _metric(Point(waterfall))
        spot = water.interpolate(water.project(here) + 9)
        marks.append({'at': (spot.x, spot.y), 'mark': 'falls'})
    point = lambda at: {'type': 'Point', 'coordinates': [round(v, 6) for v in to_geo(*at)]}
    features = [{'type': 'Feature', 'geometry': point(t['at']), 'properties': {**{k: t[k] for k in ('g', 'v', 't', 's')}, **({'m': 1, 'r': t['r']} if t['open'] else {})}}
                for t in trees]
    features += [{'type': 'Feature', 'geometry': point(m['at']), 'properties': {'mark': m['mark'], 'rotate': m.get('rotate', 0), 'offset': m.get('offset', [0, 0])}}
                 for m in marks]
    return features


# --- The style -------------------------------------------------------------------------------------------------------------
def ground_hex(palette, species, season, theme, bases):
    """A species' painted ground color for a season, as `paint` makes it, night included. `bases` are the day and night maps'."""
    c = rgb(palette['species'][species][season])
    if theme == 'dark':
        light_base, dark_base = (rgb(b) for b in bases)
        c = dark_base + (c - light_base) * palette['dark_strength'] + np.array([-2, 0, 5])
    return '#%02x%02x%02x' % tuple(int(v) for v in np.clip(np.rint(c), 0, 255))


def add_layers(style, theme, season, palette, bases=('#dfe6cc', '#30372b')):
    """The scenery's sources and layers in a package style, for one season: its ground, its meadows, and its trees. `bases`
    are the day and night maps' colors, for painting crowns as the ground's painter does."""
    zoomed = lambda *stops: ['interpolate', ['linear'], ['zoom'], *stops]
    style['sources']['terrain']['url'] = f'asset://Map/{ground_name(season, theme)}'
    corners = style['sources']['terrain']['coordinates']
    style['sources']['paper'] = {'type': 'geojson', 'data': {'type': 'Feature', 'properties': {}, 'geometry': {'type': 'Polygon', 'coordinates': [corners + corners[:1]]}}}
    style['sources']['scenery'] = {'type': 'geojson', 'data': 'asset://Map/native/scenery.geojson'}
    meadow, neighbor = palette['fields'][theme][season]
    layers = style['layers']
    at = lambda layer_id: next(i for i, layer in enumerate(layers) if layer['id'] == layer_id)
    layers[at('fields')]['paint']['fill-color'] = ['match', ['get', 'kind'], 'meadow', meadow, neighbor]
    # Paper grain and grass go over the ground and its washes, under contours and every line.
    layers.insert(at('slope') + 1, {'id': 'scenery-paper', 'type': 'fill', 'source': 'paper', 'paint': {'fill-pattern': 'grain', 'fill-opacity': .8}})
    layers.insert(at('scenery-paper') + 1, {'id': 'scenery-grass', 'type': 'fill', 'source': 'fields', 'minzoom': 15.5,
        'paint': {'fill-pattern': ['match', ['get', 'kind'], 'meadow', f'grass-meadow-{season}', f'grass-neighbor-{season}'], 'fill-opacity': zoomed(15.5, 0, 16.5, 1)}})
    # Close in, a stone wall becomes its stones.
    walls = layers[at('stone-walls')]
    walls['paint']['line-opacity'] = zoomed(14, .14, 17.4, .28, 18, 0)
    layers.insert(at('stone-walls') + 1, {'id': 'scenery-stones', 'type': 'line', 'source': 'stone_walls', 'minzoom': 17.4, 'layout': {'line-join': 'round'},
        'paint': {'line-pattern': 'stones', 'line-width': 7, 'line-opacity': zoomed(17.4, 0, 18, .85)}})
    # Trees under the water and every line, more of them each zoom level, from zoom 15.4.
    leafy = ['concat', 'tree-', ['get', 'g'], '-', ['get', 'v']]
    bare = palette['bare'].get(season, [])
    tree = ['case', ['match', ['get', 'g'], bare, True, False], ['concat', 'tree-', ['get', 'g'], '-bare-', ['get', 'v']], leafy] if bare else leafy
    size = lambda k: ['*', k, ['get', 's']]
    light = theme == 'light'
    meadow = ['==', ['get', 'm'], 1]
    layers.insert(at('water'), {'id': 'scenery-trees', 'type': 'symbol', 'source': 'scenery', 'minzoom': 15.4,
        'filter': ['all', ['has', 'g'], ['<', ['get', 't'], ['step', ['zoom'], 1, 16.6, 2, 17.3, 3, 17.9, 4]]],
        'layout': {'icon-image': tree, 'icon-anchor': 'bottom', 'icon-allow-overlap': True, 'icon-ignore-placement': True,
                   'icon-size': zoomed(15.4, size(.6), 16.5, size(.8), 17.5, size(1.2), 18.5, size(1.9), 19.5, size(2.7), 20.5, size(3.6))},
        # An open-grown tree in a meadow, a field or a house lot stands alone, so its ink is darker than the woods'.
        'paint': {'icon-opacity': zoomed(15.4, 0, 16.4, ['case', meadow, .6 if light else .72, .34 if light else .42],
                                         18.5, ['case', meadow, .7 if light else .8, .46 if light else .55])}})
    # Under each open-grown tree, its crown painted at its real size in the season's color of its kind, as the woods are, over a
    # soft shadow to the southeast, as the hillshade's sun casts it. The meadow's solid fill would hide anything in the ground.
    metres = lambda scale=1: ['interpolate', ['exponential', 2], ['zoom'], 15, ['*', ['get', 'r'], scale / M_PER_PX[15]],
                              20, ['*', ['get', 'r'], scale / M_PER_PX[20]]]
    offset = ['interpolate', ['exponential', 2], ['zoom'], 15, ['literal', [2 / M_PER_PX[15], 1.2 / M_PER_PX[15]]],
              20, ['literal', [2 / M_PER_PX[20], 1.2 / M_PER_PX[20]]]]
    crown = lambda species: ground_hex(palette, species, season, theme, bases)
    layers.insert(at('scenery-trees'), {'id': 'scenery-crowns', 'type': 'circle', 'source': 'scenery', 'minzoom': 15.4,
        'filter': ['all', ['has', 'g'], meadow],
        'paint': {'circle-radius': metres(), 'circle-blur': .5, 'circle-opacity': zoomed(15.4, 0, 16.2, .95),
                  'circle-color': ['match', ['get', 'g'], 'pine', crown('White pine'), crown('Sugar maple')]}})
    layers.insert(at('scenery-crowns'), {'id': 'scenery-shadows', 'type': 'circle', 'source': 'scenery', 'minzoom': 15.4,
        'filter': ['all', ['has', 'g'], meadow],
        'paint': {'circle-radius': metres(1.05), 'circle-translate': offset, 'circle-blur': .8,
                  'circle-color': '#352e27' if light else '#000000', 'circle-opacity': zoomed(15.4, 0, 16.4, .16 if light else .3)}})
    # The small true things, from zoom 17.6, over the trees and under the forest stands' outlines and the trails.
    layers.insert(at('forest-line'), {'id': 'scenery-marks', 'type': 'symbol', 'source': 'scenery', 'minzoom': 17.6, 'filter': ['has', 'mark'],
        'layout': {'icon-image': ['get', 'mark'], 'icon-rotate': ['get', 'rotate'], 'icon-rotation-alignment': 'map', 'icon-offset': ['get', 'offset'],
                   'icon-allow-overlap': True, 'icon-ignore-placement': True, 'icon-size': zoomed(17.6, 1.1, 18.5, 1.6, 19.5, 2.2, 20.5, 2.9)},
        'paint': {'icon-opacity': zoomed(17.6, 0, 18.2, ['case', ['==', ['get', 'mark'], 'print'], .6, .9])}})
    return style


# --- Writing it all --------------------------------------------------------------------------------------------------------
#: The scenery's own files in `native/`, which the package build keeps across its rebuild of that folder when nothing they're made
#: from changed.
FILES = ('scenery.geojson', 'scenery.json', 'scenery-light.png', 'scenery-dark.png')


def _key(*parts):
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part if isinstance(part, bytes) else json.dumps(part, sort_keys=True).encode())
    return digest.hexdigest()


def grounds_key(root, palette, stands, fields_doc, shared, mobile):
    """What the painted grounds are made from, as a key."""
    terrain = hashlib.sha256((root / shared['reference_files']['terrain']).read_bytes()).digest()
    canopy = hashlib.sha256((root / CANOPY).read_bytes()).digest()
    return _key(VERSION, 'canopy', canopy, stands, [f['geometry'] for f in fields_doc], palette, shared['terrain'], mobile['terrain'], terrain)


def write(root, out, native, stands, shared, mobile, style, previous=None, kept=None):
    """The painted grounds, the sheets and the glyphs' places. Each is made again only when what it's made from changed: the
    grounds take about 20 seconds, the sheets and places a few, and every hosted edit's publish runs this. `previous` is the last
    build's keys, from the package report; `kept` is the last build's `FILES`, by name. Returns this build's keys."""
    previous = previous if isinstance(previous, dict) else {}
    kept = kept or {}
    palette = load_palette(root)
    fields_doc = json.loads((native / 'fields.geojson').read_text())['features']
    keys = {'grounds': grounds_key(root, palette, stands, fields_doc, shared, mobile), 'sheets': _key(VERSION, palette)}
    layout = json.loads((native / 'layout.json').read_text())
    waterfall = next((p['anchor'] for p in layout['places'] if p['name'] == property_config.load(root).features.cascade), None)
    trees = (root / TREES).read_bytes()
    keys['places'] = _key(keys['grounds'], waterfall, PLACES_VERSION, trees, *[(native / f'{name}.geojson').read_bytes() for name in
                          ('trails', 'water', 'fields', 'structures', 'site', 'crossings', 'landmarks', 'forest')])
    reference = json.loads((root / 'reports/terrain-inventory.json').read_text())
    (south, west), (north, east) = reference['display_layers']['hillshade']['bounds']
    # What each treetop is doesn't move with the trails, so a trail's publish reuses it (`picks`).
    keys['picks'] = _key(keys['grounds'], PLACES_VERSION, fields_doc, trees, [south, west, north, east])
    grounds = [ground_name(s, t) for s in seasons(palette) for t in ('light', 'dark')]
    paint_grounds = keys['grounds'] != previous.get('grounds') or not all((out / g).exists() for g in grounds)
    reuse_places = keys['places'] == previous.get('places') and 'scenery.geojson' in kept
    picked = previous.get('tree_picks') if keys['picks'] == previous.get('picks') else None
    if keys['sheets'] == previous.get('sheets') and all(name in kept for name in FILES[1:]):
        for name in FILES[1:]:
            (native / name).write_bytes(kept[name])
    else:
        sheets(native, palette)
    if reuse_places:
        (native / 'scenery.geojson').write_bytes(kept['scenery.geojson'])
    if not paint_grounds and (reuse_places or picked):
        if not reuse_places:
            _write_places(native, place(root, picked, stands, native, waterfall))
        if picked:
            keys['tree_picks'] = picked
        return keys
    x0, y0 = PROJECT(west, south)
    x1, y1 = PROJECT(east, north)
    width = palette['ground_width_px']
    height = round(width * (y1 - y0) / (x1 - x0))
    bounds = (x0, y0, x1, y1)
    px_m = (x1 - x0) / width * math.cos(math.radians((south + north) / 2))
    names = list(palette['species'])
    weights = species_weights(names, stands, bounds, width, height, px_m)
    if paint_grounds:
        # Only the paint uses the patches: a publish that keeps the grounds skips their 2.7 seconds.
        soft, _ = patches(weights, px_m)
        light, variation, _ = relief(root, bounds, width, height, shared, mobile['terrain'])
        fields = burn([shape(f['geometry']) for f in fields_doc], bounds, width, height)
        common = common_ground(light, variation, fields, px_m, canopy_cover(root, bounds, width, height))
        light_base = rgb(style['light']['map'])
        dark_base = rgb(style['dark']['map'])
        for season in seasons(palette):
            pixels = paint(palette, names, weights, soft, season, common, light_base, dark_base)
            for theme in ('light', 'dark'):
                save_unless_unchanged(Image.fromarray(pixels[theme]), out / ground_name(season, theme))
    picked = picked or picks(root, names, weights, stands, fields_doc, bounds, width, height)
    keys['tree_picks'] = picked
    if not reuse_places:
        _write_places(native, place(root, picked, stands, native, waterfall))
    return keys


def _write_places(native, features):
    (native / 'scenery.geojson').write_text(json.dumps({'type': 'FeatureCollection', 'features': features}, separators=(',', ':')))
