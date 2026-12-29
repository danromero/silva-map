"""Streams and brooks from the USGS National Hydrography Dataset, with the pack's own corrections."""
import modules

NAME = 'water'
SUMMARY = 'Streams from USGS NHD flowlines'
REQUIRES = ()
#: What fetch_reference.py writes from NHD, with data/hydro-corrections.geojson applied: the package, the GeoPackage and the
#: PDF all read these.
INPUTS = ('data/hydro-reference.geojson', 'review-map/hydro.js')
WRAPS = ('fetch_reference.py (NHD)',)
NOTE = 'drawn by package, gpkg and pdf; nothing of its own to build'
#: Written empty when water is off, so the style's source still loads.
PACKAGE_FILES = ()
SWITCHES = [
    {'key': 'water', 'title': 'Water', 'group': 'Details', 'layers': ['water'], 'on': True, 'order': 100},
]


def ready(ctx):
    source = ctx.cfg.sources.water
    if source == 'none':
        return '[sources] water is "none"'
    return None


def fetch(ctx):
    source = ctx.cfg.sources.water
    if source == 'none':
        raise modules.Skip('[sources] water is "none"')
    if source.startswith('file:'):
        raise modules.Skip(f'file: source ({source[5:]}); the scripts read data/hydro-reference.geojson, and reading a file '
                           'source comes with the open-source plan\'s step 10')
    modules.have(ctx, 'data/hydro-reference.geojson', 'fetch_reference.py')
    ctx.script('fetch_reference.py')
    return 'NHD flowlines into data/hydro-reference.geojson'
