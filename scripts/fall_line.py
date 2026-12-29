"""The fall line: one straight line from the highest ground on the owner's land to the lowest, for the hosted map's switch.

The owner asked for it on November 9, "top to bottom the highest to lowest point on the property in a single line". Both
ends come from the USGS 1 m bare-earth DEM ([terrain] dem_file), taking the highest and lowest cell centers inside the
owned outline.

It isn't the way water runs: water from the top can leave in another direction within a few metres. And because it's
drawn straight rather than kept inside, it can cross a neighbor's land where the outline has a notch.

The ends move only with the outline, so this is rebuilt with the map package. Phones don't read it.
"""
import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.features import geometry_mask
from shapely import transform
from shapely.geometry import LineString, mapping
from shapely.ops import unary_union

FEET = 3.28084


def fall_line(outlines, dem_path):
    """The fall line for the highest and lowest DEM cells inside these outlines."""
    with rasterio.open(dem_path) as dem:
        heights = dem.read(1, masked=True)
        to_dem = Transformer.from_crs('EPSG:4326', dem.crs, always_xy=True)
        to_geo = Transformer.from_crs(dem.crs, 'EPSG:4326', always_xy=True)
        land = transform(unary_union(list(outlines)), lambda c: np.column_stack(to_dem.transform(c[:, 0], c[:, 1])))
        outside = geometry_mask([mapping(land)], heights.shape, dem.transform)
        inside = np.ma.array(heights, mask=np.ma.getmaskarray(heights) | outside)
        assert inside.count(), 'The DEM does not cover the property.'
        ends = []
        for index in (inside.argmax(), inside.argmin()):
            row, col = np.unravel_index(index, inside.shape)
            x, y = dem.xy(row, col)
            ends.append(((x, y), list(to_geo.transform(x, y)), float(inside[row, col])))
    (high_xy, high, high_m), (low_xy, low, low_m) = ends
    return features(high, high_m, low, low_m, LineString([high_xy, low_xy]).length)


def features(high, high_m, low, low_m, length_m):
    """A line feature from the high end to the low one, then a point for each, from their longitude and latitude, heights
    in meters and the horizontal distance between them. The sample map makes its own the same way.

    Elevations in feet are rounded first, so the drop is always the difference of the two numbers the map shows."""
    high, low = [[round(value, 7) for value in at] for at in (high, low)]
    high_ft, low_ft = round(high_m * FEET), round(low_m * FEET)
    drop_m = high_m - low_m
    line = {'high_ft': high_ft, 'low_ft': low_ft, 'drop_ft': high_ft - low_ft, 'drop_m': round(drop_m, 2),
            'length_m': round(length_m, 1), 'grade_pct': round(100 * drop_m / length_m, 1) if length_m else 0}
    point = lambda at, end, meters, feet: {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': at},
                                           'properties': {'end': end, 'elevation_m': round(meters, 2), 'elevation_ft': feet}}
    return {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'geometry': {'type': 'LineString', 'coordinates': [high, low]}, 'properties': line},
        point(high, 'high', high_m, high_ft), point(low, 'low', low_m, low_ft)]}
