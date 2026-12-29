#!/usr/bin/env python3
"""Look for Dan's private data in every file the public export would carry: names, places, IDs, coordinates, emails, big binaries.

    .venv/bin/python scripts/privacy_gate.py --report    # writes reports/open-source/privacy-baseline.md; never fails
    .venv/bin/python scripts/privacy_gate.py --enforce   # exits 1 on any finding: the quick pass runs it
    .venv/bin/python scripts/privacy_gate.py --enforce --tree <exported folder>   # every file in a folder, for publish_engine.py

What it scans: the files `publish/public-paths.txt` allows, tracked or new (ignored files are left out), as they are on disk.
What it looks for, from plans/open-source-plan.md, "Privacy gate":
  - terms from Dan's data, derived at run time: names, neighbours, owners and their surnames, parcel IDs and towns in the current
    revision's core.geojson, place names in ios/HomeMap/native/names.json, and from property.toml every [deploy] and [ios] value,
    the places it names and the elevation surveys it draws on, which say where the land is;
  - the hand terms in publish/private-terms.txt. Words that are names there and vocabulary here are in publish/generic-words.txt;
  - places within 30 km of the property's centre: decimal latitude and longitude pairs, pairs in its own projection or Web Mercator,
    and map tiles as z, x, y;
  - what gives the place away without naming it: numbers that only work out at its latitude, coordinates copied from the map and
    shifted, figures copied from it, its size in acres, labelled whole degrees near it, and the year of its lidar;
  - the map's own feature IDs, whole or cut short, its neighbours' streets, couples' first names, and a neighbour's surname that is
    also an everyday word, where a test quotes it;
  - emails outside example.com, example.org and noreply;
  - the App Store Connect IDs in release.json;
  - UUIDs, 32- and 64-character hex strings, and team-ID-shaped tokens next to the word "team";
  - binaries over 1 MB outside the sample packs, photos that say where they were taken, links, and archives it can't look inside.
File names are read like text, gzip files are read unpacked, and other binaries are searched for the terms and emails.
It fails closed: --enforce exits 2 when the private files it takes its terms from aren't there, since a pass would mean nothing.
The report names a category ("neighbor name", "deploy id") for each finding, never the private value.
"""
from __future__ import annotations

import argparse
import ast
import bisect
from collections import Counter, defaultdict
from dataclasses import dataclass
import datetime
import gzip
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import zlib

ROOT = Path(__file__).resolve().parents[1]
PATHS_FILE = 'publish/public-paths.txt'
TERMS_FILE = 'publish/private-terms.txt'
#: Names in Dan's data that are also everyday words. Private like the terms: a list of them here would publish the names.
WORDS_FILE = 'publish/generic-words.txt'
#: Dan's App Store Connect IDs, for uploads.
RELEASE_FILE = 'release.json'
REPORT = 'reports/open-source/privacy-baseline.md'
RADIUS_KM = 30
BINARY_LIMIT = 1024 * 1024
# The sample packs may carry their own rasters.
BINARY_ALLOWED = ('examples/sample-property/', 'examples/demo-property/', 'ios/Silva/Resources/Sample/')
# Which core.geojson properties are Dan's data, and what the report calls each.
DERIVED_FIELDS = {'name': 'feature name', 'neighbor_name': 'neighbor name', 'owner_of_record': 'neighbor name',
                  'parcel_id': 'parcel id', 'municipality': 'town'}
# Forest stands named by a letter, and the ends of a surname that aren't part of it.
GENERIC_PATTERNS = (re.compile(r'stand [a-z]'),)
NAME_SUFFIX = re.compile(r'\s+(?:JR|SR|II|III|IV)\.?$', re.IGNORECASE)
DERIVED_MIN_LENGTH = 4
# The public name stays public: [ios] app_name and dev_name are "Silva" and "Silva Dev".
PUBLIC_NAMES = re.compile(r'Silva(?: Dev)?')
#: The public repository's own address, Dan's pick on December 27. It begins with the private one's, which stays a finding.
PUBLIC_REPO = re.compile(r'danromero/silva-map(?![\w-])')

#: A hyphen beside an ID hides it only when the hyphen joins it to a longer one: "${NAME:-<id>}" holds an ID.
UUID = re.compile(r'(?<![0-9A-Za-z])(?<![0-9A-Za-z]-)[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?!-?[0-9A-Za-z])')
HEX = re.compile(r'(?<![0-9A-Za-z])(?:[0-9a-fA-F]{64}|[0-9a-fA-F]{32})(?![0-9A-Za-z])')
#: IDs the tests make up, 00000000-0000-4000-8000-…, and a hash of one repeated digit: they look made up and are.
MADE_UP_UUID = re.compile(r'00000000-0000-4000-8000-[0-9a-fA-F]{12}')
MADE_UP_HEX = re.compile(r'([0-9a-fA-F])\1+')
#: The engine's own constants, the same for every property: the namespace route_sync.py makes an old route's ID from.
ENGINE_IDS = frozenset({'6f1d3c52-8a44-4f0b-9d3e-2b7a5c1e9f40'})
TEAM_TOKEN = re.compile(r'(?<![0-9A-Za-z])(?=[A-Z0-9]{10}(?![0-9A-Za-z]))(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{10}')
TEAM_WORD = re.compile(r'team', re.IGNORECASE)
TEAM_REACH = 60
EMAIL = re.compile(r'(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])')
NOT_EMAIL_ENDINGS = ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.pdf', '.webp', '.heic')  # icon@2x.png
EMAIL_ALLOWED_DOMAINS = ('example.com', 'example.org')
NUMBER = re.compile(r'(?<![\w.])-?\d{1,3}\.\d{2,}(?![\w.])')
METERS = re.compile(r'(?<![\w.])-?\d{5,8}(?:\.\d+)?(?![\w.])')
ZXY = re.compile(r'(?<![\w.])(\d{1,2})(?:\s*[,/]\s*)(\d{2,8})(?:\s*[,/]\s*)(\d{2,8})(?![\w])')
PAIR_GAP = re.compile(r'[^\d]{1,40}')
#: A number as code writes it: 80_000, 80,000 or 1.2345.
FIGURE = re.compile(r'(?<![\w.])\d+(?:[_,]\d{3})*(?:\.\d+)?(?![\w.]|,\d{3})')
DEGREES = re.compile(r'lat(?:itude)?\W{1,6}(-?\d{1,2}(?:\.\d+)?)\W{1,6}(?:lon|lng|long|longitude)\W{1,6}(-?\d{1,3}(?:\.\d+)?)(?![\d.])', re.IGNORECASE)
ACRES = re.compile(r'(?<![\w.])(\d[\d,]*(?:\.\d+)?)[\s-]*(?:acres?|ac)\b|\bacres?\W{1,4}(\d[\d,]*(?:\.\d+)?)(?![\w.])', re.IGNORECASE)
TOKEN = re.compile(r'(?<!\w)(?<!\w-)(?=[\w-]*\d)[A-Za-z0-9][\w-]{7,}')
#: Where a number is arithmetic or a made-up example. A data file's numbers are measurements, too many to tell apart.
CODE = ('.py', '.ts', '.js', '.cjs', '.mjs', '.swift', '.sh', '.md', '.html', '.css', '.toml')
#: Real places that aren't Dan's, whose many exact coordinates would match his by chance.
OTHER_PLACES = ('examples/', 'scripts/fixtures/', 'ios/Silva/Resources/Sample/')
SHIFT = 10 ** 4   # Hundredths of a degree, in millionths: a shift by whole ones keeps every digit after them.
#: How near, as a share, a number must be to one worked out at the property's latitude.
LATITUDE_NEAR = 0.0005
#: A map's scale as a comment rounds it: "1.5 m a pixel", "120 meters per column", "meters_per_pixel = 1.5".
SCALE = re.compile(r'(?<![\w.,])(\d+(?:\.\d+)?)[ -]?(?:m|met(?:er|re)s?) (?:a|per|to a|to the|each) (?:(pixel|point|px|texel)|column|cell|degree)\b'
                   r'|\bmet(?:er|re)s?[ _]?per[ _]?(?:pixel|point|px)\W{1,4}(\d+(?:\.\d+)?)(?!\w|\.\d)', re.IGNORECASE)
STREET_WORDS = {'rd': 'road', 'st': 'street', 'ln': 'lane', 'dr': 'drive', 'ave': 'avenue', 'hwy': 'highway', 'ct': 'court', 'cir': 'circle'}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    category: str
    value: str  # Printed only with --show-values, never into the report.


@dataclass(frozen=True)
class Details:
    """What Dan's data says that a copy gives away without a name."""
    ids: tuple = ()  # The map's feature IDs, sorted
    points: frozenset = frozenset()  # Its points within a hundredth of a degree, in millionths, so a shifted copy still matches
    figures: tuple = ()  # Sets of numbers that belong together, such as a stand's
    surnames: frozenset = frozenset()  # Neighbours' surnames that are everyday words, looked for only where a test quotes them
    couples: frozenset = frozenset()  # First names that share an address, as pairs of lower-case beginnings
    lidar_years: frozenset = frozenset()
    numbers: frozenset = frozenset()  # Numbers fitted to the land, each telling by itself
    acres: tuple = ()  # Its size, as each source has it


@dataclass(frozen=True)
class Rules:
    terms: dict  # normalised term -> category, matched case-insensitively
    exact: dict  # term -> category, matched as written
    centre: tuple  # (lat, lon)
    radius_km: float = RADIUS_KM
    projected: tuple = ()  # The centre as (x, y, reach) in each projection whose coordinates are looked for
    details: Details = Details()


# --- What gets scanned ---------------------------------------------------------------------------------------------------

def read_pathspecs(path):
    """The allowlist's includes and excludes, in the order written."""
    includes, excludes = [], []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        (excludes if line.startswith(':!') else includes).append(line[2:] if line.startswith(':!') else line)
    return includes, excludes


def public_files(root, paths_file=None):
    """Every file the allowlist exports, tracked or new and not ignored, that exists on disk."""
    root = Path(root)
    includes, excludes = read_pathspecs(paths_file or root / PATHS_FILE)
    specs = [*includes, *(f':!{path}' for path in excludes)]
    out = subprocess.run(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z', '--', *specs],
                         cwd=root, capture_output=True, check=True).stdout.decode()
    return sorted({path for path in out.split('\0') if path and ((root / path).is_file() or (root / path).is_symlink())})


def tree_files(folder):
    """Every file in an exported folder, for publish_engine.py's run on the export."""
    folder = Path(folder)
    return sorted(str(path.relative_to(folder)) for path in folder.rglob('*')
                  if (path.is_file() or path.is_symlink()) and '.git' not in path.relative_to(folder).parts)


# --- The terms -----------------------------------------------------------------------------------------------------------

def normalise(term):
    return ' '.join(str(term).split()).lower()


def read_terms(path):
    """publish/private-terms.txt: "[category]" lines, then one term per line."""
    terms, category = {}, 'private term'
    path = Path(path)
    if not path.exists():
        return terms
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            category = line[1:-1].strip()
            continue
        terms[normalise(line)] = category
    return terms


def read_words(root):
    """publish/generic-words.txt: one word or phrase per line that isn't looked for, though Dan's data has it as a name."""
    path = Path(root) / WORDS_FILE
    lines = path.read_text().splitlines() if path.exists() else []
    return frozenset(normalise(line) for line in lines if line.strip() and not line.strip().startswith('#'))


def is_generic(term, words=frozenset()):
    key = normalise(term)
    return len(key) < DERIVED_MIN_LENGTH or key in words or any(pattern.fullmatch(key) for pattern in GENERIC_PATTERNS)


def surname(owner):
    """The surname in an owner of record, "SURNAME, FIRST M" or "SURNAME JR, FIRST", or None for a company or a town."""
    before, comma, _ = owner.partition(',')
    return NAME_SUFFIX.sub('', before).strip() if comma else None


def short_names(terms_by_value, words):
    """Names too short to look for in any case, two or three letters: looked for as written instead."""
    return {value.strip(): category for value, category in terms_by_value
            if 1 < len(value.strip()) < DERIVED_MIN_LENGTH and normalise(value) not in words}


def derived_terms(root, short=None):
    """Names from Dan's current revision and the phone's place names, without the generic words. Given a dictionary, `short` gets
    the ones too short to match in any case."""
    root = Path(root)
    terms, notes, words = {}, [], read_words(root)
    current = root / 'data/map-current.json'
    if current.exists():
        revision = json.loads(current.read_text())['revision']
        core = root / 'data/map-versions' / revision / 'core.geojson'
        if core.exists():
            for feature in json.loads(core.read_text()).get('features', []):
                properties = feature.get('properties') or {}
                values = [(properties.get(field), category) for field, category in DERIVED_FIELDS.items()]
                owner = properties.get('owner_of_record')
                values.append((surname(owner) if isinstance(owner, str) else None, 'neighbor name'))
                if short is not None:
                    short.update(short_names([(value, category) for value, category in values if isinstance(value, str)], words))
                address = properties.get('site_address')
                values += [(name, 'neighbor street') for name in (street(address) if isinstance(address, str) else [])]
                for value, category in values:
                    if isinstance(value, str) and value.strip() and not is_generic(value, words):
                        terms.setdefault(normalise(value), category)
            notes.append(f'core.geojson of revision {revision}')
        else:
            notes.append(f'no core.geojson for revision {revision}')
    else:
        notes.append('no data/map-current.json')
    names = root / 'ios/HomeMap/native/names.json'
    if names.exists():
        for label in json.loads(names.read_text()).get('labels', []):
            text = label.get('text')
            if isinstance(text, str) and text.strip() and not is_generic(text, words):
                terms.setdefault(normalise(text), 'place name')
        notes.append('ios/HomeMap/native/names.json')
    else:
        notes.append('no ios/HomeMap/native/names.json')
    return terms, notes


def street(address):
    """The street in an address, "12 MARROW LN", as its own words and spelled out, or nothing for one that has no street."""
    name = re.sub(r'^\s*[\d-]+\w?\s+', '', address).split(',')[0].strip()
    words = name.lower().split()
    if len(words) < 2:
        return []
    return [name, ' '.join([*words[:-1], STREET_WORDS.get(words[-1], words[-1])])]


def couple(owner):
    """The first names in "SURNAME, ANNA M & BEN", as sorted beginnings long enough to match a nickname, or None."""
    _, comma, given = owner.partition(',')
    first, both, second = given.partition('&')
    names = [part.split()[0].lower()[:3] for part in (first, second) if part.split()]
    return tuple(sorted(names)) if comma and both and len(names) == 2 and all(len(name) == 3 for name in names) else None


def positions(geometry):
    def walk(value):
        if value and isinstance(value[0], (int, float)):
            yield value[0], value[1]
        else:
            for item in value:
                yield from walk(item)
    return walk((geometry or {}).get('coordinates') or [])


def within_shift(lon, lat):
    """A point's place within its hundredth of a degree, which a shift by whole hundredths keeps. Longitudes west of 0 and
    latitudes north of it stay on their side, as the points looked for do."""
    return round(abs(lon) * 1e6) % SHIFT, round(abs(lat) * 1e6) % SHIFT


def figures_of(properties):
    """A record's numbers distinctive enough to know it by: three digits or more."""
    values = {float(value) for value in properties.values() if isinstance(value, (int, float)) and not isinstance(value, bool)}
    return frozenset(value for value in values if len(f'{abs(value):g}'.replace('.', '').lstrip('0')) >= 3 and not 1900 <= value <= 2100)


def fitted_numbers(table):
    """The distinctive decimals in a pack's own style settings, however deep: four digits or more, and not a coordinate's."""
    if isinstance(table, dict):
        return frozenset().union(*(fitted_numbers(value) for value in table.values())) if table else frozenset()
    if isinstance(table, float) and len(f'{abs(table):g}'.replace('.', '').lstrip('0')) >= 4:
        return frozenset({table})
    return frozenset()


def zone_acres(document, lat):
    """The acres a zones draft covers: each ring's area, on a plane at this latitude."""
    lines, total = [line['coords'] for line in document.get('lines', [])], 0
    for zone in document.get('zones', []):
        ring = [point for ref in zone['ring'] for point in (lines[ref] if ref >= 0 else lines[~ref][::-1])[:-1]]
        total += abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))) / 2
    return total * 111320 * math.cos(math.radians(lat)) * 111132 / 4046.8564


def map_details(root, config=None, lat=0.0):
    """The Details in the current revision, the phone package and property.toml."""
    root, words = Path(root), read_words(root)
    read = lambda path: json.loads((root / path).read_text()) if (root / path).is_file() else {}
    revision = read('data/map-current.json').get('revision')
    features = read(f'data/map-versions/{revision}/core.geojson').get('features', [])
    ids, points, surnames, couples = set(), set(), set(), set()
    figures = [figures_of(feature.get('properties') or {}) for path in ('ios/HomeMap/native/fall_line.geojson', 'ios/HomeMap/native/tractor_trails.geojson',
                                                                       'ios/HomeMap/native/forest.geojson')
               for feature in read(path).get('features', [])]
    figures.append(frozenset(map(float, (read('cloud/public/trees3d/index.json').get('generic') or {}).get('span_m', ()))))
    for feature in features:
        properties = feature.get('properties') or {}
        ids.update(str(value) for value in (feature.get('id'), properties.get('source_id')) if value and re.search(r'\d', str(value)) and len(str(value)) >= 8)
        points.update(within_shift(*point) for point in positions(feature.get('geometry')))
        owner, name = properties.get('owner_of_record'), properties.get('neighbor_name')
        for value in (surname(owner) if isinstance(owner, str) else None, name):
            if isinstance(value, str) and normalise(value) in words:
                surnames.add(normalise(value))
        if isinstance(owner, str) and couple(owner):
            couples.add(couple(owner))
    for path in ('ios/HomeMap/native/fall_line.geojson', 'ios/HomeMap/native/tractor_trails.geojson'):
        for feature in read(path).get('features', []):
            points.update(within_shift(*point) for point in positions(feature.get('geometry')))
    stands = sum((feature.get('properties') or {}).get('mapped_acres') or 0 for feature in read('ios/HomeMap/native/forest.geojson').get('features', []))
    flown = ((config or {}).get('terrain') or {}).get('lidar_flown') or []
    return Details(tuple(sorted(ids)), frozenset(points), tuple({group for group in figures if len(group) >= 2}), frozenset(surnames),
                   frozenset(couples), frozenset(day[:4] for day in flown), fitted_numbers(read('data/style-overrides.json').get('mobile', {})),
                   tuple(size for size in (zone_acres(read('data/zones-seed.json'), lat), stands) if size))


def missing_sources(root):
    """The private files the terms come from that aren't there. Without them a pass would mean nothing, so --enforce and the
    export refuse to run."""
    root = Path(root)
    missing = [path for path in (PATHS_FILE, TERMS_FILE, WORDS_FILE, RELEASE_FILE, 'property.toml', 'ios/HomeMap/native/names.json') if not (root / path).is_file()]
    if not read_terms(root / TERMS_FILE) and TERMS_FILE not in missing:
        missing.append(f'any term in {TERMS_FILE}')
    current = root / 'data/map-current.json'
    core = f"data/map-versions/{json.loads(current.read_text())['revision']}/core.geojson" if current.is_file() else 'data/map-current.json'
    return missing + ([] if (root / core).is_file() else [core])


def read_property(root):
    path = Path(root) / 'property.toml'
    if not path.exists():
        return None
    import tomllib
    return tomllib.loads(path.read_text())


def engine_defaults(table):
    """The engine's own default strings for a property.toml table, which are public by definition."""
    import dataclasses
    sys.path.insert(0, str(Path(__file__).parent))
    import property_config
    return {f.default for f in dataclasses.fields(property_config.TABLES[table]) if isinstance(f.default, str)}


def property_terms(config):
    """Every [deploy] and [ios] value, matched exactly, except the public app name and the engine's own defaults."""
    terms = {}
    for table, category in (('deploy', 'deploy id'), ('ios', 'ios id')):
        public = engine_defaults(table)
        for value in (config or {}).get(table, {}).values():
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, str) and item.strip() and not PUBLIC_NAMES.fullmatch(item.strip()) and item.strip() not in public:
                    terms[item.strip()] = category
    return terms


def release_terms(root):
    """The App Store Connect IDs in release.json, matched exactly. Its other values there, such as a tester group's name, are words."""
    path = Path(root) / RELEASE_FILE
    values = json.loads(path.read_text()).get('asc', {}).values() if path.is_file() else ()
    return {value: 'app store id' for value in values if isinstance(value, str) and re.fullmatch(r'(?=.*\d)[\w-]{8,}', value)}


def place_terms(config, words=frozenset()):
    """What else property.toml says about where the land is: the places it names, and the surveys and tiles of its elevation data."""
    config = config or {}
    terrain, sources, features = (config.get(table) or {} for table in ('terrain', 'sources', 'features'))
    strings = lambda value: [value] if isinstance(value, str) else [item for item in value or () if isinstance(item, str)]
    days = [datetime.date.fromisoformat(day) for day in strings(terrain.get('lidar_flown'))]
    written = [f'{day:{month}} {day.day}{comma} {day.year}' for day in days for month in ('%B', '%b') for comma in (',', '')]
    written += [f'{days[0]:{month}} {days[0].day} to {days[-1]:{month}} {days[-1].day}' for month in ('%B', '%b') if days]
    survey = written + [item for key in ('dem_project', 'dem_tiles', 'lidar_collection', 'lidar_flown') for item in strings(terrain.get(key)) if item != 'auto']
    places = [*strings((config.get('property') or {}).get('name')), *strings(sources.get('main_stream')), *strings(sources.get('folders')),
              *(item for key in ('rock_markers', 'cascade', 'reference_trails', 'label_directions', 'eaves') for item in strings(features.get(key)))]
    return {**{normalise(item): 'elevation survey' for item in survey if item.strip()},
            **{normalise(item): 'place name' for item in places if item.strip() and not is_generic(item, words)}}


def catalog_terms(root):
    """The elevation projects and tiles The National Map lists for this land, used or not (reports/*catalog*.json): any of them says
    which state it's in. A title is "USGS one meter x1y2 <project>", and a download's address has Projects/<project>/."""
    names = set()
    for path in sorted((Path(root) / 'reports').glob('*catalog*.json')):
        text = path.read_text(encoding='utf-8', errors='ignore')
        for tile, project in re.findall(r'"USGS (?:one|1) meter (?:\d+ )?(x\d+y\d+) ([^"\\]+)"', text, re.IGNORECASE):
            names |= {tile, project}
        names |= set(re.findall(r'/Projects/([\w-]+)/', text))
    return {normalise(name): 'elevation survey' for name in names if name.strip()}


def projected_centres(centre, radius_km, local_crs=None):
    """The centre in the property's own projection and in Web Mercator, as (x, y, reach)."""
    from pyproj import Transformer
    lat, lon = centre
    found = []
    for crs in filter(None, (local_crs, 'EPSG:3857')):
        to = Transformer.from_crs('EPSG:4326', crs, always_xy=True)
        x, y = to.transform(lon, lat)
        # How far the radius reaches here, measured north, in the projection's own units.
        found.append((x, y, abs(to.transform(lon, lat + radius_km / 111.2)[1] - y)))
    return tuple(found)


def bbox_from_terrain(root):
    """scripts/terrain.py's BBOX, read without importing rasterio."""
    tree = ast.parse((Path(root) / 'scripts/terrain.py').read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(target, 'id', None) == 'BBOX' for target in node.targets):
            return tuple(ast.literal_eval(node.value))
    raise ValueError('scripts/terrain.py has no BBOX')


def property_centre(root, config=None):
    """(lat, lon) of the bbox centre: property.toml's [area] bbox, else terrain.py's BBOX."""
    bbox = ((config or {}).get('area') or {}).get('bbox') or bbox_from_terrain(root)
    west, south, east, north = bbox
    return ((south + north) / 2, (west + east) / 2)


def load_rules(root):
    root = Path(root)
    config = read_property(root)
    short = {}
    derived, notes = derived_terms(root, short)
    hand = read_terms(root / TERMS_FILE)
    notes.append(f'{TERMS_FILE} ({len(hand)} terms)' if hand else f'no {TERMS_FILE}')
    own, release = property_terms(config), release_terms(root)
    exact = {**short, **own, **release}
    notes.append(f'property.toml [deploy] and [ios] ({len(own)} values)' if config else 'no property.toml yet, so no [deploy] or [ios] values')
    notes.append(f'{RELEASE_FILE} ({len(release)} values)')
    places = {**catalog_terms(root), **place_terms(config, read_words(root))}
    notes.append(f'property.toml places, and elevation surveys there and in reports/ ({len(places)} values)')
    centre = property_centre(root, config)
    area = (config or {}).get('area') or {}
    notes.append('centre from property.toml [area] bbox' if config and (config.get('area') or {}).get('bbox')
                 else 'centre from scripts/terrain.py BBOX')
    return Rules({**places, **derived, **hand}, exact, centre, projected=projected_centres(centre, RADIUS_KM, area.get('local_crs')),
                 details=map_details(root, config, centre[0])), notes


# --- Matching ------------------------------------------------------------------------------------------------------------

#: What can stand between a name's words: "Marrow Lane" is also marrow-lane, marrow_lane, MarrowLane and marrow%20lane.
_JOIN = r'(?:[\s_+-]|%20)*'


def _parts(term):
    """A name's words. A number's hyphens stay: 07-123-01 is a parcel, and 0712301 is anything."""
    return [part for part in re.split(r'[\s_]+' if re.search(r'\d', term) else r'[\s_-]+', term) if part] or [term]


def _word(term):
    return _JOIN.join(re.escape(part) for part in _parts(term))


def _squash(term):
    return re.sub(r'[\s_+-]|%20', '', term)


# A word starts after a non-alphanumeric, or at a camelCase join; it ends the same way.
_START = r'(?:(?<![A-Za-z0-9])|(?<=[a-z0-9])(?=[A-Z]))'
_END = r'(?:(?![A-Za-z0-9])|(?<=[a-z])(?=[A-Z]))'
_patterns = {}


def term_pattern(terms, ignore_case):
    key = (frozenset(terms), ignore_case)
    if key not in _patterns:
        body = '|'.join(_word(term) for term in sorted(terms, key=len, reverse=True))
        _patterns[key] = re.compile(_START + (f'(?i:{body})' if ignore_case else f'(?:{body})') + _END)
    return _patterns[key]


def find_terms(text, terms, ignore_case=True):
    """(start, end, category) for each whole-word match. A substring check first keeps the big alternation small."""
    haystack = text.lower() if ignore_case else text
    present = {term: category for term, category in terms.items() if _parts(term)[0] in haystack}
    if not present:
        return []
    by_key = {_squash(term): category for term, category in present.items()}
    return [(match.start(), match.end(), by_key.get(_squash(match.group().lower() if ignore_case else match.group()), 'private term'))
            for match in term_pattern(present, ignore_case).finditer(text)]


def distance_km(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


def find_coordinates(text, centre, radius_km=RADIUS_KM):
    """Decimal pairs, either order, a short non-numeric gap apart, within the radius of the centre."""
    numbers = list(NUMBER.finditer(text))
    found, index = [], 0
    while index < len(numbers) - 1:
        a, b = numbers[index], numbers[index + 1]
        if PAIR_GAP.fullmatch(text[a.end():b.start()]):
            x, y = float(a.group()), float(b.group())
            near = any(abs(lat) <= 90 and abs(lon) <= 180 and distance_km((lat, lon), centre) <= radius_km
                       for lat, lon in ((x, y), (y, x)))
            if near:
                found.append((a.start(), b.end(), 'coordinate'))
                index += 2
                continue
        index += 1
    return found


def find_projected(text, centres):
    """Pairs of projected coordinates, either order, within reach of the centre."""
    numbers = list(METERS.finditer(text)) if centres else []
    found = []
    for a, b in zip(numbers, numbers[1:]):
        if PAIR_GAP.fullmatch(text[a.end():b.start()]):
            p, q = float(a.group()), float(b.group())
            if any(math.hypot(u - x, v - y) <= reach for x, y, reach in centres for u, v in ((p, q), (q, p))):
                found.append((a.start(), b.end(), 'coordinate'))
    return found


def find_tiles(text, centre, radius_km=RADIUS_KM):
    """Map tiles written z, x, y or z/x/y (or z/y/x) within the radius of the centre. Below zoom 9 a tile is wider than the radius."""
    lat, lon = centre
    found = []
    for match in ZXY.finditer(text):
        z, a, b = map(int, match.groups())
        if not 9 <= z <= 24:
            continue
        n = 2 ** z
        x, y = (lon + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
        reach = n * radius_km / (40075 * math.cos(math.radians(lat))) + 1
        if any(abs(u + .5 - x) <= reach and abs(v + .5 - y) <= reach for u, v in ((a, b), (b, a))):
            found.append((match.start(), match.end(), 'map tile'))
    return found


def latitude_figures(lat):
    """The numbers that only come out so at this latitude: its cosine, the metres in a degree of longitude, and the metres in a map
    pixel at the zooms maps are read at."""
    cos = math.cos(math.radians(lat))
    return [cos, 111320 * cos, *(40075016.686 * cos / (256 * 2 ** zoom) for zoom in range(10, 22))]


def find_latitude(text, lat):
    """Numbers of four digits or more that work out to this latitude."""
    targets, found = latitude_figures(lat), []
    for match in FIGURE.finditer(text):
        written = match.group().replace('_', '').replace(',', '')
        if len(written.replace('.', '').lstrip('0')) < 4:
            continue
        value = float(written)
        if any(abs(value / target - 1) <= LATITUDE_NEAR for target in targets):
            found.append((match.start(), match.end(), 'number from its latitude'))
    return found


def find_scale(text, lat):
    """A map scale rounded to as few as two digits that this latitude rounds to: too coarse to tell without the words beside it. One
    so round that many latitudes give it, such as 1 m, is left alone."""
    cos = math.cos(math.radians(lat))
    pixels, degrees, found = latitude_figures(lat)[2:], [111320 * cos / 10 ** step for step in range(6)], []
    for match in SCALE.finditer(text):
        written, targets = match[1] or match[3], pixels if match[2] or match[3] else degrees
        value, half = float(written), .5 / 10 ** len(written.partition('.')[2])
        if value and half / value <= .06 and any(abs(value - target) <= max(half, .01 * value) for target in targets):
            found.append((match.start(), match.end(), 'map scale from its latitude'))
    return found


def find_degrees(text, centre):
    """A latitude and longitude written with their names and too few digits for `find_coordinates`, within about a degree."""
    return [(match.start(), match.end(), 'coordinate') for match in DEGREES.finditer(text)
            if any(len(value.partition('.')[2]) < 2 for value in match.groups()) and all(abs(float(value) - middle) <= 1 for value, middle in zip(match.groups(), centre))]


def find_shifted(text, points):
    """Coordinates to six places or more whose digits after the hundredths are a real point's: the map's own, moved."""
    numbers, found = [match for match in NUMBER.finditer(text) if len(match.group().partition('.')[2]) >= 6] if points else [], []
    for a, b in zip(numbers, numbers[1:]):
        if PAIR_GAP.fullmatch(text[a.end():b.start()]):
            x, y = float(a.group()), float(b.group())
            if within_shift(x, y) in points or within_shift(y, x) in points:
                found.append((a.start(), b.end(), 'shifted coordinate'))
    return found


def find_figures(text, groups, reach=200):
    """Two or more of one record's numbers, close together."""
    at = defaultdict(list)
    wanted = frozenset().union(*groups) if groups else frozenset()
    for match in FIGURE.finditer(text):
        value = float(match.group().replace('_', '').replace(',', ''))
        if value in wanted:
            at[value].append(match)
    found = set()
    for group in groups:
        hits = sorted(((match, value) for value in group for match in at.get(value, ())), key=lambda hit: hit[0].start())
        for (a, one), (b, other) in zip(hits, hits[1:]):
            if one != other and b.start() - a.end() <= reach:
                found.add((a.start(), b.end(), 'figures from the map'))
    return sorted(found)


def find_size(text, details, reach=0.005):
    """A number fitted to the land, or its size beside the word acres."""
    found = [(match.start(), match.end(), 'number fitted to the land') for match in FIGURE.finditer(text)
             if '.' in match.group() and float(match.group().replace('_', '').replace(',', '')) in details.numbers]
    for match in ACRES.finditer(text):
        size = float((match.group(1) or match.group(2)).replace(',', ''))
        if any(abs(size / acres - 1) <= reach for acres in details.acres):
            found.append((match.start(), match.end(), 'size of the land'))
    return found


def find_feature_ids(text, ids):
    """The map's feature IDs, whole or cut short, as long as enough is left to tell one from another."""
    found = []
    for match in TOKEN.finditer(text) if ids else ():
        if len(match.group().rpartition('-')[2]) < 4:
            continue
        at = bisect.bisect_left(ids, match.group())
        if at < len(ids) and ids[at].startswith(match.group()):
            found.append((match.start(), match.end(), 'feature id'))
    return found


def find_people(path, text, details):
    """Neighbours whose names pass as everyday words: alone in quotes in a test, or two first names together."""
    found = []
    if details.surnames and 'test' in path.lower():
        names = '|'.join(re.escape(name.title()) + '|' + re.escape(name.upper()) for name in details.surnames)
        found += [(match.start(), match.end(), 'neighbor name') for match in re.finditer(rf'(?<=["\'`])(?:{names})(?=["\'`])', text)]
    if details.couples:
        found += [(match.start(), match.end(), 'neighbor name') for match in re.finditer(r'\b([A-Z][A-Za-z]{2,}) (?:and|AND|&) ([A-Z][A-Za-z]{2,})\b', text)
                  if tuple(sorted(name.lower()[:3] for name in match.groups())) in details.couples]
    return found


def find_lidar_years(text, years):
    """The year the land was surveyed, beside a word for the survey."""
    if not years:
        return []
    year, words = '|'.join(years), r'(?:lidar|terrain|canopy|elevation|ground|bare earth)'
    return [(match.start(), match.end(), 'elevation survey')
            for match in re.finditer(rf'(?<!\d)(?:{year})(?!\d)[ -]{{1,2}}{words}|{words}[ ,-]{{1,3}}(?:\w+[ -])?(?:{year})(?!\d)', text, re.IGNORECASE)]


def find_details(path, text, rules):
    """Everything about the place that a copy gives away without naming it."""
    if path.startswith(OTHER_PLACES):
        return find_feature_ids(text, rules.details.ids)
    found = [*find_feature_ids(text, rules.details.ids), *find_people(path, text, rules.details), *find_degrees(text, rules.centre),
             *find_shifted(text, rules.details.points), *find_size(text, rules.details), *find_lidar_years(text, rules.details.lidar_years)]
    if path.endswith(CODE):
        found += [*find_latitude(text, rules.centre[0]), *find_scale(text, rules.centre[0]), *find_figures(text, rules.details.figures)]
    return found


def email_allowed(address):
    local, _, domain = address.lower().rpartition('@')
    return (domain in EMAIL_ALLOWED_DOMAINS or domain.endswith(tuple('.' + allowed for allowed in EMAIL_ALLOWED_DOMAINS))
            or local == 'noreply' or 'noreply' in domain.split('.'))


def find_emails(text):
    return [(match.start(), match.end(), 'email') for match in EMAIL.finditer(text)
            if not match.group().lower().endswith(NOT_EMAIL_ENDINGS) and not email_allowed(match.group())]


#: The example packs hold public records (NWI and NHD features carry UUIDs of their own) and file checksums, which look like IDs
#: and are not Dan's. Names, coordinates, emails and the IDs in his config are still checked there.
PUBLIC_ID_PATHS = ('examples/sample-property/', 'examples/demo-property/')


def find_ids(text, shapes=True):
    """Identifiers in the text. `shapes` False leaves out the ones found by their shape alone (UUIDs and long hex strings)."""
    found = [(match.start(), match.end(), 'uuid') for match in UUID.finditer(text)
             if not MADE_UP_UUID.fullmatch(match.group()) and match.group().lower() not in ENGINE_IDS] if shapes else []
    found += [(match.start(), match.end(), 'hex id') for match in HEX.finditer(text) if not MADE_UP_HEX.fullmatch(match.group())] if shapes else []
    found += [(match.start(), match.end(), 'team id') for match in TEAM_TOKEN.finditer(text)
              if TEAM_WORD.search(text, max(0, match.start() - TEAM_REACH), match.end() + TEAM_REACH)]
    return found


def scan_text(path, text, rules):
    """Every finding in one file's text. Two rules matching the same span count once, the first rule's category winning."""
    text = PUBLIC_REPO.sub(lambda match: ' ' * len(match.group()), text)
    spans = [*find_terms(text, rules.terms), *find_terms(text, rules.exact, ignore_case=False),
             *find_emails(text), *find_ids(text, not path.startswith(PUBLIC_ID_PATHS)), *find_coordinates(text, rules.centre, rules.radius_km),
             *find_projected(text, rules.projected), *find_tiles(text, rules.centre, rules.radius_km),
             *find_details(path, text, rules)]
    starts = [0] + [match.end() for match in re.finditer('\n', text)]
    seen, findings = set(), []
    for start, end, category in spans:
        if (start, end) in seen:
            continue
        seen.add((start, end))
        findings.append(Finding(path, bisect.bisect_right(starts, start), category, text[start:end]))
    return sorted(findings, key=lambda finding: (finding.line, finding.category))


def is_binary(data):
    return b'\0' in data[:8192]


#: Files that hold other files or packed text, which a search of their bytes can't read. Nothing the engine needs is one.
ARCHIVES = (b'PK\x03\x04', b'%PDF', b'BZh', b'\xfd7zXZ', b'7z\xbc\xaf', b'\x28\xb5\x2f\xfd', b'SQLite format 3')
PRINTABLE = re.compile(rb'[\x20-\x7e]{4,}')


def image_notes(data):
    """(whether a picture says where it was taken, the text it carries). (False, "") for anything that isn't a picture."""
    from PIL import Image, UnidentifiedImageError
    try:
        with Image.open(io.BytesIO(data)) as image:
            exif = image.getexif()
            gps = image.format != 'TIFF' and bool(exif.get_ifd(0x8825))
            return gps, '\n'.join(str(value) for value in [*image.info.values(), *exif.values()] if isinstance(value, (str, bytes)))
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        return False, ''


def scan_binary(path, data, rules):
    """What a binary gives away: its size, where a photo was taken, and any private term or email in its readable parts."""
    findings = []
    if len(data) > BINARY_LIMIT and not path.startswith(BINARY_ALLOWED):
        findings.append(Finding(path, 0, 'binary over 1 MB', f'{len(data):,} bytes'))
    if data.startswith(ARCHIVES):
        findings.append(Finding(path, 0, 'archive it cannot read', 'zip, PDF, database or other packed file'))
    gps, notes = image_notes(data)
    if gps:
        findings.append(Finding(path, 0, 'photo location', 'GPS tags'))
    text = '\n'.join([*(run.decode() for run in PRINTABLE.findall(data)), notes])
    for start, end, category in {*find_terms(text, rules.terms), *find_terms(text, rules.exact, ignore_case=False), *find_emails(text)}:
        findings.append(Finding(path, 0, category, text[start:end]))
    return findings


def scan(root, files, rules):
    root = Path(root)
    findings = []
    for path in files:
        findings += [Finding(path, 0, f'{found.category} in the file name', found.value) for found in scan_text(path, path, rules)]
        if (root / path).is_symlink():
            findings.append(Finding(path, 0, 'link', os.readlink(root / path)))
            continue
        data = (root / path).read_bytes()
        if data.startswith(b'\x1f\x8b'):
            try:
                data = gzip.decompress(data)
            except (OSError, EOFError, zlib.error):
                findings.append(Finding(path, 0, 'archive it cannot read', 'gzip'))
                continue
        findings += scan_binary(path, data, rules) if is_binary(data) or data.startswith(ARCHIVES) else \
            scan_text(path, data.decode('utf-8', errors='replace'), rules)
    return findings


# --- Output --------------------------------------------------------------------------------------------------------------

def report_text(findings, files, notes, seconds, commit=None, today=None):
    """The baseline, in categories and line numbers only."""
    by_file = defaultdict(list)
    for finding in findings:
        by_file[finding.path].append(finding)
    categories = Counter(finding.category for finding in findings)
    files_by_category = defaultdict(set)
    for finding in findings:
        files_by_category[finding.category].add(finding.path)
    lines = [
        '# Privacy baseline',
        '',
        f'Written by `scripts/privacy_gate.py --report`{f" at {commit}" if commit else ""} on {today or datetime.date.today()}, '
        f'in {seconds:.1f} s. The quick pass and the export run `--enforce`, which fails on any finding.',
        '',
        f'**{len(findings)} findings in {len(by_file)} of {len(files)} exported files.** Categories only: the private values '
        'stay out of this report. Run `privacy_gate.py --show-values` in a terminal to see them.',
        '',
        'Terms from: ' + '; '.join(notes) + '.',
        '',
        '## By category',
        '',
        '| Category | Findings | Files |',
        '| --- | ---: | ---: |',
        *(f'| {category} | {count} | {len(files_by_category[category])} |' for category, count in categories.most_common()),
        '',
        '## By file',
        '',
        '| File | Findings | Categories | Lines |',
        '| --- | ---: | --- | --- |',
    ]
    for path, items in sorted(by_file.items(), key=lambda item: (-len(item[1]), item[0])):
        top = ', '.join(f'{category} {count}' for category, count in Counter(item.category for item in items).most_common(4))
        rows = sorted({item.line for item in items if item.line})
        shown = ', '.join(map(str, rows[:8])) + (f' and {len(rows) - 8} more' if len(rows) > 8 else '')
        lines.append(f'| `{path}` | {len(items)} | {top} | {shown or "whole file"} |')
    return '\n'.join(lines) + '\n'


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--report', action='store_true', help=f'write {REPORT}; never fails')
    parser.add_argument('--enforce', action='store_true', help='exit 1 on any finding')
    parser.add_argument('--tree', type=Path, help='scan every file in this folder instead of the allowlist')
    parser.add_argument('--out', type=Path, help=f'where --report writes (default {REPORT})')
    parser.add_argument('--show-values', action='store_true', help='print each finding with its value, for fixing')
    args = parser.parse_args(argv)
    root = Path(root)
    missing = missing_sources(root) if args.enforce else []
    if missing:
        print("Error: the private files the gate reads are missing, so it can't vouch for anything: " + ', '.join(missing), file=sys.stderr)
        return 2
    began = time.monotonic()
    rules, notes = load_rules(root)
    scanned_root = args.tree or root
    files = tree_files(args.tree) if args.tree else public_files(root)
    findings = scan(scanned_root, files, rules)
    seconds = time.monotonic() - began
    for finding in findings if args.show_values or args.enforce else []:
        value = f': {finding.value}' if args.show_values else ''
        print(f'{"FAIL " if args.enforce else ""}{finding.path}:{finding.line}: {finding.category}{value}', file=sys.stderr if args.enforce else sys.stdout)
    count_files = len({finding.path for finding in findings})
    print(f'{len(findings)} findings in {count_files} of {len(files)} files, in {seconds:.1f} s.')
    if args.report:
        out = args.out or root / REPORT
        commit = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=root, capture_output=True, text=True).stdout.strip()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report_text(findings, files, notes, seconds, commit or None))
        print(f'Wrote {os.path.relpath(out, Path.cwd()) if out.is_absolute() else out}.')
    return 1 if args.enforce and findings else 0


if __name__ == '__main__':
    sys.exit(main())
