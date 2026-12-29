"""The hosted map's and phone's 3D trees and buildings: a tree at each lidar treetop and a building on each mapped footprint, and
where a drone survey measured them ([modules.trees_3d] grids), its crowns and walls instead."""
import modules

NAME = 'trees_3d'
SUMMARY = '3D trees and buildings'
REQUIRES = ('canopy',)
#: trees_3d.py reads the package's buildings, and its files are then copied into the package.
AFTER = ('package',)
def INPUTS(ctx):
    """The lidar's canopy, which is all the trees need. For a surveyed property, instead, the trees' files in the hosted map's
    copy ([paths] hosted), which the package copies in: trees_3d.py makes those by hand, from a survey's cloud outside Git."""
    if not ctx.settings.get('grids'):
        return ('[terrain] dem_file', '[terrain] canopy_file')
    return (f'{ctx.cfg.paths.hosted}/trees3d/index.json',)
WRAPS = ('trees_3d.py',)
def ON_REQUEST(ctx):
    """A survey's trees are made by hand; the lidar's own with every build."""
    return bool(ctx.settings.get('grids'))
PACKAGE_FILES = ('trees3d-index.json', 'trees3d-measured.bin', 'trees3d-templates.bin', 'trees3d-generic.bin', 'trees3d-roofs.bin')


#: Its [modules.trees_3d] keys: the measured treetops file, the survey cloud's grids folder (outside Git), its measured canopy
#: grid, and the credit index.json names.
KEYS = ('measured', 'grids', 'canopy', 'source')


def check_settings(table):
    from property_config import ConfigError
    unknown = sorted(set(table) - set(KEYS))
    if unknown:
        raise ConfigError(f'[modules.trees_3d] has unknown keys {unknown}. Keys are {", ".join(KEYS)}.')
    wrong = [key for key in KEYS if key in table and not isinstance(table[key], str)]
    if wrong:
        raise ConfigError(f'[modules.trees_3d] {wrong[0]} must be a string, not {table[wrong[0]]!r}.')


def ready(ctx):
    for key in ('measured', 'canopy'):
        value = ctx.settings.get(key)
        if value and not ctx.path(value).exists():
            return f'missing {value} ([modules.trees_3d] {key})'
    return None


def build(ctx):
    """trees_3d.py, then the trees' copies in the package."""
    import trees_3d
    modules.same_pack(ctx.cfg, 'trees_3d')
    if trees_3d.SURVEYED and not trees_3d.GRIDS.is_dir():
        raise modules.Skip(f"needs the survey cloud's grids in {trees_3d.GRIDS_PATH}/, outside Git; the committed trees stand")
    ctx.script('trees_3d.py')
    ctx.script('build_ios_map.py', '--trees3d')
    return 'the 3D trees, and their copies in the package'
