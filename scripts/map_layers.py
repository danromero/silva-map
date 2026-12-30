"""Layers added from a file (add_layer.py): what a map revision says of each, and how the builds draw them.

An added layer is reference features that carry their own title, so a revision holds everything needed to draw them and an earlier
one can be published again: `reference_layer` is the layer's id, and `layer_title`, `layer_kind`, `layer_color` and `layer_on`
(whether its switch starts on) are the same on each. Parcels and stone walls that add_layer.py adds are drawn as those two always
were, by their own modules, so they have no title here. A reference feature without a title is drawn only where a build names its
layer."""
from dataclasses import dataclass
import json

#: Where added layers go in Layers: at the end of Details, after everything the engine lists there.
GROUP, ORDER = 'Details', 200


@dataclass(frozen=True)
class Layer:
    id: str
    title: str
    kind: str
    color: str
    on: bool

    @property
    def source(self):
        """The style source's name, and its file's in the package's native/ folder."""
        return 'layer_' + self.id.replace('-', '_')

    @property
    def style_ids(self):
        return [f'layer-{self.id}-{part}' for part in ('fill', 'line', 'point')]

    @property
    def reference_kind(self):
        """The layer as drawn_kinds.kind_of names it."""
        return f'reference:{self.id}'


def is_added(feature):
    p = feature['properties']
    return p.get('category') == 'reference' and bool(p.get('layer_title'))


def added(features):
    """The added layers among a revision's features, in the order they first appear."""
    found = {}
    for feature in features:
        p = feature['properties']
        if is_added(feature) and p['reference_layer'] not in found:
            found[p['reference_layer']] = Layer(p['reference_layer'], p['layer_title'], p['layer_kind'], p['layer_color'], p['layer_on'])
    return list(found.values())


def published(cfg):
    """The added layers of the pack's published revision, or none before the first one."""
    pointer = cfg.path('data/map-current.json')
    if not pointer.exists():
        return []
    revision = json.loads(pointer.read_text()).get('revision')
    display = cfg.path('data/map-versions') / str(revision) / 'display.geojson'
    return added(json.loads(display.read_text())['features']) if display.exists() else []


def switches(layers):
    """Each layer's switch, as a module's SWITCHES lists them."""
    return [{'key': f'layer-{layer.id}', 'title': layer.title, 'group': GROUP, 'layers': layer.style_ids, 'on': layer.on, 'order': ORDER + i}
            for i, layer in enumerate(layers)]


def style(layers, source, zoomed, paper):
    """The layers' MapLibre sources and style layers: shapes washed and outlined, lines, and points as dots. `source` and
    `zoomed` are build_ios_map.native_style's."""
    drawn = []
    for layer in layers:
        shape = ['geometry-type']
        fill, line, point = layer.style_ids
        drawn += [
            {'id': fill, 'type': 'fill', 'source': layer.source, 'filter': ['==', shape, 'Polygon'],
             'paint': {'fill-color': layer.color, 'fill-opacity': .2}},
            {'id': line, 'type': 'line', 'source': layer.source, 'filter': ['!=', shape, 'Point'], 'layout': {'line-join': 'round'},
             'paint': {'line-color': layer.color, 'line-width': zoomed(14, 1, 18, 2)}},
            {'id': point, 'type': 'circle', 'source': layer.source, 'filter': ['==', shape, 'Point'],
             'paint': {'circle-radius': zoomed(14, 2.5, 18, 5), 'circle-color': layer.color, 'circle-stroke-color': paper, 'circle-stroke-width': 1}},
        ]
    return {layer.source: source(layer.source) for layer in layers}, drawn
