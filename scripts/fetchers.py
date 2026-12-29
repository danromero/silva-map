"""National vector sources for a US property, fetched by its bbox: wetlands (USFWS NWI), roads (Census TIGER), place names
(USGS GNIS) and building footprints (Microsoft). Each fetcher writes `<folder>/<YYYY-MM-DD>.geojson`, in EPSG:4326, and a
`README.md` beside it with the URLs, the queries, the retrieval date and the licence.

    import fetchers
    fetchers.fetch('nwi', (west, south, east, north), Path('<pack>/sources/wetlands'))   # -> Fetched(path, count, readme)

What a fetcher writes is clipped to the bbox (`clip_features`): a river polygon that runs for miles is cut where the bbox
ends, so a file's size follows the property's, not the feature's. Building footprints are kept whole, as published.

The folder is explicit, so a fetcher writes only where it's told: the modules pass `<pack>/sources/<key>/`
(property_config.Config.source_folder), and a `[sources]` key naming a fetcher then reads the newest file there
(Config.source_file). A `file:` source is never fetched. Every network read goes through `http_get`, which the tests replace
with recorded responses (scripts/fixtures/fetchers/).

ArcGIS REST layers are queried by envelope, a page at a time (resultOffset) for as long as the server says the transfer
limit was exceeded. Microsoft's footprints come as one gzipped GeoJSON-lines file per zoom-9 quadkey tile: `dataset-links.csv`
lists them, and only the tiles covering the bbox are downloaded, then filtered to the features touching the bbox.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
import gzip
import io
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import shapely
from shapely.geometry import MultiLineString, MultiPoint, MultiPolygon, box, mapping, shape


#: No personal details: a generic client name.
USER_AGENT = 'silva-map-fetchers/1'
TIMEOUT_S = 120
#: Tries per URL, waiting 2, then 4 seconds, for a server that fails now and then.
TRIES = 3
#: More pages than any property's bbox needs: a server that never stops saying "exceeded" is an error, not a loop.
MAX_PAGES = 200

NWI_LAYER = 'https://fwspublicservices.wim.usgs.gov/wetlandsmapservice/rest/services/Wetlands/MapServer/0'
TIGER_SERVICE = 'https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Transportation/MapServer'
#: The TIGERweb layers holding every road at full detail: each road class is in one of them only.
TIGER_LAYERS = ((2, 'Primary Roads'), (6, 'Secondary Roads'), (8, 'Local Roads'))
GNIS_SERVICE = 'https://carto.nationalmap.gov/arcgis/rest/services/geonames/MapServer'
#: The National Map's GNIS layers a property map names things from: towns, and the summits, streams and water near it.
GNIS_LAYERS = ((3, 'Populated Places'), (5, 'Landforms'), (6, 'Streams (Mouth)'), (7, 'Other Hydrographic Features'))
MICROSOFT_LINKS = 'https://minedbuildings.z5.web.core.windows.net/global-buildings/dataset-links.csv'
MICROSOFT_REPO = 'https://github.com/microsoft/GlobalMLBuildingFootprints'
MICROSOFT_LOCATION = 'UnitedStates'
#: The credit ODbL asks for. The buildings module adds it to the package's `site.credits` when it reads a Microsoft fetch.
MICROSOFT_CREDIT = 'Building footprints © Microsoft, ODbL'

PUBLIC_DOMAIN = 'Public domain: a work of the U.S. Government.'
ODBL = ('[Open Data Commons Open Database License (ODbL)](https://opendatacommons.org/licenses/odbl/). Credit '
        f'"{MICROSOFT_CREDIT}" wherever the map is shown; the buildings module adds it to the map\'s credits.')


class FetchError(RuntimeError):
    """A source that answered with an error, or with something other than what its fetcher reads."""


@dataclass
class Fetched:
    path: Path
    count: int
    readme: Path


@dataclass
class Result:
    """What one fetcher found: the features, and what its README says about where they came from."""
    features: list
    queries: list
    notes: list


@dataclass(frozen=True)
class Source:
    name: str
    title: str
    link: str
    licence: str
    read: object
    #: Whether what's written is cut to the bbox. A building is kept whole: half a footprint at the edge would be wrong.
    clip: bool = True


# --- The network ------------------------------------------------------------------------------------------------------------

def http_get(url):
    """The bytes at `url`. The one network read here; tests replace it."""
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    for attempt in range(TRIES):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code < 500 or attempt == TRIES - 1:
                raise FetchError(f'{url}: HTTP {error.code}') from None
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt == TRIES - 1:
                raise FetchError(f'{url}: {getattr(error, "reason", error)}') from None
        time.sleep(2 ** (attempt + 1))
    raise AssertionError('unreachable')


def get_json(url):
    try:
        data = json.loads(http_get(url))
    except ValueError:
        raise FetchError(f'{url}: not JSON') from None
    if isinstance(data, dict) and 'error' in data:
        raise FetchError(f'{url}: {data["error"]}')
    return data


# --- ArcGIS REST --------------------------------------------------------------------------------------------------------------

def envelope(bbox):
    """west,south,east,north to the micro-degree (about 0.1 m)."""
    return ','.join(repr(round(float(value), 6)) for value in bbox)


def query_url(layer, bbox, offset=0, page_size=None, where='1=1', order_by='OBJECTID'):
    params = {'where': where, 'geometry': envelope(bbox), 'geometryType': 'esriGeometryEnvelope', 'inSR': 4326,
              'spatialRel': 'esriSpatialRelIntersects', 'outFields': '*', 'outSR': 4326, 'returnGeometry': 'true',
              'orderByFields': order_by, 'resultOffset': offset}
    if page_size:
        params['resultRecordCount'] = page_size
    params['f'] = 'geojson'
    return f'{layer}/query?{urllib.parse.urlencode(params)}'


def exceeded(page):
    """Whether a GeoJSON page says more features match: ArcGIS puts the flag at the top, in `properties`, or both."""
    return bool(page.get('exceededTransferLimit') or (page.get('properties') or {}).get('exceededTransferLimit'))


def arcgis_query(layer, bbox, page_size=None, where='1=1', order_by='OBJECTID'):
    """Every feature of an ArcGIS REST layer touching the bbox, as GeoJSON features in EPSG:4326, and the URLs read.

    Pages by resultOffset while the server says the transfer limit was exceeded. `page_size` asks for pages that size;
    None takes the server's own limit."""
    features, urls, offset = [], [], 0
    for _ in range(MAX_PAGES):
        url = query_url(layer, bbox, offset, page_size, where, order_by)
        page = get_json(url)
        if page.get('type') != 'FeatureCollection':
            raise FetchError(f'{url}: not a GeoJSON FeatureCollection')
        urls.append(url)
        found = page.get('features') or []
        features += found
        offset += len(found)
        if not exceeded(page) or not found:
            break
    else:
        raise FetchError(f'{layer}: still more features after {MAX_PAGES} pages')
    seen, unique = set(), []
    for feature in features:
        key = feature.get('id')
        if key is not None and key in seen:
            continue
        seen.add(key)
        unique.append(feature)
    return unique, urls


def layered(service, layers, bbox, page_size=None):
    """Each layer's features, with the layer's name in `layer` so they stay told apart; and the queries read."""
    features, queries = [], []
    for number, name in layers:
        found, urls = arcgis_query(f'{service}/{number}', bbox, page_size)
        for feature in found:
            feature['properties'] = {**(feature.get('properties') or {}), 'layer': name}
        features += found
        queries.append((f'{name} (layer {number}): {len(found)}', urls))
    return features, queries


def read_nwi(bbox, page_size=None):
    features, urls = arcgis_query(NWI_LAYER, bbox, page_size)
    return Result(features, [(f'Wetlands (layer 0): {len(features)}', urls)],
                  ['`ATTRIBUTE` is the Cowardin code, `WETLAND_TYPE` its plain name.'])


def read_tiger(bbox, page_size=None):
    features, queries = layered(TIGER_SERVICE, TIGER_LAYERS, bbox, page_size)
    return Result(features, queries, ['`NAME` is the road\'s full name, as `map_place_names.py` reads it; unnamed roads have none. '
                                      '`MTFCC` is the road class.'])


def read_gnis(bbox, page_size=None):
    features, queries = layered(GNIS_SERVICE, GNIS_LAYERS, bbox, page_size)
    return Result(features, queries, ['`gaz_name` is the name and `gaz_featureclass` its kind; `map_place_names.py` names the '
                                      'summits (`Summit`) inside the property\'s bbox.'])


# --- Microsoft building footprints ------------------------------------------------------------------------------------------

def tile_xy(longitude, latitude, zoom):
    """The Web Mercator tile holding a point."""
    latitude = max(min(latitude, 85.05112878), -85.05112878)
    n = 2 ** zoom
    sine = math.sin(math.radians(latitude))
    x = int((longitude + 180) / 360 * n)
    y = int((0.5 - math.log((1 + sine) / (1 - sine)) / (4 * math.pi)) * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def quadkey(x, y, zoom):
    return ''.join(str(((x >> bit) & 1) + 2 * ((y >> bit) & 1)) for bit in range(zoom - 1, -1, -1))


def quadkeys_covering(bbox, zoom):
    """Every tile's quadkey at `zoom` that the bbox touches."""
    west, south, east, north = bbox
    x0, y0 = tile_xy(west, north, zoom)
    x1, y1 = tile_xy(east, south, zoom)
    return {quadkey(x, y, zoom) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}


def microsoft_tiles(links_csv, bbox, location=MICROSOFT_LOCATION):
    """The rows of dataset-links.csv for `location` whose tiles cover the bbox, at the CSV's own zoom (its quadkeys' length)."""
    rows = list(csv.DictReader(io.StringIO(links_csv)))
    if not rows or not {'Location', 'QuadKey', 'Url'} <= set(rows[0]):
        raise FetchError(f'{MICROSOFT_LINKS}: no Location, QuadKey and Url columns')
    zooms = {len(row['QuadKey']) for row in rows if row['Location'] == location}
    if not zooms:
        return []
    wanted = set().union(*(quadkeys_covering(bbox, zoom) for zoom in zooms))
    return sorted((row for row in rows if row['Location'] == location and row['QuadKey'] in wanted),
                  key=lambda row: (row['QuadKey'], row['Url']))


def read_microsoft(bbox, page_size=None):
    links = http_get(MICROSOFT_LINKS).decode('utf-8')
    tiles = microsoft_tiles(links, bbox)
    area = box(*bbox)
    features, queries = [], [(f'`dataset-links.csv`, rows for {MICROSOFT_LOCATION}', [MICROSOFT_LINKS])]
    for row in tiles:
        found = 0
        for line in gzip.decompress(http_get(row['Url'])).decode('utf-8').splitlines():
            if not line.strip():
                continue
            feature = json.loads(line)
            if feature.get('geometry') and shape(feature['geometry']).intersects(area):
                features.append({'type': 'Feature', 'properties': {**(feature.get('properties') or {}), 'quadkey': row['QuadKey']},
                                 'geometry': feature['geometry']})
                found += 1
        uploaded = f', uploaded {row["UploadDate"]}' if row.get('UploadDate') else ''
        queries.append((f'Tile {row["QuadKey"]}{uploaded}: {found} touching the bbox', [row['Url']]))
    notes = ['Footprints touching the bbox, whole, from the quadkey tiles covering it. `height` is in metres; -1 means '
             'unknown, as does a `confidence` of -1.']
    if not tiles:
        notes.append(f'No {MICROSOFT_LOCATION} tile covers this bbox.')
    return Result(features, queries, notes)


SOURCES = {
    'nwi': Source('nwi', 'USFWS National Wetlands Inventory', NWI_LAYER, PUBLIC_DOMAIN, read_nwi),
    'tiger': Source('tiger', 'Census TIGERweb roads', TIGER_SERVICE, PUBLIC_DOMAIN, read_tiger),
    'gnis': Source('gnis', 'USGS GNIS place names (The National Map)', GNIS_SERVICE, PUBLIC_DOMAIN, read_gnis),
    'microsoft': Source('microsoft', 'Microsoft Global ML Building Footprints', MICROSOFT_REPO, ODBL, read_microsoft, clip=False),
}


# --- Clipping -----------------------------------------------------------------------------------------------------------------

#: Coordinates snap to this many degrees after clipping, about 0.1 m, which keeps each file small.
PRECISION = 1e-6


def clip_geometry(geometry, area):
    """`geometry` (a GeoJSON mapping) cut to `area` (a shapely box), keeping the kind it was: polygons stay polygons, lines
    stay lines, points stay points. None when nothing is left inside (a feature that only touches the edge has no area or
    length there)."""
    shaped = shape(geometry)
    if not shaped.is_valid:
        shaped = shapely.make_valid(shaped)
    cut = shaped.intersection(area)
    kinds = {'Polygon': ('Polygon', 'MultiPolygon'), 'MultiPolygon': ('Polygon', 'MultiPolygon'),
             'LineString': ('LineString', 'MultiLineString'), 'MultiLineString': ('LineString', 'MultiLineString'),
             'Point': ('Point', 'MultiPoint'), 'MultiPoint': ('Point', 'MultiPoint')}.get(shaped.geom_type)
    if kinds is None or cut.is_empty:
        return None
    parts = [part for part in getattr(cut, 'geoms', [cut]) if part.geom_type in kinds and not part.is_empty]
    if not parts:
        return None
    joined = {'Polygon': MultiPolygon, 'LineString': MultiLineString, 'Point': MultiPoint}[parts[0].geom_type]
    kept = parts[0] if len(parts) == 1 else joined(parts)
    kept = shapely.set_precision(kept, PRECISION)
    return None if kept.is_empty else mapping(kept)


def clip_features(features, bbox):
    """The features cut to the bbox: each one's geometry clipped (clip_geometry), the others' keys unchanged, and those with
    nothing inside dropped. A feature wholly inside is returned as it came."""
    area = box(*bbox)
    kept = []
    for feature in features:
        geometry = feature.get('geometry')
        if not geometry:
            continue
        if area.contains(shape(geometry)):
            kept.append(feature)
            continue
        clipped = clip_geometry(geometry, area)
        if clipped:
            kept.append({**feature, 'geometry': clipped})
    return kept


# --- Writing ------------------------------------------------------------------------------------------------------------------

def write_atomic(path, text):
    """Writes the whole file or nothing, since a fetched file's presence means the fetch is done."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp')
    try:
        with os.fdopen(handle, 'w') as out:
            out.write(text)
        mask = os.umask(0)
        os.umask(mask)
        os.chmod(temporary, 0o666 & ~mask)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def geojson_text(features):
    """A FeatureCollection, one feature to a line: compact, and a later fetch diffs by feature."""
    lines = ',\n'.join(json.dumps(feature, separators=(',', ':'), ensure_ascii=False) for feature in features)
    return '{"type":"FeatureCollection","features":[\n' + lines + ('\n' if lines else '') + ']}\n'


def readme_entry(source, file_name, day, bbox, result):
    lines = [f'## {file_name}', '',
             f'- Source: [{source.title}]({source.link})',
             f'- Retrieved: {day.strftime("%B")} {day.day}, {day.year}',
             f'- Bbox (west, south, east, north, EPSG:4326): {envelope(bbox)}',
             f'- Features: {len(result.features)}',
             f'- Licence: {source.licence}',
             '- Queries:']
    for label, urls in result.queries:
        lines.append(f'  - {label}')
        lines += [f'    - <{url}>' for url in urls]
    lines += [f'- {note}' for note in result.notes]
    return '\n'.join(lines) + '\n'


def write_readme(folder, source, file_name, entry):
    """README.md for the folder: a heading, then one entry per fetched file, newest first. Refetching a day replaces its entry."""
    path = folder / 'README.md'
    entries = {}
    if path.exists():
        for part in re.split(r'(?m)^(?=## )', path.read_text())[1:]:
            name = part.splitlines()[0][3:].strip()
            entries[name] = part.rstrip('\n') + '\n'
    entries[file_name] = entry
    head = (f'# {source.title}\n\nFetched by `scripts/fetchers.py` (`{source.name}`) for this pack\'s `[area] bbox`. Coordinates '
            'are WGS84 (EPSG:4326). The map reads the newest file here. Delete it to fetch again.\n')
    body = '\n'.join(entries[name] for name in sorted(entries, reverse=True))
    write_atomic(path, head + '\n' + body)
    return path


def fetch(name, bbox, folder, today=None, page_size=None, log=print):
    """Fetches source `name` ("nwi", "tiger", "gnis" or "microsoft") for the bbox into `folder`: `<today>.geojson` and
    README.md. Returns what it wrote. Writes nothing when the source fails."""
    if name not in SOURCES:
        raise FetchError(f'No fetcher named {name!r}. Fetchers: {", ".join(SOURCES)}.')
    source, folder, day = SOURCES[name], Path(folder), today or date.today()
    west, south, east, north = bbox
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise FetchError(f'bbox {list(bbox)} is not [west, south, east, north] in degrees')
    log(f'Fetching {source.title} for {envelope(bbox)}')
    result = source.read(tuple(bbox), page_size)
    if source.clip:
        read = len(result.features)
        result.features = clip_features(result.features, bbox)
        result.notes.append(f'Clipped to the bbox: {read} features read, {len(result.features)} with something inside it.')
    file_name = f'{day.isoformat()}.geojson'
    path = folder / file_name
    write_atomic(path, geojson_text(result.features))
    readme = write_readme(folder, source, file_name, readme_entry(source, file_name, day, bbox, result))
    return Fetched(path, len(result.features), readme)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Fetch a national source for a bbox into a folder.')
    parser.add_argument('source', choices=sorted(SOURCES))
    parser.add_argument('folder', type=Path)
    parser.add_argument('--bbox', required=True, type=lambda text: tuple(float(v) for v in text.split(',')),
                        help='west,south,east,north in degrees, written --bbox=-82.8,35.3,-82.78,35.32 when west is negative')
    args = parser.parse_args()
    done = fetch(args.source, args.bbox, args.folder)
    print(f'{done.count} features into {done.path}')
