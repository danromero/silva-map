"""Canopy height from the USGS 3DEP lidar point cloud: Treetops for every map, Tree height and Openings for phones, and the
3D view's canopy."""
import modules

NAME = 'canopy'
SUMMARY = 'Canopy height from the lidar point cloud: Treetops, Tree height, Openings'
REQUIRES = ('terrain',)
#: relief_canopy.py reads the package's elevation grid, so it builds after the package.
AFTER = ('package',)
#: The canopy raster canopy_height.py makes. Building never downloads: fetch does, when the raster is missing.
INPUTS = ('[terrain] canopy_file',)
WRAPS = ('canopy_height.py', 'canopy_trees.py', 'canopy_package.py', 'relief_canopy.py')
PACKAGE_FILES = ('treetops.png', 'tree-height-light.png', 'tree-height-dark.png', 'openings-light.png', 'openings-dark.png',
                 'canopy_height.bin', 'canopy_height.json')
#: The style's image sources for those files, left out with their layers when the module is off.
STYLE_SOURCES = ('treetops', 'tree-height', 'openings')
#: The lidar canopy's relief in gray: crowns, gaps, walls and skid roads. See canopy_package.py.
SWITCHES = [
    {'key': 'treetops', 'title': 'Treetops', 'group': 'Terrain', 'layers': ['treetops'], 'on': False, 'order': 30},
]


def PHONE_SWITCHES(ctx):
    """The canopy's other two treatments, on phones only, each after the switch named by `after`. `legend` is the key Layers
    shows under the switch while it's on."""
    import canopy_package
    legends = canopy_package.legends()
    return [
        {'after': 'treetops', 'key': 'treeHeight', 'title': 'Tree height', 'group': 'Terrain', 'layers': ['tree-height'], 'on': False,
         'legend': legends['treeHeight']},
        {'after': 'treeHeight', 'key': 'openings', 'title': 'Openings', 'group': 'Terrain', 'layers': ['openings'], 'on': False,
         'legend': legends['openings']},
    ]


def available(ctx):
    """Off where the DEM is the 1/3 arc-second fallback ("no 1 m lidar here"), or where doctor's search found no point cloud.
    Never searches: see usgs_3dep.lidar_missing."""
    import usgs_3dep
    return usgs_3dep.lidar_missing(ctx.cfg) or usgs_3dep.point_cloud_missing(ctx.cfg)


def fetch(ctx):
    """The point cloud's tiles over the terrain grid, then the canopy raster, then the treetops the scenery draws. A
    lidar_collection of "auto" is chosen by canopy_height.py download (usgs_3dep.choose_lidar_from), after the DEM."""
    modules.have(ctx, ctx.cfg.terrain.canopy_file, 'canopy_height.py download')
    reason = available(ctx)
    if reason:
        raise modules.Skip(reason)
    if not ctx.path(ctx.cfg.terrain.dem_file).exists():
        raise modules.Skip(f'needs the DEM, {ctx.cfg.terrain.dem_file}, which terrain fetches first')
    ctx.script('canopy_height.py', 'download')
    ctx.script('canopy_height.py', 'build')
    if ctx.on('stands'):
        ctx.script('canopy_trees.py')
    return f'built {ctx.cfg.terrain.canopy_file}'


def build(ctx):
    """The 3D view's canopy, over the package's elevation grid."""
    ctx.script('relief_canopy.py')
    return 'the 3D canopy (relief_canopy.py)'
