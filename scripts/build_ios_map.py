"""Package the selected immutable map for iOS without rebuilding shared outputs."""
from pathlib import Path
import hashlib
import json
import re
import shutil
import math

import numpy as np
import rasterio
from rasterio.transform import from_bounds
from rasterio.warp import Resampling, reproject
from shapely.geometry import box as rectangle, mapping, shape
from shapely.ops import polylabel, transform, unary_union
from illustrated_model import typed_inputs, measured_trails
from drawn_kinds import refuse_unhandled
from render_illustrated_map import PROJECT
from map_style_assets import OVERRIDES,load_styles,write_terrain
from map_place_names import home_sources, package as place_name_package
from smooth_trails import to_m, to_geo
from owner_outline import property_outlines
from fall_line import fall_line
import scenery
import tractor_slope
import canopy_package
import map_layers
import property_config
import modules as pack_modules

#: The engine's styles. Everything else this reads and writes is the pack's: the selected revision, the terrain, the desktop
#: map's generated files, the reports and the package itself.
ENGINE = Path(__file__).resolve().parents[1]
#: The pack's settings: where the package goes, and the `site` facts the web and phone read from `layout.json`.
CONFIG = property_config.load()
ROOT = CONFIG.pack_root
OUT = CONFIG.path(CONFIG.paths.package)
#: The pack's DEM, which the elevation grid, the fall line and the equipment slopes read.
DEM = CONFIG.path(CONFIG.terrain.dem_file)
#: The pack's modules and which are on (scripts/modules/, docs/engine/modules.md). A module that is off adds no switch, and its
#: files are left out of the package, or written empty where the style or an older app reads them.
REGISTRY = pack_modules.load(CONFIG)

#: Every switch in Layers, in its group and in the order Layers lists them, as `layout.json`'s `switches`: each declared by the
#: module it belongs to, for the modules that are on (scripts/modules/), in the order their `order` gives. The hosted map
#: builds Layers from this since November 11. `layers` are the style's layer IDs a switch shows and hides, so a layer drawn by
#: the style and listed here reaches the hosted map and phones with a map download and no app build. A switch with no `layers`
#: is drawn by each app's own code, since it does more than show a layer: Tractor slopes checks the ground, Potential trails
#: brings the tractor study's crossing, and names and distances are placed by the label planner. `on` is how a map first opens.
SWITCHES = REGISTRY.switches()
#: Switches only phones show, after the switch named by `after`. The hosted map and Silva Dev build Layers from `switches`, which leaves
#: them out, and draws its style without their layers. The canopy mockup's other two treatments, Dan's request on December 1:
#: the hosted map keeps Treetops alone, as he chose there. `legend` is the key Layers shows under the switch while it's on.
PHONE_SWITCHES = REGISTRY.phone_switches()
#: The style's sources of the modules that are off, left out with their layers (each module's STYLE_SOURCES).
STYLE_OMITTED = tuple(source for name, module in REGISTRY.modules.items() if not REGISTRY.on(name)
                      for source in getattr(module.code, 'STYLE_SOURCES', ()))
# The tractor study is a pack's own module, so a pack without one has nothing in the registry to say so.
if not REGISTRY.on('tractor_routes') and 'tractor_trails' not in STYLE_OMITTED:
    STYLE_OMITTED += ('tractor_trails',)


def phone_list():
    """The style's switches with the phone's own placed among them, as `layout.json`'s `overlays`."""
    listed = [switch for switch in SWITCHES if 'layers' in switch]
    for extra in PHONE_SWITCHES:
        at = next((i for i, switch in enumerate(listed) if switch['key'] == extra['after']), len(listed) - 1) + 1
        listed.insert(at, {k: v for k, v in extra.items() if k != 'after'})
    return listed


#: The switches the package's style draws, as `layout.json`'s `overlays`. Silva Dev reads `switches` since December 2 and takes
#: only the phone-only switches from here, each after the entry before it. Phone builds before that (TestFlight build 7 and
#: earlier) make every entry here a switch, so the app-drawn ones stay out of it while those builds are in use.
OVERLAYS = phone_list()
#: Marks a place can carry at a point (`marker_style`), each an image of that name the hosted map and the phone draw.
MARKS = ('rock',)
#: The kinds of feature write_native draws. A landmark is a name in `layout.json`'s places, with its mark if it has one.
DRAWS = ('trail', 'potential', 'meadow', 'neighbor_field', 'structure', 'boundary', 'crossing', 'landmark',
         'reference:forest', 'reference:site', 'reference:stone-walls')
#: Kinds the map marks to draw that the package leaves out for now, and why. Any other kind stops the build. See drawn_kinds.py.
LEAVES_OUT = {
    'reference:wetlands': 'Wetlands put in a revision by hand have no switch. build_property.py add-layer --kind wetlands adds them with one.',
}
#: The fall line's own color, since in ink it would read as a trail. The hosted map's labels use the same, in fall-line.ts.
FALL_COLORS = {'light': '#b0306a', 'dark': '#f28ab4'}
#: The tractor trail study's running-grade bands, as tractor-trails.ts keys them: under 8%, 8-10%, 10-12%, 12-15%, 15% and over.
TRACTOR_BANDS = ['#1a9641', '#8cc850', '#f39a3c', '#d7191c', '#78003c']
#: One wash per forest cover, the same in light and dark, as forest.ts colors its letters.
FOREST_COVERS = {'hardwood': '#c98a2b', 'hemlock': '#1f6b5c', 'white_pine': '#4f9a6b', 'field': '#d9c34a', 'house_lot': '#8c8c8c'}
#: How closely a neighbor's parcel follows its tax polygon in `parcels.geojson`, in meters. It's for hovering, tapping and a
#: wash, while the line itself is drawn from `boundary.geojson` exactly, so a meter keeps the file small.
PARCEL_SIMPLIFY_M = 1.0
#: Gray steps kept in the hillshade image. It's drawn at half strength, so a step of 4 out of 255 can't be seen, and the file
#: is about 40% of the full image's size.
HILLSHADE_STEP = 4


def write_overlay_images(native, gray, slope):
    """Hillshade and Slope, covering exactly the terrain image. `gray` is the hillshade, 0 to 255, opaque. `slope` is RGBA in
    a few flat colors, each partly clear. It's saved as full RGBA, not a palette, though that's nearly twice the size: MapLibre
    Native on iOS applies a palette's partial alpha twice, so until December 1, 2026 phones drew Slope heavier than the hosted map."""
    from PIL import Image
    posterized = (gray // HILLSHADE_STEP * HILLSHADE_STEP + HILLSHADE_STEP // 2).astype('uint8')
    Image.fromarray(posterized, 'L').save(native / 'hillshade.png', optimize=True)
    Image.fromarray(slope.astype('uint8'), 'RGBA').save(native / 'slope.png', optimize=True)


def native_style(colors, terrain_url, bounds, omit=(), added=()):
    """A MapLibre style: the ground, then everything drawn on it, then trails. `colors['theme']` is light or dark.
    The ground is woods (the terrain image) or cleared land (the fields), one level in Dan's eyes since November 10, so
    relief, contours, parcel lines and the property line draw over a meadow just as they do over the woods.
    A trail crossing a meadow draws like any other trail, as asked for on November 10.
    `asset://Map/` stands for wherever the package is kept. The app and the hosted map each replace it.
    An overlay that starts off is hidden here, so an app without switches draws the map as it opens. `omit` names sources
    whose files a module that is off leaves out of the package (STYLE_OMITTED): they're left out with their layers. `added` is the
    layers added from files (map_layers.py), drawn under the forest's and the trails."""
    (south, west), (north, east) = bounds
    source = lambda name: {'type': 'geojson', 'data': f'asset://Map/native/{name}.geojson'}
    corners = [[west, north], [east, north], [east, south], [west, south]]
    zoomed = lambda *stops: ['interpolate', ['linear'], ['zoom'], *stops]
    track = colors['track']
    fall = FALL_COLORS[colors['theme']]
    band = ['match', ['get', 'band'], *[v for i, color in enumerate(TRACTOR_BANDS) for v in (i, color)], TRACTOR_BANDS[0]]
    forest = ['match', ['get', 'stand_cover'], *[v for cover, color in FOREST_COVERS.items() for v in (cover, color)], FOREST_COVERS['house_lot']]
    style = {'version': 8, 'sources': {
        'terrain': {'type': 'image', 'url': f'asset://Map/{terrain_url}', 'coordinates': corners},
        # The same area as the terrain, so the two line up.
        **{name: {'type': 'image', 'url': f'asset://Map/native/{name}.png', 'coordinates': corners} for name in ('hillshade', 'slope', 'treetops')},
        # The phone's canopy washes, in this theme's colors.
        **{name: {'type': 'image', 'url': f'asset://Map/native/{name}-{colors["theme"]}.png', 'coordinates': corners} for name in ('tree-height', 'openings')},
        **{name: source(name) for name in ('contours', 'fields', 'boundary', 'stone_walls', 'water', 'site', 'structures', 'trails', 'potential', 'crossings',
                                           'landmarks', 'forest', 'tractor_trails', 'fall_line')},
        'track': {'type': 'geojson', 'data': {'type': 'FeatureCollection', 'features': []}},
        'pins': {'type': 'geojson', 'data': {'type': 'FeatureCollection', 'features': []}}},
      'layers': [
        {'id': 'background', 'type': 'background', 'paint': {'background-color': colors['map']}},
        {'id': 'terrain', 'type': 'raster', 'source': 'terrain', 'paint': {'raster-fade-duration': 0}},
        # Cleared ground in place of the woods: Dan's meadows and the neighbors' fields.
        {'id': 'fields', 'type': 'fill', 'source': 'fields', 'paint': {'fill-antialias': False,
         'fill-color': ['match', ['get', 'kind'], 'meadow', colors['meadow'], colors['neighbor']]}},
        # Washes over the ground, under every line.
        {'id': 'hillshade', 'type': 'raster', 'source': 'hillshade', 'paint': {'raster-opacity': .5, 'raster-fade-duration': 0}},
        {'id': 'slope', 'type': 'raster', 'source': 'slope', 'paint': {'raster-opacity': .65, 'raster-fade-duration': 0}},
        # Color washes, under Treetops' shadow so the two read together.
        {'id': 'tree-height', 'type': 'raster', 'source': 'tree-height', 'paint': {'raster-opacity': 1, 'raster-fade-duration': 0}},
        {'id': 'openings', 'type': 'raster', 'source': 'openings', 'paint': {'raster-opacity': 1, 'raster-fade-duration': 0}},
        # Shadow only, so the same image reads on the day and night grounds.
        {'id': 'treetops', 'type': 'raster', 'source': 'treetops', 'paint': {'raster-opacity': 1, 'raster-fade-duration': 0}},
        {'id': 'contours-index', 'type': 'line', 'source': 'contours', 'filter': ['==', ['get', 'index'], True],
         'paint': {'line-color': colors['contour'], 'line-width': .65, 'line-opacity': .22}},
        {'id': 'contours-detail', 'type': 'line', 'source': 'contours', 'minzoom': 16, 'filter': ['==', ['get', 'index'], False],
         'paint': {'line-color': colors['contour'], 'line-width': .65, 'line-opacity': zoomed(16, 0, 17, .22)}},
        # Neighboring parcels are context: thin and faint, so the owner's line leads, but over the fields, which are ground.
        {'id': 'parcels', 'type': 'line', 'source': 'boundary', 'filter': ['==', ['get', 'neighbor'], True],
         'paint': {'line-color': colors['boundary'], 'line-width': zoomed(14, .5, 18, .9), 'line-opacity': zoomed(14, .28, 18, .45), 'line-dasharray': [2, 3]}},
        # The forest plan's stands, washed over the fields and under the driveways and buildings.
        # Then the survey's driveways and pond, under the property line and the trails.
        {'id': 'forest-fill', 'type': 'fill', 'source': 'forest', 'paint': {'fill-color': forest, 'fill-opacity': .32}},
        {'id': 'site-driveway', 'type': 'fill', 'source': 'site', 'filter': ['==', ['get', 'kind'], 'driveway'],
         'paint': {'fill-color': colors['structure_fill'], 'fill-opacity': .35, 'fill-outline-color': colors['structure_stroke']}},
        {'id': 'site-pond', 'type': 'fill', 'source': 'site', 'filter': ['==', ['get', 'kind'], 'pond'],
         'paint': {'fill-color': colors['water'], 'fill-opacity': .5, 'fill-outline-color': colors['water']}},
        {'id': 'boundary', 'type': 'line', 'source': 'boundary', 'filter': ['==', ['get', 'neighbor'], False], 'paint': {'line-color': colors['boundary'], 'line-width': 1, 'line-opacity': .65, 'line-dasharray': [5, 5]}},
        # Very subtle, matching the desktop default. Wetlands and other reference trails stay off there too, and aren't packaged.
        {'id': 'stone-walls', 'type': 'line', 'source': 'stone_walls', 'paint': {'line-color': colors['ink'], 'line-width': .75, 'line-opacity': zoomed(14, .14, 18, .28)}},
        # The named brooks in full, and the unnamed streams feeding them lighter and thinner, Dan's request on November 11: still
        # blue, but secondary to the main brook. A water line without `feeder`, as in the sample or an older package, is drawn in full.
        {'id': 'water', 'type': 'line', 'source': 'water', 'paint': {'line-color': colors['water'],
         'line-width': zoomed(14, ['case', ['==', ['get', 'feeder'], True], .8, 1.2], 18, ['case', ['==', ['get', 'feeder'], True], 1.3, 2]),
         'line-opacity': ['case', ['==', ['get', 'feeder'], True], .55, 1]}},
        {'id': 'site-walls', 'type': 'line', 'source': 'site', 'filter': ['==', ['get', 'kind'], 'wall'],
         'paint': {'line-color': colors['ink'], 'line-width': zoomed(15, .5, 19, 1.2), 'line-opacity': .5}},
        {'id': 'structures', 'type': 'fill', 'source': 'structures', 'paint': {'fill-color': colors['structure_fill'], 'fill-outline-color': colors['structure_stroke']}},
        # Walks, steps and decks, and the two monuments the survey found: close in only.
        {'id': 'site-details', 'type': 'line', 'source': 'site', 'minzoom': 16, 'filter': ['==', ['get', 'kind'], 'detail'],
         'paint': {'line-color': colors['ink'], 'line-width': zoomed(16, .4, 19, .9), 'line-opacity': zoomed(16, 0, 17, .45)}},
        {'id': 'site-monuments', 'type': 'circle', 'source': 'site', 'minzoom': 16, 'filter': ['==', ['get', 'kind'], 'monument'],
         'paint': {'circle-radius': zoomed(16, 1.5, 19, 3.5), 'circle-color': colors['paper'], 'circle-stroke-color': colors['ink'], 'circle-stroke-width': 1}},
        {'id': 'forest-line', 'type': 'line', 'source': 'forest', 'layout': {'line-join': 'round'},
         'paint': {'line-color': forest, 'line-width': zoomed(14, 1.2, 18, 2.5)}},
        # Every trail alike, including a meadow connector, which used to draw faded. The connector keeps its own layer only
        # because the phone looks for taps on `trail-link` by name.
        {'id': 'trail-halo', 'type': 'line', 'source': 'trails', 'layout': {'line-cap': 'round', 'line-join': 'round'},
         'paint': {'line-color': colors['paper'], 'line-width': zoomed(14, 4.2, 16, 4.8, 19, 6.5)}},
        *[{'id': layer, 'type': 'line', 'source': 'trails', 'filter': ['==', ['get', 'link'], link], 'layout': {'line-cap': 'round', 'line-join': 'round'},
           'paint': {'line-color': colors['ink'], 'line-width': zoomed(14, 2.2, 16, 2.6, 19, 3.8)}} for layer, link in (('trail', False), ('trail-link', True))],
        # Off unless someone asks to see them.
        {'id': 'potential', 'type': 'line', 'source': 'potential', 'layout': {'visibility': 'none'},
         'paint': {'line-color': colors['ink'], 'line-opacity': .7, 'line-width': zoomed(14, 1.4, 16, 1.6, 19, 2.4), 'line-dasharray': [2, 3]}},
        {'id': 'crossings', 'type': 'symbol', 'source': 'crossings', 'layout': {'icon-image': 'crossing', 'icon-rotate': ['get', 'angle'],
         'icon-rotation-alignment': 'map', 'icon-allow-overlap': True, 'icon-ignore-placement': True}},
        # A place's own mark, such as a named rock's boulder, which the hosted map and the phone each draw as the image `rock`.
        # An app from before it has no such image and draws nothing here.
        # Small at the opening view and full size close in, Dan's request on November 11: at 26 points it was too large zoomed
        # out, most of all on a phone, which opens farther out than a desktop.
        {'id': 'landmarks', 'type': 'symbol', 'source': 'landmarks', 'layout': {'icon-image': ['get', 'mark'],
         'icon-size': zoomed(13.5, 0.4, 15, 0.55, 16.5, 0.8, 18, 1), 'icon-allow-overlap': True, 'icon-ignore-placement': True}},
        # Plans, over the trails and crossings and under a hike's track and the pins.
        {'id': 'tractor-trails-casing', 'type': 'line', 'source': 'tractor_trails', 'filter': ['==', ['get', 'kind'], 'trail'],
         'layout': {'line-cap': 'round', 'line-join': 'round'}, 'paint': {'line-color': colors['paper'], 'line-width': zoomed(14, 5, 17, 7, 19, 10), 'line-opacity': .9}},
        {'id': 'tractor-trails', 'type': 'line', 'source': 'tractor_trails', 'filter': ['==', ['get', 'kind'], 'trail'],
         'layout': {'line-cap': 'round', 'line-join': 'round'}, 'paint': {'line-color': band, 'line-width': zoomed(14, 2.5, 17, 4, 19, 6)}},
        {'id': 'tractor-landings', 'type': 'circle', 'source': 'tractor_trails', 'filter': ['==', ['get', 'kind'], 'landing'],
         'paint': {'circle-radius': 3.5, 'circle-color': colors['paper'], 'circle-stroke-color': colors['ink'], 'circle-stroke-width': 1.5}},
        {'id': 'fall-line-halo', 'type': 'line', 'source': 'fall_line', 'filter': ['==', ['geometry-type'], 'LineString'], 'layout': {'line-cap': 'round'},
         'paint': {'line-color': colors['paper'], 'line-width': 5, 'line-opacity': .8}},
        {'id': 'fall-line', 'type': 'line', 'source': 'fall_line', 'filter': ['==', ['geometry-type'], 'LineString'], 'layout': {'line-cap': 'round'},
         'paint': {'line-color': fall, 'line-width': 2.5}},
        {'id': 'fall-line-ends', 'type': 'circle', 'source': 'fall_line', 'filter': ['==', ['geometry-type'], 'Point'],
         'paint': {'circle-radius': 4.5, 'circle-color': colors['paper'], 'circle-stroke-color': fall, 'circle-stroke-width': 2.5}},
        {'id': 'track-halo', 'type': 'line', 'source': 'track', 'layout': {'line-cap': 'round', 'line-join': 'round'}, 'paint': {'line-color': colors['paper'], 'line-width': 8}},
        {'id': 'track', 'type': 'line', 'source': 'track', 'layout': {'line-cap': 'round', 'line-join': 'round'}, 'paint': {'line-color': track, 'line-width': 4}},
        {'id': 'pins', 'type': 'circle', 'source': 'pins', 'paint': {'circle-radius': 5, 'circle-color': colors['paper'], 'circle-stroke-color': colors['ink'], 'circle-stroke-width': 2}},
      ]}
    if added:
        sources, drawn = map_layers.style(added, source, zoomed, colors['paper'])
        style['sources'].update(sources)
        at = next(i for i, layer in enumerate(style['layers']) if layer['id'] == 'forest-line')
        style['layers'][at:at] = drawn
    if omit:
        style['sources'] = {name: source for name, source in style['sources'].items() if name not in omit}
        style['layers'] = [layer for layer in style['layers'] if layer.get('source') not in omit]
    hidden = {layer for overlay in OVERLAYS if not overlay['on'] for layer in overlay['layers']}
    for layer in style['layers']:
        if layer['id'] in hidden:
            layer.setdefault('layout', {})['visibility'] = 'none'
    return style


#: A property this small, in metres across the fitted trails and boundary's longer side, opens at a zoom where its names are
#: already in range and crowd nothing, so the maps don't hold them back until the first zoom in (the sample
#: property is one). A larger land keeps the margin, which clears the overview of names.
SMALL_PROPERTY_M = 1000


def label_style(labels, fit):
    """`style['labels']` for a package whose property fits in `fit` (west, south, east, north in degrees): a small property
    gets an `overview_margin` of 0, so its places are named on the opening view, not after zooming in a notch. Both maps
    read the margin from layout.json, so the iPhone's names follow too."""
    west, south, east, north = fit
    across = max((east - west) * 111320 * math.cos(math.radians((south + north) / 2)), (north - south) * 110540)
    return {**labels, 'overview_margin': 0} if across <= SMALL_PROPERTY_M else labels


def earlier_names(properties):
    """A trail's earlier names, oldest kinds first and each once, leaving out its name now: the source name it was imported
    under, a former species name, and the names of trails combined into it. cloud/src/trail-document.ts `earlierNames` matches."""
    names = [properties.get('previous_name'), properties.get('former_species_name'), *(properties.get('merged_old_names') or [])]
    return [name for name in dict.fromkeys(n.strip() for n in names if isinstance(n, str) and n.strip()) if name != properties.get('name')]


def neighbor_parcels(features, raw_parcels, owned, terrain_box):
    """The neighbors' parcels for the hosted map's names, hover and card, as polygons with their details.

    The line drawn for a parcel stops at the map's edge, so the polygon comes from the full tax polygon in the raw revision,
    cut to the terrain and off Dan's own land, which a parcel can overlap a little. `name` is Dan's name for the
    neighbor, `neighbor_name` in the revision, and `field_name` is the name of a neighbor field he drew on that parcel, which
    already labels it. `anchor` is the point inside the parcel farthest from its edges, for its name. The owner's own parcels are
    never listed, so no owner's name shows."""
    terrain = rectangle(*terrain_box)
    owned_m = transform(to_m, owned)
    fields = [(f['properties']['name'], transform(to_m, shape(f['geometry']))) for f in features
              if f['properties']['feature_type'] == 'neighbor_field']
    out = []
    for f in features:
        p = f['properties']
        if p['feature_type'] != 'boundary' or p.get('parcel_role') != 'neighbor':
            continue
        polygon = shape(raw_parcels.get(f['id'], f['geometry']))
        if polygon.geom_type not in ('Polygon', 'MultiPolygon'):
            continue
        area = transform(to_m, polygon.intersection(terrain)).difference(owned_m).buffer(0)
        if area.is_empty or area.area < 1:
            continue
        largest = max(getattr(area, 'geoms', [area]), key=lambda part: part.area)
        anchor = transform(to_geo, polylabel(largest, tolerance=1))
        field = next((name for name, field in fields if largest.contains(field.representative_point())), None)
        drawn = transform(to_geo, area.simplify(PARCEL_SIMPLIFY_M, preserve_topology=True))
        rounded = json.loads(json.dumps(mapping(drawn)), parse_float=lambda value: round(float(value), 7))
        west, south, east, north = transform(to_geo, area).bounds
        out.append({'type': 'Feature', 'geometry': rounded, 'properties': {
            'id': f['id'], 'name': p.get('neighbor_name') or '', 'owner': p.get('owner_of_record'), 'address': p.get('site_address'),
            'acres': p.get('reported_acres'), 'town': p.get('municipality'), 'parcel_id': p.get('parcel_id'), 'field_name': field,
            'anchor': [round(anchor.x, 7), round(anchor.y, 7)], 'area': [round(v, 7) for v in (west, south, east, north)]}})
    return out


ELEVATION_CELL_M = 5.0  # A track's position is only good to a few meters, so finer ground detail would just add noise.


def write_elevation_grid(native, west, south, east, north, north_first_meters):
    """Ground height for the phone: rows from the north, each height a little-endian 16-bit count of tenths of a meter, 65535 for none."""
    tenths = np.where(np.isfinite(north_first_meters), np.round(north_first_meters * 10), 65535).astype('<u2')
    (native / 'elevation.bin').write_bytes(tenths.tobytes())
    rows, cols = north_first_meters.shape
    (native / 'elevation.json').write_text(json.dumps({'west': west, 'south': south, 'east': east, 'north': north, 'rows': rows, 'cols': cols}, separators=(',', ':')))


def write_elevation(native):
    (south, west), (north, east) = json.loads((ROOT / 'reports/terrain-inventory.json').read_text())['display_layers']['hillshade']['bounds']
    middle = math.radians((south + north) / 2)
    rows, cols = round((north - south) * 111320 / ELEVATION_CELL_M), round((east - west) * 111320 * math.cos(middle) / ELEVATION_CELL_M)
    grid = np.full((rows, cols), np.nan, dtype='float32')
    with rasterio.open(DEM) as dem:
        reproject(rasterio.band(dem, 1), grid, dst_transform=from_bounds(west, south, east, north, cols, rows), dst_crs='EPSG:4326',
                  resampling=Resampling.average, dst_nodata=np.nan)
    write_elevation_grid(native, west, south, east, north, grid)


def write_home_overlays(native, terrain_bounds):
    """The DEM's hillshade and slope images, which `terrain.py` draws, made smaller for the package."""
    from PIL import Image
    inventory = json.loads((ROOT / 'reports/terrain-inventory.json').read_text())['display_layers']
    for name in ('hillshade', 'slope'):
        assert np.allclose(inventory[name]['bounds'], terrain_bounds), f'{name}.png no longer covers the terrain image'
    shade = np.asarray(Image.open(ROOT / 'review-map/hillshade.png').convert('RGBA'))
    gray = shade[..., 0]
    gaps = shade[..., 3] != 255
    # A few edge pixels where the DEM's tile ends (a new pack's bbox can cross it) take their nearest neighbour's gray; a
    # real hole would lose its meaning in a gray image, so more than 0.1% is still refused.
    assert gaps.mean() <= 0.001, ('The elevation data has a hole or stops short inside [area] bbox. Make the bbox in '
                                   'property.toml smaller there, delete [terrain] dem_file and canopy_file, and fetch again')
    if gaps.any():
        from scipy import ndimage
        nearest = ndimage.distance_transform_edt(gaps, return_distances=False, return_indices=True)
        gray = gray[tuple(nearest)]
    write_overlay_images(native, gray, np.asarray(Image.open(ROOT / 'review-map/slope.png').convert('RGBA')))


#: Places kept in the package's coordinates and measures: 6 is about 0.11 m, finer than any line the map draws. Until December 2,
#: 2026 they had up to 15, a third of a megabyte gzipped more on every download.
PLACES = 6


def rounded(value):
    """Every number in a JSON value to PLACES decimals; integers, text and the rest as they are."""
    if isinstance(value, float):
        return round(value, PLACES)
    if isinstance(value, list):
        return [rounded(item) for item in value]
    if isinstance(value, dict):
        return {key: rounded(item) for key, item in value.items()}
    return value


def round_package(native):
    """The finished package's GeoJSON, `layout.json` and `names.json` with numbers to PLACES decimals. Run last, because the
    scenery reads these files exactly as written and keys its grounds and glyphs on their bytes, so rounding first would repaint
    all ten grounds. The trails and potential trails stay exact, since cloud/vite.config.ts checks them against the trail
    document, and so do `layout.json`'s trail lines, distances, fitted box and places, whose owner label positions are
    maintained data, the crossings that sit on the trails, the landmarks' marks and the tractor study's file as the study
    wrote it, all small; the scenery's places are already at 6. `site` is kept as the config gives it, so `center_lat`, which
    the hosted map's zone sizes are scaled by, matches property.toml exactly."""
    exact = {'trails.geojson', 'potential.geojson', 'crossings.geojson', 'landmarks.geojson', 'tractor_trails.geojson', 'scenery.geojson'}
    for path in sorted(native.glob('*.geojson')):
        if path.name not in exact:
            path.write_text(json.dumps(rounded(json.loads(path.read_text())), separators=(',', ':')))
    layout = json.loads((native / 'layout.json').read_text())
    kept = ('trails', 'distances', 'fit', 'places', 'crossings', 'landmarks', 'site')
    layout = {key: value if key in kept else rounded(value) for key, value in layout.items()}
    (native / 'layout.json').write_text(json.dumps(layout, separators=(',', ':')))
    if (native / 'names.json').exists():
        (native / 'names.json').write_text(json.dumps(rounded(json.loads((native / 'names.json').read_text())), separators=(',', ':')))


#: The 3D view's trees and buildings, scripts/trees_3d.py's files, which Silva Dev draws from the package so 3D works with no
#: signal (plans/native-3d-plan.md, ios/Silva/Land3DData.swift). `walls.geojson` isn't drawn by either map's 3D view.
TREES_3D = CONFIG.path(CONFIG.paths.hosted) / 'trees3d'
TREES_3D_FILES = ('index.json', 'measured.bin', 'templates.bin', 'generic.bin', 'roofs.bin')


def write_trees3d(native):
    """The trees' files, flat in the package as `trees3d-<name>`, since everything that lists the package (the Worker's build,
    this script's report) reads one folder. Apps from before 3D never open them. Returns the names written."""
    names = []
    for name in TREES_3D_FILES:
        shutil.copyfile(TREES_3D / name, native / f'trees3d-{name}')
        names.append(f'trees3d-{name}')
    return names


def package_trees3d():
    """After scripts/trees_3d.py makes new trees: only their copies in the package and their hashes in the report, without
    building the rest of the package again."""
    if not REGISTRY.on('trees_3d'):
        print(f"The 3D trees aren't packaged: trees_3d is off ({REGISTRY.status('trees_3d')[1]}).")
        return
    native, path = OUT / 'native', ROOT / 'reports/ios-map-package.json'
    report = json.loads(path.read_text())
    for name in write_trees3d(native):
        report['native_files'][name] = hashlib.sha256((native / name).read_bytes()).hexdigest()
    report['native_files'] = dict(sorted(report['native_files'].items()))
    path.write_text(json.dumps(report, indent=2) + '\n')
    print(f"Packaged the 3D trees into {report['revision']}: {', '.join(TREES_3D_FILES)}.")


def site(cfg, modules=None):
    """`layout.json`'s `site`: the property's name, units, UTM zone, the latitude the hosted map scales by, credits, the
    lidar's label, the tree height card's source line, the elevation model's year (None when its project's name has none), the
    brand, the imagery basemap and the modules on. Readers ignore keys they don't know, so the package
    format stays 1. `modules` defaults to the modules on for the pack: enabled, with what they need on and their inputs in
    the pack (scripts/modules/). The credits are `[credits] lines`, then any a module that is on adds, such as the ODbL
    credit for Microsoft's building footprints."""
    registry = REGISTRY if cfg == CONFIG else pack_modules.load(cfg)
    if modules is None:
        modules = registry.active
    credits = list(dict.fromkeys([*cfg.credits.lines, *registry.credits()]))
    return {'name': cfg.property.name, 'units': cfg.property.units, 'utm_zone': cfg.area.utm_zone,
            'center_lat': cfg.area.center_lat, 'credits': credits, 'lidar_label': cfg.terrain.lidar_label,
            'lidar_source': cfg.terrain.lidar_source, 'elevation_year': cfg.terrain.dem_year,
            'brand': {'app_name': cfg.brand.app_name, 'color': cfg.brand.color}, 'imagery': cfg.basemaps.imagery,
            'modules': list(modules)}


#: The words a feature's note can carry: `where`, a phrase after the place on its card, and `note`, its own paragraph.
NOTE_KEYS = ('where', 'note')


def feature_notes(cfg):
    """[features] notes: the owner's words for map features, keyed by feature ID, each with any of NOTE_KEYS. A pack without
    the file has none."""
    path = cfg.path(cfg.features.notes)
    if not path.is_file():
        return {}
    notes = json.loads(path.read_text())
    if not isinstance(notes, dict):
        raise property_config.ConfigError(f'{path}: must be an object keyed by feature ID.')
    for key, words in notes.items():
        if not isinstance(words, dict) or not words or set(words) - set(NOTE_KEYS) or not all(isinstance(v, str) and v for v in words.values()):
            raise property_config.ConfigError(f'{path}: "{key}" must have {" or ".join(NOTE_KEYS)}, as text.')
    return notes


def noted(collection, notes):
    """A GeoJSON collection with each feature's notes added to its properties."""
    return {**collection, 'features': [{**f, 'properties': {**f['properties'], **notes.get(f['properties'].get('id'), {})}}
                                       for f in collection['features']]}


#: NHD's feature type for a stream's line through standing water.
ARTIFICIAL_PATH = 558


def off_ponds(streams, ponds):
    """Stream features with NHD's artificial paths cut out of the ponds the map draws; every other line exactly as it was."""
    kept = []
    for f in streams:
        over = [pond for pond in ponds if f['properties'].get('ftype') == ARTIFICIAL_PATH and shape(f['geometry']).intersects(pond)]
        left = shape(f['geometry']).difference(unary_union(over)) if over else None
        if left is None:
            kept.append(f)
        elif not left.is_empty and left.geom_type in ('LineString', 'MultiLineString'):
            kept.append({**f, 'geometry': json.loads(json.dumps(mapping(left)))})
    return kept


def write_native(data, style, lengths, raw_parcels, shared, previous_scenery=None):
    """Everything the native map reads: geography, day and night styles for each season, label inputs, scenery.

    Trails carry their ID, name and full maintained length for the hosted map's routes. `raw_parcels` maps a parcel's ID to
    its full tax polygon from the raw revision. `previous_scenery` is the last build's scenery key, so unchanged grounds aren't
    painted again. Returns the native files' hashes and this build's scenery key."""
    native = OUT / 'native'
    # The scenery's files survive the folder's rebuild, to be reused if nothing they're made from changed.
    kept = {name: (native / name).read_bytes() for name in scenery.FILES if (native / name).exists()}
    if native.exists():
        shutil.rmtree(native)
    native.mkdir()
    def loaded(name, variable):
        text = (ROOT / 'review-map' / name).read_text()
        return json.JSONDecoder().raw_decode(text[re.search(rf'window\.{variable}\s*=\s*', text).end():])[0]
    on = REGISTRY.on
    # Water, from NHD (the water module), drawn and labeled; with water off, none, so the style's source still loads.
    hydro = loaded('hydro.js', 'HYDRO_DATA') if on('water') else {'type': 'FeatureCollection', 'features': []}
    contours = loaded('contours.js', 'CONTOUR_DATA')
    features = [f for f in data['features'] if f['properties'].get('render_on_map') is not False and f['properties'].get('disposition') != 'exclude']
    kind = lambda f: f['properties']['feature_type']
    def collection(name, items):
        (native / f'{name}.geojson').write_text(json.dumps({'type': 'FeatureCollection', 'features': items}, separators=(',', ':')))
    def feature(f, **properties):
        return {'type': 'Feature', 'geometry': f['geometry'], 'properties': properties}
    trails = [f for f in features if kind(f) == 'trail']
    # A combined trail lists its parts' names, so the hosted map can offer to break it. Older apps ignore the extra field.
    parts = lambda f: {'parts': [part['name'] for part in f['properties']['parts']]} if f['properties'].get('parts') else {}
    def earlier(f):
        """Names a trail had before, so the hosted map's search still finds it by them, as the desktop map's Find does."""
        names = earlier_names(f['properties'])
        return {'earlier_names': names} if names else {}
    collection('trails', [feature(f, link=bool(f['properties'].get('meadow_connector')), id=f['id'], name=f['properties']['name'],
                                  length_m=round(lengths[f['id']]['length_m'], 1), **parts(f), **earlier(f)) for f in trails])
    collection('potential', [feature(f, id=f['id'], name=f['properties']['name'], **earlier(f)) for f in features if kind(f) == 'potential'])
    collection('fields', [feature(f, kind=kind(f)) for f in features if kind(f) in ('meadow', 'neighbor_field')])
    collection('structures', [feature(f, id=f['id'], name=f['properties']['name']) for f in features if kind(f) == 'structure'])
    neighbor = lambda f: f['properties'].get('parcel_role') == 'neighbor'
    # Dan's land draws as one outline, so the lines between his own parcels don't. See owner_outline.py.
    outlines = property_outlines([f for f in features if kind(f) == 'boundary' and not neighbor(f)])
    outline_of = {f['id']: (name, members, outline) for name, members, outline in outlines for f in members}
    def drawn_boundary(f):
        if neighbor(f):
            return feature(f, id=f['id'], name=f['properties']['name'], parcel_id=f['properties'].get('parcel_id'), neighbor=True)
        name, members, outline = outline_of[f['id']]
        if len(members) == 1:
            return feature(f, id=f['id'], name=f['properties']['name'], parcel_id=f['properties'].get('parcel_id'), neighbor=False)
        return {'type': 'Feature', 'geometry': mapping(outline), 'properties': {'id': 'property:' + name, 'name': name,
                'parcel_ids': [m['properties'].get('parcel_id') for m in members], 'neighbor': False}}
    # The outline goes where its first parcel was.
    drawn = [drawn_boundary(f) for f in features if kind(f) == 'boundary' and (neighbor(f) or outline_of[f['id']][1][0] is f)]
    collection('boundary', drawn)
    # The hosted map's neighbor names, hover and card. Phones from before it never read this file.
    terrain_box = [style['terrain']['bounds'][0][1], style['terrain']['bounds'][0][0], style['terrain']['bounds'][1][1], style['terrain']['bounds'][1][0]]
    owned = unary_union([shape(f['geometry']) for f in drawn if not f['properties']['neighbor']])
    collection('parcels', neighbor_parcels(features, raw_parcels, owned, terrain_box) if on('parcels') else [])
    collection('crossings', [feature(f, angle=f['properties']['app_crossing_angle_deg']) for f in features if kind(f) == 'crossing'])
    # Places with a mark of their own at a point, such as a meadow whose name belongs to the rock in it.
    marked = [f for f in features if f['properties'].get('marker_style') in MARKS and f['properties'].get('marker_coordinates')]
    marks = [f['properties']['marker_coordinates'][:2] for f in marked]
    marked_ids = {f['id'] for f in marked}
    collection('landmarks', [{'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': f['properties']['marker_coordinates'][:2]},
                              'properties': {'id': f['id'], 'name': f['properties']['name'], 'mark': f['properties']['marker_style']}} for f in marked])
    collection('stone_walls', [feature(f) for f in features if f['properties'].get('reference_layer') == 'stone-walls' and on('stone_walls')])
    # Layers added from files, each its own file and switch. Buildings among them also stand in 3D (trees_3d.py).
    added = map_layers.added(features)
    for layer in added:
        collection(layer.source, [feature(f, id=f['id'], name=f['properties']['name'], kind=layer.kind) for f in features
                                  if map_layers.is_added(f) and f['properties']['reference_layer'] == layer.id])
    # The survey's site features. Tree lines are kept in the data but not drawn, so render_on_map leaves them out above.
    collection('site', [feature(f, kind=f['properties']['site_kind'], id=f['id'], name=f['properties']['name'])
                        for f in features if f['properties'].get('reference_layer') == 'site'])
    # The forest plan's stands, for the Forest stands switch, its letters and its card, on the hosted map and the phone.
    stand_keys = ('stand_id', 'stand_piece', 'stand_cover', 'cover_name', 'mapped_acres', 'plan_acres', 'area_acres', 'land_use',
                  'management_priorities', 'size_class', 'basal_area', 'trees_per_acre', 'mean_stand_diameter_in',
                  'volume_mbf_per_acre', 'species', 'treatments', 'stand_summary', 'label_coordinates')
    # [modules.stands] source, the plan's credit, goes on each stand for its card, only when the pack sets one.
    from modules import stands as stands_module
    credit = {'source': stands_module.source(CONFIG)} if stands_module.source(CONFIG) else {}
    collection('forest', [feature(f, id=f['id'], name=f['properties']['name'], **{k: f['properties'].get(k) for k in stand_keys}, **credit)
                          for f in features if f['properties'].get('reference_layer') == 'forest' and on('stands')])
    # NHD runs a stream on through a pond or a lake as an "artificial path". Where the map draws the pond itself, the line stops at its shore.
    drawn_water = off_ponds(hydro['features'], [shape(f['geometry']) for f in features if f['properties'].get('reference_layer') == 'site'
                                                and f['properties'].get('site_kind') == 'pond'])
    collection('water', [feature(f, **({} if f['properties'].get('gnis_name') else {'feeder': True})) for f in drawn_water])
    collection('contours', [feature(f, index=bool(f['properties'].get('index'))) for f in contours['features']
                            if f['properties'].get('index') or f['properties'].get('elevation_ft', 1) % 20 == 0])
    def lines(geometry):
        kinds = {'LineString': lambda c: [c], 'MultiLineString': lambda c: c, 'Polygon': lambda c: c, 'MultiPolygon': lambda c: [r for p in c for r in p]}
        return [[point[:2] for point in line] for line in kinds[geometry['type']](geometry['coordinates'])]
    # Labels steer clear of the property lines that are drawn, not of a line inside the owner's land.
    owner_lines = [line for f in drawn if not f['properties']['neighbor'] for line in lines(f['geometry'])]
    def box(f):
        points = [p for line in lines(f['geometry']) for p in line]
        xs, ys = zip(*points)
        return [min(xs), min(ys), max(xs), max(ys)]
    places = []
    for f in features:
        p = f['properties']
        # A potential trail's line can be hidden, and a name left behind would float over nothing.
        if p.get('show_label') is False or kind(f) in ('trail', 'boundary', 'potential'):
            continue
        area = None if f['geometry']['type'] == 'Point' else box(f)
        anchor = p.get('label_anchor_coordinates') or p.get('label_coordinates') or (f['geometry']['coordinates'] if not area else [(area[0] + area[2]) / 2, (area[1] + area[3]) / 2])
        places.append({'id': f['id'], 'name': p['name'], 'kind': kind(f), 'anchor': anchor[:2], 'area': area,
                       'owner': (p.get('label_position_coordinates') or [None, None])[:2] if p.get('label_position_coordinates') else None,
                       'leader': bool(p.get('label_leader')), 'minZoom': style['zoom']['compact_labels'] if f['id'] in style['compact_label_ids'] else style['zoom']['neighbor_labels'] if kind(f) == 'neighbor_field' else style['zoom']['place_labels'],
                       **({'mark': p['marker_style']} if f['id'] in marked_ids else {})})
    distances = [{'id': 'distance:' + f['id'], 'text': f['properties']['app_distance_text'], 'anchor': f['properties']['app_distance_anchor_coordinates'][:2],
                  'pinned': f['properties'].get('label_position_coordinates')[:2] if f['properties'].get('label_pinned') and f['properties'].get('label_position_coordinates') else None,
                  'line': lines(f['geometry'])[0]} for f in trails if f['properties'].get('app_distance_text') and f['properties'].get('app_distance_anchor_coordinates')]
    # Fit the maintained trail network and all adopted owner parcels.
    fitted = trails + [f for f in features if kind(f) == 'boundary' and f['properties'].get('parcel_role') == 'owner']
    points = [p for f in fitted for line in lines(f['geometry']) for p in line]
    xs, ys = zip(*points)
    (native / 'layout.json').write_text(json.dumps({'fit': [min(xs), min(ys), max(xs), max(ys)],
        'terrain': [style['terrain']['bounds'][0][1], style['terrain']['bounds'][0][0], style['terrain']['bounds'][1][1], style['terrain']['bounds'][1][0]],
        'distanceZoom': style['zoom']['distances'], 'labelStyle': label_style(style['labels'], [min(xs), min(ys), max(xs), max(ys)]),
        'places': places, 'distances': distances, 'trails': [line for f in trails for line in lines(f['geometry'])],
        'water': [line for f in drawn_water for line in lines(f['geometry'])],
        'boundary': owner_lines,
        'fields': [{'id': f['id'], 'rings': lines(f['geometry'])} for f in features if kind(f) in ('meadow', 'neighbor_field')],
        'structures': [box(f) for f in features if kind(f) == 'structure'],
        'crossings': [f['geometry']['coordinates'][:2] for f in features if kind(f) == 'crossing'],
        # Marks that names keep clear of, as they do of crossings. Apps from before them don't read this.
        'landmarks': marks,
        'colors': {theme: {k: style[theme][k] for k in ('ink', 'paper', 'map', 'leader', 'neighbor_label', 'distance')} for theme in ('light', 'dark')},
        'overlays': OVERLAYS, 'switches': SWITCHES,
        # The scenery's seasons by starting date, MM-DD. An app picks `style-<theme>-<season>.json` for today; an app from before
        # them reads `style-<theme>.json`, which is the default season. Without stands there's no scenery and one style a theme.
        **({'seasons': scenery.load_palette(ENGINE)['seasons']} if on('stands') else {}),
        'site': site(CONFIG)}, separators=(',', ':')))
    palette = scenery.load_palette(ENGINE)
    for theme, image, track in (('light', 'woodland.png', '#d9361e'), ('dark', 'woodland-dark.png', '#ff7a59')):
        base = native_style({**style[theme], 'track': track, 'theme': theme}, image, style['terrain']['bounds'], STYLE_OMITTED, added)
        if not on('stands'):
            (native / f'style-{theme}.json').write_text(json.dumps(base, separators=(',', ':')))
            continue
        dump = lambda season: json.dumps(scenery.add_layers(json.loads(json.dumps(base)), theme, season, palette,
                                                            (style['light']['map'], style['dark']['map'])), separators=(',', ':'))
        (native / f'style-{theme}.json').write_text(dump(palette['default_season']))
        for season in scenery.seasons(palette):
            (native / f'style-{theme}-{season}.json').write_text(dump(season))
    write_home_overlays(native, style['terrain']['bounds'])
    write_elevation(native)
    # The Fall line switch, which the style draws and both maps label. The tractor trail study's lines, landings and brook crossing,
    # from modules/analyze_tractor_routes.py, for the Tractor trails switch; the crossing also shows with potential trails.
    if on('tractor_routes'):
        # The study's own file, with the owner's words for its crossing's card.
        study = json.loads((ROOT / 'reports/tractor-routes/web.geojson').read_text())
        (native / 'tractor_trails.geojson').write_text(json.dumps(noted(study, feature_notes(CONFIG)), separators=(',', ':')))
    terrain = DEM
    if on('fall_line'):
        (native / 'fall_line.geojson').write_text(json.dumps(fall_line([shape(f['geometry']) for f in drawn if not f['properties']['neighbor']], terrain), separators=(',', ':')))
    # The Tractor Slopes switch, on the hosted map and the phone. Apps from before it never read these three files.
    if on('equipment_slope'):
        tractor_slope.from_dem(native, [shape(f['geometry']) for f in drawn if not f['properties']['neighbor']], terrain)
    # The canopy switches' images, and the canopy heights on Dan's land for the tree card.
    if on('canopy'):
        canopy_package.write(native, [shape(f['geometry']) for f in drawn if not f['properties']['neighbor']], style['terrain']['bounds'])
    # A pack whose trees come from the lidar alone has none until trees_3d builds, after this, and then copies them in itself.
    if on('trees_3d') and (TREES_3D / 'index.json').exists():
        write_trees3d(native)
    # Reference data the app adds itself, so a phone on an older build just never reads these two files.
    if on('roads_names'):
        water_names, other_water, hills, roads = home_sources(hydro['features'])
        road_lines, names = place_name_package(style, terrain_box, [(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2],
            [line for f in trails for line in lines(f['geometry'])], [f['geometry']['coordinates'][:2] for f in features if kind(f) == 'crossing'] + marks,
            [box(f) for f in features if kind(f) == 'structure'], owner_lines,
            places + [{'anchor': d['pinned'] or d['anchor'], 'name': d['text'], 'minZoom': style['zoom']['distances']} for d in distances], water_names, other_water, hills, roads)
        collection('roads', road_lines)
        (native / 'names.json').write_text(json.dumps(names, separators=(',', ':')))
    # The plan's credit isn't what the grounds are painted from, so it's left out of their key: setting it repaints nothing.
    stands = [{**f, 'properties': {k: v for k, v in f['properties'].items() if k != 'source'}}
              for f in json.loads((native / 'forest.geojson').read_text())['features']]
    key = scenery.write(ROOT, OUT, native, stands, shared, style, style, previous_scenery, kept) if on('stands') else None
    round_package(native)
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(native.iterdir())}, key


def build():
    selection = json.loads((ROOT / 'data/map-current.json').read_text())
    revision = selection['revision']
    snapshot = ROOT / 'data/map-versions' / revision
    manifest = json.loads((snapshot / 'manifest.json').read_text())
    assert hashlib.sha256((snapshot / 'manifest.json').read_bytes()).hexdigest() == selection['manifest_sha256']
    raw = (snapshot / 'display.geojson').read_bytes()
    assert hashlib.sha256(raw).hexdigest() == manifest['files']['display.geojson']
    OUT.mkdir(parents=True, exist_ok=True)
    # Copy the complete reviewed metadata, including pinned labels and visibility.
    core_raw = (snapshot / 'core.geojson').read_bytes()
    assert hashlib.sha256(core_raw).hexdigest() == manifest['files']['core.geojson']
    raw_source = (snapshot / 'raw.geojson').read_bytes()
    assert hashlib.sha256(raw_source).hexdigest() == manifest['files']['raw.geojson']
    raw_parcels = {f['id']: f['geometry'] for f in json.loads(raw_source)['features'] if f['properties'].get('category') == 'boundary'}
    catalog = json.loads((ROOT / 'data/map-catalog.json').read_text())
    core, data = typed_inputs(json.loads(core_raw), json.loads(raw), catalog)
    refuse_unhandled(data['features'], catalog, (*DRAWS, *(layer.reference_kind for layer in map_layers.added(data['features']))), LEAVES_OUT, 'The phone package')
    shared,mobile,style=load_styles(ENGINE,CONFIG)
    lengths = measured_trails(core)
    core_by_id = {feature['id']:feature for feature in core['features']}
    for feature in data['features']:
        if feature['id'] in lengths:
            feature['properties']['app_distance_text'] = lengths[feature['id']]['text']
            source = core_by_id[feature['id']]
            anchor = source['properties'].get('label_anchor_coordinates')
            if not anchor:
                line = transform(to_m,shape(source['geometry']))
                anchor = list(transform(to_geo,line.interpolate(.5,normalized=True)).coords[0])[:2]
            feature['properties']['app_distance_anchor_coordinates'] = anchor
    trail_lines = [transform(PROJECT,shape(f['geometry'])) for f in data['features']
                   if f['properties']['feature_type'] == 'trail' and f['properties'].get('render_on_map') is not False
                   and f['properties'].get('disposition') != 'exclude']
    for feature in data['features']:
        if feature['properties']['feature_type'] != 'crossing':continue
        p = transform(PROJECT,shape(feature['geometry']))
        line = min(trail_lines, key=lambda line:line.distance(p))
        t = line.project(p)
        a,b = [line.interpolate(v) for v in (max(0,t-8),min(line.length,t+8))]
        feature['properties']['app_crossing_angle_deg'] = math.degrees(math.atan2(-(b.y-a.y),b.x-a.x))
    # The retired web view's data.js and style.js aren't written any more: no phone or browser downloaded them (December 1, 2026).
    for retired in ('data.js', 'style.js'):
        (OUT / retired).unlink(missing_ok=True)
    (OUT / 'revision.txt').write_text(revision + '\n')
    coverage=write_terrain(ROOT,OUT,shared,mobile,style)
    south_west,north_east=style['terrain']['bounds']
    previous = ROOT / 'reports/ios-map-package.json'
    previous_scenery = json.loads(previous.read_text()).get('scenery_inputs') if previous.exists() else None
    native_files, scenery_key = write_native(data, style, lengths, raw_parcels, shared, previous_scenery)
    report = {'revision': revision, 'display_sha256': manifest['files']['display.geojson'],
              'core_sha256':manifest['files']['core.geojson'],
              'feature_count': len(data['features']),
              'crossing_count':sum(f['properties']['feature_type']=='crossing' for f in data['features']),
              'style_sources':{name:hashlib.sha256(((ENGINE if name.startswith('styles/') else ROOT)/name).read_bytes()).hexdigest() for name in
                               (mobile['inherits'],'styles/mobile-map.json','styles/scenery.json','data/map-catalog.json',
                                *([OVERRIDES] if (ROOT/OVERRIDES).exists() else []))},
              'terrain':{'source':shared['reference_files']['terrain'],'source_sha256':hashlib.sha256((ROOT/shared['reference_files']['terrain']).read_bytes()).hexdigest(),
                         'valid_coverage_fraction':coverage,'bounds':[south_west,north_east]},
              'files': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.iterdir()) if p.is_file()},
              'native_files': native_files, 'scenery_inputs': scenery_key}
    (ROOT / 'reports').mkdir(exist_ok=True)
    (ROOT / 'reports/ios-map-package.json').write_text(json.dumps(report, indent=2) + '\n')
    print(f'Packaged reviewed {revision}: {len(data["features"])} features, all local resources.')


if __name__ == '__main__':
    import sys
    if sys.argv[1:] == ['--trees3d']:
        package_trees3d()
    else:
        build()
