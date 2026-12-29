"""Printed maintenance zone sheets: a key to all the zones, then one page per zone with its map, trails and landmarks.

    .venv/bin/python scripts/build_zone_sheets.py

Takes the zones saved on the hosted map and copies them to data/maintenance-zones.json, so other agents and machines can see them.
Until a zone is saved, or on a Mac without the deploy token, it uses that copy, or else the draft the hosted map starts from.
Rerun it after editing the zones or publishing a map revision. Writes reports/maintenance-zones/zone-sheets.pdf and .json.
"""
from pathlib import Path
import json
import sys

try:
    import reportlab
except ImportError:
    # The configured bundled runtime has it, as for the trail PDF.
    sys.path.append(str(Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"))
from PIL import Image
from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from shapely import force_2d
from shapely.geometry import LineString, Point, Polygon, box, shape
from shapely.ops import transform, unary_union

from cloud_backup import BackupFailed, Cloudflare
from map_versions import current, read, revision_dir
from smooth_trails import to_m, water_features
import property_config

ENGINE = Path(__file__).resolve().parents[1]
CONFIG = property_config.load()
#: The pack: every file this reads and writes is in it.
ROOT = CONFIG.pack_root
SNAPSHOT = ROOT / "data/maintenance-zones.json"
#: The draft the hosted map starts from; a pack without one has no zones.
SEED = ROOT / "data/zones-seed.json"
OUTPUT = ROOT / "reports/maintenance-zones/zone-sheets.pdf"
TMP = ROOT / "tmp/pdfs"

INK = HexColor("#242824")
SECONDARY = HexColor("#616661")
HAIRLINE = HexColor("#c8ccc6")
TRAIL = HexColor("#96513b")
MEADOW = HexColor("#dce8d9")
WATER = HexColor("#326e98")
PARCEL = HexColor("#a4aaa3")
STRUCTURE = HexColor("#6d716c")
WIDTH, HEIGHT = 612.0, 792.0
MARGIN = 36.0
MIN_IN_ZONE_M = 10.0  # Less is a trail touching the edge, not a trail in the zone, and would print as 0.00 mi.
WHOLE_SHARE = 0.98   # Above this a trail counts as wholly in the zone.
M_PER_MILE = 1609.344
M2_PER_ACRE = 4046.856


def load_zones(api=None):
    """The saved zones if there are any, and otherwise the last copy, or the draft. The saved zones are in the hosted map's
    database, which cloud_backup.py reaches for this repository's own pack only, once [deploy] d1_id names it; any other pack
    reads its copy or its draft."""
    if api is None and (ROOT != ENGINE or not CONFIG.deploy.d1_id):
        return saved_copy()
    try:
        rows = (api or Cloudflare()).batch(["SELECT document, version FROM zones WHERE id = 1"])[0]
    except BackupFailed:
        rows = []
    if rows:
        return {**json.loads(rows[0]["document"]), "source": "saved", "version": rows[0]["version"]}
    return saved_copy()


def saved_copy():
    if SNAPSHOT.exists():
        return json.loads(SNAPSHOT.read_text())
    seed = json.loads(SEED.read_text()) if SEED.exists() else {"zones": []}
    return {**seed, "source": "draft", "version": 0}


def ring_path(document, zone):
    path = []
    for ref in zone["ring"]:
        coords = document["lines"][ref]["coords"] if ref >= 0 else list(reversed(document["lines"][~ref]["coords"]))
        path.extend(coords[1:] if path else coords)
    return path


def zone_polygon(document, zone):
    polygon = transform(to_m, Polygon(ring_path(document, zone)))
    return polygon if polygon.is_valid else polygon.buffer(0)


def trails_in(polygon, trails):
    found = []
    for trail in trails:
        inside = trail["line"].intersection(polygon)
        if inside.length < MIN_IN_ZONE_M:
            continue
        found.append({"name": trail["name"], "length_m": inside.length, "whole": inside.length >= WHOLE_SHARE * trail["line"].length, "inside": inside})
    return sorted(found, key=lambda item: -item["length_m"])


def landmarks_in(polygon, places):
    return sorted({place["name"] for place in places if polygon.contains(place["point"])})


def title(zone):
    return f"Zone {zone['name']}" if zone["name"].isdigit() else zone["name"]


def miles(meters):
    return f"{meters / M_PER_MILE:.2f} mi"


def size_text(zone, acres="ac"):
    """A mowing zone has no trail miles to give."""
    trail = sum(item["length_m"] for item in zone["trails"])
    area = f"{zone['polygon'].area / M2_PER_ACRE:.1f} {acres}"
    return f"{miles(trail)}  ·  {area}" if trail else area


def lines_of(geometry):
    if geometry.geom_type == "LineString":
        return [geometry]
    return [line for part in getattr(geometry, "geoms", []) for line in lines_of(part)]


def rings(geometry):
    if geometry.geom_type == "Polygon":
        return [geometry.exterior, *geometry.interiors]
    if geometry.geom_type in ("LineString", "LinearRing"):
        return [geometry]
    return [ring for part in getattr(geometry, "geoms", []) for ring in rings(part)]


class Layers:
    """Everything drawn under the zones, measured in the same local meters as the zones."""

    def __init__(self, revision):
        data = read(revision_dir(revision) / "display.geojson")
        kept = [(f, transform(to_m, force_2d(shape(f["geometry"])))) for f in data["features"] if f["properties"].get("disposition") != "exclude" and f["properties"].get("render_on_map") is not False]
        self.trails = [{"name": f["properties"]["name"], "line": g} for f, g in kept if f["properties"].get("category") == "existing" and g.geom_type == "LineString"]
        self.meadows = [g for f, g in kept if f["properties"].get("place_role") in ("destination area", "neighbor field")]
        self.structures = [g for f, g in kept if f["properties"].get("place_role") == "structure"]
        self.parcels = [g for f, g in kept if f["properties"].get("category") == "boundary"]
        self.places = [{"name": f["properties"]["name"], "point": g if g.geom_type == "Point" else g.representative_point()} for f, g in kept
                       if f["properties"].get("category") == "points" and f["properties"].get("place_role") != "neighbor field"]
        self.water = [transform(to_m, force_2d(shape(f["geometry"]))) for f in water_features(ROOT) if f["geometry"]["type"] in ("LineString", "MultiLineString")]
        self.contours = [transform(to_m, force_2d(shape(f["geometry"]))) for f in read(ROOT / "data/contours-10ft.geojson")["features"] if f["properties"].get("index")]
        terrain = read(ROOT / "reports/terrain-inventory.json")["display_layers"]["hillshade"]
        TMP.mkdir(parents=True, exist_ok=True)
        shade = Image.open(ROOT / "review-map" / terrain["url"]).convert("RGBA")
        paper = Image.new("RGBA", shade.size, "white")
        paper.alpha_composite(shade)
        self.relief = TMP / "zone-sheet-relief.png"
        Image.blend(Image.new("RGB", shade.size, "white"), paper.convert("RGB"), 0.15).save(self.relief)
        (south, west), (north, east) = terrain["bounds"]
        self.relief_box = (*to_m(west, south), *to_m(east, north))


class View:
    """A rectangle of the page showing a rectangle of the ground, with the scale fixed by whichever side fills first."""

    def __init__(self, c, frame, bounds, pad_m):
        self.c, self.frame = c, frame
        x1, y1, x2, y2 = bounds[0] - pad_m, bounds[1] - pad_m, bounds[2] + pad_m, bounds[3] + pad_m
        left, bottom, right, top = frame
        self.scale = min((right - left) / (x2 - x1), (top - bottom) / (y2 - y1))
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        self.origin = (left + right) / 2 - cx * self.scale, (bottom + top) / 2 - cy * self.scale
        half_w, half_h = (right - left) / 2 / self.scale, (top - bottom) / 2 / self.scale
        self.ground = box(cx - half_w, cy - half_h, cx + half_w, cy + half_h)

    def xy(self, x, y):
        return self.origin[0] + x * self.scale, self.origin[1] + y * self.scale

    def path(self, geometry):
        path = self.c.beginPath()
        for ring in rings(geometry):
            coords = list(ring.coords)
            path.moveTo(*self.xy(*coords[0]))
            for point in coords[1:]:
                path.lineTo(*self.xy(*point))
            if ring.is_ring:
                path.close()
        return path

    def draw(self, geometries, stroke=None, width=0.5, fill=None, dash=None):
        c = self.c
        c.saveState()
        if stroke is not None:
            c.setStrokeColor(stroke)
            c.setLineWidth(width)
            c.setLineCap(1)
            c.setLineJoin(1)
        if fill is not None:
            c.setFillColor(fill)
        if dash:
            c.setDash(*dash)
        for geometry in geometries:
            if geometry.intersects(self.ground):
                c.drawPath(self.path(geometry), stroke=int(stroke is not None), fill=int(fill is not None))
        c.restoreState()

    def base(self, layers):
        c = self.c
        left, bottom, right, top = self.frame
        clip = c.beginPath()
        clip.rect(left, bottom, right - left, top - bottom)
        c.clipPath(clip, stroke=0)
        x1, y1, x2, y2 = layers.relief_box
        a, b = self.xy(x1, y1), self.xy(x2, y2)
        c.drawImage(ImageReader(str(layers.relief)), a[0], a[1], width=b[0] - a[0], height=b[1] - a[1], mask="auto")
        self.draw(layers.contours, stroke=Color(0.45, 0.48, 0.44, alpha=0.3), width=0.3)
        self.draw(layers.meadows, stroke=None, fill=MEADOW)
        self.draw(layers.parcels, stroke=PARCEL, width=0.5, dash=([3, 2], 0))
        self.draw(layers.water, stroke=WATER, width=0.7)
        self.draw(layers.structures, stroke=STRUCTURE, width=0.4, fill=STRUCTURE)
        self.draw([trail["line"] for trail in layers.trails], stroke=TRAIL, width=1.5)

    def text(self, x, y, value, size, bold=False, color=INK):
        font = "Helvetica-Bold" if bold else "Helvetica"
        c = self.c
        for mode, line in ((1, 2.4), (0, 0)):
            t = c.beginText(x - stringWidth(value, font, size) / 2, y - size * 0.35)
            t.setFont(font, size)
            t.setTextRenderMode(mode)
            c.saveState()
            if mode:
                c.setStrokeColor(white)
                c.setLineWidth(line)
                c.setLineJoin(1)
            c.setFillColor(color)
            t.textLine(value)
            c.drawText(t)
            c.restoreState()


def place_label(view, placed, line, name, size=7.5):
    """Along the longest piece in the zone, at the first spot clear of the other names. The list below has any that don't fit."""
    width = stringWidth(name, "Helvetica", size) + 6
    left, bottom, right, top = view.frame
    for share in (0.5, 0.35, 0.65, 0.2, 0.8):
        point = line.interpolate(share, normalized=True)
        x, y = view.xy(point.x, point.y)
        y += 7
        label = box(x - width / 2, y - 6, x + width / 2, y + 6)
        if label.bounds[0] >= left + 2 and label.bounds[2] <= right - 2 and label.bounds[1] >= bottom + 2 and label.bounds[3] <= top - 2 and not any(label.intersects(other) for other in placed):
            placed.append(label)
            view.text(x, y, name, size)
            return True
    return False


def footer(c, document, revision):
    c.setFillColor(SECONDARY)
    c.setFont("Helvetica", 8)
    c.drawString(MARGIN, 26, f"{CONFIG.property.name} · {'Draft zones' if document['source'] == 'draft' else 'Zones, version ' + str(document['version'])} · Map {revision}")


def key_page(c, document, zones, layers, revision):
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(MARGIN, 748, "Maintenance zones")
    total = sum(item["length_m"] for zone in zones for item in zone["trails"])
    c.setFont("Helvetica", 11)
    c.drawRightString(WIDTH - MARGIN, 750, f"{miles(total)} of trail")
    frame = (MARGIN, 210, WIDTH - MARGIN, 736)
    view = View(c, frame, unary_union([zone["polygon"] for zone in zones]).bounds, 40)
    c.saveState()
    view.base(layers)
    view.draw([zone["polygon"] for zone in zones], stroke=INK, width=1.1)
    for zone in zones:
        point = zone["polygon"].representative_point()
        view.text(*view.xy(point.x, point.y), zone["name"], 9, bold=True)
    c.restoreState()
    per_column = (len(zones) + 1) // 2
    for column in range(2):
        x = MARGIN + column * (WIDTH - 2 * MARGIN) / 2
        right = x + (WIDTH - 2 * MARGIN) / 2 - 18
        for row, zone in enumerate(zones[column * per_column:(column + 1) * per_column]):
            y = 190 - row * 18
            c.setFillColor(INK)
            c.setFont("Helvetica", 10)
            c.drawString(x, y, title(zone))
            c.setFillColor(SECONDARY)
            c.drawRightString(right, y, size_text(zone))
    footer(c, document, revision)
    c.showPage()


def zone_page(c, document, zone, zones, layers, revision):
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(MARGIN, 748, title(zone))
    c.setFont("Helvetica", 11)
    c.drawRightString(WIDTH - MARGIN, 750, size_text(zone, "acres"))
    frame = (MARGIN, 330, WIDTH - MARGIN, 736)
    view = View(c, frame, zone["polygon"].bounds, 45)
    c.saveState()
    view.base(layers)
    # The rest of the map fades back, so this zone is what reads.
    fade = box(*view.ground.bounds).difference(zone["polygon"])
    c.saveState()
    c.setFillColor(Color(1, 1, 1, alpha=0.62))
    c.drawPath(view.path(fade), stroke=0, fill=1, fillMode=0)
    c.restoreState()
    others = [other for other in zones if other is not zone]
    view.draw([other["polygon"] for other in others], stroke=SECONDARY, width=0.5)
    view.draw([zone["polygon"]], stroke=INK, width=1.8)
    placed = []
    for other in others:
        point = other["polygon"].intersection(view.ground).representative_point() if other["polygon"].intersects(view.ground) else None
        if point is not None and not point.is_empty:
            x, y = view.xy(point.x, point.y)
            view.text(x, y, other["name"], 9, color=SECONDARY)
            placed.append(box(x - 22, y - 7, x + 22, y + 7))
    for place in layers.places:
        if zone["polygon"].contains(place["point"]):
            x, y = view.xy(place["point"].x, place["point"].y)
            c.setFillColor(INK)
            c.circle(x, y, 1.8, stroke=0, fill=1)
            place_label(view, placed, LineString([(place["point"].x, place["point"].y), (place["point"].x + 0.001, place["point"].y)]), place["name"], 8)
    for item in zone["trails"]:
        place_label(view, placed, max(lines_of(item["inside"]), key=lambda piece: piece.length), item["name"])
    c.restoreState()

    y = 306
    if zone["trails"]:
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(MARGIN, y, "Trails")
    middle = MARGIN + (WIDTH - 2 * MARGIN) * 0.56
    for item in zone["trails"]:
        y -= 19
        c.setStrokeColor(INK)
        c.setLineWidth(0.7)
        c.rect(MARGIN, y - 2, 10, 10, stroke=1, fill=0)
        c.setFillColor(INK)
        c.setFont("Helvetica", 10)
        c.drawString(MARGIN + 17, y, item["name"])
        c.setFillColor(SECONDARY)
        c.drawRightString(middle - 18, y, ("" if item["whole"] else "part  ·  ") + miles(item["length_m"]))
    x = middle
    y = 306
    if zone["landmarks"]:
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(x, y, "Landmarks")
        c.setFont("Helvetica", 10)
        for name in zone["landmarks"]:
            y -= 15
            c.drawString(x, y, name)
        y -= 26
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(x, y, "Date and notes")
    c.setStrokeColor(HAIRLINE)
    c.setLineWidth(0.5)
    y -= 24
    while y > 44:
        c.line(x, y, WIDTH - MARGIN, y)
        y -= 24
    footer(c, document, revision)
    c.showPage()


def build(document, revision, output=OUTPUT):
    layers = Layers(revision)
    zones = []
    for zone in document["zones"]:
        polygon = zone_polygon(document, zone)
        zones.append({"name": zone["name"], "polygon": polygon, "trails": trails_in(polygon, layers.trails), "landmarks": landmarks_in(polygon, layers.places)})
    output.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(output), pagesize=(WIDTH, HEIGHT), pageCompression=1, invariant=1)
    c.setTitle(f"{CONFIG.property.name} - Maintenance Zones")
    c.setAuthor(CONFIG.property.name)
    key_page(c, document, zones, layers, revision)
    for zone in zones:
        zone_page(c, document, zone, zones, layers, revision)
    c.save()
    return zones, layers


def summary(document, revision, zones, layers):
    land = unary_union([zone["polygon"] for zone in zones])
    inside = sum(trail["line"].intersection(land).length for trail in layers.trails)
    counted = sum(item["length_m"] for zone in zones for item in zone["trails"])
    return {
        "map_revision": revision, "zones_source": document["source"], "zones_version": document["version"],
        "trail_miles_inside_zones": round(inside / M_PER_MILE, 3), "trail_miles_on_sheets": round(counted / M_PER_MILE, 3),
        "acres": round(land.area / M2_PER_ACRE, 1),
        "trails_outside_every_zone": sorted(trail["name"] for trail in layers.trails if trail["line"].intersection(land).length < MIN_IN_ZONE_M),
        "zones": [{"name": zone["name"], "acres": round(zone["polygon"].area / M2_PER_ACRE, 1), "landmarks": zone["landmarks"],
                   "trails": [{"name": item["name"], "miles": round(item["length_m"] / M_PER_MILE, 3), "whole": item["whole"]} for item in zone["trails"]]} for zone in zones],
    }


def main():
    document = load_zones()
    if not document["zones"]:
        # A new pack has none until its owner draws them on the hosted map, or puts a draft in data/zones-seed.json.
        print(f"No maintenance zones yet ({document['source']}), so no zone sheets.")
        return
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(json.dumps(document, indent=1) + "\n")
    revision = current()["revision"]
    zones, layers = build(document, revision)
    report = summary(document, revision, zones, layers)
    OUTPUT.with_suffix(".json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(zones) + 1} pages from {document['source']} zones on {revision}: {report['trail_miles_on_sheets']} mi, {report['acres']} acres. {OUTPUT}")


if __name__ == "__main__":
    main()
