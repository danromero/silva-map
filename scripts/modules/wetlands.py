"""Wetlands: the USFWS National Wetlands Inventory, fetched by the bbox ("nwi"), or the pack's own file."""
from modules import _sources

NAME = 'wetlands'
SUMMARY = 'Wetlands from the National Wetlands Inventory'
REQUIRES = ()
#: A `file:`, or the newest NWI fetch in sources/wetlands/.
INPUTS = ('[sources] wetlands',)
NOTE = 'imported into map revisions as a reference layer; the package leaves them out for now (build_ios_map.LEAVES_OUT)'


def fetch(ctx):
    """NWI polygons touching the bbox, by ArcGIS REST envelope query (scripts/fetchers.py), when [sources] wetlands is "nwi"."""
    return _sources.fetch(ctx, 'wetlands')
