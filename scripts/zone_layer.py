"""Maintenance zones as the desktop map and the trail PDF draw them. Read only: editing stays on the hosted map.

The zones are shared lines, each drawn once, with a name for each ring. The map shows the saved zones when this Mac can read
them. The PDF always uses the copy in Git, so it can be rebuilt the same anywhere.
"""
from math import hypot
import json

from shapely import force_2d
from shapely.geometry import LineString, Point, Polygon, box, shape
from shapely.ops import linemerge, polylabel, transform, unary_union
from shapely.prepared import prep

import map_versions as versions
from build_zone_sheets import SNAPSHOT, load_zones, ring_path, saved_copy, zone_polygon
from cloud_backup import Cloudflare
from smooth_trails import to_geo, to_m

READ_SECONDS = 4     # The switch shouldn't wait on a slow network, so one quick try and then the copy in Git.
MAP_NAME_M = 90, 28  # About a name's size where the map starts to read: zoom 16, 13 px type.
OUTLINE_CLEAR_M = 1  # A locked line this close to a drawn outline is that outline.
ZONE_REACH_M = 3     # Two zones meet along a line where both come this close to it.
SHORTEST_M = 5       # A shorter leftover is where a line leaves the outline or a division ends.
TRAIL_CLEAR_M = 6


def zones_now(connect=lambda: Cloudflare(timeout=READ_SECONDS, attempts=1)):
    """The saved zones if this Mac can read them, and otherwise the copy in Git."""
    try:
        return load_zones(connect())
    except Exception:  # No token, no network or an answer that doesn't parse all mean the same thing here.
        return saved_copy()


def snapshot(path=SNAPSHOT):
    """The copy in Git and its outline, or None for a project without a usable one."""
    try:
        document = json.loads(path.read_text())
        return document, outline(document)
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def outline(document):
    """In longitude and latitude: the lines to draw, each once, and each zone's name and shape.

    A locked line is an owned parcel's edge, which both maps already draw, and a line no zone uses has nothing to divide.
    The trail PDF draws only the outside of Dan's land, so it adds back `locked_divisions`.
    """
    used = sorted({ref if ref >= 0 else ~ref for zone in document["zones"] for ref in zone["ring"]})
    lines = [LineString(document["lines"][index]["coords"]) for index in used if not document["lines"][index].get("locked")]
    zones = []
    for zone in document["zones"]:
        polygon = Polygon(ring_path(document, zone))
        polygon = polygon if polygon.is_valid else polygon.buffer(0)
        zones.append((zone["name"], max(getattr(polygon, "geoms", [polygon]), key=lambda part: part.area)))
    return lines, zones


def locked_divisions(document, outlines):
    """Where two zones meet along a locked line that no outline draws, each stretch once, in longitude and latitude.

    The trail PDF leaves locked lines, owned parcel edges, to the parcel outline. That outline goes
    around all of the owner's land, so zones meeting along a line inside it would run together without these. A stretch
    with the same zone on both sides isn't drawn: it's a spur the zone builder left, and two mapped edges of one line,
    a little apart, draw as one."""
    used = sorted({ref if ref >= 0 else ~ref for zone in document["zones"] for ref in zone["ring"]})
    edge = unary_union([transform(to_m, g).boundary for g in outlines]).buffer(OUTLINE_CLEAR_M)
    reach = [zone_polygon(document, zone).buffer(ZONE_REACH_M) for zone in document["zones"]]  # Already in meters.
    between = unary_union([a.intersection(b) for i, a in enumerate(reach) for b in reach[i + 1:] if a.intersects(b)])
    stretches = lambda g: [part for part in getattr(g, "geoms", [g]) if part.geom_type == "LineString" and part.length >= SHORTEST_M]
    found = [piece for index in used if document["lines"][index].get("locked")
             for piece in stretches(linemerge_any(transform(to_m, LineString(document["lines"][index]["coords"])).difference(edge).intersection(between)))]
    kept = []
    for piece in sorted(found, key=lambda line: -line.length):
        kept += stretches(piece.difference(unary_union(kept).buffer(ZONE_REACH_M))) if kept else [piece]
    return [transform(to_geo, line) for line in kept]


def linemerge_any(geometry):
    """Join touching stretches of a line, whatever an overlay handed back."""
    flat = lambda g: [line for part in getattr(g, "geoms", [g]) for line in (flat(part) if hasattr(part, "geoms") else [part])
                      if line.geom_type == "LineString" and not line.is_empty]
    lines = flat(geometry)
    return linemerge(lines) if lines else geometry


def name_spot(polygon, width, height, blocked):
    """Where a name of this size goes: nearest the zone's middle, wholly inside if it fits, and never on anything blocked."""
    middle = polylabel(polygon, tolerance=height / 2)
    left, bottom, right, top = polygon.bounds
    step = height / 2
    spots = sorted(((left + i * step, bottom + j * step) for i in range(int((right - left) / step) + 1) for j in range(int((top - bottom) / step) + 1)),
                   key=lambda p: hypot(p[0] - middle.x, p[1] - middle.y))
    area, partly = prep(polygon), None
    for x, y in spots:
        label = box(x - width / 2, y - height / 2, x + width / 2, y + height / 2)
        if not area.contains(Point(x, y)) or blocked(label):
            continue
        if area.contains(label):
            return x, y
        partly = partly or (x, y)
    return partly


def map_layer(document, trails):
    """What the page draws. Trails are in meters; a name with no spot clear of them goes at the zone's middle."""
    lines, zones = outline(document)
    trail_area = prep(unary_union(trails).buffer(TRAIL_CLEAR_M)) if trails else None
    named = []
    for name, polygon in zones:
        ground = transform(to_m, polygon)
        spot = name_spot(ground, *MAP_NAME_M, lambda label: bool(trail_area and trail_area.intersects(label)))
        x, y = spot or polylabel(ground, tolerance=MAP_NAME_M[1]).coords[0]
        named.append({"name": name, "label": [round(value, 7) for value in to_geo(x, y)]})
    return {"source": document["source"], "version": document["version"], "lines": [[list(c[:2]) for c in line.coords] for line in lines], "zones": named}


def map_zones():
    """Reads the current trails without the project lock: a revision never changes once it's written."""
    revision = versions.current()["revision"]
    display = versions.read(versions.revision_dir(revision) / "display.geojson")
    trails = [transform(to_m, force_2d(shape(f["geometry"]))) for f in display["features"] if f["properties"].get("category") == "existing" and f["geometry"]["type"] == "LineString"]
    return map_layer(zones_now(), trails)
