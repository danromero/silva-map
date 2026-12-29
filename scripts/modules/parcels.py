"""Tax parcels: the county's export, for neighbors' names, owners and lines. File only: there is no free national source."""
from modules import _sources

NAME = 'parcels'
SUMMARY = "The county's tax parcels: neighbors' names and lines"
REQUIRES = ()
INPUTS = ('[sources] parcels',)
NOTE = 'imported into map revisions as neighbor parcels; drawn by package'
#: parcels.geojson is written empty when parcels is off, so the hosted map's neighbor cards find no one.
PACKAGE_FILES = ()


def fetch(ctx):
    _sources.fetch(ctx, 'parcels')
