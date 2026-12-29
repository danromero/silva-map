"""Each build names the kinds of feature it draws and the ones it leaves out on purpose, and stops on any other kind marked to draw.

Without this, a new kind vanishes from a build with every check passing, as v0041's two wetlands did from the phone package.
A kind is the feature's type, and for reference data its layer, such as `reference:stone-walls`.
"""
from collections import Counter

from illustrated_model import feature_type


def kind_of(feature, catalog):
    kind = feature_type(feature, catalog)
    return f"reference:{feature['properties'].get('reference_layer')}" if kind == 'reference' else kind


def marked_to_draw(feature):
    """The test both builds use to choose what they draw."""
    p = feature['properties']
    return p.get('render_on_map') is not False and p.get('disposition') != 'exclude'


def refuse_unhandled(features, catalog, draws, leaves_out, build):
    """Stops the build, naming each kind marked to draw that `build` neither draws nor leaves out on purpose."""
    unknown = Counter(kind_of(f, catalog) for f in features if marked_to_draw(f))
    for kind in (*draws, *leaves_out):
        unknown.pop(kind, None)
    if unknown:
        found = ', '.join(f'{count} {kind}' for kind, count in sorted(unknown.items()))
        raise SystemExit(f"{build} doesn't draw {found}, which the map marks to draw. Draw it there, or add it to the build's "
                         "list of kinds left out on purpose, saying why. Nothing built.")
