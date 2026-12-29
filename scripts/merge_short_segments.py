"""Join trails end to end at their shared points, so no vertex moves: what combining trails uses."""
#: How far apart, in degrees, two ends may be and still be one point: about 0.1 mm. Some ends on the map differ only in the
#: last digits, floating-point noise from earlier edits, and look joined. cloud/src/trail-edits.ts and
#: cloud/src/client/trail-chain.ts use the same number.
END_TOLERANCE = 1e-9


def meets(a, b):
    """Two points are one end: the same to within END_TOLERANCE, east and north."""
    return abs(a[0] - b[0]) <= END_TOLERANCE and abs(a[1] - b[1]) <= END_TOLERANCE


def join(lines):
    """Concatenate lines in order, flipping each to meet the last at a shared point.

    Where the ends differ in the last digits, the joined line keeps the earlier piece's, so the point appears once."""
    first, second = lines[0], lines[1]
    merged = list(first if meets(first[-1], second[0]) or meets(first[-1], second[-1]) else first[::-1])
    for line in lines[1:]:
        if meets(merged[-1], line[0]):
            merged += line[1:]
        elif meets(merged[-1], line[-1]):
            merged += line[::-1][1:]
        else:
            raise ValueError(f'Pieces do not share an endpoint at {merged[-1]}')
    return merged
