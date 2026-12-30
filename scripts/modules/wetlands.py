"""Wetlands: the USFWS National Wetlands Inventory, fetched by the bbox ("nwi"), or the pack's own file."""
from modules import _sources

NAME = 'wetlands'
SUMMARY = 'Wetlands from the National Wetlands Inventory'
REQUIRES = ()
#: A `file:`, or the newest NWI fetch in sources/wetlands/.
INPUTS = ('[sources] wetlands',)
NOTE = 'drawn once added to the map: build_property.py add-layer --kind wetlands'


def fetch(ctx):
    """NWI polygons touching the bbox, by ArcGIS REST envelope query (scripts/fetchers.py), when [sources] wetlands is "nwi"."""
    return _sources.fetch(ctx, 'wetlands')
