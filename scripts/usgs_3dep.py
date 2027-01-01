"""USGS 3DEP by bbox: which bare-earth DEM and which lidar point cloud cover a property, for property.toml's "auto".

    import usgs_3dep
    dem = usgs_3dep.choose_dem(bbox, 'EPSG:26915')       # searches The National Map; see choose_dem_from() for the rule
    lidar = usgs_3dep.choose_lidar(bbox, dem['project'])  # searches Planetary Computer's 3dep-lidar-copc

The DEM is the newest "Digital Elevation Model (DEM) 1 meter" project whose tiles' bounding boxes cover at least 99% of the bbox
and whose tiles hold real elevations over at least 90% of it: newest by the acquisition year in its name, then by publication
date. A tile's box says nothing about its cells (several projects are mostly no-data inside theirs), so the check reads each
candidate's cloud-optimized GeoTIFFs by range, at the overview level, over the bbox (valid_share()), newest candidate first,
and stops at the first that passes. When no 1 m project covers it, the DEM is the newest
"National Elevation Dataset (NED) 1/3 arc-second" cell over each part, about 10 m, and the modules that need 1 m lidar (canopy,
trees_3d, equipment_slope) are off with the reason NO_LIDAR. The point cloud is the 3dep-lidar-copc project matching the DEM's,
else the most recently flown.

Pinned values in property.toml ([terrain] dem_project and lidar_collection other than "auto") never search: terrain.py and
canopy_height.py read them as they always have. When terrain.py runs for "auto", it records its choice under `auto` in
reports/terrain-inventory.json, which the registry reads offline (recorded()); build_property.py doctor searches live
(survey()) and shows the coverage either way.

Where Planetary Computer has no point cloud (it stops at 2022, and misses whole forests), "auto" asks The National Map's "Lidar
Point Cloud (LPC)" dataset instead: USGS's own LAZ tiles, 150 to 250 MB each, on rockyweb.usgs.gov, in the project's state plane
CRS and feet. choose_lidar_tnm_from() chooses the project and tiles as choose_lidar_from() does, and canopy_height.py downloads
them politely, one at a time. A pinned lidar_collection never searches either place.

The searches are plain HTTPS GETs and POSTs to tnmaccess.nationalmap.gov and planetarycomputer.microsoft.com; the tests replay
responses recorded in scripts/fixtures/3dep/.
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

TNM = 'https://tnmaccess.nationalmap.gov/api/v1/products'
STAC = 'https://planetarycomputer.microsoft.com/api/stac/v1/search'
DEM_1M = 'Digital Elevation Model (DEM) 1 meter'
NED_13 = 'National Elevation Dataset (NED) 1/3 arc-second'
LPC = 'Lidar Point Cloud (LPC)'
COPC = '3dep-lidar-copc'
#: The share of the bbox a DEM project's tiles must cover to be chosen.
MIN_COVERAGE = 0.99
#: Why the lidar modules are off where only the 1/3 arc-second DEM covers the bbox.
NO_LIDAR = 'no 1 m lidar here'
#: The modules NO_LIDAR turns off.
LIDAR_MODULES = ('canopy', 'trees_3d', 'equipment_slope')
#: Why canopy and trees_3d are off where neither Planetary Computer nor The National Map has a point cloud over the bbox.
NO_POINT_CLOUD = 'no lidar point cloud covers the bbox'
INVENTORY = 'reports/terrain-inventory.json'
USER_AGENT = 'silva-usgs-3dep/1.0'
PAGE = 100
#: The share of the bbox's cells a DEM project's tiles must hold real elevations in, read from the tiles' overviews. Below
#: 100% so the edge of a survey, or a river's no-data, doesn't reject a project that covers the property.
MIN_VALID = 0.90
#: Sample points per side across the bbox, for valid_share().
SAMPLES = 40
#: The most cells per side valid_share() reads from a tile. Large enough that GDAL takes an overview of 1/8 or finer: a
#: project's coarsest overviews can be all no-data even over land (seen in a 2017 FEMA project's 1/32 overview).
READ_SIZE = 200

TILE = re.compile(r'\bx(\d+)y(\d+)\b')
#: The UTM zone newer titles name before the tile: "USGS 1 Meter 15 x63y407 MO_Statewide_A23".
ZONE = re.compile(r'\b(\d{1,2})[ _]x\d+y\d+\b')
#: A 1/3 arc-second cell: "USGS 1/3 Arc Second n36w083 20220512".
CELL = re.compile(r'\b([ns]\d\d[ew]\d\d\d)\b')
YEAR = re.compile(r'(?<!\d)(?:19|20)\d\d(?!\d)')
#: The acquisition suffix of newer project names when they carry no four-digit year: "MO_Statewide_A23" is 2023.
SUFFIX_YEAR = re.compile(r'(?:^|[ _])[A-Z](\d\d)$')


# --- Names -----------------------------------------------------------------------------------------------------------------

def project_of(title):
    """The DEM project in a catalog title, the words after the tile name: "USGS one meter x1y2 <project>"."""
    match = TILE.search(title)
    return title[match.end():].strip() if match else ''


def project_year(project):
    """The acquisition year in a project's name: its last four-digit year, else a trailing "A23"-style suffix, else 0."""
    years = YEAR.findall(project)
    if years:
        return int(years[-1])
    match = SUFFIX_YEAR.search(project)
    return 2000 + int(match[1]) if match else 0


def utm_zone(lon):
    return math.floor((lon + 180) / 6) + 1


def tile_zone(item):
    """The UTM zone of a 1 m tile: named in newer titles, else the zone in which the tile's xNN index is its easting in 10 km."""
    title = item['title']
    match = ZONE.search(title) or ZONE.search(item.get('downloadURL', '').rsplit('/', 1)[-1])
    if match:
        return int(match[1])
    tile = TILE.search(title)
    box = item['boundingBox']
    lon, lat = (box['minX'] + box['maxX']) / 2, (box['minY'] + box['maxY']) / 2
    # A tile can lie past its zone's edge, so the zones on either side are candidates too.
    zones = sorted({zone for z in (utm_zone(box['minX']), utm_zone(box['maxX'])) for zone in (z - 1, z, z + 1) if 1 <= zone <= 60})
    from pyproj import Transformer
    def miss(zone):
        easting, _ = Transformer.from_crs('EPSG:4326', f'EPSG:{32600 + zone}', always_xy=True).transform(lon, lat)
        return abs(easting / 10000 - (int(tile[1]) + 0.5))
    return min(zones, key=miss)


def crs_zone(crs):
    """The UTM zone of a NAD83 (269NN) or WGS84 (326NN) UTM CRS, else None."""
    match = re.fullmatch(r'EPSG:(?:269|326)(\d\d)', crs or '')
    return int(match[1]) if match else None


# --- Coverage --------------------------------------------------------------------------------------------------------------

def coverage(items, bbox):
    """The share of the bbox covered by the union of the items' bounding boxes, 0 to 1."""
    from shapely.geometry import box
    from shapely.ops import unary_union
    if not items:
        return 0.0
    area = box(*bbox)
    covered = unary_union([box(i['boundingBox']['minX'], i['boundingBox']['minY'], i['boundingBox']['maxX'],
                               i['boundingBox']['maxY']) for i in items if i.get('boundingBox')])
    return covered.intersection(area).area / area.area


def touches(item, bbox):
    box = item.get('boundingBox') or {}
    west, south, east, north = bbox
    return bool(box) and box['minX'] < east and box['maxX'] > west and box['minY'] < north and box['maxY'] > south


# --- The DEM ---------------------------------------------------------------------------------------------------------------

def _summary(item):
    return {'title': item['title'], 'download_url': item['downloadURL'], 'publication_date': item.get('publicationDate')}


def projects_1m(items, bbox, local_crs=None):
    """Every 1 m project touching the bbox, newest first, each with the tiles it would use and their coverage.

    A project's tiles in the zone of local_crs are used alone when they cover the bbox; otherwise its tiles in every zone
    are, and `zones` says so, for terrain.py to reproject them into local_crs."""
    home = crs_zone(local_crs)
    grouped = {}
    for item in items:
        project = project_of(item['title'])
        if project and touches(item, bbox):
            grouped.setdefault(project, []).append(item)
    found = []
    for project, tiles in grouped.items():
        zones = {item['title']: tile_zone(item) for item in tiles}
        # The local zone's tiles first: where tiles overlap, terrain.py keeps the first.
        tiles = sorted(tiles, key=lambda item: (zones[item['title']] != home, item['title']))
        own = [item for item in tiles if zones[item['title']] == home]
        if own and coverage(own, bbox) >= MIN_COVERAGE:
            tiles = own
        found.append({'dataset': DEM_1M, 'project': project, 'year': project_year(project),
                      'published': max(item.get('publicationDate') or '' for item in tiles),
                      'coverage': round(coverage(tiles, bbox), 4), 'zones': sorted({zones[item['title']] for item in tiles}),
                      'tiles': [TILE.search(item['title'])[0] for item in tiles], 'items': tiles, 'resolution_m': 1.0})
    # Newest first: the acquisition year, then publication; then fewer tiles, the shorter name and the alphabet, so a
    # project's parts ("... P2 2019") come after the project of the same year and date.
    found.sort(key=lambda p: (len(p['tiles']), len(p['project']), p['project']))
    found.sort(key=lambda p: (p['year'], p['published']), reverse=True)
    return found


def cells_13(items, bbox):
    """The 1/3 arc-second DEM over the bbox: the newest publication of each 1-degree cell touching it."""
    newest = {}
    for item in items:
        cell = CELL.search(item['title'])
        if not cell or not touches(item, bbox):
            continue
        held = newest.get(cell[1])
        if held is None or (item.get('publicationDate') or '') > (held.get('publicationDate') or ''):
            newest[cell[1]] = item
    tiles = [newest[cell] for cell in sorted(newest)]
    return {'dataset': NED_13, 'project': NED_13, 'year': 0,
            'published': max((item.get('publicationDate') or '' for item in tiles), default=''),
            'coverage': round(coverage(tiles, bbox), 4), 'zones': [], 'tiles': sorted(newest), 'items': tiles,
            'resolution_m': 10.0}


def valid_share(items, bbox, samples=SAMPLES):
    """The share of the bbox with real elevations in the tiles, 0 to 1, or None when a tile can't be read.

    Reads each tile's window over the bbox at a coarse size, so GDAL takes a cloud-optimized GeoTIFF's overview by range
    requests and not the 1 m cells, then looks up a samples-by-samples grid of points across the bbox. A point counts when
    any tile has a cell there that isn't no-data (or NaN). `items` are TNM items; their `downloadURL` may be a local path."""
    import numpy as np
    import rasterio
    from rasterio.transform import Affine
    from rasterio.warp import transform as warp_points, transform_bounds
    from rasterio.windows import Window, from_bounds
    west, south, east, north = bbox
    lons = np.linspace(west, east, samples + 2)[1:-1]
    lats = np.linspace(south, north, samples + 2)[1:-1]
    lon, lat = (a.ravel() for a in np.meshgrid(lons, lats))
    valid = np.zeros(lon.shape, dtype=bool)
    try:
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', CPL_VSIL_CURL_ALLOWED_EXTENSIONS='.tif', GDAL_HTTP_TIMEOUT='40'):
            for item in items:
                with rasterio.open(item['downloadURL']) as src:
                    bounds = transform_bounds('EPSG:4326', src.crs, west, south, east, north, densify_pts=21)
                    win = from_bounds(*bounds, transform=src.transform).round_offsets().round_lengths()
                    win = win.intersection(Window(0, 0, src.width, src.height))
                    if win.width < 1 or win.height < 1:
                        continue
                    out = (max(1, min(int(win.height), READ_SIZE)), max(1, min(int(win.width), READ_SIZE)))
                    cells = src.read(1, window=win, out_shape=out, masked=True)
                    held = ~np.ma.getmaskarray(cells) & np.isfinite(cells.filled(np.nan).astype('float64'))
                    to_cell = ~(src.window_transform(win) * Affine.scale(win.width / out[1], win.height / out[0]))
                    xs, ys = warp_points('EPSG:4326', src.crs, lon.tolist(), lat.tolist())
                    cols, rows = to_cell * (np.array(xs), np.array(ys))
                    cols, rows = np.floor(cols).astype(int), np.floor(rows).astype(int)
                    inside = (cols >= 0) & (cols < out[1]) & (rows >= 0) & (rows < out[0])
                    valid[inside] |= held[rows[inside], cols[inside]]
    except Exception as error:  # a tile that can't be read, or no network: the check says so and doesn't decide
        print(f'usgs_3dep: could not read the tiles to count valid cells ({error})', flush=True)
        return None
    return round(float(valid.mean()), 4)


def choose_dem_from(items_1m, bbox, local_crs=None, items_13=None, valid=None):
    """The DEM for "auto" from search results: the newest 1 m project covering MIN_COVERAGE of the bbox by its tiles' boxes
    and, when `valid(items, bbox)` is given, MIN_VALID of it by real elevations, else the 1/3 arc-second cells, with `lidar`
    False. `valid` is valid_share(), or a stand-in; it is asked only down the newest-first list until a project passes, and
    its answer None (unreadable) lets a project through unchecked. `others` lists every 1 m project considered, with its
    coverage, and `valid_share` where it was checked."""
    considered = projects_1m(items_1m, bbox, local_crs)
    others = [{'project': p['project'], 'coverage': p['coverage'], 'year': p['year'], 'published': p['published']}
              for p in considered]
    chosen = None
    for project, other in zip(considered, others):
        if project['coverage'] < MIN_COVERAGE:
            continue
        share = valid(project['items'], bbox) if valid else None
        if valid:
            other['valid_share'] = share
        if share is None or share >= MIN_VALID:
            chosen = {**project, 'valid_share': share}
            break
    if chosen:
        return {**chosen, 'lidar': True, 'others': others}
    if items_13 is None:
        return None
    fallback = cells_13(items_13, bbox)
    if fallback['coverage'] < MIN_COVERAGE:
        raise LookupError(f'No USGS DEM covers {MIN_COVERAGE:.0%} of {list(bbox)}: the best 1 m project covers '
                          f'{max((p["coverage"] for p in considered), default=0):.0%}, the 1/3 arc-second cells '
                          f'{fallback["coverage"]:.0%}.')
    return {**fallback, 'lidar': False, 'others': others}


def choose_dem(bbox, local_crs=None, search=None, valid=None):
    """Searches The National Map for the bbox and chooses as choose_dem_from() does. The 1/3 arc-second search runs only
    when no 1 m project passes. `search(dataset, bbox)` defaults to tnm_search. `valid` defaults to valid_share() for the
    live search; a `search` of your own is offline, so it gets no valid-cell check unless you pass `valid` too."""
    valid = valid if valid is not None else (valid_share if search is None else None)
    search = search or tnm_search
    if valid:  # the second pass, with the 1/3 arc-second cells, doesn't read the same tiles again
        asked, check = {}, valid

        def valid(items, area):
            key = tuple(i['title'] for i in items)
            if key not in asked:
                asked[key] = check(items, area)
            return asked[key]
    items_1m = search(DEM_1M, bbox)
    return (choose_dem_from(items_1m, bbox, local_crs, valid=valid)
            or choose_dem_from(items_1m, bbox, local_crs, search(NED_13, bbox), valid=valid))


def record(choice, bbox):
    """The choice as terrain.py writes it under `auto` in reports/terrain-inventory.json."""
    return {'bbox': list(bbox), 'dataset': choice['dataset'], 'project': choice['project'], 'year': choice['year'] or None,
            'tiles': choice['tiles'], 'zones': choice['zones'], 'coverage': choice['coverage'],
            'valid_share': choice.get('valid_share'), 'lidar': choice['lidar'],
            'rule': f'newest {DEM_1M!r} project whose tiles cover {MIN_COVERAGE:.0%} of the bbox and hold elevations over '
                    f'{MIN_VALID:.0%} of it, by the year in its name and then publication; else {NED_13!r}',
            'considered': choice['others']}


# --- The point cloud -------------------------------------------------------------------------------------------------------

def _words(name):
    """A project name's words, lowercase, without USGS's prefix, the LAS delivery suffix and the year."""
    name = re.sub(r'^USGS_LPC_', '', name)
    name = re.sub(r'_LAS_(?:19|20)\d\d$', '', name)
    words = re.findall(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+', name)
    return {word.lower() for word in words if not YEAR.fullmatch(word) and word.lower() not in {'usgs', 'lpc', 'las'}}


def lidar_projects(features):
    """Each 3dep-lidar-copc project in a search's features: its tiles and when it was flown."""
    projects = {}
    for feature in features:
        p = feature['properties']
        project = projects.setdefault(p['3dep:usgs_id'], {'usgs_id': p['3dep:usgs_id'], 'tiles': [],
                                                          'flown': [p['start_datetime'][:10], p['end_datetime'][:10]]})
        project['tiles'].append(feature['id'])
        project['flown'] = [min(project['flown'][0], p['start_datetime'][:10]), max(project['flown'][1], p['end_datetime'][:10])]
    return projects


def matches(usgs_id, dem_project):
    """Whether a lidar project is the DEM project's flight: the same acquisition year and at least two shared words."""
    year = project_year(dem_project)
    if not year or not YEAR.search(usgs_id) or int(YEAR.findall(usgs_id)[0]) != year:
        return 0
    shared = len(_words(usgs_id) & _words(dem_project))
    return shared if shared >= 2 else 0


def choose_lidar_from(features, dem_project=None):
    """The lidar project for "auto": the one matching the DEM project (most shared words), else the most recently flown.
    None when no point cloud covers the area."""
    projects = lidar_projects(features)
    if not projects:
        return None
    newest = max(projects.values(), key=lambda p: (p['flown'][1], p['usgs_id']))
    scored = [(matches(p['usgs_id'], dem_project or ''), p['flown'][1], p['usgs_id']) for p in projects.values()]
    best = max(scored)
    chosen = projects[best[2]] if best[0] else newest
    return {**chosen, 'matches_dem': bool(best[0]), 'others': sorted(projects)}


def choose_lidar(bbox, dem_project=None, post=None, search=None):
    """The point cloud for "auto" (`source` says where from): Planetary Computer's when it has the DEM's own flight, else The
    National Map's LAZ tiles when they have it, else Planetary Computer's newest, else The National Map's. None when neither
    covers the bbox. `post` and `search` replace the two network reads, as in stac_search and tnm_search."""
    return choose_lidar_sources(stac_search(bbox, post), bbox, dem_project, search)


def choose_lidar_sources(features, bbox, dem_project=None, search=None):
    """choose_lidar() for Planetary Computer features already searched. Ground and treetops from different years disagree
    wherever land was graded or trees were cut in between, so the DEM's own flight comes first. The National Map's tiles must
    cover as much of the bbox as a DEM has to."""
    found = choose_lidar_from(features, dem_project)
    if found:
        found = {**found, 'source': 'planetary-computer'}
        if found['matches_dem'] or not dem_project:
            return found
        try:
            usgs = choose_lidar_tnm(bbox, dem_project, search)
        except (OSError, RuntimeError):   # The National Map is down: what was found still makes a map.
            return found
        return usgs if usgs and usgs['matches_dem'] and usgs['coverage'] >= MIN_COVERAGE else found
    return choose_lidar_tnm(bbox, dem_project, search)


# --- The point cloud from The National Map ---------------------------------------------------------------------------------

#: "<root>/Projects/[legacy/]<project>/[<county or block>/]LAZ/<tile>.laz": the project is the folder under Projects.
LPC_PATH = re.compile(r'/Projects/(?:legacy/)?([^/]+)/')


def lpc_project(item):
    """The USGS lidar project of a TNM LPC item, from its LAZ URL: "NC_Phase5_2018_A18", the DEM project's own name when
    both came from one flight. Else the words after the title's "USGS Lidar Point Cloud"."""
    match = LPC_PATH.search(item.get('downloadLazURL') or item.get('downloadURL') or '')
    if match:
        return match[1]
    title = re.sub(r'^USGS Lidar Point Cloud\s+', '', item['title'])
    return title.rsplit(' ', 1)[0]


def lpc_url(item):
    """The LAZ's URL, the one `downloadLazURL` names; None for an item that offers no LAZ."""
    url = item.get('downloadLazURL') or (item.get('urls') or {}).get('LAZ') or item.get('downloadURL')
    return url if url and url.lower().split('?')[0].endswith('.laz') else None


def choose_lidar_tnm_from(items, bbox, dem_project=None):
    """The lidar project for "auto" from The National Map's LPC items over the bbox: the one flown with the DEM (the same
    project name, else the same year and two shared words, as matches() says), else the newest by the year in its name and
    then publication. Its tiles are the items touching the bbox, each with a LAZ. None when there are none.

    Returns what choose_lidar_from() does (`usgs_id`, `tiles`, `flown`, `matches_dem`, `others`) plus `source` "tnm" and the
    tiles' `items`. `flown` is [] because TNM doesn't say; canopy_height.py reads the dates from the points."""
    projects = {}
    for item in items:
        if lpc_url(item) and touches(item, bbox):
            projects.setdefault(lpc_project(item), []).append(item)
    if not projects:
        return None

    def published(project):
        return max(item.get('publicationDate') or '' for item in projects[project])

    scored = {name: (name == dem_project or matches(name, dem_project or '') > 0, project_year(name), published(name), name)
              for name in projects}
    name = max(scored, key=scored.get)
    tiles = sorted(projects[name], key=lambda item: item['title'])
    return {'usgs_id': name, 'tiles': [item['title'] for item in tiles], 'flown': [], 'matches_dem': scored[name][0],
            'others': sorted(projects), 'source': 'tnm', 'items': tiles,
            'coverage': round(coverage(tiles, bbox), 4), 'megabytes': round(sum(i.get('sizeInBytes') or 0 for i in tiles) / 1e6)}


def choose_lidar_tnm(bbox, dem_project=None, search=None):
    """Searches The National Map's LPC dataset over the bbox and chooses as choose_lidar_tnm_from() does."""
    return choose_lidar_tnm_from((search or tnm_search)(LPC, bbox), bbox, dem_project)


# --- Searching -------------------------------------------------------------------------------------------------------------

#: How often a search is asked before its error counts.
TRIES = 6


def _get_json(url, body=None, complete=lambda answer: True):
    """The JSON at `url`, asked again while the server is busy. The National Map often answers a good search with a 504 after
    30 s, or with a 200 that holds only an "error"; the same search then works. `complete(answer)` tells such an answer apart."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json', 'User-Agent': USER_AGENT})
    for attempt in range(TRIES):
        last = attempt == TRIES - 1
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                answer = json.load(response)
            if last or complete(answer):
                return answer
            problem = 'an incomplete answer'
        except OSError as error:  # HTTPError and URLError are both OSErrors.
            if last or (isinstance(error, urllib.error.HTTPError) and error.code < 500 and error.code != 429):
                raise
            problem = str(error)
        print(f'usgs_3dep: {urllib.parse.urlsplit(url).hostname} is busy ({problem}); asking again', file=sys.stderr, flush=True)
        time.sleep(min(2 ** (attempt + 1), 8))
    raise AssertionError('unreachable')


def _tnm_page(url):
    return _get_json(url, complete=lambda page: 'items' in page)


def tnm_search(dataset, bbox, get=None):
    """Every TNM product of the dataset over the bbox, paging until the total is read. An answer with no list of products is an
    error, never "nothing there": taken as nothing, it would quietly swap the 1 m DEM for the 10 m one."""
    get = get or _tnm_page
    items, offset = [], 0
    while True:
        query = {'datasets': dataset, 'bbox': ','.join(str(v) for v in bbox), 'max': PAGE, 'offset': offset,
                 'outputFormat': 'JSON'}
        page = get(f'{TNM}?{urllib.parse.urlencode(query)}')
        if page.get('errors'):
            raise RuntimeError(f'The National Map: {page["errors"]}')
        if 'items' not in page:
            raise RuntimeError(f'The National Map gave no answer to the search: {page.get("error") or page.get("message") or page}')
        items += page.get('items', [])
        offset += PAGE
        if not page.get('items') or len(items) >= page.get('total', 0):
            return items


def stac_search(bbox, post=None):
    """Every 3dep-lidar-copc item over the bbox, following the search's `next` links."""
    post = post or _get_json
    body = {'collections': [COPC], 'limit': PAGE, 'bbox': list(bbox)}
    url, features = STAC, []
    while url:
        page = post(url, body)
        features += page.get('features', [])
        follow = next((link for link in page.get('links', []) if link.get('rel') == 'next'), None)
        url, body = (follow['href'], follow.get('body', body)) if follow else (None, None)
    return features


# --- What the registry and doctor read -------------------------------------------------------------------------------------

#: A live survey for this process, by bbox: build_property.py doctor sets it before the registry decides.
_SURVEYED = {}


def recorded(cfg):
    """The `auto` choice terrain.py recorded for this bbox in reports/terrain-inventory.json, else None."""
    path = cfg.path(INVENTORY)
    if not path.exists():
        return None
    try:
        auto = json.loads(path.read_text()).get('auto')
    except ValueError:
        return None
    return auto if auto and auto.get('bbox') == list(cfg.area.bbox) else None


def current(cfg):
    """The DEM choice the pack builds with: None for a pinned dem_project; else this process's survey, else the recorded one."""
    if cfg.terrain.dem_project != 'auto':
        return None
    surveyed = _SURVEYED.get(tuple(cfg.area.bbox))
    return surveyed['dem'] if surveyed and surveyed.get('dem') else recorded(cfg)


def lidar_missing(cfg):
    """NO_LIDAR when the pack's DEM is the 1/3 arc-second fallback, else None. Never searches."""
    choice = current(cfg)
    return NO_LIDAR if choice and choice.get('lidar') is False else None


def point_cloud_missing(cfg):
    """For an "auto" lidar_collection, the reason no point cloud covers the bbox, when this process's survey found none."""
    surveyed = _SURVEYED.get(tuple(cfg.area.bbox))
    if cfg.terrain.lidar_collection == 'auto' and surveyed and 'lidar' in surveyed and surveyed['lidar'] is None:
        return NO_POINT_CLOUD
    return None


def survey(cfg, search=None, post=None, valid=None):
    """For doctor: searches for whatever property.toml leaves "auto" and keeps the result for this process.
    Returns {'dem': record or None, 'lidar': choice or None}, with only the keys that were searched."""
    bbox = tuple(cfg.area.bbox)
    found = {}
    if cfg.terrain.dem_project == 'auto':
        choice = choose_dem(bbox, cfg.area.local_crs, search, valid)
        found['dem'] = record(choice, bbox)
    if cfg.terrain.lidar_collection == 'auto' and (found.get('dem') or {}).get('lidar', True):
        project = cfg.terrain.dem_project if cfg.terrain.dem_project != 'auto' else found['dem']['project']
        found['lidar'] = choose_lidar(bbox, project, post, search)
    _SURVEYED[bbox] = found
    return found


def coverage_lines(cfg, surveyed=None, error=None):
    """Doctor's lines on the DEM and the point cloud: what's pinned or chosen, and how much of the bbox it covers."""
    t = cfg.terrain
    lines = []
    dem = (surveyed or {}).get('dem') or (recorded(cfg) if t.dem_project == 'auto' else None)
    if t.dem_project != 'auto':
        tiles = f', tiles {", ".join(t.dem_tiles)}' if t.dem_tiles else ''
        lines.append(f'DEM: {t.dem_project}{tiles} (pinned){_inventory_coverage(cfg)}')
    elif dem:
        where = 'searched now' if (surveyed or {}).get('dem') else f'recorded in {INVENTORY}'
        zones = f' in UTM zones {" and ".join(str(z) for z in dem["zones"])}, reprojected' if len(dem['zones']) > 1 else ''
        lines.append(f'DEM: auto picks {dem["project"]} ({dem["dataset"]}), tiles {", ".join(dem["tiles"])}{zones}; '
                     f'covers {dem["coverage"]:.1%} of the bbox ({where})'
                     + (f', {dem["valid_share"]:.1%} of it with elevations' if dem.get('valid_share') is not None else ''))
        others = [o for o in dem.get('considered', []) if o['project'] != dem['project']]
        if others:
            lines.append('  also over the bbox: ' + '; '.join(
                f'{o["project"]} {o["coverage"]:.1%}' + (f' (elevations over {o["valid_share"]:.0%}, too little)'
                                                         if o.get('valid_share') is not None and o['valid_share'] < MIN_VALID else '')
                for o in others))
        if dem['lidar'] is False:
            lines.append(f'  {NO_LIDAR}: {", ".join(LIDAR_MODULES)} off')
    elif error:
        lines.append(f'DEM: auto; the search failed ({error})')
    else:
        lines.append('DEM: auto, not chosen yet (fetch chooses it)')
    if t.lidar_collection != 'auto':
        lines.append(f'lidar: {t.lidar_collection} (pinned)')
    elif surveyed and 'lidar' in surveyed:
        lidar = surveyed['lidar']
        if lidar is None:
            lines.append(f'lidar: auto finds no point cloud over the bbox ({COPC} or The National Map\'s LPC); canopy off')
        else:
            how = 'matches the DEM project' if lidar['matches_dem'] else 'the newest; none matches the DEM project'
            if lidar.get('source') == 'tnm':
                lines.append(f'lidar: auto picks {lidar["usgs_id"]} from The National Map\'s LPC (no {COPC} here), '
                             f'{len(lidar["tiles"])} LAZ tiles, {lidar["megabytes"]} MB to download ({how})')
            else:
                lines.append(f'lidar: auto picks {lidar["usgs_id"]}, flown {lidar["flown"][0]} to {lidar["flown"][1]}, '
                             f'{len(lidar["tiles"])} tiles ({how})')
    elif dem and dem.get('lidar') is False:
        lines.append(f'lidar: none ({NO_LIDAR})')
    else:
        lines.append('lidar: auto, not chosen yet (canopy fetch chooses it)')
    return lines


def _inventory_coverage(cfg):
    path = cfg.path(INVENTORY)
    if not path.exists():
        return ''
    try:
        share = json.loads(path.read_text()).get('coverage_fraction_of_crop')
    except ValueError:
        return ''
    return f'; covers {share:.1%} of the bbox ({INVENTORY})' if isinstance(share, (int, float)) else ''
