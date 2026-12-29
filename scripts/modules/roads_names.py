"""Roads and the names of nearby places: hills, streams and roads, from TIGER and GNIS or the pack's own files."""
from modules import _sources

NAME = 'roads_names'
SUMMARY = 'Roads and nearby place names'
REQUIRES = ()
#: Each a `file:`, or the newest fetch in sources/roads/ (TIGER) and sources/names/ (GNIS). map_place_names.py reads either.
INPUTS = ('[sources] roads', '[sources] names')
WRAPS = ('map_place_names.py',)
NOTE = 'placed by package (map_place_names.py); nothing of its own to build'
PACKAGE_FILES = ('names.json', 'roads.geojson')
#: Placed by the label planner, so the apps draw them.
SWITCHES = [
    {'key': 'names', 'title': 'Place names', 'group': 'Details', 'on': True, 'order': 80},
]


def fetch(ctx):
    """TIGERweb roads ("tiger") and GNIS names ("gnis") touching the bbox (scripts/fetchers.py), for each key that names them."""
    return _sources.fetch(ctx, 'roads', 'names')
