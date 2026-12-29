"""Stone walls: a state's mapped walls, from the pack's own file. File only."""
from modules import _sources

NAME = 'stone_walls'
SUMMARY = 'Stone walls from a state file'
REQUIRES = ()
INPUTS = ('[sources] stone_walls',)
NOTE = 'imported into map revisions as a reference layer; drawn by package'
#: stone_walls.geojson is written empty when stone_walls is off, so the style's source still loads.
PACKAGE_FILES = ()
SWITCHES = [
    {'key': 'walls', 'title': 'Stone walls', 'group': 'Details', 'layers': ['stone-walls'], 'on': True, 'order': 120},
]


def fetch(ctx):
    _sources.fetch(ctx, 'stone_walls')
