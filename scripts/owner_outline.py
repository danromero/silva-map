"""The owner's land as the maps draw it: one outline around all of the owned parcels.

A line between two of the owner's own parcels isn't a property line, so the hosted map, the phone and the trail PDF draw
only the outside of all of them, by the owner's requests on November 9, 2026.

Two parcels that share a line can be mapped a little apart: overlapping in places, with a thin gap in others. So the
outline fills thin gaps that lie between two parcels, leaving every outside edge as its source maps it.

Only the drawing changes. Every revision, the GIS package and the desktop parcel inspector keep each parcel.
"""
from shapely.geometry import shape
from shapely.ops import transform, unary_union

from smooth_trails import to_geo, to_m

OWNED = 'Owned land'
SEAM_GAP_M = 3     # A gap between two owned parcels up to twice this wide is the mapping, not land.
SEAM_MIN_M2 = 1    # Smaller slivers are rounding where edges meet.


def outline(parcels):
    """The outside of these parcels, in longitude and latitude. A lone parcel keeps its geometry exactly."""
    if len(parcels) == 1:
        return shape(parcels[0]['geometry'])
    pieces = [transform(to_m, shape(f['geometry'])) for f in parcels]
    merged = unary_union(pieces)
    closed = merged.buffer(SEAM_GAP_M, join_style='mitre').buffer(-SEAM_GAP_M, join_style='mitre')
    gaps = closed.difference(merged)
    # Fill only gaps that lie between two of the parcels, so every outside edge stays as its source maps it.
    seams = [gap for gap in getattr(gaps, 'geoms', [gaps]) if gap.area >= SEAM_MIN_M2
             and sum(gap.distance(piece) < .01 for piece in pieces) >= 2]
    return transform(to_geo, unary_union([merged, *seams]))


def property_outlines(boundaries):
    """(name, parcel features, outline) for the owned parcels together and for each other boundary feature.

    `boundaries` are boundary features other than neighbors. Earlier revisions' onX outline and reference parcels
    have no `parcel_role: owner`, so each stays its own."""
    groups = {}
    for f in boundaries:
        groups.setdefault(OWNED if f['properties'].get('parcel_role') == 'owner' else f['id'], []).append(f)
    return [(name, parcels, outline(parcels)) for name, parcels in groups.items()]

