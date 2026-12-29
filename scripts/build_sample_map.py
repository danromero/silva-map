"""Generate the sample map: a made-up place in the same format as the home map's native package.

Everything here comes from the numbers in this file and a fixed seed. It reads no geography, so nothing about the home
can reach the sample. Only colors and label settings are shared. Run it again only to change the sample.
"""
from pathlib import Path
import hashlib
import json
import math
import shutil

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter
from scipy.spatial import cKDTree
import shapely
from shapely.geometry import LineString, Point, Polygon
from skimage.measure import find_contours

from build_ios_map import OVERLAYS, SWITCHES, native_style, write_elevation_grid, write_overlay_images
# The made-up map has no forest plan, so no scenery and no Scenery switch.
OVERLAYS = [o for o in OVERLAYS if o['key'] != 'scenery']
SWITCHES = [s for s in SWITCHES if s['key'] != 'scenery']
from fall_line import features as fall_line_features
import terrain_views
import tractor_slope
import canopy_package
from map_place_names import package as place_name_package
from map_style_assets import load_styles, tint_scale
from property_config import Brand

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'ios/Silva/Resources/Sample'
SEED = 2026
#: Idaho backcountry, far from anywhere the app is used.
CENTER = (44.52, -114.63)
HALF_SIZE_M = 1700
IMAGE_PX = 1400
FEET = 3.28084
METERS_PER_MILE = 1609.344
#: This map fills the screen further out than the home map, so its names start further out too.
PLACE_ZOOM = 14.2

STREAM = [(-1900, -1700), (-900, -950), (-450, -650), (-120, -250), (60, 150), (120, 550), (400, 950), (850, 1300), (1900, 1800)]
BROOK = [(1900, -1200), (1100, -700), (720, -360), (420, 40), (60, 150)]
NODES = {'A': (-430, -300), 'B': (-240, -40), 'C': (-330, 360), 'D': (-120, 720), 'E': (190, 880), 'F': (470, 620),
         'G': (560, 180), 'H': (330, -120), 'I': (60, -420), 'J': (-180, -520)}
TRAILS = [('A', (-330, -180), 'B'), ('B', (-330, 130), 'C'), ('C', (-280, 560), 'D'), ('D', (30, 830), 'E'),
          ('E', (360, 780), 'F'), ('F', (590, 400), 'G'), ('G', (480, 10), 'H'), ('H', (210, -300), 'I'),
          ('I', (-50, -500), 'J'), ('J', (-330, -430), 'A'), ('B', (60, -20), 'H'), ('D', (150, 620), 'F'),
          ('G', (700, 90), (800, -60)), ('C', (-500, 480), (-640, 600))]
MEADOWS = [('meadow-fern', 'Fern Meadow', (-590, -390), 190), ('meadow-aster', 'Aster Meadow', (560, 560), 100)]
#: One faded link across a meadow, as the home map draws them.
LINK = [NODES['A'], (-500, -350), (-590, -390)]
BOUNDARY = [(-900, -780), (360, -740), (1000, -240), (1030, 440), (740, 1120), (-300, 1090), (-880, 700)]
PARCELS = [[(-900, -780), (-1500, -760), (-1520, 300), (-880, 700)], [(1000, -240), (1600, -280), (1620, 500), (1030, 440)]]
NEIGHBOR_FIELD = ('field-far', 'Far Field', (1300, 90), 170)
WALLS = [[(-860, 640), (-460, 780), (-300, 1040)], [(-700, -740), (-650, -610), (-410, -560)], [(780, 980), (820, 620), (960, 430)]]
CABIN = (-500, -280, 22, 14)
OVERLOOK = (800, -60)
FORDS = ['Alder Ford', 'Stone Ford', 'Heron Ford', 'Mill Ford', 'Birch Ford']
STREAM_NAME = 'Alder Creek'
SUMMIT = ('Wren Knob', (1280, -980))
#: `layout.json`'s `site`, as the home package writes it from its pack's settings, but made up: the sample reads no pack's settings,
#: only the engine's default brand. Zone 11 is CENTER's UTM zone. `modules` are the ones the sample draws: its canopy is a clear
#: stand-in, and it has no parcels, stands, buildings or wetlands.
SITE = {'name': 'Sample map', 'units': 'imperial', 'utm_zone': 11, 'center_lat': CENTER[0], 'credits': ['Made-up place'],
        'lidar_label': '', 'lidar_source': '', 'elevation_year': None, 'brand': {'app_name': Brand().app_name, 'color': Brand().color}, 'imagery': 'usgs',
        'modules': ['boundary', 'trails', 'terrain', 'water', 'roads_names', 'stone_walls', 'equipment_slope', 'fall_line',
                    'package']}
ROADS = {'Cache Creek Rd': [(-1650, -1350), (-1250, -1050), (-1120, -400), (-1180, 300), (-1030, 900), (-1150, 1620)],
         'Forest Rd 412': [(-1030, 900), (-500, 1300), (300, 1420), (1200, 1380), (1650, 1500)]}


TRAIL_NAMES = ['Ridge Path', 'Creek Path', 'Upper Loop', 'Lower Loop', 'Mill Path', 'Spring Path', 'Ledge Path', 'Orchard Path', 'Hollow Path', 'Sawmill Path',
               'Overlook Path', 'Cabin Path', 'Pasture Path', 'Quarry Path', 'Fence Path', 'Gully Path']


def geo(x, y):
    """Local meters to longitude and latitude."""
    return [round(CENTER[1] + x / (111320 * math.cos(math.radians(CENTER[0]))), 7), round(CENTER[0] + y / 110574, 7)]


def bbox_geo(points):
    coords = [geo(*p) for p in points]
    xs, ys = zip(*coords)
    return [min(xs), min(ys), max(xs), max(ys)]


def smooth(points, passes=3):
    """Chaikin corner cutting, keeping both ends so trails still meet at their junctions."""
    line = [tuple(p) for p in points]
    for _ in range(passes):
        out = [line[0]]
        for (x0, y0), (x1, y1) in zip(line, line[1:]):
            out += [(x0 * .75 + x1 * .25, y0 * .75 + y1 * .25), (x0 * .25 + x1 * .75, y0 * .25 + y1 * .75)]
        line = out + [line[-1]]
    return line


def wander(points, random, amount=24):
    """A hand-walked look: sideways drift that fades to nothing at both ends."""
    line = np.array(smooth(points, 4), dtype=float)
    tangent = np.gradient(line, axis=0)
    normal = np.stack([-tangent[:, 1], tangent[:, 0]], axis=1)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-9)
    drift = gaussian_filter(random.normal(size=len(line)), 3, mode='nearest')
    drift *= amount / max(np.abs(drift).max(), 1e-9)
    drift *= np.sin(np.linspace(0, np.pi, len(line)))
    walked = gaussian_filter(line + normal * drift[:, None], (1.5, 0), mode='nearest')
    walked[[0, -1]] = line[[0, -1]]
    return walked


def blob(center, radius, random, points=48):
    angle = np.linspace(0, 2 * np.pi, points, endpoint=False)
    noise = gaussian_filter(random.normal(size=points), 4, mode='wrap')
    noise /= max(np.abs(noise).max(), 1e-9)
    ring = np.stack([center[0] + radius * (1 + .28 * noise) * np.cos(angle), center[1] + radius * (1 + .28 * noise) * .8 * np.sin(angle)], axis=1)
    return [tuple(p) for p in ring] + [tuple(ring[0])]


def elevation(random):
    """Meters on a square grid, with the south row first: a slope to the north, a valley along the stream and rolling hills."""
    axis = np.linspace(-HALF_SIZE_M, HALF_SIZE_M, IMAGE_PX)
    xs, ys = np.meshgrid(axis, axis)
    water = np.array(smooth(STREAM, 5))
    distance, _ = cKDTree(water).query(np.stack([xs.ravel(), ys.ravel()], axis=1))
    valley = -42 * np.exp(-(distance.reshape(xs.shape) / 260) ** 2)
    hills = gaussian_filter(random.normal(size=xs.shape), 110, mode='reflect')
    hills = hills / np.abs(hills).max() * 34
    knolls = gaussian_filter(random.normal(size=xs.shape), 30, mode='reflect')
    knolls = knolls / np.abs(knolls).max() * 5
    return axis, 1450 + .045 * ys + valley + hills + knolls


def write_terrain(height, shared, mobile, style):
    """The same relief and tint as the home map's terrain, from made-up elevations."""
    # Row 0 of an image is its north edge, and the grid starts at the south.
    north_first = height[::-1]
    gy, gx = np.gradient(gaussian_filter(north_first, 5))
    relief = np.clip((gx - gy) * 2, -1, 1)
    smoothed = gaussian_filter(north_first, 32)
    center, span = tint_scale(smoothed, mobile['terrain'])
    variation = (smoothed - center) / span
    colors = shared['terrain']
    source = np.array(colors['base_rgb'], dtype=float)
    pixels = source[None, None, :] + relief[:, :, None] * np.array(colors['light_rgb']) + variation[:, :, None] * np.array(colors['variation_rgb'])
    rgb = lambda value: np.array([int(value[i:i + 2], 16) for i in (1, 3, 5)], dtype=float)
    size = height.shape[0]
    yy, xx = np.indices(height.shape)
    blend = np.clip(np.minimum.reduce([xx, yy, size - 1 - xx, size - 1 - yy]) / mobile['terrain']['edge_blend_px'], 0, 1)[:, :, None]
    day = rgb(style['light']['map']) + (pixels - source) * blend
    night = rgb(style['dark']['map']) + (pixels - source) * mobile['terrain']['dark_tint_strength'] * blend
    for name, image in (('woodland.png', day), ('woodland-dark.png', night)):
        Image.fromarray(np.clip(image, 0, 255).astype(np.uint8)).save(OUT / name, optimize=True)


def contour_lines(axis, height):
    step = axis[1] - axis[0]
    feet = gaussian_filter(height, 6) * FEET
    features = []
    for level in range(int(feet.min() // 20 + 1) * 20, int(feet.max()), 20):
        for line in find_contours(feet, level):
            if len(line) < 12:
                continue
            simple = LineString([(axis[0] + c * step, axis[0] + r * step) for r, c in line]).simplify(1.5)
            features.append(feature('LineString', [geo(*p) for p in simple.coords], index=level % 100 == 0))
    return features


def feature(geometry, coordinates, **properties):
    return {'type': 'Feature', 'geometry': {'type': geometry, 'coordinates': coordinates}, 'properties': properties}


def collection(name, items):
    (OUT / 'native' / f'{name}.geojson').write_text(json.dumps({'type': 'FeatureCollection', 'features': items}, separators=(',', ':')))


def bearing_on(line, point):
    """The angle the crossing symbol needs, following its trail 8 m each way, as the home package does."""
    distance = line.project(point)
    a, b = line.interpolate(max(0, distance - 8)), line.interpolate(min(line.length, distance + 8))
    return math.degrees(math.atan2(-(b.y - a.y), b.x - a.x))


def build():
    random = np.random.default_rng(SEED)
    shared, mobile, style = load_styles(ROOT)
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / 'native').mkdir(parents=True)

    axis, height = elevation(random)
    write_terrain(height, shared, mobile, style)
    # Hillshade and Slope, drawn as the home map's are, from the same made-up heights as the terrain and over the same area.
    north_first, cell = height[::-1], axis[1] - axis[0]
    dy, dx = terrain_views.gradients(north_first, cell, cell)
    write_overlay_images(OUT / 'native', terrain_views.hillshade_gray(terrain_views.shade(dx, dy)),
                         terrain_views.slope_rgba(terrain_views.slope_percent(dx, dy), np.ones(north_first.shape, dtype=bool)))

    trails = []
    for start, middle, end in TRAILS:
        trails.append(LineString(wander([NODES[start], middle, NODES.get(end, end)], random)))
    link = LineString(smooth(LINK))
    stream = LineString(smooth(STREAM, 5))
    meets = stream.interpolate(stream.project(Point(BROOK[-1])))
    water = [stream, LineString(smooth(BROOK[:-1] + [(meets.x, meets.y)], 5))]

    crossings = []
    for line in water:
        for trail in trails:
            hit = trail.intersection(line)
            for point in getattr(hit, 'geoms', [hit]):
                if not point.is_empty and all(point.distance(other) > 90 for other, _ in crossings):
                    crossings.append((point, bearing_on(trail, point)))
    crossings.sort(key=lambda c: -c[0].y)
    if len(crossings) > len(FORDS):
        raise ValueError(f'{len(crossings)} crossings need names')

    meadows = [(id, name, blob(center, radius, random)) for id, name, center, radius in MEADOWS]
    far = (NEIGHBOR_FIELD[0], NEIGHBOR_FIELD[1], blob(NEIGHBOR_FIELD[2], NEIGHBOR_FIELD[3], random))
    x, y, half_w, half_h = CABIN
    cabin = [(x - half_w, y - half_h), (x + half_w, y - half_h), (x + half_w, y + half_h), (x - half_w, y + half_h), (x - half_w, y - half_h)]

    collection('trails', [feature('LineString', [geo(*p) for p in t.coords], link=False, id=f'sample-trail-{i}', name=TRAIL_NAMES[i], length_m=round(t.length, 1)) for i, t in enumerate(trails)]
               + [feature('LineString', [geo(*p) for p in link.coords], link=True, id='sample-link', name='Meadow Link', length_m=round(link.length, 1))])
    collection('potential', [])
    collection('fields', [feature('Polygon', [[geo(*p) for p in ring]], kind='meadow') for _, _, ring in meadows]
               + [feature('Polygon', [[geo(*p) for p in far[2]]], kind='neighbor_field')])
    collection('structures', [feature('Polygon', [[geo(*p) for p in cabin]])])
    collection('boundary', [feature('Polygon', [[geo(*p) for p in BOUNDARY + BOUNDARY[:1]]], neighbor=False)]
               + [feature('Polygon', [[geo(*p) for p in parcel + parcel[:1]]], neighbor=True) for parcel in PARCELS])
    collection('crossings', [feature('Point', geo(p.x, p.y), angle=angle) for p, angle in crossings])
    # The style draws places' marks from here. The sample has none.
    collection('landmarks', [])
    collection('stone_walls', [feature('LineString', [geo(*p) for p in smooth(wall, 2)]) for wall in WALLS])
    collection('site', [])
    # No neighbors here, so no names, hover or card for them.
    collection('parcels', [])
    collection('forest', [])
    collection('tractor_trails', [])
    collection('water', [feature('LineString', [geo(*p) for p in w.coords]) for w in water])
    collection('contours', contour_lines(axis, height))
    # The hosted map's Fall line, which the phone doesn't read: from the highest made-up ground inside the boundary to the lowest.
    xs, ys = np.meshgrid(axis, axis)
    inside = np.where(shapely.contains_xy(Polygon(BOUNDARY), xs, ys), height, np.nan)
    (hi_row, hi_col), (lo_row, lo_col) = (np.unravel_index(pick(inside), inside.shape) for pick in (np.nanargmax, np.nanargmin))
    top, bottom = (axis[hi_col], axis[hi_row]), (axis[lo_col], axis[lo_row])
    (OUT / 'native/fall_line.geojson').write_text(json.dumps(fall_line_features(geo(*top), float(height[hi_row, hi_col]), geo(*bottom), float(height[lo_row, lo_col]),
                                                                               math.dist(top, bottom)), separators=(',', ':')))

    # Tractor Slopes, from the same made-up heights, over the boundary's box only, in cells of about 5 m.
    pool = 2
    area = Polygon(BOUNDARY).buffer(tractor_slope.MARGIN_M)
    cols, rows = [np.flatnonzero((axis >= low) & (axis <= high)) for low, high in ((area.bounds[0], area.bounds[2]), (area.bounds[1], area.bounds[3]))]
    cols, rows = cols[:len(cols) // pool * pool], rows[:len(rows) // pool * pool]
    half = (axis[1] - axis[0]) / 2
    (west, south), (east, north) = geo(axis[cols[0]] - half, axis[rows[0]] - half), geo(axis[cols[-1]] + half, axis[rows[-1]] + half)
    crop = lambda grid: grid[np.ix_(rows, cols)][::-1]
    tractor_slope.from_heights(OUT / 'native', west, south, east, north, crop(height), crop(shapely.contains_xy(area, xs, ys)), pool)
    # Treetops, which the stand-in has no lidar for: a clear image, and open ground over the same box.
    canopy_package.write_sample(OUT / 'native', west, south, east, north)

    zoom = style['zoom']
    ring_area = lambda ring: bbox_geo(ring)
    centered = lambda box: [(box[0] + box[2]) / 2, (box[1] + box[3]) / 2]
    place = lambda id, name, kind, anchor, area, minimum: {'id': id, 'name': name, 'kind': kind, 'anchor': anchor, 'area': area, 'owner': None, 'leader': False, 'minZoom': minimum}
    places = [place(id, name, 'meadow', centered(ring_area(ring)), ring_area(ring), PLACE_ZOOM) for id, name, ring in meadows]
    places.append(place(far[0], far[1], 'neighbor_field', centered(ring_area(far[2])), ring_area(far[2]), zoom['neighbor_labels']))
    places.append(place('structure-cabin', 'Cabin', 'structure', centered(ring_area(cabin)), ring_area(cabin), PLACE_ZOOM))
    places.append(place('place-overlook', 'Overlook', 'crossing', geo(*OVERLOOK), None, PLACE_ZOOM))
    places += [place(f'crossing-{i}', FORDS[i], 'crossing', geo(p.x, p.y), None, PLACE_ZOOM) for i, (p, _) in enumerate(crossings)]

    distances = []
    for i, trail in enumerate(trails):
        middle = trail.interpolate(.5, normalized=True)
        distances.append({'id': f'distance:trail-{i}', 'text': f'{max(.1, trail.length / METERS_PER_MILE):.1f}', 'anchor': geo(middle.x, middle.y), 'pinned': None, 'line': [geo(*p) for p in trail.coords]})

    trail_points = [p for t in trails + [link] for p in t.coords] + [p for _, _, ring in meadows for p in ring]
    bounds =[geo(-HALF_SIZE_M, -HALF_SIZE_M), geo(HALF_SIZE_M, HALF_SIZE_M)]
    step = max(1, IMAGE_PX // 200)
    write_elevation_grid(OUT / 'native', bounds[0][0], bounds[0][1], bounds[1][0], bounds[1][1], height[::-1][::step, ::step].astype('float32'))
    (OUT / 'native/layout.json').write_text(json.dumps({
        'fit': bbox_geo(trail_points), 'terrain': [bounds[0][0], bounds[0][1], bounds[1][0], bounds[1][1]],
        'distanceZoom': zoom['distances'], 'labelStyle': style['labels'], 'places': places, 'distances': distances,
        'trails': [[geo(*p) for p in t.coords] for t in trails + [link]], 'water': [[geo(*p) for p in w.coords] for w in water],
        'boundary': [[geo(*p) for p in BOUNDARY + BOUNDARY[:1]]],
        'fields': [{'id': id, 'rings': [[geo(*p) for p in ring]]} for id, _, ring in meadows + [far]],
        'structures': [bbox_geo(cabin)], 'crossings': [geo(p.x, p.y) for p, _ in crossings], 'landmarks': [],
        'colors': {theme: {k: style[theme][k] for k in ('ink', 'paper', 'map', 'leader', 'neighbor_label', 'distance')} for theme in ('light', 'dark')},
        'overlays': OVERLAYS, 'switches': SWITCHES, 'site': SITE,
    }, separators=(',', ':')))
    corner = [(bounds[0][1], bounds[0][0]), (bounds[1][1], bounds[1][0])]
    for theme, image, track in (('light', 'woodland.png', '#d9361e'), ('dark', 'woodland-dark.png', '#ff7a59')):
        (OUT / f'native/style-{theme}.json').write_text(json.dumps(native_style({**style[theme], 'track': track, 'theme': theme}, image, corner), separators=(',', ':')))
    road_lines, names = place_name_package(style, [bounds[0][0], bounds[0][1], bounds[1][0], bounds[1][1]], geo(0, 150),
        [[geo(*p) for p in t.coords] for t in trails], [geo(p.x, p.y) for p, _ in crossings], [bbox_geo(cabin)], [[geo(*p) for p in BOUNDARY + BOUNDARY[:1]]],
        places, {STREAM_NAME: [[geo(*p) for p in stream.coords]]}, [[geo(*p) for p in water[1].coords]], [(SUMMIT[0], geo(*SUMMIT[1]))],
        {name: [[geo(*p) for p in smooth(line, 4)]] for name, line in ROADS.items()})
    collection('roads', road_lines)
    (OUT / 'native/names.json').write_text(json.dumps(names, separators=(',', ':')))

    files = sorted(p for p in OUT.rglob('*') if p.is_file())
    report = {'seed': SEED, 'center': CENTER, 'trails': len(trails), 'crossings': len(crossings),
              'files': {str(p.relative_to(OUT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
    (ROOT / 'reports/ios-sample-map.json').write_text(json.dumps(report, indent=2) + '\n')
    size = sum(p.stat().st_size for p in files)
    print(f'Sample map: {len(trails)} trails, {len(crossings)} crossings, {size / 1e6:.1f} MB.')


if __name__ == '__main__':
    build()
