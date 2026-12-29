"""Equipment slopes: how steep the owner's ground is for a machine, tier by tier, with a check at any spot."""
NAME = 'equipment_slope'
SUMMARY = 'Slope tiers for a tractor or mower, checked at a spot'
REQUIRES = ('terrain', 'boundary')
INPUTS = ('[terrain] dem_file',)
WRAPS = ('tractor_slope.py',)
NOTE = 'drawn by package (tractor_slope.from_dem); nothing of its own to build'
PACKAGE_FILES = ('tractor_slope.json', 'tractor_slope.bin', 'tractor_slope.png')


def available(ctx):
    """Off where the DEM is the 1/3 arc-second fallback: its 10 m cells smooth away the slopes a machine meets."""
    import usgs_3dep
    return usgs_3dep.lidar_missing(ctx.cfg)


def check_settings(table):
    """[modules.equipment_slope]: label, machine and tiers, checked by tractor_slope.settings."""
    import tractor_slope
    return tractor_slope.settings(table)


def SWITCHES(ctx):
    """Drawn by each app's own code, since it checks the ground. Its title is [modules.equipment_slope] label."""
    label = check_settings(ctx.settings)[0]
    return [{'key': 'tractor', 'title': label, 'group': 'Terrain', 'on': False, 'order': 40}]
