"""How the Hillshade and Slope layers look, from ground heights. `terrain.py` draws the home map's from the DEM, and
`build_sample_map.py` the sample's from made-up heights, so the two can't drift apart."""
import math

import numpy as np

#: Light from the northwest, 45 degrees up.
ZENITH, AZIMUTH = math.radians(45), math.radians(315)
#: Slope bands in percent rise over run: transparent green for gentle ground, then amber and red as it steepens.
SLOPE_EDGES = [0, 10, 20, 30, 50, np.inf]
SLOPE_COLORS = [(72, 145, 100, 80), (196, 186, 91, 125), (235, 155, 62, 160), (217, 92, 49, 190), (159, 47, 50, 220)]


def gradients(north_first, cell_y, cell_x):
    """Height change per horizontal meter. Row 0 is the north edge, so `dy` grows southward."""
    return np.gradient(north_first, cell_y, cell_x)


def shade(dx, dy):
    """0 for ground facing away from the light, 1 for ground facing it."""
    norm = np.sqrt(dx * dx + dy * dy + 1)
    return np.clip(((-dx * np.sin(AZIMUTH) + dy * np.cos(AZIMUTH)) * np.sin(ZENITH) + np.cos(ZENITH)) / norm, 0, 1)


def slope_percent(dx, dy):
    return np.hypot(dx, dy) * 100


def hillshade_gray(values):
    """The hillshade image's gray, 35 to 245, with no data as black."""
    return np.clip(np.nan_to_num(values) * 210 + 35, 0, 255).astype('uint8')


def slope_rgba(values, ok):
    rgba = np.zeros(values.shape + (4,), dtype='uint8')
    for low, high, color in zip(SLOPE_EDGES[:-1], SLOPE_EDGES[1:], SLOPE_COLORS):
        rgba[ok & (values >= low) & (values < high)] = color
    return rgba
