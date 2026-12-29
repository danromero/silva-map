"""Propose trail centerline refinements from phone hikes. A report-only prototype: it writes reports and changes no map data.

Each hike is matched to the maintained trails. A stretch counts as a pass of a trail only if it runs close to the trail, in the
trail's direction, along it without jumping, for at least MIN_RUN_M. Everything else is off trail and contributes nothing, so
leaving a trail without saying so can't drag it. A guard is cut from each pass's ends, where it joins or leaves the trail.

A hike can sit to one side of its direction of travel everywhere, from how the phone was carried. That side bias is measured
from all of the hike's passes together and removed. What's left more than EXCURSION_M from the trail is treated as walking
beside it and dropped, which catches leaving a trail without going far.

The current centerline is the prior: it counts as the independent recording days it was averaged from. Passes on one day share
GPS error, so each day counts once wherever it covers a trail. Offsets are combined by a weighted average smoothed along the
trail, capped, and tapered to nothing at junctions and ends, so shared junctions stay exact. Display smoothing still runs
afterwards on any revision built from this, as it does now.

Run from the project root, with hike files copied from the phone:
    .venv/bin/python scripts/analyze_hike_tracks.py tmp/phone-hikes-after/walk.json tmp/phone-hikes-after/utv.json
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import argparse
import hashlib
import json
import math
import sys
import warnings

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from shapely import STRtree, force_2d
from shapely.geometry import LineString, Point, shape
from shapely.ops import transform, unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent))
from smooth_trails import to_geo, to_m  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
warnings.filterwarnings('ignore', category=DeprecationWarning)
APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)

# Fixes
MAX_ACCURACY_M = 12.0      # The phone reports 4.7 m on most fixes; the first fix of a hike is often 15 m.
MIN_SPEED_M_S = 0.3        # Standing still scatters fixes around one spot.
MAX_GAP_S, MAX_GAP_M = 20.0, 40.0
STEP_M = 2.0
# Matching
MATCH_M = 10.0             # About 2.5 times the 4 m cross-track 95% range in gps-error-analysis.json, plus side bias.
MAX_ANGLE_DEG = 35.0
AMBIGUOUS_M = 3.0          # Two aligned trails this close in distance: don't guess.
MIN_RUN_M = 50.0
GUARD_M = 15.0             # Cut from each end of a pass.
MIN_OFF_TRAIL_M = 30.0
# Side bias and walking beside a trail
MIN_BIAS_PASSES = 6        # Fewer, and the hike's side bias isn't measured or removed.
EXCURSION_M = 6.0          # After side bias, three times the 2 m per-pass GPS error.
DRIFT_M = 2.5              # A pass end this far from the pass's median offset is trimmed as drifting off.
MIN_PIECE_M = 20.0
# Combining
SMOOTH_M = 8.0             # Gaussian sigma along the trail.
MAX_SHIFT_M = 3.0          # Per refinement, like the cap in refine_network.averaged_paths.
TAPER_M = 20.0             # From any junction or trail end.
REVIEW_SHIFT_M = 2.0
REVIEW_SPREAD_M = 4.0


def apple_time(seconds):
    return APPLE_EPOCH + timedelta(seconds=seconds)


def local(t):
    return apple_time(t).astimezone().strftime('%H:%M')


def load_trails(revision):
    core = json.loads((ROOT / f'data/map-versions/{revision}/core.geojson').read_text())
    trails = []
    for f in core['features']:
        p = f['properties']
        if p.get('category') == 'existing' and f['geometry']['type'] == 'LineString':
            trails.append({'id': f['id'], 'name': p['name'], 'line': transform(to_m, force_2d(shape(f['geometry'])))})
    return trails


def junction_points(trails):
    """Every trail end, and every place two trails touch, including a trail ending part way along another."""
    points = []
    lines = [t['line'] for t in trails]
    for i, a in enumerate(lines):
        points.extend([Point(a.coords[0]), Point(a.coords[-1])])
        for b in lines[i + 1:]:
            hit = a.intersection(b)
            points.extend(getattr(hit, 'geoms', [hit]) if not hit.is_empty else [])
    return [p if p.geom_type == 'Point' else p.centroid for p in points]


def prior_days():
    """Independent recording days behind each trail, from the GPS error report. Missing means one."""
    path = ROOT / 'reports/gps-error-analysis.json'
    if not path.exists():
        return {}
    return {r['trail']: max(1.0, float(r['median_days'])) for r in json.loads(path.read_text())['trails']}


def load_hike(path):
    data = json.loads(Path(path).read_text())
    started = apple_time(data['startedAt'])
    pieces, counts = [], defaultdict(int)
    for segment in data['segments']:
        rows = []
        for p in segment:
            counts['fixes'] += 1
            if p['accuracy'] < 0 or p['accuracy'] > MAX_ACCURACY_M:
                counts['dropped_accuracy'] += 1
                continue
            x, y = to_m(p['coordinate']['longitude'], p['coordinate']['latitude'])
            rows.append((x, y, p['timestamp'], p['accuracy']))
        if not rows:
            continue
        a = np.array(rows)
        # Drop fixes while standing still: speed across the neighbouring fixes.
        keep = np.ones(len(a), bool)
        for i in range(len(a)):
            j, k = max(0, i - 1), min(len(a) - 1, i + 1)
            dt = a[k, 2] - a[j, 2]
            if dt > 0 and math.hypot(a[k, 0] - a[j, 0], a[k, 1] - a[j, 1]) / dt < MIN_SPEED_M_S:
                keep[i] = False
        counts['dropped_still'] += int((~keep).sum())
        a = a[keep]
        # Split where the recording jumps, so a gap is never interpolated as walking.
        start = 0
        for i in range(1, len(a) + 1):
            if i == len(a) or a[i, 2] - a[i - 1, 2] > MAX_GAP_S or math.hypot(*(a[i, :2] - a[i - 1, :2])) > MAX_GAP_M:
                if i - start >= 2:
                    pieces.append(a[start:i])
                start = i
    # Hikes saved before kinds existed have no activity; the file name is the better label then.
    # The day keeps two hikes of one kind apart in the report.
    day = started.astimezone().date().isoformat()
    label = f"{data.get('activity') or Path(path).stem} {day}"
    return {'path': str(path), 'id': data['id'], 'name': data.get('name'), 'label': label,
            'started': started, 'day': day, 'pieces': pieces, 'counts': dict(counts)}


def resample(piece):
    line = LineString(piece[:, :2])
    if line.length < STEP_M * 3:
        return None
    s = np.arange(0, line.length, STEP_M)
    xy = np.array([line.interpolate(d).coords[0] for d in s])
    # Time at each station, from the fixes' distance along the line.
    along = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(piece[:, :2], axis=0).T))])
    t = np.interp(s, along, piece[:, 2])
    ahead = np.array([line.interpolate(min(d + 6, line.length)).coords[0] for d in s])
    behind = np.array([line.interpolate(max(d - 6, 0)).coords[0] for d in s])
    tangent = ahead - behind
    tangent /= np.maximum(np.linalg.norm(tangent, axis=1, keepdims=True), 1e-9)
    return {'xy': xy, 't': t, 'tangent': tangent}


def trail_frame(line, s):
    ahead, behind = line.interpolate(min(s + 3, line.length)), line.interpolate(max(s - 3, 0))
    tangent = np.array([ahead.x - behind.x, ahead.y - behind.y])
    return tangent / max(np.linalg.norm(tangent), 1e-9)


def match(stations, trails, tree):
    """For each station: the trail it runs along, its chainage and signed offset (left of the trail positive), or why not."""
    out = []
    for point_xy, tangent in zip(stations['xy'], stations['tangent']):
        point = Point(point_xy)
        nearest = min(trails[i]['line'].distance(point) for i in tree.query_nearest(point))
        aligned = []
        for i in tree.query(point.buffer(MATCH_M)):
            line = trails[i]['line']
            d = line.distance(point)
            if d > MATCH_M:
                continue
            s = line.project(point)
            t = trail_frame(line, s)
            if abs(float(t @ tangent)) < math.cos(math.radians(MAX_ANGLE_DEG)):
                continue
            foot = line.interpolate(s)
            offset = t[0] * (point.y - foot.y) - t[1] * (point.x - foot.x)
            aligned.append((d, i, s, offset, float(t @ tangent)))
        aligned.sort()
        if not aligned:
            out.append({'state': 'off', 'nearest_m': nearest})
        elif len(aligned) > 1 and aligned[1][0] - aligned[0][0] < AMBIGUOUS_M and aligned[1][1] != aligned[0][1]:
            out.append({'state': 'ambiguous', 'nearest_m': nearest})
        else:
            d, i, s, offset, facing = aligned[0]
            out.append({'state': 'on', 'trail': i, 's': s, 'offset': offset, 'facing': facing, 'nearest_m': d})
    return out


def classify(hike, trails, tree):
    """Passes of trails, and off-trail stretches, for one hike."""
    passes, off = [], []
    guard = int(GUARD_M / STEP_M)
    for piece in hike['pieces']:
        stations = resample(piece)
        if stations is None:
            continue
        matched = match(stations, trails, tree)
        n = len(matched)
        # Runs on one trail with continuous chainage.
        runs, i = [], 0
        while i < n:
            m = matched[i]
            if m['state'] != 'on':
                i += 1
                continue
            j = i + 1
            while j < n and matched[j]['state'] == 'on' and matched[j]['trail'] == m['trail'] \
                    and abs(matched[j]['s'] - matched[j - 1]['s']) <= 2 * STEP_M + 1:
                j += 1
            runs.append((i, j))
            i = j
        in_pass = np.zeros(n, bool)
        for i, j in runs:
            if (j - i) * STEP_M < MIN_RUN_M:
                continue
            a, b = i + guard, j - guard
            if b - a < 2:
                continue
            in_pass[i:j] = True
            rows = matched[a:b]
            passes.append({'hike': hike['id'], 'day': hike['day'], 'trail': rows[0]['trail'],
                           'sign': 1 if np.mean([r['facing'] for r in rows]) > 0 else -1,
                           's': np.array([r['s'] for r in rows]), 'offset': np.array([r['offset'] for r in rows]),
                           'xy': stations['xy'][a:b], 'start': stations['t'][a], 'end': stations['t'][b - 1]})
        # Off-trail stretches: long runs of stations that matched no trail.
        i = 0
        while i < n:
            if matched[i]['state'] == 'on' or in_pass[i]:
                i += 1
                continue
            j = i
            while j < n and matched[j]['state'] != 'on' and not in_pass[j]:
                j += 1
            if (j - i) * STEP_M >= MIN_OFF_TRAIL_M:
                off.append({'hike': hike['id'], 'start': stations['t'][i], 'end': stations['t'][j - 1], 'length_m': (j - i) * STEP_M,
                            'farthest_from_trail_m': max(matched[k]['nearest_m'] for k in range(i, j)), 'xy': stations['xy'][i:j]})
            i = j
    return passes, off


def side_bias(passes):
    """How far right of its direction of travel the hike sits, as the length-weighted median over all its passes."""
    if len(passes) < MIN_BIAS_PASSES:
        return None, None
    right = np.concatenate([-p['sign'] * p['offset'] for p in passes])
    per_pass = [float(np.mean(-p['sign'] * p['offset'])) for p in passes]
    return float(np.median(right)), float(np.mean(np.array(per_pass) > 0))


def remove_bias_and_excursions(passes, bias):
    """Subtract the side bias, then drop stations that still sit beyond EXCURSION_M: walking beside the trail."""
    kept, beside = [], []
    for p in passes:
        offset = p['offset'] + (p['sign'] * bias if bias is not None else 0.0)
        # A pass cut where the hiker drifted away keeps the start of the drift. Trim each end inward while it strays from the
        # pass's own median, so a trail that really is off by a few metres still keeps its passes.
        middle, window = np.median(offset), 5
        rolling = np.convolve(offset, np.ones(window) / window, mode='same')
        drifting = np.abs(rolling - middle) > DRIFT_M
        lo, hi = 0, len(offset)
        while lo < hi and drifting[lo]:
            lo += 1
        while hi > lo and drifting[hi - 1]:
            hi -= 1
        if hi - lo < 2:
            continue
        p = {**p, 's': p['s'][lo:hi], 'offset': p['offset'][lo:hi], 'xy': p['xy'][lo:hi]}
        offset = offset[lo:hi]
        far = np.abs(offset) > EXCURSION_M
        # The drift out and back is still within EXCURSION_M, so cut a guard around each stretch beside the trail too.
        guard = int(GUARD_M / STEP_M)
        good = ~np.convolve(far, np.ones(2 * guard + 1), mode='same').astype(bool)
        i = 0
        while i < len(good):
            j = i
            while j < len(good) and good[j] == good[i]:
                j += 1
            part = slice(i, j)
            if good[i] and (j - i) * STEP_M >= MIN_PIECE_M:
                kept.append({**p, 's': p['s'][part], 'offset': offset[part], 'raw_offset': p['offset'][part], 'xy': p['xy'][part]})
            elif not good[i]:
                beside.append({'hike': p['hike'], 'trail': p['trail'], 'length_m': (j - i) * STEP_M, 'xy': p['xy'][part],
                               'farthest_m': float(np.abs(offset[part]).max())})
            i = j
    return kept, beside


def taper(line, junctions):
    on_line = [line.project(p) for p in junctions if line.distance(p) <= 1.0] + [0.0, line.length]
    def factor(s):
        x = min(1.0, min(abs(s - j) for j in on_line) / TAPER_M)
        return x * x * (3 - 2 * x)
    return factor


def refine_trail(trail, passes, prior, junctions):
    line = trail['line']
    stations = np.arange(0, line.length + STEP_M / 2, STEP_M)
    stations[-1] = min(stations[-1], line.length)
    k = len(stations)
    by_day = defaultdict(list)
    for p in passes:
        by_day[p['day']].append(p)
    day_sum, day_has = np.zeros(k), np.zeros(k)
    every = [[] for _ in range(k)]
    for group in by_day.values():
        total, count = np.zeros(k), np.zeros(k)
        for p in group:
            index = np.clip(np.rint(p['s'] / STEP_M).astype(int), 0, k - 1)
            # Average a pass within each bin first, so a slow pass doesn't count more.
            bins = defaultdict(list)
            for b, o in zip(index, p['offset']):
                bins[b].append(o)
            for b, values in bins.items():
                total[b] += np.mean(values)
                count[b] += 1
                every[b].append(np.mean(values))
        has = count > 0
        day_sum[has] += total[has] / count[has]
        day_has[has] += 1
    spread = np.array([(max(v) - min(v)) if len(v) > 1 else 0.0 for v in every])
    # Kernel-weighted average along the trail of the prior (offset 0, weight `prior` per station) and each day.
    kernel = np.exp(-0.5 * ((stations[:, None] - stations[None, :]) / SMOOTH_M) ** 2)
    raw_shift = (kernel @ day_sum) / (kernel @ day_has + prior * kernel.sum(axis=1))
    factor = taper(line, junctions)
    shift = np.clip(raw_shift, -MAX_SHIFT_M, MAX_SHIFT_M) * np.array([factor(s) for s in stations])
    covered = day_has > 0
    moved = []
    for s, o in zip(stations, shift):
        foot = line.interpolate(s)
        t = trail_frame(line, s)
        moved.append((foot.x - t[1] * o, foot.y + t[0] * o))
    moved[0], moved[-1] = line.coords[0], line.coords[-1]
    proposed = LineString(moved).simplify(0.2)
    review = covered & ((np.abs(shift) > REVIEW_SHIFT_M) | (spread > REVIEW_SPREAD_M))
    offsets = np.concatenate([p['offset'] for p in passes]) if passes else np.array([])
    raw = np.concatenate([p['raw_offset'] for p in passes]) if passes else np.array([])
    return {
        'stations': stations, 'shift': shift, 'proposed': proposed,
        'summary': {
            'id': trail['id'], 'name': trail['name'], 'length_m': round(line.length, 1),
            'prior_days': prior, 'new_days': len(by_day), 'passes': len(passes),
            'hikes': len({p['hike'] for p in passes}), 'directions': len({p['sign'] for p in passes}),
            'covered_share': round(float(covered.mean()), 3),
            'mean_offset_before_side_bias_m': round(float(raw.mean()), 2) if len(raw) else None,
            'mean_offset_m': round(float(offsets.mean()), 2) if len(offsets) else None,
            'shift_median_m': round(float(np.median(np.abs(shift[covered]))), 2) if covered.any() else 0.0,
            'shift_max_m': round(float(np.abs(shift).max()), 2),
            'moved_over_1m_m': round(float((np.abs(shift) > 1).sum() * STEP_M)),
            'capped_stations': int((np.abs(raw_shift) > MAX_SHIFT_M).sum()),
            'stations_for_review': int(review.sum()),
            'length_change_m': round(proposed.length - line.length, 2),
        }}


def between_hikes(passes, key):
    """Median over trails passed by more than one hike of the gap between those hikes' mean offsets."""
    per = defaultdict(lambda: defaultdict(list))
    for p in passes:
        per[p['trail']][p['hike']].append(p[key])
    gaps = []
    for hikes in per.values():
        if len(hikes) > 1:
            means = [float(np.mean(np.concatenate(v))) for v in hikes.values()]
            gaps.append(max(means) - min(means))
    return (round(float(np.median(gaps)), 2), len(gaps)) if gaps else (None, 0)


# Drawing ---------------------------------------------------------------------------------------------------------------

def render(path, trails, hikes, results, offs, beside, title):
    lines = [t['line'] for t in trails]
    every = unary_union(lines + [LineString(p[:, :2]) for h in hikes for p in h['pieces'] if len(p) > 1])
    x0, y0, x1, y1 = every.bounds
    pad, k, panel_w, top = 30, 2, 1000, 70
    s = panel_w / (x1 - x0 + 2 * pad)
    panel_h = int((y1 - y0 + 2 * pad) * s)
    W, H = panel_w * 2 + 40, panel_h + top + 70
    image = Image.new('RGB', (W * k, H * k), (250, 248, 242))
    draw = ImageDraw.Draw(image)
    try:
        font, small, bold = (ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', size * k) for size in (15, 12, 13))
    except OSError:
        font = small = bold = ImageFont.load_default()

    def P(xy, panel):
        return ((panel * (panel_w + 40) + (xy[0] - x0 + pad) * s) * k, (top + (y1 + pad - xy[1]) * s) * k)

    def polyline(coords, panel, color, width):
        if len(coords) > 1:
            draw.line([P(c, panel) for c in coords], fill=color, width=max(1, int(width * k)), joint='curve')

    for line in lines:
        polyline(line.coords, 0, (190, 196, 186), 5)
    for h in hikes:
        for piece in h['pieces']:
            polyline(piece[:, :2], 0, (150, 150, 150), 1)
        for p in h['passes']:
            polyline(p['xy'], 0, (21, 101, 192), 2.5)
    for b in beside:
        polyline(b['xy'], 0, (230, 140, 30), 3)
    for o in offs:
        polyline(o['xy'], 0, (198, 40, 40), 3)
    placed = []
    for n, o in enumerate(offs, 1):
        mid = LineString(o['xy']).interpolate(0.5, normalized=True)
        if any(mid.distance(q) < 40 for q in placed):
            continue
        placed.append(mid)
        cx, cy = P(mid.coords[0], 0)
        r = 11 * k
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(198, 40, 40))
        draw.text((cx, cy), str(n), fill='white', font=bold, anchor='mm')

    def shift_color(v):
        v = abs(v)
        for limit, color in ((0.25, (200, 205, 196)), (0.75, (153, 196, 132)), (1.5, (52, 140, 82)), (2.5, (230, 140, 30))):
            if v < limit:
                return color
        return (198, 40, 40)
    for trail, result in zip(trails, results):
        st, sh = result['stations'], result['shift']
        for a in range(len(st) - 1):
            p0, p1 = trail['line'].interpolate(st[a]), trail['line'].interpolate(st[a + 1])
            polyline([p0.coords[0], p1.coords[0]], 1, shift_color((sh[a] + sh[a + 1]) / 2), 5)
    draw.text((20 * k, 18 * k), title, fill=(34, 34, 34), font=font)
    draw.text((20 * k, 42 * k), 'Left: blue counts as a pass of a trail. Red is off trail, numbered as in the report. Orange is beside a trail.'
              ' Gray is cut at the ends or too short.', fill=(80, 80, 80), font=small)
    draw.text(((panel_w + 60) * k, 42 * k), 'Right: how far each part of a trail would move toward the hikes, after removing side bias.',
              fill=(80, 80, 80), font=small)
    legend = [((200, 205, 196), 'under 0.25 m or no pass'), ((153, 196, 132), '0.25 to 0.75 m'), ((52, 140, 82), '0.75 to 1.5 m'),
              ((230, 140, 30), '1.5 to 2.5 m'), ((198, 40, 40), '2.5 m or more, capped at 3 m')]
    x, y = (panel_w + 60) * k, (H - 40) * k
    for color, text in legend:
        draw.line([(x, y), (x + 26 * k, y)], fill=color, width=6 * k)
        draw.text((x + 32 * k, y), text, fill=(60, 60, 60), font=small, anchor='lm')
        x += draw.textlength(text, font=small) + 64 * k
    bx, by = 20 * k, (H - 40) * k
    draw.line([(bx, by), (bx + 100 * s * k, by)], fill=(60, 60, 60), width=3 * k)
    draw.text((bx + 100 * s * k + 8 * k, by), '100 m', fill=(60, 60, 60), font=small, anchor='lm')
    image.resize((W, H), Image.LANCZOS).save(path, optimize=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('hikes', nargs='+', type=Path, help='Hike JSON files copied from the phone')
    parser.add_argument('--revision', help='Defaults to the revision in data/map-current.json')
    parser.add_argument('--out', type=Path, default=ROOT / 'reports/hike-refinement', help='Report folder')
    args = parser.parse_args()
    revision = args.revision or json.loads((ROOT / 'data/map-current.json').read_text())['revision']
    trails = load_trails(revision)
    tree = STRtree([t['line'] for t in trails])
    junctions = junction_points(trails)
    days = prior_days()

    hikes, all_passes, all_off, all_beside = [], [], [], []
    for path in args.hikes:
        hike = load_hike(path)
        passes, off = classify(hike, trails, tree)
        bias, right_share = side_bias(passes)
        kept, beside = remove_bias_and_excursions(passes, bias)
        hike['passes'] = kept
        recorded = sum(LineString(p[:, :2]).length for p in hike['pieces'] if len(p) > 1)
        hike['summary'] = {
            'file_sha256': hashlib.sha256(Path(path).read_bytes()).hexdigest(), 'id': hike['id'], 'label': hike['label'],
            'day': hike['day'], **hike['counts'], 'usable_length_m': round(recorded),
            'passes': len(passes), 'trails_passed': len({p['trail'] for p in passes}),
            'side_bias_right_of_travel_m': round(bias, 2) if bias is not None else None,
            'passes_right_of_travel_share': round(right_share, 2) if right_share is not None else None,
            'used_m': round(sum(len(p['s']) for p in kept) * STEP_M),
            'beside_trail_m': round(sum(b['length_m'] for b in beside)),
            'off_trail_m': round(sum(o['length_m'] for o in off)), 'off_trail_stretches': len(off)}
        hikes.append(hike)
        all_passes.extend(kept)
        all_off.extend(off)
        all_beside.extend(beside)
    all_off.sort(key=lambda o: o['start'])

    results = [refine_trail(t, [p for p in all_passes if p['trail'] == i], days.get(t['name'], 1.0), junctions)
               for i, t in enumerate(trails)]

    args.out.mkdir(parents=True, exist_ok=True)
    stamp = '-'.join(sorted({h['day'] for h in hikes}))
    image = args.out / f'refinement-{stamp}.png'
    render(image, trails, hikes, results, all_off, all_beside,
           f'Hikes of {stamp} against map {revision}: what would refine the trails (report only, no map change)')
    labels = {h['id']: h['label'] for h in hikes}
    rows = sorted((r['summary'] for r in results if r['summary']['passes']), key=lambda r: -r['shift_max_m'])
    network = sum(r['summary']['length_m'] for r in results)
    covered = sum(r['summary']['covered_share'] * r['summary']['length_m'] for r in results)
    gap_before, compared = between_hikes(all_passes, 'raw_offset')
    gap_after, _ = between_hikes(all_passes, 'offset')
    report = {
        'schema_version': 1, 'revision': revision, 'writes_map_data': False,
        'method': ' '.join(__doc__.split('\n\nRun from')[0].split()),
        'parameters': {k: v for k, v in globals().items() if k.isupper() and isinstance(v, (int, float)) and not isinstance(v, bool)},
        'hikes': [h['summary'] for h in hikes],
        'agreement': {'trails_passed_by_more_than_one_hike': compared,
                      'median_gap_between_hikes_m': gap_before, 'median_gap_after_side_bias_m': gap_after,
                      'note': 'Gap between the hikes\' mean offsets on the same trail. One pass has about 2 m of GPS error, so two '
                              'passes differ by about 2.8 m RMS by chance alone.'},
        'network': {'trails': len(trails), 'trails_with_passes': len(rows), 'length_m': round(network),
                    'covered_m': round(covered), 'covered_share': round(covered / network, 3),
                    'moved_over_1m_m': sum(r['moved_over_1m_m'] for r in rows),
                    'largest_shift_m': max((r['shift_max_m'] for r in rows), default=0),
                    'stations_for_review': sum(r['stations_for_review'] for r in rows)},
        'off_trail': [{'number': n, 'hike': labels[o['hike']], 'from': local(o['start']), 'to': local(o['end']),
                       'length_m': round(o['length_m']), 'farthest_from_trail_m': round(o['farthest_from_trail_m']),
                       'middle': [round(v, 6) for v in to_geo(*LineString(o['xy']).interpolate(.5, normalized=True).coords[0])]}
                      for n, o in enumerate(all_off, 1)],
        'beside_trail': [{'hike': labels[b['hike']], 'trail': trails[b['trail']]['name'], 'length_m': round(b['length_m']),
                          'farthest_m': round(b['farthest_m'], 1)} for b in all_beside],
        'trails': rows,
        'image': image.name,
    }
    (args.out / f'refinement-{stamp}.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({k: report[k] for k in ('hikes', 'agreement', 'network', 'beside_trail')}, indent=2))
    for row in rows:
        print(f"{row['name']:<22} {row['length_m']:>5.0f} m  passes {row['passes']}  covered {row['covered_share']:.0%}  "
              f"offset {row['mean_offset_before_side_bias_m']:+.1f} -> {row['mean_offset_m']:+.1f}  "
              f"median shift {row['shift_median_m']:.2f}  max {row['shift_max_m']:.2f}  over 1 m {row['moved_over_1m_m']} m")
    for o in report['off_trail']:
        print(o)
    return 0


if __name__ == '__main__':
    sys.exit(main())
