"""Copy synced hikes from the hosted service to this Mac, for trail refinement and anything else that reads tracks.

The service lists every hike at GET /api/hikes?since=N and serves each track at GET /api/files/<track_hash>, through the same
Access gate as the phone, using this Mac's device token, which scripts/cloud_add_device.py keeps in the Keychain:

    .venv/bin/python scripts/fetch_cloud_hikes.py

SILVA_CLOUD_CLIENT_ID and SILVA_CLOUD_CLIENT_SECRET override the Keychain.

Each hike is written as data/.application/cloud-hikes/<ID>.json, outside Git, in the shape of a file copied from the phone, so
scripts/analyze_hike_tracks.py reads them as they are. Tracks never change, so one already here isn't fetched again. A hike
deleted in the cloud is removed from this folder. See plans/cloud-sync-plan.md.
"""
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import property_config  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = property_config.load().deploy  # property.toml's [deploy]
BASE = f'https://{DEPLOY.map_host}'
OUT = ROOT / 'data/.application/cloud-hikes'
APPLE_EPOCH_UNIX = 978307200  # The phone's saved times count from 2001. Track files in the cloud use Unix seconds.
KEYCHAIN_SERVICE = DEPLOY.keychain_desktop


def keychain(*args):
    result = subprocess.run(['/usr/bin/security', 'find-generic-password', '-s', KEYCHAIN_SERVICE, *args], capture_output=True, text=True, timeout=30)
    return result.stdout if result.returncode == 0 else ''


def credentials(environ=os.environ, read=keychain):
    """The ID and secret, from the environment or else the Keychain. Empty strings if neither has them."""
    if environ.get('SILVA_CLOUD_CLIENT_ID') and environ.get('SILVA_CLOUD_CLIENT_SECRET'):
        return environ['SILVA_CLOUD_CLIENT_ID'], environ['SILVA_CLOUD_CLIENT_SECRET']
    account = re.search(r'"acct"<blob>="([^"]+)"', read())
    return (account.group(1), read('-w').strip()) if account else ('', '')


def opener(client_id, client_secret):
    def get(path):
        request = urllib.request.Request(BASE + path, headers={
            'CF-Access-Client-Id': client_id, 'CF-Access-Client-Secret': client_secret, 'User-Agent': 'map-desktop',
        })
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.read()
    return get


def list_hikes(get):
    """Every hike, with deletions, from the service's paged list."""
    since, hikes, more = 0, {}, True
    while more:
        page = json.loads(get('/api/hikes?' + urllib.parse.urlencode({'since': since})))
        for hike in page['changes']:
            hikes[hike['id']] = hike
        since, more = page['cursor'], page['more']
    return list(hikes.values())


def fetch_track(get, track_hash):
    data = get(f'/api/files/{track_hash}')
    if hashlib.sha256(data).hexdigest() != track_hash:
        raise ValueError(f"Track {track_hash} doesn't match its hash")
    track = json.loads(gzip.decompress(data))
    if track.get('format') != 1:
        raise ValueError(f"Track {track_hash} is format {track.get('format')}, which this script doesn't know")
    return track


def phone_shape(hike, track):
    """The hike as the phone saves it. Every field of every fix is kept."""
    segments = [[{**fix, 'timestamp': fix['timestamp'] - APPLE_EPOCH_UNIX} for fix in segment] for segment in track['segments']]
    return {
        'id': hike['id'].upper(), 'name': hike['name'], 'activity': hike['activity'], 'mapRevision': hike['map_revision'],
        'startedAt': hike['started_at'] / 1000 - APPLE_EPOCH_UNIX, 'endedAt': hike['ended_at'] / 1000 - APPLE_EPOCH_UNIX,
        'distanceMeters': hike['distance_m'], 'activeSeconds': hike['active_seconds'], 'segments': segments,
        'trackHash': hike['track_hash'],
    }


def sync(get, out):
    out.mkdir(parents=True, exist_ok=True)
    fetched, kept, removed, skipped = 0, 0, 0, 0
    for hike in list_hikes(get):
        path = out / f"{hike['id'].upper()}.json"
        if hike['deleted']:
            if path.exists():
                path.unlink()
                removed += 1
            continue
        if not hike['track_hash']:
            skipped += 1
            continue
        if path.exists():
            existing = json.loads(path.read_text())
            if existing.get('trackHash') == hike['track_hash']:
                # A name or kind can still change, and doesn't need the track again.
                path.write_text(json.dumps({**existing, 'name': hike['name'], 'activity': hike['activity']}))
                kept += 1
                continue
        path.write_text(json.dumps(phone_shape(hike, fetch_track(get, hike['track_hash']))))
        fetched += 1
    return {'fetched': fetched, 'already_here': kept, 'removed': removed, 'no_track': skipped}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=OUT)
    args = parser.parse_args()
    client_id, client_secret = credentials()
    if not client_id or not client_secret:
        raise SystemExit('No device token for this Mac. Run scripts/cloud_add_device.py, or see plans/cloud-sync-plan.md.')
    print(sync(opener(client_id, client_secret), args.out))


if __name__ == '__main__':
    main()
