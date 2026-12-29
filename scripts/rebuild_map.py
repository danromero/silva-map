"""Rebuild every map output from the selected published revision.

The desktop map's single file isn't one of them since December 2, 2026: scripts/build_standalone.py makes it when it's wanted.
Its web style is, since a publication requires those files (REQUIRED in scripts/import_publication.py).

The chain is the `trails` and `gpkg` modules' builds (scripts/modules/), under the map's publication lock: the published
revision's files and the desktop map's style, then the GeoPackage and the contours. `build_property.py build` runs the same
builds, then every other module's."""
import modules
import property_config
from map_versions import current

#: The modules whose builds are this script's chain, run in build order.
CHAIN = ('trails', 'gpkg')

if __name__ == '__main__':
    modules.build(property_config.load(), only=CHAIN)
    print('All map outputs rebuilt from', current()['revision'])
