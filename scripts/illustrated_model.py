"""Typed map inputs, independent measurements and conservative network checks."""
import copy
import hashlib
import json
import math
import uuid

import networkx as nx
from shapely.geometry import Point, LineString, shape, mapping
from shapely.ops import transform, substring

from smooth_trails import to_m, to_geo
from segment_distances import distance_text


TYPES = {'trail', 'crossing', 'meadow', 'neighbor_field', 'structure', 'boundary', 'landmark', 'reference', 'potential'}


def visibility_hidden(feature, hidden_ids):
    p = feature['properties']
    ancestors = [feature['id'], p.get('split_from_feature_id'),
                 *p.get('parent_segment_ids', []), *p.get('ancestor_segment_ids', [])]
    return any(uid in hidden_ids for uid in ancestors)


def feature_type(feature, catalog):
    p = feature['properties']
    kind = p.get('feature_type') or catalog.get('feature_types', {}).get(feature['id'])
    if kind is None:
        # Backwards-compatible adapter for immutable earlier map revisions.
        kind = {'destination area': 'meadow', 'neighbor field': 'neighbor_field',
                'structure': 'structure'}.get(p.get('place_role'))
        kind = kind or {'existing': 'trail', 'boundary': 'boundary', 'reference': 'reference'}.get(p.get('category'), 'landmark')
    if kind not in TYPES:
        raise ValueError(f"{feature['id']}: unsupported feature_type {kind}")
    expected = {'trail': 'LineString', 'crossing': 'Point', 'meadow': 'Polygon',
                'neighbor_field': 'Polygon', 'structure': 'Polygon', 'boundary': 'Polygon'}
    if kind == 'boundary' and p.get('parcel_role') == 'neighbor' and feature['geometry']['type'] in ('LineString', 'MultiLineString'):
        return kind
    if kind in expected and feature['geometry']['type'] != expected[kind]:
        raise ValueError(f"{feature['id']}: {kind} needs {expected[kind]} geometry")
    return kind


def typed_inputs(core, display, catalog):
    """No name-based symbols and no dependence on historical report files."""
    core, display = copy.deepcopy(core), copy.deepcopy(display)
    by_id = {f['id']: f for f in core['features']}
    if set(by_id) != {f['id'] for f in display['features']}:
        raise ValueError('Core/display feature IDs differ')
    missing = set(catalog.get('feature_types', {})) - by_id.keys()
    if missing:
        raise ValueError('Catalog types refer to unavailable features: ' + ', '.join(sorted(missing)))
    for data in (core, display):
        for f in data['features']:
            f['properties']['feature_type'] = feature_type(f, catalog)
    grouped = set()
    for trail in catalog.get('named_trails', []):
        if not trail.get('id') or not trail.get('name') or not trail.get('segment_ids'):
            raise ValueError('Named trails need an ID, name and segment IDs')
        for uid in trail['segment_ids']:
            if uid in grouped or uid not in by_id or by_id[uid]['properties']['feature_type'] != 'trail':
                raise ValueError('Invalid or duplicate named-trail segment: ' + uid)
            grouped.add(uid)
            for data in (core, display):
                next(f for f in data['features'] if f['id'] == uid)['properties']['trail_id'] = trail['id']
    for spec in catalog.get('derived_features', []):
        if spec['id'] in by_id:
            raise ValueError('Duplicate derived feature ID: ' + spec['id'])
        anchor = spec['anchor']
        def endpoint(ref):
            f = by_id.get(ref['feature_id'])
            if not f or f['geometry']['type'] != 'LineString':
                raise ValueError('Unresolved catalog endpoint: ' + ref['feature_id'])
            if ref['endpoint'] not in ('start', 'end'):
                raise ValueError('Catalog endpoint must be start or end')
            return f['geometry']['coordinates'][0 if ref['endpoint'] == 'start' else -1][:2]
        refs = [anchor, *([anchor['shared_with']] if anchor.get('shared_with') else [])]
        if all(ref['feature_id'] in by_id for ref in refs) or 'coordinates' not in spec:
            coords = endpoint(anchor)
            if anchor.get('shared_with') and coords != endpoint(anchor['shared_with']):
                raise ValueError('Derived crossing endpoints no longer coincide; review catalog anchor')
        else:
            # Later splits retire the anchor IDs and removals can retire the trail.
            # The crossing stays only where a maintained trail still passes through it.
            coords = next((c[:2] for f in core['features'] if f['properties']['feature_type'] == 'trail'
                           for c in f['geometry']['coordinates']
                           if abs(c[0] - spec['coordinates'][0]) < 1e-8 and abs(c[1] - spec['coordinates'][1]) < 1e-8), None)
            if coords is None:
                continue
        f = {'type': 'Feature', 'id': spec['id'],
             'properties': {'name': spec['name'], 'category': 'points', 'disposition': 'keep',
                            'feature_type': spec['feature_type'], 'show_label': spec.get('show_label', False),
                            'provenance': spec['provenance'], 'derived_anchor': anchor},
             'geometry': {'type': 'Point', 'coordinates': coords}}
        feature_type(f, catalog)
        for data in (core, display):
            data['features'].append(copy.deepcopy(f))
    return core, display


def measured_trails(core):
    result = {}
    for f in core['features']:
        if f['properties'].get('feature_type') != 'trail':
            continue
        length = transform(to_m, shape(f['geometry'])).length
        p = f['properties']
        # Existing editorial suppression is honored; absent annotations on new
        # trails are derived from full maintained length, never smoothed length.
        visible = p.get('distance_label_visible', True)
        text = distance_text(length) if visible else None
        result[f['id']] = {'length_m': length, 'length_miles': length / 1609.344,
                           'text': text, 'trail_id': p.get('trail_id', p.get('split_from_feature_id', f['id']))}
    return result


def network_review(core, display):
    trails = [f for f in core['features'] if f['properties'].get('feature_type') == 'trail'
              and f['properties'].get('disposition') != 'exclude']
    graph = nx.MultiGraph()
    lines = {f['id']: transform(to_m, shape(f['geometry'])) for f in trails}
    by_display = {f['id']: f for f in display['features']}
    issues = []
    for f in trails:
        cs = f['geometry']['coordinates']
        ends = [tuple(c[:2]) for c in (cs[0], cs[-1])]
        graph.add_edge(*ends, id=f['id'])
        other = by_display[f['id']]['geometry']['coordinates']
        if ends != [tuple(c[:2]) for c in (other[0], other[-1])]:
            issues.append({'severity': 'error', 'kind': 'moved_endpoint', 'feature_ids': [f['id']]})
    # A geometric intersection is a review item, never an invented connection.
    for i, a in enumerate(trails):
        for b in trails[i + 1:]:
            la, lb = lines[a['id']], lines[b['id']]
            inter = la.intersection(lb)
            ends_a = [Point(la.coords[0]), Point(la.coords[-1])]
            ends_b = [Point(lb.coords[0]), Point(lb.coords[-1])]
            if inter.geom_type == 'Point' and not inter.is_empty:
                if not (min(inter.distance(p) for p in ends_a) < .001 and
                        min(inter.distance(p) for p in ends_b) < .001):
                    issues.append({'severity': 'review', 'kind': 'unsplit_intersection',
                                   'feature_ids': [a['id'], b['id']]})
            elif not inter.is_empty:
                issues.append({'severity':'review','kind':'overlap_or_multiple_intersections',
                               'feature_ids':[a['id'],b['id']]})
            if inter.is_empty:
                distance = min(p.distance(lb) for p in ends_a)
                distance = min(distance, min(p.distance(la) for p in ends_b))
                if .001 < distance < 2:
                    issues.append({'severity': 'review', 'kind': 'near_connection',
                                   'feature_ids': [a['id'], b['id']], 'distance_m': distance})
    components = sorted([sorted(e['id'] for _, _, e in graph.subgraph(nodes).edges(data=True))
                         for nodes in nx.connected_components(graph)], key=lambda c: (-len(c), c))
    nodes = [{'id':'junction-'+hashlib.sha256(json.dumps(c).encode()).hexdigest()[:16],
              'coordinates':list(c),'segment_ids':sorted(e['id'] for *_,e in graph.edges(c,data=True))}
             for c in sorted(graph.nodes)]
    return {'node_identity':'Derived from exact maintained WGS84 coordinates; no snapping',
            'connections_inferred': False,'nodes':nodes,
            'components': components, 'issues': issues}


def topology_changes(before, after):
    old, new = before['components'], after['components']
    issues = []
    if len(new) > len(old):
        issues.append({'severity':'review','kind':'additional_network_components',
                       'before':len(old),'after':len(new),
                       'feature_ids':sorted(uid for c in new for uid in c
                                            if uid not in {u for x in old for u in x})})
    membership = {uid:i for i,c in enumerate(new) for uid in c}
    for component in old:
        survivors = [uid for uid in component if uid in membership]
        if len({membership[uid] for uid in survivors}) > 1:
            issues.append({'severity':'review','kind':'previous_network_disconnected','feature_ids':survivors})
    return issues


def geographic_changes(before, after):
    a = {f['id']: f for f in before['features']}
    b = {f['id']: f for f in after['features']}
    return {'added': sorted(b.keys() - a.keys()), 'removed': sorted(a.keys() - b.keys()),
            'geometry_changed': sorted(k for k in a.keys() & b.keys() if a[k]['geometry'] != b[k]['geometry']),
            'properties_changed': sorted(k for k in a.keys() & b.keys() if a[k]['properties'] != b[k]['properties'])}


def split_segment(core, feature_id, coordinate):
    """Draft edit only: retire a segment and retain its logical trail identity.

    Both children get stable new IDs. Saved routes referencing the retired ID
    consequently require review instead of silently adopting half of a trail.
    Save/review/publish the returned working GeoJSON with map_versions.py.
    """
    result = copy.deepcopy(core)
    parent = next(f for f in result['features'] if f['id'] == feature_id)
    if parent['properties'].get('category') != 'existing':
        raise ValueError('Only trail segments can be split')
    line = transform(to_m, shape(parent['geometry']))
    point = transform(to_m, Point(coordinate))
    along = line.project(point)
    if line.distance(point) > .02 or along < .1 or line.length - along < .1:
        raise ValueError('Split must lie on the trail and away from its endpoints')
    if parent['properties'].get('label_pinned'):
        raise ValueError('Pinned segment label requires an explicit layout decision before splitting')
    split_geo = list(transform(to_geo, line.interpolate(along)).coords[0])[:2]
    children = []
    for side, piece in enumerate((substring(line, 0, along), substring(line, along, line.length))):
        child = copy.deepcopy(parent)
        child['id'] = str(uuid.uuid5(uuid.NAMESPACE_URL, feature_id + json.dumps(split_geo) + str(side)))
        p = child['properties']
        p.update(id=child['id'], name=p['name'] + f' / {side + 1}',
                 trail_id=p.get('trail_id', p.get('split_from_feature_id', feature_id)),
                 ancestor_segment_ids=sorted(set(p.get('ancestor_segment_ids', []) + p.get('parent_segment_ids', []) + [feature_id])),
                 parent_segment_ids=[feature_id], split_from_feature_id=feature_id)
        for k in ('distance_label_text', 'segment_length_m', 'segment_length_miles', 'label_anchor_coordinates'):
            p.pop(k, None)
        cs = [list(c[:2]) for c in transform(to_geo, piece).coords]
        cs[0] = parent['geometry']['coordinates'][0][:2] if side == 0 else split_geo
        cs[-1] = split_geo if side == 0 else parent['geometry']['coordinates'][-1][:2]
        child['geometry'] = {'type': 'LineString', 'coordinates': cs}
        children.append(child)
    index = result['features'].index(parent)
    result['features'][index:index + 1] = children
    return result, {'operation': 'split', 'parent_ids': [feature_id],
                    'child_ids': [f['id'] for f in children], 'trail_id': children[0]['properties']['trail_id']}
