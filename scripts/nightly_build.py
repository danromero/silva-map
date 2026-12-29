"""The nightly build of live trails: step 3 of plans/live-trails-plan.md.

Once trails are edited live, D1's trails document is the current trails and Git is at most a day behind. Each night, and when
Dan asks with Build Now, this writes the document's trails into a new map revision, builds the PDF, GIS and phone files the
publisher builds, commits, pushes and deploys. It does nothing when nothing changed since the last build, and nothing before
trails are saved live at all. GitHub Actions runs it (.github/workflows/map-publisher.yml, mode nightly).

    .venv/bin/python scripts/nightly_build.py

Like the publisher, it resets its checkout to origin/main, so it runs only in GitHub Actions or the publisher's own clone.
"""
import json
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import map_edit_worker as publisher  # noqa: E402

#: What the last build wrote: the document's version and the revision it became. Committed with the build.
EXPORTED = ROOT / 'data/live-trails-export.json'
JOINABLE = ('existing', 'potential')


def live_document(db):
    """D1's trails document and its version, or None before trails are saved live."""
    try:
        rows = db.query("SELECT document, version FROM trails WHERE id = 1")
    except RuntimeError as error:
        if 'no such table' in str(error):
            return None
        raise
    return (json.loads(rows[0]['document']), rows[0]['version']) if rows else None


def live_in(feature):
    """Whether a core feature is one the trails document holds: a trail or potential trail the maps draw."""
    p = feature['properties']
    return (p.get('category') in JOINABLE and feature['geometry']['type'] == 'LineString'
            and p.get('render_on_map') is not False and p.get('disposition') != 'exclude')


def merged_core(core, document):
    """The revision's core with the document's trails in place of its own. A trail keeps its place; one gone is dropped; a new
    piece follows the trail it was cut from, and anything else new follows the last trail. Everything else is untouched."""
    as_core = lambda f: {'type': 'Feature', 'id': f['id'], 'properties': f['properties'], 'geometry': f['core']}
    live = {f['id']: f for f in document['features']}
    known = {f['id'] for f in core['features']}
    fresh = [f for f in document['features'] if f['id'] not in known]
    features, after_trails = [], None
    for f in core['features']:
        if not live_in(f):
            features.append(f)
            continue
        if f['id'] in live:
            features.append(as_core(live[f['id']]))
        pieces = [g for g in fresh if g['properties'].get('split_from_id') == f['id']]
        features.extend(as_core(g) for g in pieces)
        fresh = [g for g in fresh if g not in pieces]
        after_trails = len(features)
    at = len(features) if after_trails is None else after_trails
    features[at:at] = [as_core(g) for g in fresh]
    return {**core, 'features': features}


def build(db=None, sync=None, save=None, outputs=None, ship=None, clock=time.time):
    """One build. Returns the new revision, or None when there was nothing to build."""
    import import_publication as publication
    import map_versions as versions
    db = db or publisher.D1()
    for attempt in range(1, publisher.PUSH_ATTEMPTS + 1):
        (sync or publisher.synced_clone)()
        found = live_document(db)
        if not found:
            print('No trails are saved live yet. Nothing built.', flush=True)
            return None
        document, version = found
        last = json.loads(EXPORTED.read_text()) if EXPORTED.exists() else {}
        if last.get('version') == version:
            print(f"Live trails version {version} is already {last['revision']}. Nothing built.", flush=True)
            return None
        base, current = last.get('revision') or document['revision'], versions.current()['revision']
        if current != base:
            raise RuntimeError(f'The map is {current}, published since live trails last matched {base}, so building now would undo it. '
                               'Nothing built. See plans/live-trails-plan.md.')
        core = versions.read(versions.revision_dir(current) / 'core.geojson')
        reason = f'Nightly build of live trails version {version}'
        revision = (save or versions.save_revision)(merged_core(core, document), reason)
        job = {'id': uuid.uuid4().hex, 'kind': 'nightly', 'previous_revision': current, 'created_at': publication.now(),
               'result': {'revision': revision, 'previous_revision': current, 'live_version': version}}
        publication.publish_selection(revision, reason, job)
        versions.write(EXPORTED, {'version': version, 'revision': revision, 'built_at': int(clock())})
        (outputs or publisher.build_outputs)()
        try:
            (ship or publisher.publish)(f'Nightly build {revision}: live trails version {version}')
        except publisher.PushRejected:
            if attempt == publisher.PUSH_ATTEMPTS:
                raise
            continue
        return revision


def main():
    publisher.refuse_outside_clone()
    revision = build()
    if revision:
        print(f'{time.strftime("%F %T")} built {revision}', flush=True)


if __name__ == '__main__':
    from only_arguments import refuse_unknown
    refuse_unknown(__doc__)
    main()
