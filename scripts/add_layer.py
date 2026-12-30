"""Adds a layer to a pack's map from a file, or takes one off: build_property.py add-layer and remove-layer.

The file's shapes are read in any coordinate system, moved to longitude and latitude, cut to the pack's area, and put in a new
map revision, which is published unless it's a draft. What was read is kept in the pack as GeoJSON, so the pack doesn't depend on the file.

- parcels: the neighbors' parcels, with names and details. Land already inside the owner's boundary is left out.
- stone-walls: lines, drawn as the stone walls module draws them.
- wetlands, buildings, and any other name: a layer with its own switch (map_layers.py). Buildings also stand in 3D.

Wetlands and buildings with no file take the one `build_property.py fetch` downloaded."""
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
import tomllib
import zipfile
import zlib

# GDAL's virtual files point to other files or web addresses, and it opens those whatever format it was told to expect. It reads
# this once, when fiona is first imported, so it's set before anything here can import fiona.
os.environ['GDAL_SKIP'] = ','.join(dict.fromkeys([*filter(None, re.split(r'[ ,]+', os.environ.get('GDAL_SKIP', ''))), 'OGR_VRT']))

import build_property
from build_property import InitError
import map_layers
import property_config

PARCELS, WALLS, WETLANDS, BUILDINGS, OTHER = 'parcels', 'stone-walls', 'wetlands', 'buildings', 'other'
KINDS = (PARCELS, WALLS, WETLANDS, BUILDINGS, OTHER)
TITLES = {PARCELS: 'Parcels', WALLS: 'Stone walls', WETLANDS: 'Wetlands', BUILDINGS: 'Buildings'}
#: The name a shape gets when its file gives it none.
SINGULAR = {PARCELS: 'Parcel', WALLS: 'Stone wall', WETLANDS: 'Wetland', BUILDINGS: 'Building'}
#: The [sources] key and the module of the kinds that have one.
SOURCES = {PARCELS: 'parcels', WALLS: 'stone_walls', WETLANDS: 'wetlands', BUILDINGS: 'buildings'}
#: The kinds drawn by a module that is off until a pack has the file.
MODULES = (PARCELS, WALLS)
COLORS = {WETLANDS: '#2f7fb0', BUILDINGS: '#7a6552'}
#: The colors other layers take in turn.
PALETTE = ('#b3541e', '#2a7f74', '#7a4fa3', '#a8842c', '#b83b72', '#4a6fb5')
#: The property.toml columns a parcel or shape can fill, each with the column names tried, in order and any letter case.
COLUMNS = {
    'name': ('name', 'title', 'label', 'wetland_type', 'description'),
    'owner': ('owner', 'owner_name', 'ownername', 'owner1', 'ownernme1', 'own_name', 'neighbor_name'),
    'parcel': ('parcel_id', 'parcelid', 'parcel', 'pin', 'apn', 'map_lot', 'maplot', 'parcelnumb'),
    'address': ('site_address', 'siteaddress', 'address', 'location', 'situs'),
    'acres': ('reported_acres', 'acres', 'acreage', 'gisacres', 'calc_acres'),
}
#: Reference layers the engine draws its own way, whose ids an added layer can't take.
RESERVED = ('forest', 'site', 'stone-walls', 'parcels')
#: A parcel this much inside the owner's land is the owner's own.
OWNED_SHARE = .5
#: A file inside an archive larger than this is refused, unread.
MAX_BYTES = 500_000_000
#: How each format GDAL reads here begins, after any blank space for GeoJSON.
BEGINS = {'GeoJSON': b'{', 'ESRI Shapefile': b'\x00\x00\x27\x0a', 'GPKG': b'SQLite format 3\x00'}
#: Coordinates are kept to this many degrees, about a centimeter.
GRID = 1e-7
#: More shapes than this build, but make every map slow to open.
MANY = 5000


@dataclass
class Read:
    """What a file held: (geometry, properties) in longitude and latitude, and how many shapes it had that can't be drawn."""
    shapes: list
    skipped: int = 0


@dataclass
class Change:
    """What adding a file does to a map: the new features, and those kept out, by reason."""
    core: list = field(default_factory=list)
    raw: list = field(default_factory=list)
    left_out: dict = field(default_factory=dict)

    def leave(self, reason):
        self.left_out[reason] = self.left_out.get(reason, 0) + 1


def _shapes(count):
    return f'{count} shape' + ('' if count == 1 else 's')


def slug(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')


# --- Reading ---------------------------------------------------------------------------------------------------------------

def _kml(path):
    from shapely.geometry import LineString, Point, Polygon
    tag, text = build_property._tag, build_property._text
    shapes, skipped = [], 0
    for place in build_property._xml(path).iter():
        if tag(place) != 'Placemark':
            continue
        properties = {'name': text(place, 'name')}
        for element in place.iter():
            if tag(element) == 'SimpleData':
                properties[element.get('name')] = (element.text or '').strip()
            elif tag(element) == 'Data':
                properties[element.get('name')] = text(element, 'value')
        found = []
        for element in place.iter():
            kind = tag(element)
            if kind == 'Polygon':
                rings = {side: [build_property._ring(build_property._kml_coordinates(path, ring)) for part in element if tag(part) == side
                                for ring in part if tag(ring) == 'LinearRing'] for side in ('outerBoundaryIs', 'innerBoundaryIs')}
                found += [Polygon(ring, rings['innerBoundaryIs']) for ring in rings['outerBoundaryIs'] if len(ring) >= 4]
            elif kind in ('LineString', 'Point'):
                points = build_property._kml_coordinates(path, element)
                if len(points) >= (2 if kind == 'LineString' else 1):
                    found.append(LineString(points) if kind == 'LineString' else Point(points[0]))
        shapes += [(geometry, properties) for geometry in found]
        skipped += not found
    return Read(shapes, skipped)


def _gpx(path):
    from shapely.geometry import LineString, Point
    root = build_property._xml(path)
    shapes = [(LineString(points), {'name': name}) for name, points in build_property._gpx_lines(path, root) if len(points) >= 2]
    shapes += [(Point(build_property._point(path, e.get('lon'), e.get('lat'))), {'name': build_property._text(e, 'name')})
               for e in root if build_property._tag(e) == 'wpt']
    return Read(shapes)


def _check_begins(path, driver):
    """Refuses a file that isn't what its name says, before GDAL sees it. GDAL tells formats by their contents, and some are
    pointers to other files, which it opens before it checks the format it was told to expect. GDAL_SKIP, above, turns off the
    one that can also hide further into a file that begins as it should."""
    with open(path, 'rb') as file:
        start = file.read(4096)
    if driver == 'GeoJSON':
        start = start.removeprefix(b'\xef\xbb\xbf').lstrip()
    if not start.startswith(BEGINS[driver]):
        raise InitError(f'{path}: can\'t be read. Its contents aren\'t {"a " + driver if driver != "ESRI Shapefile" else "a shapefile"}.')


def _table(path, driver, layer, crs):
    """A GeoJSON, shapefile or GeoPackage, through GDAL, which is held to the one format the file's name says."""
    _check_begins(path, driver)
    import fiona
    import numpy as np
    from pyproj import CRS, Transformer
    from pyproj.exceptions import CRSError
    import shapely
    from shapely.geometry import shape
    try:
        if driver == 'GPKG':
            names = fiona.listlayers(path)
            if layer is None and len(names) > 1:
                raise InitError(f'{path}: holds {len(names)} layers. Name one with --layer: {", ".join(names)}.')
            if layer is not None and layer not in names:
                raise InitError(f'{path}: has no layer {layer!r}. It has {", ".join(names)}.')
        with fiona.open(path, allowed_drivers=[driver], **({'layer': layer} if layer and driver == 'GPKG' else {})) as source:
            system = crs or source.crs_wkt
            if not system:
                raise InitError(f'{path}: doesn\'t say its coordinate system (a shapefile\'s is in its .prj file). Name it with '
                                '--crs, such as --crs EPSG:4326 for longitude and latitude.')
            rows = [(row.geometry, dict(row.properties)) for row in source]
        project = Transformer.from_crs(CRS.from_user_input(system), 'EPSG:4326', always_xy=True)
    except CRSError as error:
        raise InitError(f'{path}: an unknown coordinate system, {system!r} ({error}).') from None
    except fiona.errors.FionaError as error:
        raise InitError(f'{path}: can\'t be read ({error}).') from None
    move = lambda points: np.column_stack(project.transform(points[:, 0], points[:, 1]))
    shapes = [(shapely.transform(shapely.force_2d(shape(geometry)), move), properties) for geometry, properties in rows if geometry]
    return Read(shapes, len(rows) - len(shapes))


def _member(path, archive, suffix, layer):
    """The one file in a zip with this ending, or the one --layer names."""
    found = [name for name in archive.namelist() if name.lower().endswith(suffix) and not name.startswith('__MACOSX/')]
    if layer:
        found = [name for name in found if Path(name).stem == layer]
    if not found:
        raise InitError(f'{path}: holds no {suffix} file' + (f' named {layer}.' if layer else '.'))
    if len(found) > 1:
        raise InitError(f'{path}: holds {len(found)} {suffix} files. Name one with --layer: {", ".join(Path(n).stem for n in found)}.')
    return found[0]


def _zipped(path, layer, crs):
    """A KMZ, or a zipped shapefile: its files are copied out by their own names, never to a path the archive gives."""
    kmz = path.suffix.lower() == '.kmz'
    try:
        with zipfile.ZipFile(path) as archive, tempfile.TemporaryDirectory() as folder:
            names = archive.namelist()
            chosen = 'doc.kml' if kmz and 'doc.kml' in names and not layer else _member(path, archive, '.kml' if kmz else '.shp', layer)
            stem = chosen[:-4]
            wanted = [chosen] if kmz else [name for name in names if name[:-4] == stem and re.fullmatch(r'\.[A-Za-z]{3}', name[-4:])]
            if sum(archive.getinfo(name).file_size for name in wanted) > MAX_BYTES:
                raise InitError(f'{path}: is over {MAX_BYTES // 1_000_000} MB unzipped. Cut it to the property first, in QGIS.')
            for name in wanted:
                with archive.open(name) as source, open(Path(folder) / ('layer' + name[-4:].lower()), 'wb') as target:
                    shutil.copyfileobj(source, target)
            inside = Path(folder) / ('layer' + chosen[-4:].lower())
            try:
                return _kml(inside) if kmz else _table(inside, 'ESRI Shapefile', None, crs)
            except InitError as error:
                raise InitError(str(error).replace(str(inside), f'{path} ({chosen})')) from None
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise InitError(f'{path}: isn\'t a readable zip file.') from None
    except (RuntimeError, NotImplementedError):  # What zipfile raises for a password, and for a compression it doesn't have.
        raise InitError(f'{path}: has a password, or is packed in a way this can\'t read. Unzip it and use the file inside.') from None


def read(path, layer=None, crs=None):
    """The shapes in a file, by its name's ending."""
    path = Path(path).expanduser()
    if not path.is_file():
        raise InitError(f'{path}: no such file.')
    suffix = path.suffix.lower()
    if suffix in ('.geojson', '.json'):
        found = _table(path, 'GeoJSON', None, crs)
    elif suffix == '.shp':
        found = _table(path, 'ESRI Shapefile', None, crs)
    elif suffix == '.gpkg':
        found = _table(path, 'GPKG', layer, crs)
    elif suffix in ('.kmz', '.zip'):
        found = _zipped(path, layer, crs)
    elif suffix in ('.kml', '.gpx'):
        found = _kml(path) if suffix == '.kml' else _gpx(path)
    else:
        raise InitError(f'{path}: a layer is a .geojson, .kml, .kmz, .gpx, .shp, .gpkg, or a .zip of a shapefile.')
    for geometry, _ in found.shapes:
        if not geometry.is_empty and not all(math.isfinite(v) and abs(v) <= limit for v, limit in zip(geometry.bounds, (180, 90, 180, 90))):
            raise InitError(f'{path}: its coordinates aren\'t longitude and latitude. Name their system with --crs, such as --crs EPSG:26917.')
    return found


# --- Making features ---------------------------------------------------------------------------------------------------------

def parts(geometry):
    """A geometry's points, lines and polygons, each valid, on the coordinate grid and on its own. Repairing a shape can leave
    lines and points of no size beside it, so only parts of the kind it was are kept."""
    import shapely
    dimension = shapely.get_dimensions(geometry)
    if not geometry.is_valid:
        geometry = shapely.make_valid(geometry)
    geometry = shapely.set_precision(geometry, GRID)
    found, waiting = [], [geometry]
    while waiting:
        part = waiting.pop(0)
        if hasattr(part, 'geoms'):
            waiting[:0] = part.geoms
        elif not part.is_empty and shapely.get_dimensions(part) == dimension:
            found.append(part)
    return found


def columns(shapes, chosen):
    """Which of the file's columns gives each of COLUMNS: the one chosen, else the first name known that has a value."""
    seen = {}
    for _, properties in shapes:
        for key, value in properties.items():
            if value not in (None, ''):
                seen.setdefault(str(key), None)
    lower = {key.lower(): key for key in reversed(seen)}
    result = {}
    for what, known in COLUMNS.items():
        if what in chosen:
            if chosen[what].lower() not in lower:
                raise InitError(f'--field {what}={chosen[what]}: the file has no such column with a value in it. It has {", ".join(seen) or "none"}.')
            result[what] = lower[chosen[what].lower()]
        else:
            match = next((lower[name] for name in known if name in lower), None)
            if match:
                result[what] = match
    return result


def _number(value):
    try:
        number = float(str(value).replace(',', ''))
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def features(kind, layer, shapes, named, bbox, owned, source_file, retrieved_from):
    """The map's features for a file's shapes. `layer` is the map_layers.Layer, whose id marks the features; `owned` is the
    owner's land as one geometry."""
    from shapely.geometry import box, mapping
    area, change, number = box(*bbox), Change(), 0
    for geometry, properties in shapes:
        value = lambda what: str(properties.get(named.get(what)) or '').strip() or None
        kept = [part for part in parts(geometry) if part.intersects(area)]
        if not kept:
            change.leave('outside the area')
            continue
        for part in kept:
            polygon = part.geom_type == 'Polygon'
            if kind in (PARCELS, BUILDINGS) and not polygon or kind == WALLS and part.geom_type != 'LineString':
                change.leave('not ' + ('lines' if kind == WALLS else 'polygons'))
                continue
            if kind == PARCELS and part.intersection(owned).area >= OWNED_SHARE * part.area:
                change.leave("the owner's own land")
                continue
            # A parcel's line stops at the map's edge, and its whole polygon stays in the raw features for its card.
            drawn = (part.boundary if kind == PARCELS else part).intersection(area)
            pieces = parts(drawn) if not drawn.is_empty else []
            if kind == PARCELS and len(pieces) > 1:
                from shapely import line_merge, multilinestrings
                merged = line_merge(multilinestrings(pieces))
                pieces = [merged]
            if not pieces:
                change.leave('no edge inside the area' if kind == PARCELS else 'outside the area')
                continue
            for piece in pieces:
                number += 1
                uid = f'layer-{layer.id}-{number}'
                name = (value('owner') if kind == PARCELS else None) or value('name') or SINGULAR.get(kind, layer.title)
                p = {'name': name, 'disposition': 'keep', 'source_id': uid, 'source_ids': [uid], 'source_file': source_file, 'accuracy': 'as in the file',
                     'acquisition': f'{retrieved_from}, by build_property.py add-layer', 'added_layer': layer.id, 'show_label': False, 'exclude_from_fit': True}
                if kind == PARCELS:
                    acres = _number(value('acres'))
                    details = {'neighbor_name': value('owner') or value('name'), 'owner_of_record': value('owner'), 'parcel_id': value('parcel'),
                               'site_address': value('address'), 'reported_acres': acres}
                    p.update(category='boundary', parcel_role='neighbor', **{k: v for k, v in details.items() if v is not None})
                else:
                    p.update(category='reference', reference_layer=layer.id)
                    if kind != WALLS:
                        p.update(layer_title=layer.title, layer_kind=layer.kind, layer_color=layer.color, layer_on=layer.on)
                feature = lambda shape: {'type': 'Feature', 'id': uid, 'geometry': json.loads(json.dumps(mapping(shape))), 'properties': dict(p)}
                change.core.append(feature(piece))
                change.raw.append(feature(part if kind == PARCELS else piece))
    return change


# --- property.toml -------------------------------------------------------------------------------------------------------------

def set_key(text, table, key, value):
    """property.toml's text with one key set, every other line and comment as it was."""
    lines = text.splitlines()
    header = next((i for i, line in enumerate(lines) if re.fullmatch(rf'\s*\[{re.escape(table)}\]\s*(#.*)?', line)), None)
    setting = f'{key} = {build_property._toml(value)}'
    if header is None:
        lines += ['', f'[{table}]', setting]
    else:
        end = next((i for i in range(header + 1, len(lines)) if re.match(r'\s*\[+[\w."\' -]+\]+\s*(#.*)?$', lines[i])), len(lines))
        start = next((i for i in range(header + 1, end) if re.match(rf'\s*{re.escape(key)}\s*=', lines[i])), None)
        if start is None:
            lines.insert(header + 1, setting)
        else:
            stop = start + 1
            while stop <= end:  # A list can run over several lines.
                try:
                    tomllib.loads('\n'.join(lines[start:stop]))
                    break
                except tomllib.TOMLDecodeError:
                    stop += 1
            comment = re.search(r'\s+#[^"\]]*$', lines[min(stop, end) - 1])
            lines[start:stop] = [setting + (comment.group() if comment else '')]
    result = '\n'.join(lines) + '\n'
    expected = tomllib.loads(text)
    expected.setdefault(table, {})[key] = value
    if tomllib.loads(result) != expected:
        raise InitError(f'property.toml: couldn\'t set {key} in [{table}] without changing something else. Set it by hand: {setting}')
    return result


def settings_for(cfg, kind, source_file):
    """property.toml's text once the module that draws parcels or stone walls is on and names this file, or None when it is already."""
    key = SOURCES[kind]
    before = text = cfg.file.read_text()
    wanted = f'file:{source_file}'
    if getattr(cfg.sources, key) != wanted:
        text = set_key(text, 'sources', key, wanted)
    if key not in cfg.modules.enabled:
        text = set_key(text, 'modules', 'enabled', [*cfg.modules.enabled, key])
    return text if text != before else None


# --- The commands ----------------------------------------------------------------------------------------------------------------

def _published():
    """map_versions and the published revision's core and raw features."""
    import map_versions
    selected = map_versions.current()
    if not selected:
        raise InitError(f'{map_versions.ROOT}: has no published map yet. Start it with build_property.py init.')
    folder = map_versions.revision_dir(selected['revision'])
    return map_versions, map_versions.read(folder / 'core.geojson'), map_versions.read(folder / 'raw.geojson')


def _of(layer_id):
    return lambda feature: feature['properties'].get('added_layer') == layer_id


def _save(map_versions, core, raw, message, draft, out):
    revision = map_versions.save_revision(core, message, raw)
    if draft:
        out(f'  Saved {revision} as a draft. Publish it with map_versions.py publish {revision} --message "..."')
    else:
        map_versions.publish(revision, message)
        out(f'  Published {revision}. Next: build_property.py build --property {map_versions.ROOT}')
    return revision


def _layer(cfg, kind, title, color, on, core):
    """The map_layers.Layer to add. Adding one again keeps its color unless a new one is given."""
    title = (title or TITLES.get(kind) or '').strip()
    layer_id = kind if kind in MODULES else slug(title)
    if not layer_id:
        raise InitError('--name is the layer\'s name, as Layers lists it.')
    if kind not in MODULES and (layer_id in RESERVED or layer_id in cfg.features.reference_trails):
        raise InitError(f'--name {title!r}: the map has a layer of its own by that name. Choose another' +
                        (f', or use --kind {layer_id}.' if layer_id in MODULES else '.'))
    if color and not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
        raise InitError(f'--color {color}: a color is written like #b3541e.')
    layers = map_layers.added(core['features'])
    before = next((layer for layer in layers if layer.id == layer_id), None)
    color = color or (before and before.color) or COLORS.get(kind)
    if not color:
        used = [layer.color for layer in layers]
        color = min(PALETTE, key=lambda each: (used.count(each), PALETTE.index(each)))
    return map_layers.Layer(layer_id, title, kind, color, on)


def add(cfg, kind=OTHER, path=None, title=None, color=None, on=True, layer=None, crs=None, fields=None, draft=False, dry_run=False, out=print):
    """Adds a file's shapes as a layer, in place of those the layer had. Returns the new revision, or None for a dry run."""
    from shapely.geometry import shape
    from shapely.ops import unary_union
    if path is None:
        if kind not in (WETLANDS, BUILDINGS):
            raise InitError('Name the file to add.')
        path = cfg.source_file(SOURCES[kind])
        if not path:
            raise InitError(f'No {kind} are downloaded yet: run build_property.py fetch --property {cfg.pack_root}, or name a file.')
    path = Path(path).expanduser().resolve()
    map_versions, core, raw = _published()
    added = _layer(cfg, kind, title, color, on, core)
    found = read(path, layer, crs)
    named = columns(found.shapes, fields or {})
    inside = path.is_relative_to(cfg.pack_root)
    keep_as_is = inside and path.suffix.lower() in ('.geojson', '.json') and not crs
    copy = path if keep_as_is else cfg.path(f'sources/{"layers" if kind not in MODULES else kind}/{added.id}.geojson')
    source_file = str(copy.relative_to(cfg.pack_root))
    owned = unary_union([shape(f['geometry']) for f in core['features']
                         if f['properties'].get('category') == 'boundary' and f['properties'].get('parcel_role') == 'owner'])
    change = features(kind, added, found.shapes, named, cfg.area.bbox, owned, source_file, path.name)
    if found.skipped:
        change.left_out['no shape'] = found.skipped
    ours = _of(added.id)
    replaced = sum(map(ours, core['features']))
    others = [f for f in core['features'] if not ours(f) and (f['properties'].get('parcel_role') == 'neighbor' if kind == PARCELS
                                                              else f['properties'].get('reference_layer') == added.id)]
    if others and kind not in MODULES:
        raise InitError(f'The map already has {len(others)} {added.id} features that add-layer didn\'t add. Choose another --name.')

    out(f'{added.title}: {_shapes(len(change.core))} from {path.name}' + (f', in place of {replaced}' if replaced else ''))
    for reason, count in change.left_out.items():
        out(f'  Left out {count}: {reason}')
    out('  Columns: ' + (', '.join(f'{what} from {column}' for what, column in named.items() if kind == PARCELS or what == 'name') or 'none used')
        + '. Choose others with --field name=COLUMN')
    if others:
        out(f'  The map has {len(others)} more {kind.replace("-", " ")} that add-layer didn\'t add. They stay, so a shape in both is drawn twice.')
    if not change.core:
        raise InitError(f'{path}: nothing in it to add inside the property\'s area, {list(cfg.area.bbox)}. Nothing changed.')
    if len(change.core) > MANY:
        out('  That is a lot of shapes, and the maps will open slowly. Cut the file down first if you can.')
    if dry_run:
        out('  Nothing changed: this was a dry run.')
        return None

    settings = settings_for(cfg, kind, source_file) if kind in MODULES else None
    if not keep_as_is:
        import fetchers
        from shapely.geometry import box, mapping
        area = box(*cfg.area.bbox)
        # A shape that crosses itself can't be tested against the area, so its box is.
        near = [{'type': 'Feature', 'geometry': json.loads(json.dumps(mapping(geometry))), 'properties': json.loads(json.dumps(properties, default=str))}
                for geometry, properties in found.shapes if (geometry if geometry.is_valid else box(*geometry.bounds)).intersects(area)]
        fetchers.write_atomic(copy, fetchers.geojson_text(near))
        out(f'  Kept what it read in {source_file}')
    core['features'] = [f for f in core['features'] if not ours(f)] + change.core
    raw['features'] = [f for f in raw['features'] if not ours(f)] + change.raw
    revision = _save(map_versions, core, raw, f'{added.title}: {_shapes(len(change.core))} from {path.name}', draft, out)
    if settings:
        cfg.file.write_text(settings)
        out(f'  Turned on the {SOURCES[kind]} module in {property_config.FILE_NAME}')
    return revision


def remove(cfg, title, draft=False, out=print):
    """Takes an added layer off the map. Its file and the earlier revisions stay in the pack."""
    map_versions, core, raw = _published()
    ids = {}
    for f in core['features']:
        if f['properties'].get('added_layer'):
            ids.setdefault(f['properties']['added_layer'], 0)
            ids[f['properties']['added_layer']] += 1
    layer_id = slug(title)
    if layer_id not in ids:
        raise InitError(f'No added layer is named {title!r}. ' + (f'Added: {", ".join(ids)}.' if ids else 'None has been added.'))
    ours = _of(layer_id)
    core['features'] = [f for f in core['features'] if not ours(f)]
    raw['features'] = [f for f in raw['features'] if not ours(f)]
    out(f'{title}: {_shapes(ids[layer_id])} taken off the map')
    return _save(map_versions, core, raw, f'{title} taken off the map', draft, out)
