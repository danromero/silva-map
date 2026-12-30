#!/usr/bin/env python3
"""One command for a property pack: start one from a boundary file, fetch its sources, build its map, and say which modules
are on and why.

    .venv/bin/python scripts/build_property.py init DIR --name NAME --boundary FILE [--trails GPX ...]
    .venv/bin/python scripts/build_property.py doctor [--property DIR]
    .venv/bin/python scripts/build_property.py fetch  [--property DIR] [--only MODULE ...]
    .venv/bin/python scripts/build_property.py build  [--property DIR] [--only MODULE ...]
    .venv/bin/python scripts/build_property.py add-layer [FILE] --name NAME | --kind KIND [--property DIR]
    .venv/bin/python scripts/build_property.py remove-layer NAME [--property DIR]

- init: a new pack in DIR from the owner's boundary (KML, GPX or GeoJSON, in longitude and latitude): property.toml with the
  name, the bbox (the boundary's bounds plus 500 m), its UTM zone and centre latitude, and the modules the place's 3DEP
  coverage allows; the boundary and any GPX trails copied to sources/boundary/ and sources/trails/; the seed made from them;
  and the first map revision, v0001, saved and published (map_versions.py init --seed). Searching the coverage needs The
  National Map; offline, init keeps the default modules and says so, and doctor checks again later.
- doctor: the pack's area and the DEM and lidar it uses, with the share of the bbox the DEM covers, then every module, on or
  off, with the reason: what it reads when it's on; when it's off, whether the place lacks what it needs (no 1 m lidar), it
  isn't enabled, needs a module that's off, or misses an input. Changes nothing. Pinned terrain values read the pack's
  inventory; "auto" ones search The National Map and Planetary Computer now (usgs_3dep.py).
- fetch: each enabled module's fetcher, in build order. A fetcher whose files are already in the pack fetches nothing, so it
  never reaches the network for a pack whose sources are `file:` or already fetched.
- build: each module that is on, in build order: rebuild_map.py's chain (trails, gpkg) and the rest. Studies and slow builds
  that need files outside Git build only when --only names them.
- add-layer: a file's shapes (GeoJSON, KML, KMZ, GPX, shapefile or GeoPackage) as a layer with its own switch, in a new map
  revision (add_layer.py). Run it again to replace the layer. remove-layer takes one off. Both need a build after.

The pack is --property, else SILVA_PROPERTY, else this repository's root. It can be anywhere: the wrapped scripts read the
engine's files from this repository and read and write only the pack's. The modules are in scripts/modules/ and the pack's
own modules/ folder; docs/engine/modules.md has the contract, the table and the steps for a new pack.
"""
import argparse
from datetime import date
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import modules
import property_config
import usgs_3dep

SCRIPTS = Path(__file__).resolve().parent
#: How far the bbox reaches past the boundary on every side, so the terrain fills the screen around the land.
MARGIN_M = 500
#: The bbox's corners are rounded outward to this many decimal places of a degree, about 10 m.
BBOX_PLACES = 4
METERS_PER_DEGREE = 111320
#: A new pack's map catalog: no typed features, derived crossings or named trails yet (illustrated_model.typed_inputs).
EMPTY_CATALOG = {'schema_version': 1, 'feature_types': {}, 'derived_features': [], 'named_trails': []}
#: What Git leaves out of a pack: the desktop map's database, scratch work, the lock and the built standalone page.
PACK_GITIGNORE = 'data/.application/\ndata/.map-publication.lock\ndata/.import-recovery/\ntmp/\nreview-map/standalone/\n'


def survey(cfg):
    """Searches for the terrain values property.toml leaves "auto", before the registry decides: ({...}, None), or
    (None, the error) when the search fails, as it does offline. Pinned values never search."""
    if 'terrain' not in cfg.modules.enabled or (cfg.terrain.dem_project != 'auto' and cfg.terrain.lidar_collection != 'auto'):
        return None, None
    try:
        return usgs_3dep.survey(cfg), None
    except (OSError, ValueError, LookupError, RuntimeError) as error:
        return None, error


def doctor(registry, out=print, surveyed=None, error=None):
    cfg = registry.cfg
    out(f'{cfg.property.name}: {cfg.pack_root}')
    out(f'  area {list(cfg.area.bbox)}, {cfg.area.local_crs}, {cfg.property.units}')
    if 'terrain' in cfg.modules.enabled:
        for line in usgs_3dep.coverage_lines(cfg, surveyed, error):
            out(f'  {line}')
    out(f'  {len(registry.active)} of {len(registry.modules)} modules on')
    width = max(len(name) for name in registry.modules)
    for name in registry.order:
        module = registry.modules[name]
        on, reason = registry.status(name)
        tags = ', '.join(tag for tag, flag in (('private', module.private), ('builds on request', module.on_request)) if flag)
        out(f'  {"on " if on else "off"}  {name:<{width}}  {reason}' + (f' [{tags}]' if tags else ''))


# --- init ------------------------------------------------------------------------------------------------------------------

class InitError(ValueError):
    """A boundary or trail file init can't use, or a folder that already holds a pack. The message names the file."""


def _tag(element):
    return element.tag.rsplit('}', 1)[-1]


def _text(element, name):
    return next((child.text or '' for child in element if _tag(child) == name), '').strip()


def _point(path, lon, lat):
    try:
        x, y = float(lon), float(lat)
    except (TypeError, ValueError):
        raise InitError(f'{path}: an unreadable coordinate, {lon!r}, {lat!r}.') from None
    if not (math.isfinite(x) and math.isfinite(y) and -180 <= x <= 180 and -90 <= y <= 90):
        raise InitError(f'{path}: coordinates must be longitude and latitude (WGS84), not {x}, {y}.')
    return (x, y)


def _xml(path):
    text = Path(path).read_text(encoding='utf-8-sig')
    if re.search(r'<!\s*(DOCTYPE|ENTITY)', text, re.I):
        raise InitError(f'{path}: XML document types and entities are not read.')
    try:
        return ET.fromstring(text)
    except ET.ParseError as error:
        raise InitError(f'{path}: not readable XML ({error}).') from None


def _kml_coordinates(path, element):
    return [_point(path, *item.split(',')[:2]) for item in _text(element, 'coordinates').split()]


def _gpx_lines(path, root):
    """(name, points) for each GPX track (all its segments, in order) and route."""
    lines = []
    for element in root:
        kind = _tag(element)
        if kind not in ('trk', 'rte'):
            continue
        groups = [child for child in element if _tag(child) == 'trkseg'] if kind == 'trk' else [element]
        for group in groups:
            points = [_point(path, p.get('lon'), p.get('lat')) for p in group if _tag(p) in ('trkpt', 'rtept')]
            if points:
                lines.append((_text(element, 'name'), points))
    return lines


def _ring(points):
    """A closed ring from points, dropping repeats."""
    ring = [p for i, p in enumerate(points) if not i or p != points[i - 1]]
    if ring and ring[0] != ring[-1]:
        ring.append(ring[0])
    return ring


def read_boundary(path):
    """The owner's land in a boundary file, as [(name, shapely Polygon)], in longitude and latitude. GeoJSON: its Polygons and
    MultiPolygons, and closed LineStrings. KML: each Placemark's Polygons, with their holes, else its LineStrings as rings.
    GPX: each track or route as a ring."""
    from shapely.geometry import Polygon, shape
    path = Path(path)
    if not path.is_file():
        raise InitError(f'{path}: no such boundary file.')
    suffix = path.suffix.lower()
    found = []
    if suffix in ('.geojson', '.json'):
        try:
            data = json.loads(path.read_text())
        except ValueError as error:
            raise InitError(f'{path}: not readable GeoJSON ({error}).') from None
        features = data.get('features') if data.get('type') == 'FeatureCollection' else [data if data.get('type') == 'Feature'
                                                                                         else {'geometry': data, 'properties': {}}]
        for feature in features or []:
            geometry = feature.get('geometry') or {}
            name = (feature.get('properties') or {}).get('name') or ''
            kind = geometry.get('type')
            if kind in ('Polygon', 'MultiPolygon'):
                for polygon in getattr(shape(geometry), 'geoms', [shape(geometry)]):
                    found.append((name, Polygon(polygon.exterior.coords, [hole.coords for hole in polygon.interiors])))
            elif kind == 'LineString':
                found.append((name, Polygon(_ring([_point(path, *c[:2]) for c in geometry['coordinates']]))))
        for _, polygon in found:
            for x, y in polygon.exterior.coords:
                _point(path, x, y)
    elif suffix == '.kml':
        for place in _xml(path).iter():
            if _tag(place) != 'Placemark':
                continue
            name = _text(place, 'name')
            polygons = [e for e in place.iter() if _tag(e) == 'Polygon']
            for polygon in polygons:
                outer = [_ring(_kml_coordinates(path, ring)) for part in polygon if _tag(part) == 'outerBoundaryIs'
                         for ring in part if _tag(ring) == 'LinearRing']
                holes = [_ring(_kml_coordinates(path, ring)) for part in polygon if _tag(part) == 'innerBoundaryIs'
                         for ring in part if _tag(ring) == 'LinearRing']
                for ring in outer:
                    found.append((name, Polygon(ring, holes)))
            if not polygons:
                for line in (e for e in place.iter() if _tag(e) == 'LineString'):
                    found.append((name, Polygon(_ring(_kml_coordinates(path, line)))))
    elif suffix == '.gpx':
        found = [(name, Polygon(_ring(points))) for name, points in _gpx_lines(path, _xml(path))]
    else:
        raise InitError(f'{path}: a boundary is a .kml, .gpx or .geojson file.')
    found = [(name, polygon) for name, polygon in found if not polygon.is_empty]
    if not found:
        raise InitError(f'{path}: no boundary in it: no polygon, closed line, track or route.')
    for name, polygon in found:
        if not polygon.is_valid or polygon.area <= 0:
            raise InitError(f'{path}: the boundary {name or "without a name"} crosses itself or has no area.')
    return found


def read_trails(path):
    """The lines in a GPX (tracks and routes) or KML (LineStrings) file, as [(name, [(lon, lat), ...])]."""
    path = Path(path)
    if not path.is_file():
        raise InitError(f'{path}: no such trail file.')
    suffix = path.suffix.lower()
    if suffix == '.gpx':
        lines = _gpx_lines(path, _xml(path))
    elif suffix == '.kml':
        lines = [(_text(place, 'name'), _kml_coordinates(path, line)) for place in _xml(path).iter() if _tag(place) == 'Placemark'
                 for line in place.iter() if _tag(line) == 'LineString']
    else:
        raise InitError(f'{path}: trails are a .gpx or .kml file.')
    lines = [(name, [p for i, p in enumerate(points) if not i or p != points[i - 1]]) for name, points in lines]
    lines = [(name, points) for name, points in lines if len(points) >= 2]
    if not lines:
        raise InitError(f'{path}: no track, route or line with two points or more.')
    return lines


def bbox_around(polygons, margin_m=MARGIN_M):
    """The polygons' bounds plus margin_m on every side, rounded outward to BBOX_PLACES decimals: [west, south, east, north]."""
    from shapely.ops import unary_union
    west, south, east, north = unary_union(polygons).bounds
    middle = math.radians((south + north) / 2)
    dlat = margin_m / METERS_PER_DEGREE
    dlon = margin_m / (METERS_PER_DEGREE * math.cos(middle))
    scale = 10 ** BBOX_PLACES
    return [math.floor((west - dlon) * scale) / scale, math.floor((south - dlat) * scale) / scale,
            math.ceil((east + dlon) * scale) / scale, math.ceil((north + dlat) * scale) / scale]


def seed(name, boundaries, boundary_file, trail_files=()):
    """The first revision's geometry: each boundary polygon as an owned parcel, and each line of the trail files, given as
    [(file name, [(name, points), ...])], as an existing trail."""
    from shapely.geometry import mapping
    features = []
    for number, (label, polygon) in enumerate(boundaries, 1):
        uid = f'boundary-{number}'
        features.append({'type': 'Feature', 'id': uid, 'geometry': mapping(polygon), 'properties': {
            'name': label or (name if len(boundaries) == 1 else f'{name} {number}'), 'category': 'boundary', 'parcel_role': 'owner',
            'disposition': 'keep', 'source_id': uid, 'source_ids': [uid], 'source_file': f'sources/boundary/{boundary_file}',
            'accuracy': 'as drawn in the boundary file', 'acquisition': 'The owner\'s boundary file, by build_property.py init',
            'geometry_role': 'retained source line'}})
    number = 0
    for file, lines in trail_files:
        for label, points in lines:
            number += 1
            uid = f'trail-{number}'
            features.append({'type': 'Feature', 'id': uid, 'geometry': {'type': 'LineString', 'coordinates': [list(p) for p in points]},
                             'properties': {
                'name': label or f'Trail {number}', 'category': 'existing', 'feature_type': 'trail', 'disposition': 'keep',
                'source_id': uid, 'source_ids': [uid], 'source_file': f'sources/trails/{file}', 'accuracy': 'unknown',
                'vehicle_access': 'unverified', 'acquisition': 'GPX recording, by build_property.py init',
                'surface_status': 'Owner-added trail; surface conditions unverified', 'geometry_role': 'retained source line'}})
    return {'type': 'FeatureCollection', 'features': features}


def _toml(value):
    """A TOML value: strings as JSON writes them, which TOML reads the same; lists of numbers or strings."""
    if isinstance(value, (list, tuple)):
        return '[' + ', '.join(_toml(item) for item in value) + ']'
    if isinstance(value, float):
        return repr(value)
    return json.dumps(value) if isinstance(value, str) else str(value)


#: What a new pack shows for [brand] and [deploy], commented out: the engine's defaults and example.com stand-ins, so an owner sees
#: what to fill in. Until map_host is set the hosted map is off and the pack builds without either table.
BRAND_AND_DEPLOY = [
    '# The hosted map\'s name and accent colour. These are the engine\'s own; set them to make it yours.',
    '[brand]',
    '# app_name = "Silva"',
    '# color = "#004225"                # "#rrggbb"',
    '# icon = ""                        # an SVG in the pack for the favicon and marks; empty means the engine\'s own',
    '',
    '# The hosted map, on your own Cloudflare account. It is on only when map_host is set; the pack builds without it.',
    '# Identifiers, not secrets: tokens stay in your Keychain or environment.',
    '[deploy]',
    '# worker = "my-property-map"',
    '# d1_name = "my-property-map"',
    '# r2_bucket = "my-property-map-files"',
    '# account_id = ""                  # your Cloudflare account id',
    '# home_host = "example.com"',
    '# map_host = "map.example.com"',
    '# check_host = "check.example.com"',
    '# access_team = "my-team"          # your Cloudflare Zero Trust team name',
    '# access_aud = ""                  # the Access application\'s audience tag',
    '# editors = []                     # who may edit the map, e.g. ["you@example.com"]; empty means nobody. A change takes a redeploy',
    '# github_repo = ""                 # "owner/repo", for map edits from the hosted map; empty turns them off',
    '',
]


def settings_text(name, bbox, local_crs, center_lat, boundary_file, enabled=None, note=''):
    """A new pack's property.toml: the name, the area, commented-out [brand] and [deploy] examples, and the modules when the
    coverage turns some off. Every other key keeps its
    default (examples/property.example.toml)."""
    lines = [f'# {name}: a property pack written by `build_property.py init` on {date.today().isoformat()}, from',
             f'# sources/boundary/{boundary_file}. Every key not here has its default: examples/property.example.toml lists them all,',
             '# and docs/engine/property-config.md says what each does.',
             '',
             '[property]',
             f'name = {_toml(name)}',
             '',
             '[area]',
             f'bbox = {_toml(bbox)}   # west, south, east, north: the boundary\'s bounds plus {MARGIN_M} m',
             f'local_crs = {_toml(local_crs)}   # the NAD83 UTM zone of the bbox centre',
             f'center_lat = {_toml(center_lat)}   # the bbox centre\'s latitude',
             '']
    lines += BRAND_AND_DEPLOY
    if enabled is not None:
        lines += ['[modules]', f'enabled = {_toml(list(enabled))}' + (f'   # {note}' if note else ''), '']
    return '\n'.join(lines)


def coverage(cfg, search=None):
    """The modules the place's coverage allows, as (enabled or None for the defaults, a note, the doctor's coverage lines).
    `search` is usgs_3dep.survey or a stand-in; a failed search, as offline, keeps the defaults and says why."""
    try:
        surveyed = (search or usgs_3dep.survey)(cfg)
    except (OSError, ValueError, LookupError, RuntimeError) as error:
        return None, '', usgs_3dep.coverage_lines(cfg, None, error)
    lines = usgs_3dep.coverage_lines(cfg, surveyed, None)
    dem, lidar = surveyed.get('dem') or {}, surveyed.get('lidar', True)
    if dem.get('lidar') is False:
        off, note = usgs_3dep.LIDAR_MODULES, f'{", ".join(usgs_3dep.LIDAR_MODULES)} off: {usgs_3dep.NO_LIDAR}'
    elif 'lidar' in surveyed and lidar is None:
        off, note = ('canopy', 'trees_3d'), f'canopy and trees_3d off: {usgs_3dep.NO_POINT_CLOUD}'
    else:
        return None, '', lines
    return [m for m in cfg.modules.enabled if m not in off], note, lines


def init(folder, name, boundary, trails=(), search=None, out=print):
    """Writes a new pack in `folder` and publishes its first revision. Returns the pack's settings."""
    folder = Path(folder).expanduser().resolve()
    if (folder / property_config.FILE_NAME).exists():
        raise InitError(f'{folder} already has a {property_config.FILE_NAME}: init starts a new pack only.')
    if not name.strip():
        raise InitError('--name is the property\'s name, as the PDF and the maps title it.')
    boundary = Path(boundary)
    polygons = read_boundary(boundary)
    lines = [(Path(path), read_trails(path)) for path in trails]
    bbox = bbox_around([polygon for _, polygon in polygons])
    local_crs = property_config.utm_crs(bbox)
    center_lat = round((bbox[1] + bbox[3]) / 2, 6)

    folder.mkdir(parents=True, exist_ok=True)
    for sub in ('sources/boundary', 'data', 'reports', 'review-map'):
        (folder / sub).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(boundary, folder / 'sources/boundary' / boundary.name)
    if lines:
        (folder / 'sources/trails').mkdir(parents=True, exist_ok=True)
        for path, _ in lines:
            shutil.copyfile(path, folder / 'sources/trails' / path.name)
    settings = folder / property_config.FILE_NAME
    settings.write_text(settings_text(name, bbox, local_crs, center_lat, boundary.name))
    cfg = property_config.load(folder)
    enabled, note, found = coverage(cfg, search)
    for line in found:
        out(f'  {line}')
    if enabled is not None:
        settings.write_text(settings_text(name, bbox, local_crs, center_lat, boundary.name, enabled, note))
        out(f'  {note}')
        cfg = property_config.load(folder)
    seed_path = cfg.path(cfg.paths.seed)
    seed_path.parent.mkdir(parents=True, exist_ok=True)
    seed_path.write_text(json.dumps(seed(name, polygons, boundary.name, [(path.name, trail) for path, trail in lines]), indent=2) + '\n')
    catalog = folder / 'data/map-catalog.json'
    if not catalog.exists():
        catalog.write_text(json.dumps(EMPTY_CATALOG, indent=2) + '\n')
    if not (folder / '.gitignore').exists():
        (folder / '.gitignore').write_text(PACK_GITIGNORE)
    env = {**os.environ, property_config.ENV: str(folder)}
    made = subprocess.run([sys.executable, str(SCRIPTS / 'map_versions.py'), 'init', '--seed', str(seed_path),
                           '--message', f'The first map of {name}, from {boundary.name}'],
                          cwd=folder, env=env, check=True, capture_output=True, text=True)
    revision = made.stdout.strip().splitlines()[-1]
    trail_count = sum(len(trail) for _, trail in lines)
    out(f'{name}: a new pack in {folder}')
    out(f'  bbox {bbox}, {local_crs}; {len(polygons)} boundary polygon{"s" if len(polygons) != 1 else ""}, '
        f'{trail_count} trail{"s" if trail_count != 1 else ""}; published {revision}')
    out(f'  Next: build_property.py fetch --property {folder}, then build --property {folder}')
    return cfg


def change_layers(cfg, args):
    """add-layer and remove-layer, with a plain message for a file or a name they can't use."""
    import add_layer
    try:
        if args.command == 'remove-layer':
            add_layer.remove(cfg, args.name, draft=args.draft)
            return 0
        fields = dict(item.partition('=')[::2] for item in args.field)
        unknown = [what for what, column in fields.items() if what not in add_layer.COLUMNS or not column]
        if unknown:
            raise InitError(f'--field {unknown[0]}: write it as WHAT=COLUMN, where WHAT is one of {", ".join(add_layer.COLUMNS)}.')
        add_layer.add(cfg, args.kind, args.file, args.name, args.color, not args.off, args.layer, args.crs, fields, args.draft, args.dry_run)
    except ValueError as error:
        print(f'build_property.py: {error}', file=sys.stderr)
        return 2
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    text = 'Start a new pack from a boundary file, and publish its first map revision.'
    start = commands.add_parser('init', help=text, description=text)
    start.add_argument('folder', metavar='DIR', help='The new pack\'s folder: anywhere, without a property.toml yet.')
    start.add_argument('--name', required=True, help='The property\'s name, as the PDF and the maps title it.')
    start.add_argument('--boundary', required=True, metavar='FILE', help='The owner\'s boundary: KML, GPX or GeoJSON.')
    start.add_argument('--trails', nargs='+', default=[], metavar='GPX', help='Trails to start with: GPX or KML lines.')
    for name, text in (('doctor', 'List every module, on or off, with its reason.'),
                       ('fetch', "Run each enabled module's fetcher."),
                       ('build', 'Build each module that is on.')):
        command = property_config.add_argument(commands.add_parser(name, help=text, description=text))
        if name != 'doctor':
            command.add_argument('--only', nargs='+', metavar='MODULE', help='Only these modules.')
    text = 'Add a file\'s shapes to the map as a layer with its own switch, or replace the layer of that name.'
    adding = property_config.add_argument(commands.add_parser('add-layer', help=text, description=text))
    adding.add_argument('file', nargs='?', metavar='FILE', help='GeoJSON, KML, KMZ, GPX, a shapefile (or a zip of one) or a GeoPackage. '
                        'Leave it out for wetlands or buildings, to add those fetch downloaded.')
    adding.add_argument('--kind', choices=('parcels', 'stone-walls', 'wetlands', 'buildings', 'other'), default='other',
                        help='What the shapes are. Parcels and stone walls draw as the engine\'s own. Default: other.')
    adding.add_argument('--name', help='The layer\'s name in Layers. Needed for --kind other.')
    adding.add_argument('--color', help='Such as "#b3541e". Default: one not used yet.')
    adding.add_argument('--off', action='store_true', help='Start with the layer\'s switch off. The PDF then leaves it out.')
    adding.add_argument('--layer', help='Which layer of a GeoPackage, or which file in a zip, when it holds several.')
    adding.add_argument('--crs', help='The file\'s coordinate system, such as EPSG:26917, when it doesn\'t say.')
    adding.add_argument('--field', action='append', default=[], metavar='WHAT=COLUMN',
                        help='The column that gives a shape\'s name, or a parcel\'s owner, parcel, address or acres.')
    adding.add_argument('--dry-run', action='store_true', help='Say what would be added, and change nothing.')
    text = 'Take an added layer off the map.'
    removing = property_config.add_argument(commands.add_parser('remove-layer', help=text, description=text))
    removing.add_argument('name', help='The layer\'s name.')
    for command in (adding, removing):
        command.add_argument('--draft', action='store_true', help='Save the map revision without publishing it.')
    args = parser.parse_args(argv)
    if args.command == 'init':
        try:
            init(args.folder, args.name, args.boundary, args.trails)
        except (InitError, property_config.ConfigError) as error:
            print(f'build_property.py: {error}', file=sys.stderr)
            return 2
        except subprocess.CalledProcessError as error:
            print(f'build_property.py: map_versions.py init failed, so the pack has no revision yet. Delete {args.folder} and run '
                  f'init again once this is fixed:\n{error.stderr}', file=sys.stderr)
            return 1
        return 0
    # The wrapped scripts, and the ones imported here, read the pack's settings at import: point them all at this pack.
    os.environ[property_config.ENV] = str(property_config.pack_root(args.property))
    try:
        cfg = property_config.from_args(args)
        if args.command == 'doctor':
            surveyed, error = survey(cfg)
            doctor(modules.load(cfg), surveyed=surveyed, error=error)
            return 0
        if args.command in ('add-layer', 'remove-layer'):
            return change_layers(cfg, args)
        registry = modules.load(cfg)
        run = modules.fetch if args.command == 'fetch' else modules.build
        run(registry=registry, only=args.only)
    except subprocess.CalledProcessError as error:
        script = next((Path(part).name for part in error.cmd if str(part).endswith('.py')), error.cmd[0])
        print(f'build_property.py: {args.command} stopped, because {script} failed; its error is above. ' + (
              'If it names an HTTP error or a timeout, the data\'s server is busy: run the same command again. Files already '
              'fetched are kept.' if args.command == 'fetch' else 'Once it is fixed, run the same command again.'), file=sys.stderr)
        return 1
    except property_config.ConfigError as error:
        print(f'build_property.py: {error}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
