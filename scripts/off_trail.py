"""Find the parts of a recording that no mapped trail covers, once each.

Matching is the hike analysis's own, close to a trail and running along it, so the two can't disagree about what's on trail.
Out-and-backs and repeat passes keep only their first pass. All distances are metres along a line in the local projection.
"""
import numpy as np
from shapely import STRtree

from analyze_hike_tracks import MIN_RUN_M, STEP_M, match, resample

MIN_STRETCH_M = 50.0     # Shorter wanders are GPS noise or stepping aside.
MIN_FARTHEST_M = 15.0    # A stretch that never gets this far from a trail is that trail, recorded badly.
REPEAT_M = 10.0          # About 2.5 times the 4 m cross-track GPS range, as for matching a trail.
REPEAT_GAP = 8           # Stations nearer than this along a line can't be it repeating itself: 16 m.
MIN_REPEAT_M = 30.0


def _piece(line):
    """The hike analysis's input: x, y, then anything increasing in place of time."""
    xy = np.array(line.coords)[:, :2]
    along = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))])
    return np.column_stack([xy, along, np.zeros(len(xy))])


def _runs(mask):
    i, n, runs = 0, len(mask), []
    while i < n:
        if not mask[i]:
            i += 1
            continue
        j = i
        while j < n and mask[j]:
            j += 1
        runs.append((i, j))
        i = j
    return runs


def _off(matched):
    """Stations off every trail. A short touch of a trail between two off-trail runs doesn't count as being on it."""
    on = np.array([m['state'] != 'off' for m in matched])
    off = ~on
    for i, j in _runs(on):
        if (j - i) * STEP_M < MIN_RUN_M and i > 0 and j < len(on):
            off[i:j] = True
    return off


def _first_pass(xy, earlier):
    """Which stations of a stretch are new, given stations already kept."""
    new = np.ones(len(xy), bool)
    for k in range(len(xy)):
        before = xy[:max(0, k - REPEAT_GAP)][new[:max(0, k - REPEAT_GAP)]]
        pool = np.concatenate([earlier, before])
        if len(pool) and np.min(np.hypot(*(pool - xy[k]).T)) <= REPEAT_M:
            new[k] = False
    # A tight corner brings a line near itself briefly. Only going back over ground keeps it close for this long.
    for a, b in _runs(~new):
        if (b - a) * STEP_M < MIN_REPEAT_M:
            new[a:b] = True
    return new


def _without_hook(xy):
    """How much of a run to keep: the start of a return leg is too close along the line for the repeat test to see."""
    end = len(xy)
    while end > REPEAT_GAP + 2 and np.min(np.hypot(*(xy[:end - REPEAT_GAP] - xy[end - 1]).T)) <= REPEAT_M:
        end -= 1
    return end


def stretches(lines, trails, recorded=None):
    """For each LineString, the (start, end) metres along it that are new.

    A recording has to show a real stretch. A drawn line nowhere on a trail is all new, however short: someone drew it on purpose."""
    recorded = recorded or [False] * len(lines)
    records = [{'line': line} for line in trails]
    tree = STRtree([r['line'] for r in records]) if records else None
    kept, result = np.empty((0, 2)), []
    for line, is_recording in zip(lines, recorded):
        stations = resample(_piece(line)) if tree is not None else None
        if stations is None:
            result.append([] if is_recording and tree is not None else [(0.0, line.length)])
            continue
        matched = match(stations, records, tree)
        off = _off(matched)
        if off.all() and not is_recording:
            result.append([(0.0, line.length)])
            kept = np.concatenate([kept, stations['xy']])
            continue
        spans, last = [], len(matched)
        for i, j in _runs(off):
            for a, b in _runs(_first_pass(stations['xy'][i:j], kept)):
                b = a + _without_hook(stations['xy'][i + a:i + b])
                if (b - a) * STEP_M < MIN_STRETCH_M or max(m['nearest_m'] for m in matched[i + a:i + b]) < MIN_FARTHEST_M:
                    continue
                kept = np.concatenate([kept, stations['xy'][i + a:i + b]])
                spans.append((float((i + a) * STEP_M), line.length if i + b == last else float((i + b - 1) * STEP_M)))
        result.append(spans)
    return result
