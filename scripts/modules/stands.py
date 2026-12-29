"""Forest stands, from a forest plan's stands file, and the enchanted base map painted from them: ground, ink trees by
species, and the seasons.

The stands in a map revision are its reference features on the `forest` layer (`is_stand`). Their plan's own record of each,
with cover, size class and species, is [modules.stands] plan (`plan_file`), which the canopy, 3D tree and survey scripts read.
[modules.stands] source (`source`) is the plan's credit, which the stand card shows. The base map's few small true things
stand in the stands `scene_stands` names.
"""
from property_config import ConfigError

NAME = 'stands'
SUMMARY = "A forest plan's stands, and the enchanted base map painted from them"
#: The scenery paints from the canopy and its treetops.
REQUIRES = ('trails', 'canopy')
INPUTS = ('[modules.stands] plan',)
WRAPS = ('scenery.py',)
NOTE = 'drawn by package (scenery.py); nothing of its own to build'
FETCH_NOTE = "no fetcher: the stands come from the owner's forest plan"
#: The scenery's files, and a style for each season. forest.geojson is written empty when stands is off.
PACKAGE_FILES = ('scenery.geojson', 'scenery.json', 'scenery-light.png', 'scenery-dark.png', 'style-<theme>-<season>.json')
SETTING_KEYS = ('plan', 'source', 'evergreen_stand', 'hardwood_stand', 'bucket_stand', 'owl_stand', 'meters_per_pixel')


def check_settings(table):
    unknown = sorted(set(table) - set(SETTING_KEYS))
    if unknown:
        raise ConfigError(f'[modules.stands] has unknown keys {unknown}. Keys are {", ".join(SETTING_KEYS)}.')
    if not isinstance(table.get('plan', ''), str):
        raise ConfigError(f'[modules.stands] plan must be a pack-relative path, not {table["plan"]!r}.')
    if not isinstance(table.get('source', ''), str):
        raise ConfigError(f'[modules.stands] source must be a sentence, not {table["source"]!r}.')
    for key in ('evergreen_stand', 'hardwood_stand', 'bucket_stand', 'owl_stand'):
        if not isinstance(table.get(key, ''), str):
            raise ConfigError(f'[modules.stands] {key} must be a stand_id, such as "A", not {table[key]!r}.')
    scale = table.get('meters_per_pixel', [1.0, 1.0])
    if not (isinstance(scale, list) and len(scale) == 2 and all(type(v) in (int, float) and v > 0 for v in scale)):
        raise ConfigError(f'[modules.stands] meters_per_pixel must be two numbers over 0, at zoom 15 and 20, not {scale!r}.')


def SWITCHES(ctx):
    import scenery
    return [
        # The enchanted base map's drawn parts: paper grain, grass, laid stones, trees and the small true things. The painted
        # ground itself is the terrain image, so it stays with the switch off. See scenery.py.
        {'key': 'scenery', 'title': 'Scenery', 'group': 'Details', 'layers': scenery.LAYERS, 'on': True, 'order': 130},
        {'key': 'forest', 'title': 'Forest stands', 'group': 'Details', 'layers': ['forest-fill', 'forest-line'], 'on': False, 'order': 140},
    ]


def is_stand(feature):
    """Whether a map revision's feature is one of the forest plan's stands."""
    return feature['properties'].get('reference_layer') == 'forest'


def plan_file(cfg):
    """[modules.stands] plan, as an absolute path, or None when it isn't set."""
    plan = cfg.modules.settings.get('stands', {}).get('plan')
    return cfg.path(plan) if plan else None


def source(cfg):
    """[modules.stands] source, the plan's credit for the stand card, or None when it isn't set."""
    return cfg.modules.settings.get('stands', {}).get('source') or None


def sorting_stands(cfg):
    """The stand_ids canopy_trees.py tells evergreens from hardwoods by: one nearly all evergreen, one nearly all hardwood."""
    table = cfg.modules.settings.get('stands', {})
    if not (table.get('evergreen_stand') and table.get('hardwood_stand')):
        raise ConfigError('Set [modules.stands] evergreen_stand and hardwood_stand, to tell evergreens from hardwoods by.')
    return table['evergreen_stand'], table['hardwood_stand']


def scene_stands(cfg):
    """The stand_ids whose woods hold the base map's small true things: the sugar maple's sap bucket, then the blazed hemlock, owl
    and deer prints. Each is None when it isn't set, and then they aren't drawn."""
    table = cfg.modules.settings.get('stands', {})
    return table.get('bucket_stand') or None, table.get('owl_stand') or None


def meters_per_pixel(cfg):
    """[modules.stands] meters_per_pixel, the map's scale at zoom 15 and 20, or None to work it out from the latitude."""
    return cfg.modules.settings.get('stands', {}).get('meters_per_pixel') or None


def plan_stands(cfg):
    """The plan's stands, as GeoJSON features, or [] when [modules.stands] plan isn't set."""
    import json
    path = plan_file(cfg)
    return json.loads(path.read_text())['features'] if path else []
