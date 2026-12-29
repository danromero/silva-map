#!/usr/bin/env python3
"""Draws Spruce Lake, the demo property: everything on it that isn't public data is made here, from the numbers in this file.

    .venv/bin/python examples/demo-property/make_demo.py            # after `build_property.py fetch`: needs the DEM and the canopy

The ground, the lake's shore, the clearings and the streams come from USGS data for the place. The property line, trails, names,
buildings, stone walls, neighbors, forest stands and zones are invented. A trail is the easiest walk over the ground between two
chosen points, not anyone's path. Points below are metres east and south of CORNER, read off the DEM's hillshade.

It writes the sources the settings name (`sources/`), `data/zones-seed.json`, `data/feature-notes.json`, `data/records.json` (the
tasks, pins, routes, hikes and notes scripts/run_local_map.cjs starts with) and `tmp/edit.geojson`,
which `map_versions.py save` makes the next revision (README.md).
"""
import json
import math
import os
from pathlib import Path
import sys
import uuid

PACK = Path(__file__).resolve().parent
sys.path.insert(0, str(PACK.parents[1] / 'scripts'))
os.environ['SILVA_PROPERTY'] = str(PACK)

import numpy as np
import rasterio
from rasterio.features import shapes
from pyproj import Transformer
from scipy import ndimage
from shapely import transform
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box, mapping, shape
from shapely.ops import substring, unary_union
from skimage.graph import route_through_array

import property_config

CFG = property_config.load()
CORNER = (621749, 4285723)
TO_GEO = Transformer.from_crs(CFG.area.local_crs, 'EPSG:4326', always_xy=True)
TO_M = Transformer.from_crs('EPSG:4326', CFG.area.local_crs, always_xy=True)
MADE_UP = 'Made up for the demo (make_demo.py)'

PROPERTY = [(190, 500), (560, 610), (900, 660), (1080, 610), (1500, 560), (1660, 860), (1640, 1290), (1500, 1510), (1120, 1560),
            (740, 1545), (540, 1390), (250, 1180)]
# Where trails meet, and the pairs they join. `via` is a point a trail goes by.
SPOTS = {'landing': (842, 806), 'dam': (786, 1034), 'cove': (1195, 1150), 'inlet': (1330, 1010), 'point': (1040, 818), 'knoll': (1500, 790),
         'cabin': (1545, 1235), 'overlook': (1000, 1410), 'bench': (520, 1180), 'south': (1385, 1420)}
TRAILS = [('dam-walk', 'Dam Walk', 'landing', 'dam', []), ('north-shore', 'North Shore', 'landing', 'point', []),
          ('inlet-path', 'Inlet Path', 'point', 'inlet', []), ('south-shore', 'South Shore', 'dam', 'cove', []),
          ('cove-trail', 'Cove Trail', 'cove', 'inlet', []), ('knoll-trail', 'Knoll Trail', 'point', 'knoll', [(1270, 690)]),
          ('knoll-spur', 'Sedge Loop', 'knoll', 'inlet', [(1530, 940)]), ('cabin-path', 'Cabin Path', 'inlet', 'cabin', []),
          ('ridge-trail', 'Ridge Trail', 'cove', 'overlook', []), ('south-ridge', 'South Ridge', 'overlook', 'south', []),
          ('cabin-climb', 'Camp Road', 'south', 'cabin', []), ('bench-trail', 'Hemlock Bench', 'dam', 'bench', []),
          ('bench-ridge', 'Long Bench', 'bench', 'overlook', []), ('brook-trail', 'Brook Trail', 'landing', 'bench', [(330, 940)])]
POTENTIAL = [('potential-cutoff', 'Ridge Cutoff', 'dam', 'overlook', [(880, 1200)]), ('potential-north', 'North Line', 'landing', 'knoll', [(1010, 690)])]
MEADOWS = [('dam-meadow', 'Dam Meadow', [(520, 740), (770, 800), (800, 900), (780, 1010), (640, 960), (540, 830)]),
           ('inlet-meadow', 'Inlet Meadow', [(1270, 900), (1560, 880), (1580, 1040), (1440, 1090), (1380, 1130), (1260, 1130)]),
           ('cabin-meadow', 'Cabin Meadow', [(1395, 1130), (1600, 1080), (1610, 1330), (1470, 1360), (1400, 1240)])]
NEIGHBOR_FIELD = ('north-field', 'High Meadow', [(1060, -260), (1960, -260), (1960, 280), (1500, 290), (1060, 60)])
# The dam's top is a straight walk, which the easiest-walk search leaves for the grass below it.
STRAIGHT = {'dam-walk': [(826, 822), (808, 908)]}
# Middle, length, width, turn in degrees.
BUILDINGS = [('cabin', 'Cabin', (1575, 1205), 13, 9, 20), ('barn', 'Barn', (1612, 1160), 18, 11, 20), ('woodshed', 'Woodshed', (1550, 1180), 5, 4, 20),
             ('boathouse', 'Boathouse', (872, 818), 8, 5, -20)]
WALLS = [[(1420, 1345), (1500, 1375), (1560, 1350), (1625, 1290)], [(1100, 1530), (1090, 1450), (1130, 1390), (1210, 1370)],
         [(1390, 640), (1420, 720), (1405, 800), (1440, 860)]]
NEIGHBORS = [('High Meadow Farm', [(-900, -900), (1080, -900), (1080, 610), (900, 660), (560, 610), (190, 500), (-900, 300)]),
             ('Birch Run', [(1080, -900), (2900, -900), (2900, 860), (1660, 860), (1500, 560), (1080, 610)]),
             ('Laurel Camp', [(1660, 860), (2900, 860), (2900, 2900), (1500, 2900), (1500, 1510), (1640, 1290)]),
             ('Old Mill Woods', [(1500, 1510), (1500, 2900), (540, 2900), (540, 1390), (740, 1545), (1120, 1560)]),
             ('Fernwood', [(-900, 300), (190, 500), (250, 1180), (540, 1390), (540, 2900), (-900, 2900)])]
#: letter: cover, cover name, size, basal area, trees an acre, mean diameter, MBF an acre, species with shares, summary, work.
STANDS = {
    'A': ('hemlock', 'Hemlock', 'Sawlog', 150, 210, 12.4, 9, [('Hemlock', 70), ('Yellow birch', 20), ('Red maple', 10)],
          'A shady bench of old hemlock above the outlet, with birch along the wet ground.', [(2030, 'Deer yard', 'Leave as it is, for deer in winter.')]),
    'B': ('white_pine', 'Pine and spruce', 'Pole sawlog', 170, 320, 9.8, 7, [('White pine', 75), ('Hemlock', 15), ('Black cherry', 10)],
          'A planted block on the south shore, close and dark.', [(2028, 'Thinning', 'Thin every third row.'), (2036, 'Thinning', 'Thin again, keeping the best crowns.')]),
    'C': ('hardwood', 'Northern hardwoods', 'Sawlog', 115, 160, 13.1, 6, [('Sugar maple', 45), ('Black cherry', 25), ('Yellow birch', 20), ('Red maple', 10)],
          'Tall maple and cherry on the slope north of the lake.', [(2029, 'Firewood', 'Mark a light firewood cut near the road.')]),
    'D': ('hardwood', 'Young hardwoods', 'Sapling pole', 80, 520, 6.2, None, [('Red maple', 40), ('Black cherry', 25), ('Aspen', 20), ('White ash', 15)],
          'Woods coming back on an old clearing along the south ridge.', [(2032, 'Crop tree release', 'Free the best cherry from its neighbors.')]),
    'E': ('field', 'Meadow', None, None, None, None, None, [], 'Open ground, kept open.', [(2028, 'Mowing', 'Mow a third each fall.')]),
}
FOREST_AREAS = [('A', [(100, 700), (640, 960), (786, 1034), (900, 1110), (860, 1290), (700, 1420), (400, 1500), (100, 1200)]),
                ('B', [(786, 1034), (1010, 1000), (1300, 1000), (1330, 1130), (1300, 1370), (1080, 1330), (860, 1290), (900, 1110)]),
                ('D', [(860, 1290), (1080, 1330), (1300, 1370), (1330, 1130), (1700, 1080), (1700, 1700), (400, 1700), (400, 1500), (700, 1420)]),
                ('C', [(100, 400), (1700, 400), (1700, 1080), (1330, 1130), (1300, 1000), (1010, 1000), (786, 1034), (640, 960), (100, 700)])]


def at(point):
    return CORNER[0] + point[0], CORNER[1] - point[1]


def polygon(points):
    return Polygon([at(p) for p in points])


def geo(geometry):
    made = transform(geometry, lambda c: np.column_stack(TO_GEO.transform(c[:, 0], c[:, 1])))
    return json.loads(json.dumps(mapping(made)), parse_float=lambda v: round(float(v), 7))


def write(relative, features):
    path = PACK / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'type': 'FeatureCollection', 'features': features}, separators=(',', ':')) + '\n')


def feature(uid, geometry, **properties):
    return {'type': 'Feature', 'id': uid, 'geometry': geo(geometry),
            'properties': {'disposition': 'keep', 'source_ids': [uid], 'source_name': properties.get('name'), 'classification_basis': MADE_UP, **properties}}


with rasterio.open(CFG.path(CFG.terrain.dem_file)) as src:
    DEM, GRID = src.read(1).astype('f8'), src.transform
with rasterio.open(CFG.path(CFG.terrain.canopy_file)) as src:
    stored = src.read(1)
    CANOPY = np.where(stored == src.nodata, 0, stored * src.scales[0])
LAND = polygon(PROPERTY)


def cell(x, y):
    return int((GRID.f - y) / -GRID.e), int((x - GRID.c) / GRID.a)


def pieces(mask, least):
    return [g for g in (shape(s) for s, _v in shapes(mask.astype('u1'), mask=mask, transform=GRID)) if g.area >= least]


def lake():
    """The lake: the DEM lays water perfectly flat, so it's the level patch round a point in it."""
    level = np.abs(DEM - DEM[cell(*at((1000, 960)))]) < 0.02
    labels, _ = ndimage.label(level)
    water = labels == labels[cell(*at((1000, 960)))]
    return Polygon(max(pieces(water, 100), key=lambda g: g.area).exterior).buffer(4).buffer(-4).simplify(1)


LAKE = lake()
STREAMS = [transform(shape(f['geometry']), lambda c: np.column_stack(TO_M.transform(c[:, 0], c[:, 1])))
           for f in json.loads((PACK / 'data/hydro-reference.geojson').read_text())['features']]
BROOKS = unary_union(STREAMS).difference(LAKE)


def clearing(rough):
    """Where the lidar finds nothing over 2 m inside a rough outline, as one soft-edged shape."""
    low = ndimage.binary_opening(ndimage.binary_closing(CANOPY < 2, iterations=4), iterations=4)
    area = unary_union(pieces(low, 200)).intersection(polygon(rough)).difference(LAKE.buffer(6))
    area = area.buffer(-7).buffer(16).buffer(-9)
    biggest = max(getattr(area, 'geoms', [area]), key=lambda g: g.area)
    return Polygon(biggest.exterior).simplify(3).buffer(6).buffer(-12).buffer(6).simplify(0.6)


STEP = 4
SMALL = DEM[::STEP, ::STEP]
GY, GX = np.gradient(ndimage.gaussian_filter(SMALL, 1), STEP)
COST = 1 + (np.hypot(GX, GY) / 0.10) ** 2
ROWS, COLS = np.indices(SMALL.shape)
XS, YS = GRID.c + (COLS * STEP + 0.5) * GRID.a, GRID.f - (ROWS * STEP + 0.5) * -GRID.e


def near(geometry, metres):
    from shapely import contains_xy, prepare
    zone = geometry.buffer(metres)
    prepare(zone)
    return contains_xy(zone, XS, YS)


COST[near(LAKE, 9)] = 400
COST[near(BROOKS, 5)] += 40
COST[~near(LAND, -14)] += 300


def small_cell(point):
    row, col = cell(*at(point))
    return row // STEP, col // STEP


def walk(start, end, via):
    """The easiest walk between two spots, smoothed, keeping its ends where other trails meet them."""
    stops = [SPOTS[start], *via, SPOTS[end]]
    path = []
    for a, b in zip(stops, stops[1:]):
        found, _cost = route_through_array(COST, small_cell(a), small_cell(b), fully_connected=True, geometric=True)
        path += found[1 if path else 0:]
    points = np.array([(XS[r, c], YS[r, c]) for r, c in path], 'f8')
    # Turned about each end, the points past it keep the smoothed line running straight to the very spot.
    points[0], points[-1] = at(SPOTS[start]), at(SPOTS[end])
    past = min(14, len(points) - 1)
    long = np.vstack([2 * points[0] - points[past:0:-1], points, 2 * points[-1] - points[-2:-past - 2:-1]])
    smooth = ndimage.gaussian_filter1d(long, 3.5, axis=0)[past:past + len(points)]
    smooth[0], smooth[-1] = at(SPOTS[start]), at(SPOTS[end])
    line = LineString(smooth).simplify(0.8)
    # The next trail keeps off this one, except where they meet.
    beside = near(line, 14) & ~near(MultiPoint([at(SPOTS[start]), at(SPOTS[end])]), 50)
    COST[beside] += 12
    return line


def rectangle(middle, long, wide, turn):
    from shapely import affinity
    x, y = at(middle)
    return affinity.rotate(box(x - long / 2, y - wide / 2, x + long / 2, y + wide / 2), turn)


def cut(line, *points):
    """A line in pieces, cut at the places on it nearest `points`, in order along it."""
    stops = [0, *sorted(line.project(Point(p)) for p in points), line.length]
    return [substring(line, a, b) for a, b in zip(stops, stops[1:])]


def zones():
    """Five zones that share their lines: north and south of a line through the brook and the lake, and the lake itself."""
    ring = LineString([at(p) for p in PROPERTY + PROPERTY[:1]])
    west, east = at((214, 760)), at((1652, 1032))
    north, south = at((1080, 610)), at((1120, 1560))
    west, east = (ring.interpolate(ring.project(Point(p))).coords[0] for p in (west, east))
    # The property line, from its first corner: north corner, east, south, west.
    a, b, c, d, e = cut(ring, north, east, south, west)
    shore = LAKE.buffer(4).simplify(1)
    from shapely import force_2d
    from shapely.geometry.polygon import orient
    round_lake = LineString(orient(force_2d(shore), 1.0).exterior.coords)
    start = round_lake.project(Point(at((790, 900))))
    round_lake = LineString([*substring(round_lake, start, round_lake.length).coords, *substring(round_lake, 0, start).coords[1:]])
    outlet, inlet = round_lake.coords[0], at((1290, 1040))
    # Counterclockwise from the dam: the south shore, the inlet, the north shore.
    s1, s2, n1, n2 = cut(round_lake, at((1100, 1150)), inlet, at((1060, 830)))
    lines = {'north west': [*e.coords, *a.coords[1:]], 'north east': b.coords, 'south east': c.coords, 'south west': d.coords,
             'shore sw': s1.coords, 'shore se': s2.coords, 'shore ne': n1.coords, 'shore nw': n2.coords,
             'outlet': [west, at((420, 745)), at((560, 790)), at((680, 865)), outlet], 'inlet': [s2.coords[-1], at((1450, 1020)), east],
             'north cut': [n1.coords[-1], at((1075, 720)), north], 'south cut': [s1.coords[-1], at((1090, 1330)), south]}
    order, spots = list(lines), {}

    def degrees(p):
        # Lines that meet end on the very same numbers.
        key = (round(p[0], 2), round(p[1], 2))
        return spots.setdefault(key, [round(v, 7) for v in TO_GEO.transform(*key)])
    i = order.index
    rings = [('west-woods', 'North Woods', [i('north west'), ~i('north cut'), i('shore nw'), ~i('outlet')]),
             ('knoll-woods', 'Knoll Woods', [i('north east'), ~i('inlet'), i('shore ne'), i('north cut')]),
             ('lake', 'Spruce Lake', [i('shore sw'), i('shore se'), i('shore ne'), i('shore nw')]),
             ('camp', 'Camp and Meadows', [i('south east'), ~i('south cut'), i('shore se'), i('inlet')]),
             ('bench', 'Hemlock Bench', [i('south west'), i('outlet'), i('shore sw'), i('south cut')])]
    drawn = []
    for name in order:
        coords = [degrees(p) for p in lines[name]]
        drawn.append({'coords': [p for k, p in enumerate(coords) if not k or p != coords[k - 1]], 'locked': name.startswith(('north ', 'south ')) and 'cut' not in name})
    for uid, _name, refs in rings:
        ends = [drawn[r]['coords'] if r >= 0 else drawn[~r]['coords'][::-1] for r in refs]
        for one, two in zip(ends, ends[1:] + ends[:1]):
            assert one[-1] == two[0], f'{uid}: its lines do not meet'
    return {'schema': 1, 'map_revision': 'v0002', 'about': MADE_UP, 'lines': drawn, 'zones': [{'id': u, 'name': n, 'ring': r} for u, n, r in rings]}


def records(lines):
    """What two made-up people have saved: the owner, who gives out the work, and Sam, who does it. Days count back from today."""
    owner, sam = 'owner@example.com', 'sam@example.com'
    uid = lambda name: str(uuid.uuid5(uuid.NAMESPACE_URL, f'spruce-lake-demo/{name}'))
    spot = lambda x, y: dict(zip(('longitude', 'latitude'), geo(Point(at((x, y))))['coordinates']))
    trail = lambda i, name: {'place_kind': 'trail', 'place_id': i, 'place_name': name, **dict(zip(('longitude', 'latitude'), geo(lines[i].interpolate(0.5, normalized=True))['coordinates']))}
    zone = lambda i, name: {'place_kind': 'zone', 'place_id': i, 'place_name': name}
    point = lambda x, y: {'place_kind': 'point', **spot(x, y)}

    def track(*names, seed):
        """A walk along trails end to end, a few metres off them, as a phone records it."""
        points = []
        for name in names:
            line = np.array(lines[name].segmentize(9).coords)
            if points and np.hypot(*(line[0] - points[-1])) > np.hypot(*(line[-1] - points[-1])):
                line = line[::-1]
            points += list(line)
        drift = ndimage.gaussian_filter1d(np.random.default_rng(seed).normal(0, 9, (len(points), 2)), 4, axis=0)
        return geo(LineString(np.array(points) + drift))['coordinates']

    tasks = [
        {'by': owner, 'title': 'Mow the Cabin Meadow edges', 'detail': 'Leave the middle until the birds are done.', 'kind': 'routine', 'every_days': 21, 'due_in': 2,
         'assignee': sam, 'place': zone('camp', 'Camp and Meadows'), 'done': [{'by': sam, 'days_ago': 19, 'note': 'Done, and trimmed round the woodshed.'}]},
        {'by': owner, 'title': 'Clear the windfall on Hemlock Bench', 'detail': 'One big one across the trail near the brook.', 'assignee': sam, 'due_in': 5,
         'place': trail('bench-trail', 'Hemlock Bench')},
        {'by': owner, 'title': 'Check the dam after rain', 'kind': 'routine', 'every_days': 30, 'due_in': -1, 'assignee': owner, 'place': trail('dam-walk', 'Dam Walk')},
        {'by': owner, 'title': 'Stack the firewood', 'assignee': sam, 'place': point(1550, 1180), 'done': [{'by': sam, 'days_ago': 3, 'note': 'Two rows, covered.'}]},
        {'by': sam, 'title': 'Loose board on the dock', 'detail': 'Third from the end.', 'place': point(908, 880)},
    ]
    for task in tasks:
        task['id'] = uid(task['title'])
        for i, check in enumerate(task.get('done', [])):
            check['id'] = uid(f"{task['title']} {i}")
    pins = [('Heron nest', 1262, 1118, 24), ('Good blackberries', 1420, 905, 130), ('Spring', 610, 1105, 60), ('Best view of the lake', 1010, 1395, 12)]
    walk = lambda *names: [{'trail': name} for name in names]
    return {
        'about': MADE_UP,
        'people': [{'email': owner, 'name': 'Owner', 'role': 'assigner'}, {'email': sam, 'name': 'Sam', 'role': 'worker'}, {'email': 'visitor@example.com', 'name': 'Visitor', 'role': 'guest'}],
        'tasks': tasks,
        'pins': [{'by': owner, 'id': uid(name), 'name': name, **spot(x, y), 'days_ago': days} for name, x, y, days in pins],
        'notes': [{'by': owner, 'feature': 'dam-walk', 'text': 'The best place to start. Benches at both ends.'},
                  {'by': owner, 'feature': 'table-rock', 'text': 'A flat boulder big enough for a picnic.'}],
        'routes': [{'by': owner, 'id': uid('route lake'), 'name': 'Around the lake', 'trails': walk('dam-walk', 'north-shore', 'inlet-path', 'cove-trail', 'south-shore')},
                   {'by': owner, 'id': uid('route ridge'), 'name': 'Bench and ridge loop', 'trails': walk('brook-trail', 'bench-ridge', 'ridge-trail', 'south-shore', 'dam-walk')}],
        'hikes': [{'by': owner, 'id': uid('hike lake'), 'name': 'Morning lap', 'activity': 'walk', 'days_ago': 4, 'minutes': 41,
                   'track': track('north-shore', 'inlet-path', 'cove-trail', 'south-shore', 'dam-walk', seed=1)},
                  {'by': owner, 'id': uid('hike ridge'), 'name': 'Over Table Rock', 'activity': 'hike', 'days_ago': 11, 'minutes': 58,
                   'track': track('south-shore', 'ridge-trail', 'south-ridge', 'cabin-climb', seed=2)}],
    }


def main():
    acres = lambda g: round(g.area / 4046.8564, 1)
    features = [feature('boundary-1', LAND, name='Spruce Lake', category='boundary', parcel_role='owner', show_label=False)]
    lines = {}
    for uid, name, start, end, via in TRAILS + POTENTIAL:
        lines[uid] = (LineString([at(p) for p in (SPOTS[start], *STRAIGHT[uid], SPOTS[end])]) if uid in STRAIGHT else walk(start, end, via))
        potential = uid.startswith('potential')
        features.append(feature(uid, lines[uid], name=name, category='potential' if potential else 'existing',
                                **({'feature_type': 'potential'} if potential else {})))
    meadows = {uid: clearing(rough) for uid, _name, rough in MEADOWS}
    for uid, name, _rough in MEADOWS:
        features.append(feature(uid, meadows[uid], name=name, category='points', place_role='destination area'))
    uid, name, rough = NEIGHBOR_FIELD
    features.append(feature(uid, clearing(rough), name=name, category='points', place_role='neighbor field', exclude_from_fit=True))
    for uid, name, middle, long, wide, turn in BUILDINGS:
        features.append(feature(uid, rectangle(middle, long, wide, turn), name=name, category='points', place_role='structure'))
    # Where a trail steps over a brook.
    names = {'brook-trail': 'Stepping Stones'}
    for uid, name in names.items():
        met = lines[uid].intersection(BROOKS)
        first = getattr(met, 'geoms', [met])[0]
        features.append(feature('stepping-stones', first, name=name, category='points', feature_type='crossing'))
    rock = lines['ridge-trail'].interpolate(0.55, normalized=True)
    place = Point(rock.x + 14, rock.y + 6)
    features.append(feature('table-rock', place, name='Table Rock', category='points', marker_style='rock',
                            marker_coordinates=geo(place)['coordinates']))
    walls = [feature(f'wall-{i}', LineString([at(p) for p in points]).segmentize(12), name='Stone wall', category='reference',
                     reference_layer='stone-walls', exclude_from_fit=True, show_label=False) for i, points in enumerate(WALLS, 1)]
    write('sources/stone-walls/walls.geojson', walls)
    # The camp's site plan: the lake, the drive, a dock, a low wall and a corner pin.
    drive = LineString([at(p) for p in ((1640, 1262), (1612, 1250), (1595, 1226), (1597, 1195), (1606, 1174))]).buffer(1.8)
    dock = LineString(LineString([at((905, 855)), at((909, 884))]).buffer(1.1).exterior.coords)
    site = [('lake', 'Spruce Lake', 'pond', LAKE), ('drive', 'Camp drive', 'driveway', drive), ('dock', 'Dock', 'detail', dock),
            ('garden-wall', 'Garden wall', 'wall', LineString([at((1556, 1222)), at((1566, 1229)), at((1580, 1226))])),
            ('corner-pin', 'Corner pin', 'monument', Point(at((1500, 1510))))]
    site = [feature(f'site-{uid}', g, name=name, category='reference', reference_layer='site', site_kind=kind, show_label=False, exclude_from_fit=True)
            for uid, name, kind, g in site]
    write('sources/site-plan/site.geojson', site)
    # A name on the lake itself, as the streams have theirs: a place with no mark.
    features.append(feature('lake-name', Point(at((1010, 985))), name='Spruce Lake', category='points'))
    around = box(*TO_M.transform(CFG.area.bbox[0], CFG.area.bbox[1]), *TO_M.transform(CFG.area.bbox[2], CFG.area.bbox[3])).buffer(60)
    parcels = []
    for i, (name, points) in enumerate(NEIGHBORS, 1):
        g = polygon(points).intersection(around).difference(LAND)
        parcels.append(feature(f'parcel-{i}', g, name=f'Parcel D-{i}', category='boundary', parcel_role='neighbor', parcel_id=f'D-{i}', municipality='Demo County',
                               neighbor_name=name, owner_of_record=f'{name} (made up)', reported_acres=acres(g), show_label=False, exclude_from_fit=True))
    write('sources/parcels/parcels.geojson', parcels)
    # The forest plan's stands: the woods by area, then each meadow.
    open_ground = unary_union(list(meadows.values()))
    parts = []
    for letter, points in FOREST_AREAS:
        area = polygon(points).intersection(LAND).difference(unary_union([LAKE.buffer(3), open_ground.buffer(0.5)])).buffer(-1).buffer(1)
        parts.append((letter, max(getattr(area, 'geoms', [area]), key=lambda g: g.area)))
    parts += [('E', g.intersection(LAND)) for g in meadows.values()]
    total = {letter: sum(acres(g) for other, g in parts if other == letter) for letter in STANDS}
    stands = []
    for i, (letter, g) in enumerate(parts, 1):
        cover, cover_name, size, basal, trees, diameter, mbf, mix, summary, work = STANDS[letter]
        spot = g.representative_point()
        stands.append(feature(f'stand-{i}', g, name=f'Stand {letter}', category='reference', reference_layer='forest', show_label=False, exclude_from_fit=True,
                              stand_id=letter, stand_piece=None, stand_cover=cover, cover_name=cover_name, plan_acres=round(total[letter]),
                              area_acres=round(total[letter], 1), mapped_acres=acres(g), land_use='Field' if cover == 'field' else 'Forest',
                              management_priorities=None, size_class=size, basal_area=basal, trees_per_acre=trees, mean_stand_diameter_in=diameter,
                              volume_mbf_per_acre=mbf, species=[{'species': s, 'basal_area': round(basal * share / 100), 'percent': share} for s, share in mix],
                              stand_summary=summary, treatments=[{'year': year, 'type': kind, 'subtype': kind, 'acres': round(total[letter]), 'description': words}
                                                                 for year, kind, words in work], label_coordinates=geo(spot)['coordinates']))
    write('sources/forest-plan/stands.geojson', stands)
    (PACK / 'data/zones-seed.json').write_text(json.dumps(zones(), separators=(',', ':')) + '\n')
    (PACK / 'data/feature-notes.json').write_text(json.dumps({
        'potential-cutoff': {'note': 'A steeper way up from the dam. Made up, like everything here but the ground.'}}, indent=1) + '\n')
    (PACK / 'data/records.json').write_text(json.dumps(records(lines), indent=1) + '\n')
    write('sources/boundary/boundary.geojson', [{'type': 'Feature', 'properties': {'name': 'Spruce Lake'}, 'geometry': geo(LAND)}])
    write('tmp/edit.geojson', features + parcels + walls + site + stands)
    for uid, line in lines.items():
        print(f'{uid:18} {line.length:6.0f} m')
    print(f'{acres(LAND)} acres, lake {acres(LAKE)}; meadows', {k: acres(g) for k, g in meadows.items()}, 'stands', {k: round(v, 1) for k, v in total.items()})


if __name__ == '__main__':
    main()
