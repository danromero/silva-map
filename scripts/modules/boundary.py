"""The owner's land: the owned parcels from the published revision, drawn as one outline."""
NAME = 'boundary'
SUMMARY = "The owner's parcels, drawn as one outline"
REQUIRES = ()
#: The published revision, which holds the owned parcels. `build_property.py init` makes the first.
INPUTS = ('data/map-current.json',)
WRAPS = ('owner_outline.py',)
NOTE = 'drawn by package, pdf and illustrated (owner_outline.py); nothing of its own to build'
FETCH_NOTE = 'no fetcher: the boundary is the seed the first revision starts from'
PACKAGE_FILES = ('boundary.geojson',)
