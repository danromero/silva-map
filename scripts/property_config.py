"""A property pack's settings, from its `property.toml`: the one place a property's name, area, sources, modules and
deploy and phone identifiers live. Every key has a generic default here; a pack's file sets only what differs.

    import property_config
    cfg = property_config.load()                 # the pack named by SILVA_PROPERTY, else this repository's root
    cfg.area.local_crs                           # 'EPSG:26915'
    cfg.path(cfg.paths.package)                  # a pack-relative path, resolved against cfg.pack_root
    cfg.modules.settings['equipment_slope']      # a [modules.<name>] table, as a plain dict, which its module validates

A script with argparse calls `add_argument(parser)` and then `from_args(args)`, which adds and reads `--property <dir>`.
`load()` never reads sys.argv. The keys and their defaults are documented in docs/engine/property-config.md, and listed
with every default in examples/property.example.toml.

`[area] bbox` is required: `build_property.py init` writes it from the owner's boundary. Identifiers in [deploy] and [ios] are not secrets; tokens never go in this file.
"""
from __future__ import annotations

import sys

if sys.version_info < (3, 11):
    raise SystemExit(f'property_config needs Python 3.11 or newer, for tomllib; this is Python {sys.version.split()[0]}.')

import argparse
from dataclasses import dataclass, field, fields, replace
from datetime import date
import math
import os
from pathlib import Path
import re
import tomllib

REPO_ROOT = Path(__file__).resolve().parents[1]
#: Where the engine's own files are (scripts/, styles/, the desktop map's code in review-map/): this repository. A pack's
#: files are under its own root (Config.pack_root), which for Dan's map is this same folder.
ENGINE_ROOT = REPO_ROOT
FILE_NAME = 'property.toml'
ENV = 'SILVA_PROPERTY'

#: The engine's modules, in the order the module table lists them (plans/open-source-plan.md, "Modules").
ENGINE_MODULES = ('boundary', 'trails', 'terrain', 'water', 'wetlands', 'roads_names', 'buildings', 'parcels', 'stone_walls',
                  'equipment_slope', 'fall_line', 'canopy', 'trees_3d', 'stands', 'illustrated', 'pdf', 'gpkg', 'standalone',
                  'package', 'hosted')
#: On unless a pack says otherwise. `canopy` and `trees_3d` still need lidar, and `hosted` needs [deploy]: the registry
#: skips a module whose inputs are absent, with its reason.
DEFAULT_MODULES = tuple(name for name in ENGINE_MODULES if name not in ('parcels', 'stone_walls', 'stands', 'illustrated'))
#: The national fetcher each [sources] key can name, besides "none" and "file:<path>".
FETCHERS = {'water': ('nhd',), 'wetlands': ('nwi',), 'stone_walls': (), 'roads': ('tiger',), 'names': ('gnis',),
            'buildings': ('microsoft',), 'parcels': ()}
UNITS = ('imperial', 'metric')
#: Where a print label is tried first, beside its point ([features] label_directions).
LABEL_DIRECTIONS = ('right', 'left', 'top', 'bottom', 'center')
IMAGERY = ('usgs', 'esri')


class ConfigError(ValueError):
    """A property.toml that can't be used. The message names the file and the key."""


def _kind(kind, **extra):
    return {'kind': kind, **extra}


@dataclass(frozen=True)
class Property:
    name: str = field(default='My Property', metadata=_kind('str'))
    #: File names, such as <slug>-trail-map.pdf. Empty means made from the name.
    slug: str = field(default='', metadata=_kind('str'))
    units: str = field(default='imperial', metadata=_kind('str'))


@dataclass(frozen=True)
class Area:
    #: West, south, east, north, in degrees. Required: `build_property.py init` writes the boundary's bounds plus 500 m.
    bbox: tuple[float, float, float, float] | None = field(default=None, metadata=_kind('bbox'))
    #: "auto" becomes the NAD83 UTM zone of the bbox centre, EPSG:269NN.
    local_crs: str = field(default='auto', metadata=_kind('str'))
    #: Empty means the bbox centre's latitude.
    center_lat: float | None = field(default=None, metadata=_kind('number?'))
    survey_crs: str = field(default='', metadata=_kind('str'))

    @property
    def utm_zone(self):
        """The UTM zone number of local_crs (NAD83 269NN or WGS84 326NN), else None."""
        match = re.fullmatch(r'EPSG:(?:269|326)(\d\d)', self.local_crs)
        return int(match[1]) if match and 1 <= int(match[1]) <= 60 else None


@dataclass(frozen=True)
class Paths:
    package: str = field(default='build/package', metadata=_kind('str'))
    pdf_dir: str = field(default='build/pdf', metadata=_kind('str'))
    gpkg: str = field(default='build/property.gpkg', metadata=_kind('str'))
    seed: str = field(default='sources/boundary/seed.geojson', metadata=_kind('str'))
    #: The hosted map's own copies of the 3D trees and the 3D canopy: `<hosted>/trees3d/` and `<hosted>/terrain/`.
    hosted: str = field(default='build/hosted', metadata=_kind('str'))
    #: The desktop map's own database, outside Git: notes, drafts and imports. Never change it once it holds data.
    database: str = field(default='data/.application/silva.sqlite3', metadata=_kind('str'))


@dataclass(frozen=True)
class Terrain:
    dem_file: str = field(default='data/terrain-1m.tif', metadata=_kind('str'))
    slope_file: str = field(default='data/slope-percent.tif', metadata=_kind('str'))
    dem_project: str = field(default='auto', metadata=_kind('str'))
    #: Empty means every tile covering the bbox.
    dem_tiles: tuple[str, ...] = field(default=(), metadata=_kind('strings'))
    lidar_collection: str = field(default='auto', metadata=_kind('str'))
    lidar_label: str = field(default='USGS lidar', metadata=_kind('str'))
    #: The first and last day the lidar was flown, as "YYYY-MM-DD". Empty means unknown: source notes then name no dates,
    #: and the lidar's working folders have no year in their names.
    lidar_flown: tuple[str, ...] = field(default=(), metadata=_kind('strings'))
    canopy_file: str = field(default='data/canopy-height-1m.tif', metadata=_kind('str'))
    #: Taller cells are birds or stray returns. 100 m clears the tallest US trees; a pack lowers it where trees are shorter.
    canopy_cap_m: float = field(default=100.0, metadata=_kind('number'))

    @property
    def lidar_year(self):
        """The year the lidar was flown, from lidar_flown, else None."""
        return int(self.lidar_flown[0][:4]) if self.lidar_flown else None

    @property
    def dem_year(self):
        """The year in dem_project's name, such as 2017 in "NC Phase5 2017", else None."""
        years = re.findall(r'(?<!\d)(?:19|20)\d\d(?!\d)', self.dem_project)
        return int(years[-1]) if years else None

    @property
    def lidar_source(self):
        """The tree height card's source line: "Lidar, spring 2019" when the lidar was flown within one season, "Lidar, 2019 to 2020"
        or "Lidar, 2019" when it wasn't, and lidar_label when the dates are unknown."""
        if not self.lidar_flown:
            return self.lidar_label
        first, last = (date.fromisoformat(day) for day in self.lidar_flown)
        season = lambda d: ('winter', 'spring', 'summer', 'fall')[d.month % 12 // 3]
        if first.year != last.year:
            return f'Lidar, {first.year} to {last.year}'
        # January and December are both winter, so one year's season also has to run without a break.
        same = season(first) == season(last) and last.month - first.month < 3
        return f'Lidar, {season(first)} {first.year}' if same else f'Lidar, {first.year}'

    def flown_text(self, short=False):
        """lidar_flown as words, "December 28, 2017 to January 9, 2018", or with `short` "Dec 28 2017 to Jan 9 2018"; empty if unknown."""
        if not self.lidar_flown:
            return ''
        first, last = (date.fromisoformat(day) for day in self.lidar_flown)
        month = '%b' if short else '%B'
        comma = '' if short else ','
        day = lambda d: f'{d.strftime(month)} {d.day}'
        if first.year == last.year:
            return f'{day(first)} to {day(last)}{comma} {last.year}'
        return f'{day(first)}{comma} {first.year} to {day(last)}{comma} {last.year}'


@dataclass(frozen=True)
class Sources:
    water: str = field(default='nhd', metadata=_kind('source'))
    wetlands: str = field(default='nwi', metadata=_kind('source'))
    stone_walls: str = field(default='none', metadata=_kind('source'))
    roads: str = field(default='tiger', metadata=_kind('source'))
    names: str = field(default='gnis', metadata=_kind('source'))
    buildings: str = field(default='microsoft', metadata=_kind('source'))
    parcels: str = field(default='none', metadata=_kind('source'))
    #: The stream whose name the map labels first. Empty means none.
    main_stream: str = field(default='', metadata=_kind('str'))
    #: More folders in sources/ whose files a new revision's manifest lists, beside the engine's own.
    folders: tuple[str, ...] = field(default=(), metadata=_kind('strings'))


@dataclass(frozen=True)
class Credits:
    lines: tuple[str, ...] = field(default=('USGS 3DEP',), metadata=_kind('strings'))
    pdf_footer: str = field(default='Tax parcels', metadata=_kind('str'))


@dataclass(frozen=True)
class Features:
    #: Buildings drawn in 3D with walls: name to eave height in metres.
    eaves: dict[str, float] = field(default_factory=dict, metadata=_kind('heights'))
    rock_markers: tuple[str, ...] = field(default=(), metadata=_kind('strings'))
    #: Reference layers the PDF draws as dashed lines, each named in the key by its own feature's name.
    reference_trails: tuple[str, ...] = field(default=(), metadata=_kind('strings'))
    #: Where the PDF tries a place's label first, by name; a feature's own label_direction wins. Unlisted names try right.
    label_directions: dict[str, str] = field(default_factory=dict, metadata=_kind('directions'))
    #: The stream crossing with a cascade below it, which the painted base map draws. Empty means none.
    cascade: str = field(default='', metadata=_kind('str'))
    notes: str = field(default='data/feature-notes.json', metadata=_kind('str'))


@dataclass(frozen=True)
class Modules:
    enabled: tuple[str, ...] = field(default=DEFAULT_MODULES, metadata=_kind('strings'))
    #: Each [modules.<name>] table, as a plain dict, for its module to validate.
    settings: dict[str, dict] = field(default_factory=dict, metadata=_kind('settings'))


@dataclass(frozen=True)
class Illustrated:
    profile_id: str = field(default='illustrated', metadata=_kind('str'))


@dataclass(frozen=True)
class Brand:
    app_name: str = field(default='Silva', metadata=_kind('str'))
    color: str = field(default='#004225', metadata=_kind('str'))
    #: An SVG in the pack. Empty means the engine's own mark.
    icon: str = field(default='', metadata=_kind('str'))


@dataclass(frozen=True)
class Basemaps:
    imagery: str = field(default='usgs', metadata=_kind('str'))


@dataclass(frozen=True)
class Deploy:
    worker: str = field(default='silva', metadata=_kind('str'))
    d1_name: str = field(default='silva', metadata=_kind('str'))
    d1_id: str = field(default='', metadata=_kind('str'))
    r2_bucket: str = field(default='silva-files', metadata=_kind('str'))
    account_id: str = field(default='', metadata=_kind('str'))
    home_host: str = field(default='', metadata=_kind('str'))
    map_host: str = field(default='', metadata=_kind('str'))
    check_host: str = field(default='', metadata=_kind('str'))
    access_team: str = field(default='', metadata=_kind('str'))
    access_aud: str = field(default='', metadata=_kind('str'))
    access_retired_issuer: str = field(default='', metadata=_kind('str'))
    #: The day the former team name stops being accepted, as "YYYY-MM-DD". Empty means it already isn't.
    access_retired_until: str = field(default='', metadata=_kind('str'))
    #: The addresses that may edit the map, zones and trails on the hosted map. Empty means nobody can.
    editors: tuple[str, ...] = field(default=(), metadata=_kind('strings'))
    github_repo: str = field(default='', metadata=_kind('str'))
    user_agent: str = field(default='silva-map', metadata=_kind('str'))
    keychain_deploy: str = field(default='silva-cloudflare-deploy', metadata=_kind('str'))
    keychain_desktop: str = field(default='silva-cloud-desktop', metadata=_kind('str'))
    backup_dir: str = field(default='~/Silva Backups', metadata=_kind('str'))
    launchd_prefix: str = field(default='', metadata=_kind('str'))

    @property
    def is_set(self):
        """Whether this pack is hosted: the `hosted` module is on only then."""
        return bool(self.map_host)


@dataclass(frozen=True)
class Ios:
    team_id: str = field(default='', metadata=_kind('str'))
    bundle_id: str = field(default='', metadata=_kind('str'))
    app_name: str = field(default='Silva', metadata=_kind('str'))
    #: Empty means app_name plus " Dev".
    dev_name: str = field(default='', metadata=_kind('str'))
    url_scheme: str = field(default='silva', metadata=_kind('str'))
    #: The folder the app keeps hikes and waypoints in. Never change it once a phone has data.
    data_folder: str = field(default='Silva', metadata=_kind('str'))
    #: A name found only on your own map. testflight.sh stops an upload whose archive contains it.
    private_name: str = field(default='', metadata=_kind('str'))


TABLES = {'property': Property, 'area': Area, 'paths': Paths, 'terrain': Terrain, 'sources': Sources, 'credits': Credits,
          'features': Features, 'modules': Modules, 'illustrated': Illustrated, 'brand': Brand, 'basemaps': Basemaps,
          'deploy': Deploy, 'ios': Ios}


@dataclass(frozen=True)
class Config:
    property: Property
    area: Area
    paths: Paths
    terrain: Terrain
    sources: Sources
    credits: Credits
    features: Features
    modules: Modules
    illustrated: Illustrated
    brand: Brand
    basemaps: Basemaps
    deploy: Deploy
    ios: Ios
    pack_root: Path
    file: Path

    def path(self, relative):
        """A pack-relative path from the config, as an absolute Path."""
        return self.pack_root / relative

    def source_folder(self, key):
        """Where a fetcher writes this source: <pack>/sources/<key>/ (scripts/fetchers.py)."""
        return self.pack_root / 'sources' / key

    def source_file(self, key):
        """The file a source reads: a `file:` source's file; for a fetcher's name, the newest file it fetched into
        source_folder(key), else None until one is fetched; None for "none"."""
        value = getattr(self.sources, key)
        if value.startswith('file:'):
            return self.pack_root / value[len('file:'):]
        if value == 'none':
            return None
        return newest_fetched(self.source_folder(key))


#: A fetched source's file name, the day it was fetched: sources/<key>/<YYYY-MM-DD>.geojson.
FETCHED_NAME = re.compile(r'\d{4}-\d\d-\d\d\.geojson')


def newest_fetched(folder):
    """The newest fetched file in a folder, by its date name, else None."""
    folder = Path(folder)
    if not folder.is_dir():
        return None
    found = sorted(path for path in folder.glob('*.geojson') if FETCHED_NAME.fullmatch(path.name))
    return found[-1] if found else None


def pack_root(pack=None):
    """The pack folder: `pack`, else SILVA_PROPERTY, else this repository's root."""
    chosen = pack if pack is not None else os.environ.get(ENV) or REPO_ROOT
    return Path(chosen).expanduser().resolve()


def add_argument(parser: argparse.ArgumentParser):
    parser.add_argument('--property', metavar='DIR', default=None,
                        help=f'The property pack folder holding {FILE_NAME}. Default: ${ENV}, else this repository.')
    return parser


def from_args(args):
    return load(getattr(args, 'property', None))


def utm_crs(bbox):
    """The NAD83 UTM CRS of the bbox centre, EPSG:269NN, for zones 1 to 23 north of the equator."""
    west, south, east, north = bbox
    lon, lat = (west + east) / 2, (south + north) / 2
    zone = math.floor((lon + 180) / 6) + 1
    if lat < 0 or not 1 <= zone <= 23:
        raise ConfigError(f'local_crs "auto" covers NAD83 UTM zones 1 to 23 north of the equator; bbox {list(bbox)} is in '
                          f'zone {zone} {"south" if lat < 0 else "north"}. Set [area] local_crs to an EPSG code.')
    return f'EPSG:{26900 + zone}'


def slugify(name):
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or 'property'


def load(pack=None):
    """The pack's settings as nested frozen dataclasses, with defaults filled and checked."""
    root = pack_root(pack)
    path = root / FILE_NAME
    if not path.is_file():
        raise ConfigError(f'No {FILE_NAME} in {root}. Pass --property <dir> or set {ENV}.')
    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f'{path}: {error}') from None
    for name, value in data.items():
        if name not in TABLES:
            raise ConfigError(f'{path}: unknown key "{name}". Tables are {", ".join(f"[{t}]" for t in TABLES)}.')
        if not isinstance(value, dict):
            raise ConfigError(f'{path}: "{name}" must be a table, [{name}].')
    tables = {name: _table(path, root, name, cls, data.get(name, {})) for name, cls in TABLES.items()}
    tables = _derive(path, tables)
    return Config(**tables, pack_root=root, file=path)


def _table(path, root, name, cls, raw):
    known = {f.name: f for f in fields(cls)}
    values = {}
    if name == 'modules':
        settings = {key: value for key, value in raw.items() if isinstance(value, dict)}
        raw = {key: value for key, value in raw.items() if key not in settings}
        values['settings'] = settings
    for key, value in raw.items():
        if key not in known or known[key].metadata['kind'] == 'settings':
            raise ConfigError(f'{path}: unknown key "{key}" in [{name}]. Keys are {", ".join(k for k in known if k != "settings")}.')
        values[key] = _value(path, root, f'[{name}] {key}', known[key].metadata['kind'], value, key)
    return cls(**values)


def _value(path, root, label, kind, value, key):
    def fail(expected):
        raise ConfigError(f'{path}: {label} must be {expected}, not {value!r}.')

    def number(item):
        return isinstance(item, (int, float)) and not isinstance(item, bool) and math.isfinite(item)

    if kind == 'str':
        return value if isinstance(value, str) else fail('a string')
    if kind in ('number', 'number?'):
        return float(value) if number(value) else fail('a number')
    if kind == 'strings':
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            fail('a list of strings')
        return tuple(value)
    if kind == 'heights':
        if not isinstance(value, dict) or not all(number(item) for item in value.values()):
            fail('a table of names to heights in metres')
        return {name: float(height) for name, height in value.items()}
    if kind == 'directions':
        if not isinstance(value, dict) or not all(item in LABEL_DIRECTIONS for item in value.values()):
            fail(f'a table of names to {", ".join(repr(d) for d in LABEL_DIRECTIONS)}')
        return dict(value)
    if kind == 'bbox':
        if not isinstance(value, list) or len(value) != 4 or not all(number(item) for item in value):
            fail('[west, south, east, north] in degrees')
        west, south, east, north = map(float, value)
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            fail('[west, south, east, north] in degrees, west below east and south below north')
        return (west, south, east, north)
    if kind == 'source':
        if not isinstance(value, str):
            fail('"none", "file:<path>" or a fetcher name')
        if value.startswith('file:'):
            target = value[len('file:'):]
            if not target or not (root / target).exists():
                raise ConfigError(f'{path}: {label} names {value!r}, and {root / target} does not exist.')
            return value
        allowed = ('none', *FETCHERS[key])
        if value not in allowed:
            fail(' or '.join(f'"{item}"' for item in (*allowed, 'file:<path>')))
        return value
    raise AssertionError(kind)


def _derive(path, tables):
    """Fill the defaults made from other values, and check the values that have a fixed set."""
    def fail(message):
        raise ConfigError(f'{path}: {message}')

    prop, area, ios = tables['property'], tables['area'], tables['ios']
    if prop.units not in UNITS:
        fail(f'[property] units must be {" or ".join(UNITS)}, not {prop.units!r}.')
    slug = prop.slug or slugify(prop.name)
    if not re.fullmatch(r'[a-z0-9]+(-[a-z0-9]+)*', slug):
        fail(f'[property] slug must be lower-case letters, digits and hyphens, not {slug!r}.')
    tables['property'] = replace(prop, slug=slug)

    if area.bbox is None:
        fail('[area] bbox is required: [west, south, east, north] in degrees. `build_property.py init` writes it from the '
             'owner\'s boundary.')
    local_crs = utm_crs(area.bbox) if area.local_crs == 'auto' else area.local_crs
    for label, crs, expected in (('local_crs', local_crs, '"EPSG:<code>" or "auto"'), ('survey_crs', area.survey_crs, '"EPSG:<code>"')):
        if crs and not re.fullmatch(r'EPSG:\d+', crs):
            fail(f'[area] {label} must be {expected}, not {crs!r}.')
    center_lat = area.center_lat if area.center_lat is not None else (area.bbox[1] + area.bbox[3]) / 2
    tables['area'] = replace(area, local_crs=local_crs, center_lat=center_lat)

    flown = tables['terrain'].lidar_flown
    try:
        days = [date.fromisoformat(day) for day in flown if re.fullmatch(r'\d{4}-\d\d-\d\d', day)]
    except ValueError:
        days = []
    if flown and (len(flown) != 2 or len(days) != 2 or days[0] > days[1]):
        fail(f'[terrain] lidar_flown must be ["YYYY-MM-DD", "YYYY-MM-DD"], the first and last day flown, or [], not {list(flown)!r}.')
    if not re.fullmatch(r'#[0-9a-fA-F]{6}', tables['brand'].color):
        fail(f'[brand] color must be "#rrggbb", not {tables["brand"].color!r}.')
    if tables['basemaps'].imagery not in IMAGERY:
        fail(f'[basemaps] imagery must be {" or ".join(IMAGERY)}, not {tables["basemaps"].imagery!r}.')
    enabled = tables['modules'].enabled
    if len(set(enabled)) != len(enabled):
        fail(f'[modules] enabled names a module twice: {sorted({m for m in enabled if enabled.count(m) > 1})}.')
    if not ios.dev_name:
        tables['ios'] = replace(ios, dev_name=f'{ios.app_name} Dev')
    return tables


if __name__ == '__main__':
    parser = add_argument(argparse.ArgumentParser(description='Print a property pack\'s settings.'))
    cfg = from_args(parser.parse_args())
    for name in TABLES:
        print(f'[{name}]', getattr(cfg, name))
