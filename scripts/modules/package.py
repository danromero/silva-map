"""The map package the hosted map and the phone draw: geography, styles for each theme and season, label inputs, and each
on module's files, and the layers added from files (map_layers.py), each with its own switch."""
import map_layers

NAME = 'package'
SUMMARY = 'The map package the hosted map and the phone read'
REQUIRES = ('boundary', 'trails', 'terrain')
#: In rebuild_map.py's order: after the GeoPackage.
AFTER = ('gpkg',)
INPUTS = ('data/map-current.json',)
WRAPS = ('build_ios_map.py',)
PACKAGE_FILES = ('revision.txt', 'woodland.png', 'woodland-dark.png', 'layout.json', 'style-light.json', 'style-dark.json',
                 'fields.geojson', 'structures.geojson', 'site.geojson', 'landmarks.geojson', 'water.geojson',
                 'stone_walls.geojson', 'parcels.geojson', 'forest.geojson')


def SWITCHES(ctx):
    return map_layers.switches(map_layers.published(ctx.cfg))


def build(ctx):
    ctx.script('build_ios_map.py')
    return f'{ctx.cfg.paths.package}'
