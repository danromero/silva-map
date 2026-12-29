"""Terrain from the USGS 3DEP 1 m bare-earth DEM, or the 1/3 arc-second one where no 1 m covers the bbox: the painted ground,
Hillshade, Slope and contours."""
import modules

NAME = 'terrain'
SUMMARY = 'The 1 m bare-earth DEM: painted ground, Hillshade, Slope and contours'
REQUIRES = ()
#: terrain.py's outputs: the DEM it clips, and the display images and inventory it draws from it.
INPUTS = ('[terrain] dem_file', 'reports/terrain-inventory.json', 'review-map/hillshade.png', 'review-map/slope.png')
WRAPS = ('usgs_3dep.py', 'fetch_reference.py', 'terrain.py', 'terrain_views.py', 'package_gis.py (contours)')
PACKAGE_FILES = ('hillshade.png', 'slope.png', 'contours.geojson', 'elevation.bin', 'elevation.json')
SWITCHES = [
    {'key': 'hillshade', 'title': 'Hillshade', 'group': 'Terrain', 'layers': ['hillshade'], 'on': False, 'order': 10},
    {'key': 'slope', 'title': 'Slope', 'group': 'Terrain', 'layers': ['slope'], 'on': False, 'order': 20},
    {'key': 'contours', 'title': 'Contours', 'group': 'Details', 'layers': ['contours-index', 'contours-detail'], 'on': True, 'order': 110},
]


def fetch(ctx):
    """The DEM's tiles by range reads (terrain.py). A pinned project reads the TNM catalog fetch_reference.py saves; "auto"
    searches by the bbox and records its choice and coverage in reports/terrain-inventory.json (usgs_3dep.py)."""
    modules.have(ctx, ctx.cfg.terrain.dem_file, 'terrain.py')
    auto = ctx.cfg.terrain.dem_project == 'auto'
    if not auto and not ctx.path('reports/dem_products-catalog.json').exists():
        ctx.script('fetch_reference.py')
    ctx.script('terrain.py')
    if auto:
        import usgs_3dep
        chosen = usgs_3dep.recorded(ctx.cfg) or {}
        return (f'clipped {ctx.cfg.terrain.dem_file} from {chosen.get("project")}, tiles {", ".join(chosen.get("tiles", []))}, '
                f'covering {chosen.get("coverage", 0):.1%} of the bbox')
    return f'clipped {ctx.cfg.terrain.dem_file}'


def build(ctx):
    """The 10-foot contours, made again only when they no longer reach the DEM's edges (package_gis.py --contours)."""
    ctx.script('package_gis.py', '--contours')
    return 'contours (data/contours-10ft.geojson, review-map/contours.js)'
