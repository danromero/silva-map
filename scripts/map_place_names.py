"""Roads and the names of nearby places, for the iPhone map's `native/roads.geojson` and `native/names.json`.

These are reference data from public sources, kept apart from the owner's geography: nothing here reads or writes a map
revision, and the roads are not trails. The offline style has no glyphs, so the app draws each name in SF as an image and
places it from these records. Placement happens here because the image is straight and fixed in screen size, which means it
only follows a line that is straight enough at the zoom it first appears.
"""
from collections import defaultdict
import json
import math
from pathlib import Path

from shapely.geometry import LineString, MultiLineString, Point, box
from shapely.ops import linemerge, substring
from shapely.prepared import prep

import property_config

CONFIG = property_config.load()
#: The pack: every file this reads is in it.
ROOT = CONFIG.pack_root
#: [sources] roads: a GeoJSON of road lines, a `file:` or the newest TIGER fetch (scripts/fetchers.py). None, for a fetcher
#: not run yet or "none", means no roads.
ROADS_SOURCE = CONFIG.source_file('roads')
#: The property naming a road: a state's E911 `STREET`, or TIGER's `NAME`. The first a feature has is its name; a road with
#: an empty one has no name to place.
ROAD_NAME_KEYS = ('STREET', 'NAME')
#: [sources] names: GNIS names, as an ArcGIS JSON query response (a `file:`) or the newest GNIS fetch's GeoJSON. Its summits
#: inside [area] bbox are the hills the map names; a state can have several summits of one name, and those elsewhere are left out.
HILL_SOURCE = CONFIG.source_file('names')
#: [sources] main_stream: the stream named on the map. Empty means none.
BROOK = CONFIG.sources.main_stream

SIZES = {'water': 11, 'hill': 11, 'road': 10}
#: How far a name's center sits from its line or summit, in points. Road names sit on the road. Water names beside the water.
OFFSETS = {'water': (9, -9), 'hill': (-11,), 'road': (0,)}
#: Which zoom a copy first appears at, and how far apart copies are, in meters. Each closer zoom adds nearer copies.
TIERS = {'water': ((15.5, 1100), (16.4, 600), (17.6, 300)), 'road': ((15.5, 1200), (17, 450))}
HILL_ZOOM = 15
#: A straight name can part from its line by this much before it stops reading as following it, in points.
MAX_BEND = {'water': 3.5, 'road': 2.6}
STEP_M = 12


def meters_per_point(zoom, latitude):
    return 40_075_016.686 * math.cos(math.radians(latitude)) / (512 * 2 ** zoom)


def text_box(text, kind):
    """The space a name takes, in points. Estimated, since Python has no SF; it runs a little wide on purpose."""
    size = SIZES[kind]
    return .54 * size * len(text) + 6, size * 1.35 + 2


class Frame:
    """Local meters around a point, near enough to true at this scale and the same angles as the map's projection."""
    def __init__(self, longitude, latitude):
        self.longitude, self.latitude = longitude, latitude
        self.x, self.y = 111_320 * math.cos(math.radians(latitude)), 110_574

    def m(self, point):
        return (point[0] - self.longitude) * self.x, (point[1] - self.latitude) * self.y

    def geo(self, point):
        return [round(self.longitude + point[0] / self.x, 7), round(self.latitude + point[1] / self.y, 7)]

    def line(self, coordinates):
        return LineString([self.m(c) for c in coordinates])


def merged(lines):
    """Lines joined end to end where they meet, so a name can follow a road or brook across its source sections."""
    joined = linemerge(MultiLineString([[tuple(p[:2]) for p in line] for line in lines]))
    return [[list(p) for p in part.coords] for part in getattr(joined, 'geoms', [joined])]


class Placer:
    """Picks spots for names so that none lands on a trail, a building, an existing label or each other."""
    def __init__(self, frame, terrain, focus, trails, crossings, structures, boundary, places, named_water=(), other_water=()):
        self.frame, self.taken = frame, []
        west, south, east, north = terrain
        self.area = box(*frame.m((west, south)), *frame.m((east, north))).buffer(-40)
        self.focus = Point(frame.m(focus))
        lines = [frame.line(line) for line in trails]
        self.trails = prep(MultiLineString(lines).union(MultiLineString(lines))) if lines else None
        self.boundary = prep(MultiLineString([frame.line(line) for line in boundary])) if boundary else None
        others = [frame.line(line) for line in other_water]
        self.other_water = prep(MultiLineString(others)) if others else None
        every_water = others + [frame.line(line) for line in named_water]
        self.every_water = prep(MultiLineString(every_water)) if every_water else None
        self.crossings = [Point(frame.m(c)) for c in crossings]
        self.structures = [box(*frame.m(b[:2]), *frame.m(b[2:])) for b in structures]
        self.places = places
        self.latitude = frame.latitude

    def rectangle(self, at, angle, offset, width, height, zoom):
        scale = meters_per_point(zoom, self.latitude)
        ux, uy = math.cos(angle), math.sin(angle)
        nx, ny = -uy, ux
        half_w, half_h = width * scale / 2, height * scale / 2
        cx, cy = at[0] + nx * offset * scale, at[1] + ny * offset * scale
        return LineString([(cx - ux * half_w - nx * half_h, cy - uy * half_w - ny * half_h), (cx + ux * half_w - nx * half_h, cy + uy * half_w - ny * half_h),
                           (cx + ux * half_w + nx * half_h, cy + uy * half_w + ny * half_h), (cx - ux * half_w + nx * half_h, cy - uy * half_w + ny * half_h)]).convex_hull

    def clear_of_map(self, at, angle, offset, width, height, zoom):
        """Against what's fixed on the map. Closer zooms shrink the name toward its anchor, so the first zoom is the worst."""
        scale = meters_per_point(zoom, self.latitude)
        shape = self.rectangle(at, angle, offset, width, height, zoom)
        swept = shape.union(Point(at)).convex_hull.buffer(2.5 * scale)
        if not self.area.contains(shape) or (self.trails and self.trails.intersects(swept)):
            return False
        return not any(p.distance(shape) < 10 * scale for p in self.crossings) and not any(s.distance(shape) < 4 * scale for s in self.structures)

    def clear_of_labels(self, at, angle, offset, width, height, zoom):
        """Against everything visible at the same time, at the first zoom where both show."""
        for other in self.taken:
            both = max(zoom, other['zoom'])
            if self.rectangle(at, angle, offset, width, height, both).buffer(6 * meters_per_point(both, self.latitude)).intersects(
                    self.rectangle(other['at'], other['angle'], other['offset'], other['width'], other['height'], both)):
                return False
        for place in self.places:
            both = max(zoom, place['minZoom'])
            scale = meters_per_point(both, self.latitude)
            mine = self.rectangle(at, angle, offset, width, height, both)
            for spot in filter(None, (place.get('anchor'), place.get('owner'))):
                x, y = self.frame.m(spot)
                # Fields hold their names, and other labels sit near their marks, so leave room around each.
                half_w = (.54 * 11 * len(place['name']) + 18) * scale / 2
                half_h = 26 * scale / 2
                if mine.intersects(box(x - half_w, y - half_h, x + half_w, y + half_h)):
                    return False
        return True

    def take(self, label):
        self.taken.append(label)

    def along(self, lines, text, kind, order, slack=1):
        """Every copy of one name at one tier. A name with no straight enough stretch at its first tier gets one looser try."""
        zoom, spacing = TIERS[kind][order]
        width, height = text_box(text, kind)
        scale = meters_per_point(zoom, self.latitude)
        span = width * scale
        found = []
        for line in lines:
            start = span / 2 + 1
            for i in range(int(max(0, line.length - span - 2) / STEP_M) + 1):
                d = start + i * STEP_M
                a, b = line.interpolate(d - span / 2), line.interpolate(d + span / 2)
                part = substring(line, d - span / 2, d + span / 2)
                chord = LineString([a, b])
                if chord.length == 0:
                    continue
                bend = max(Point(c).distance(chord) for c in part.coords) / scale
                if bend > MAX_BEND[kind] * slack:
                    continue
                angle = math.atan2(b.y - a.y, b.x - a.x)
                if angle > math.pi / 2:
                    angle -= math.pi
                elif angle <= -math.pi / 2:
                    angle += math.pi
                at = line.interpolate(d)
                for offset in OFFSETS[kind]:
                    shape = self.rectangle((at.x, at.y), angle, offset, width, height, zoom)
                    if offset and shape.intersects(line):
                        continue
                    # A name doesn't cross a stream it could avoid. A brook's name stays clear of the streams joining it.
                    streams = self.other_water if kind == 'water' else self.every_water
                    if streams and streams.intersects(shape.buffer(1.5 * scale)):
                        continue
                    if not self.clear_of_map((at.x, at.y), angle, offset, width, height, zoom):
                        continue
                    crosses_boundary = self.boundary and self.boundary.intersects(shape)
                    # Straight enough to read, level enough to read easily, and above all near the property, where the map is used.
                    score = bend + abs(math.degrees(angle)) / 90 + at.distance(self.focus) / 150 + (4 if crosses_boundary else 0) + (.2 if offset < 0 else 0)
                    found.append((score, at.x, at.y, angle, offset))
        placed = [t for t in self.taken if t['text'] == text]
        count = 0
        for _, x, y, angle, offset in sorted(found):
            if any(math.hypot(x - t['at'][0], y - t['at'][1]) < spacing * (1 if t['zoom'] == zoom else .75) for t in placed):
                continue
            if not self.clear_of_labels((x, y), angle, offset, width, height, zoom):
                continue
            label = {'text': text, 'kind': kind, 'at': (x, y), 'angle': angle, 'offset': offset, 'zoom': zoom, 'width': width, 'height': height}
            self.take(label)
            placed.append(label)
            count += 1
        if not count and order == 0 and slack == 1:
            return self.along(lines, text, kind, order, slack=1.8)
        return count

    def records(self):
        return [{'text': t['text'], 'kind': t['kind'], 'at': self.frame.geo(t['at']), 'angle': round(-math.degrees(t['angle']), 1),
                 'offset': t['offset'], 'minZoom': t['zoom']} for t in self.taken]


def road_features(roads, frame, terrain, simplify=1.5):
    """One feature per name, joined, clipped to just past the terrain and simplified to what the map can show."""
    west, south, east, north = terrain
    area = box(west - .002, south - .0015, east + .002, north + .0015)
    features = []
    kept = []
    for name, lines in sorted(roads.items()):
        parts = []
        for line in merged(lines):
            clipped = LineString(line).intersection(area)
            for piece in getattr(clipped, 'geoms', [clipped]):
                if piece.geom_type == 'LineString' and len(piece.coords) > 1:
                    simple = frame.line(piece.coords).simplify(simplify)
                    parts.append([frame.geo(p) for p in simple.coords])
        if parts:
            kept.append((name, parts))
            geometry = {'type': 'LineString', 'coordinates': parts[0]} if len(parts) == 1 else {'type': 'MultiLineString', 'coordinates': parts}
            features.append({'type': 'Feature', 'geometry': geometry, 'properties': {'name': name}})
    return features, kept


def colors(style):
    def blend(a, b, amount):
        return '#' + ''.join(f'{round(int(a[i:i + 2], 16) * (1 - amount) + int(b[i:i + 2], 16) * amount):02x}' for i in (1, 3, 5))
    water = {'light': style['light']['water_label'], 'dark': style['dark']['water']}
    return {theme: {'road': blend(style[theme]['map'], style[theme]['ink'], .22), 'road_name': style[theme]['neighbor_label'],
                    'water_name': water[theme], 'hill_name': style[theme]['neighbor_label'], 'halo': style[theme]['paper']} for theme in ('light', 'dark')}


def package(style, terrain, focus, trails, crossings, structures, boundary, places, water, other_water, hills, roads):
    """What the two files hold. `water` and `roads` map a name to its lines, `other_water` is every unnamed stream's lines,
    `hills` is a list of (name, longitude and latitude)."""
    frame = Frame((terrain[0] + terrain[2]) / 2, (terrain[1] + terrain[3]) / 2)
    placer = Placer(frame, terrain, focus, trails, crossings, structures, boundary, places, [line for lines in water.values() for line in lines], other_water)
    features, kept_roads = road_features(roads, frame, terrain)
    for name, point in hills:
        at = frame.m(point)
        width, height = text_box(name, 'hill')
        placer.take({'text': name, 'kind': 'hill', 'at': at, 'angle': 0.0, 'offset': OFFSETS['hill'][0], 'zoom': HILL_ZOOM, 'width': width, 'height': height})
    water_lines = [(name, [frame.line(line) for line in merged(lines)]) for name, lines in water.items()]
    road_lines = sorted(((name, [frame.line(p) for p in parts]) for name, parts in kept_roads), key=lambda r: -sum(l.length for l in r[1]))
    for order in range(max(len(t) for t in TIERS.values())):
        for name, lines in water_lines:
            placer.along(lines, name, 'water', order)
        if order < len(TIERS['road']):
            for name, lines in road_lines:
                placer.along(lines, name, 'road', order)
    return features, {'labels': placer.records(), 'colors': colors(style)}


def read_roads(path):
    """Each road's lines, by name, from a roads GeoJSON (ROAD_NAME_KEYS). Roads without a name are left out."""
    roads = defaultdict(list)
    for feature in json.loads(path.read_text())['features'] if path else []:
        properties, geometry = feature['properties'] or {}, feature['geometry']
        key = next((key for key in ROAD_NAME_KEYS if key in properties), None)
        name = (properties[key] or '').strip() if key else ''
        if not name or not geometry:
            continue
        roads[name] += [geometry['coordinates']] if geometry['type'] == 'LineString' else geometry['coordinates']
    return dict(roads)


def home_sources(hydro_features):
    """The home map's named water, hills and roads, from the saved public responses."""
    roads = read_roads(ROADS_SOURCE)
    flowing = [f for f in hydro_features if f['geometry']['type'] == 'LineString']
    water = [f['geometry']['coordinates'] for f in flowing if BROOK and f['properties'].get('gnis_name') == BROOK]
    others = [f['geometry']['coordinates'] for f in flowing if not BROOK or f['properties'].get('gnis_name') != BROOK]
    return {BROOK: water} if BROOK else {}, others, hills(), roads


def hills():
    """(name, longitude and latitude) of each summit in the names source inside the property's box, once each."""
    return read_hills(HILL_SOURCE, CONFIG.area.bbox)


def read_hills(path, bbox):
    """(name, longitude and latitude) of each GNIS summit in a names file inside the bbox, once each. The file is an ArcGIS
    JSON response (`attributes`, multipoint `points`) or GeoJSON (`properties`, a Point or MultiPoint)."""
    if not path:
        return []
    west, south, east, north = bbox
    found = {}
    for feature in json.loads(path.read_text())['features']:
        if 'attributes' in feature:
            attributes, (x, y) = feature['attributes'], feature['geometry']['points'][0][:2]
        else:
            attributes, geometry = feature['properties'] or {}, feature['geometry']
            if not geometry:
                continue
            x, y = (geometry['coordinates'][0] if geometry['type'] == 'MultiPoint' else geometry['coordinates'])[:2]
        if attributes.get('gaz_featureclass') == 'Summit' and west <= x <= east and south <= y <= north:
            found.setdefault(attributes['gaz_id'], (attributes['gaz_name'], [x, y]))
    return list(found.values())
