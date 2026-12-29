"""Trails, with reviewed revisions: the published revision's maintained trails, and the desktop review map's files."""
import modules

NAME = 'trails'
SUMMARY = 'Trails in reviewed revisions, with distances, labels and GPX/KML imports'
REQUIRES = ('boundary',)
INPUTS = ('data/map-current.json',)
WRAPS = ('map_versions.py', 'smooth_trails.py', 'segment_distances.py', 'label_layout.py', 'trail_import.py',
         'import_publication.py', 'build_web_style.py')
FETCH_NOTE = 'no fetcher: trails come from the seed and GPX/KML imports'
PACKAGE_FILES = ('trails.geojson', 'potential.geojson', 'crossings.geojson')
#: Potential trails are drawn by each app's own code, since they bring the tractor study's crossing; distances are placed
#: by the label planner.
SWITCHES = [
    {'key': 'potential', 'title': 'Potential trails', 'group': 'Plans', 'on': False, 'order': 70},
    {'key': 'distances', 'title': 'Distances', 'group': 'Details', 'on': True, 'order': 90},
]


def build(ctx):
    """The first of rebuild_map.py's chain: the published revision's files for the desktop review map, then its style."""
    from map_versions import materialize
    from build_web_style import build as build_web_style
    modules.same_pack(ctx.cfg, 'map_versions')
    modules.same_pack(ctx.cfg, 'build_web_style')
    manifest = materialize()
    build_web_style()
    return f"materialized {manifest['revision']} and the desktop map's style"
