"""The GeoPackage: the reviewed map and its 10-foot contours, for any GIS."""
NAME = 'gpkg'
SUMMARY = 'A GeoPackage of the reviewed map and contours'
REQUIRES = ('trails', 'terrain')
INPUTS = ('data/map-current.json', '[terrain] dem_file')
WRAPS = ('package_gis.py',)


def build(ctx):
    """The second of rebuild_map.py's chain. It makes the contours too, when they don't reach the terrain's edges."""
    ctx.script('package_gis.py')
    return f'{ctx.cfg.paths.gpkg} and the contours'
