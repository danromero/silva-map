"""The owner's synced hikes as sources for the trail review, so an agent no longer has to cut a phone copy into GPX.

Reads with the deploy token in the Keychain and changes nothing on Cloudflare. A Mac without the token simply lists no hikes.
Only the owner's own hikes appear: the desktop map is theirs, and other people's tracks are not.
"""
from datetime import datetime, timezone
from xml.sax.saxutils import escape, quoteattr
import base64
import gzip
import hashlib
import json
import re

import map_versions as versions
import property_config
from app_database import database
from cloud_backup import BackupFailed, Cloudflare, file_key
from trail_import import create_draft


def owner_key(email):
    """The first 32 hex of the SHA-256 of an address, the name of its folder in R2."""
    return hashlib.sha256(email.encode()).hexdigest()[:32]


#: The desktop map's own person: the first of [deploy] editors.
OWNER = next((owner_key(email.lower()) for email in property_config.load().deploy.editors), "")


def own_hikes(api):
    rows = api.batch(["SELECT id, owner, name, activity, distance_m, track_hash FROM hikes WHERE deleted_at IS NULL AND track_hash IS NOT NULL ORDER BY started_at DESC"])[0]
    return [row for row in rows if owner_key(row["owner"]) == OWNER]


def reviewed_ids():
    return {review["hike_id"] for review in database(versions.ROOT).reviews() if review.get("hike_id")}


def list_hikes(api=None):
    """Hikes with no review yet. One in progress is under Resume, and a finished one doesn't come back."""
    reviewed = reviewed_ids()
    return [{"id": row["id"], "name": row["name"], "activity": row["activity"], "distance_m": row["distance_m"]}
            for row in own_hikes(api or Cloudflare()) if row["id"] not in reviewed]


def gpx(row, track):
    """A track file as GPX, keeping its sections apart: a gap between them is time the phone wasn't recording."""
    document = json.loads(gzip.decompress(track))
    if document.get("format") != 1:
        raise ValueError("This hike was saved in a format this map doesn't read yet.")
    sections = []
    for fixes in document["segments"]:
        if len(fixes) < 2:
            continue
        points = "".join(
            f'<trkpt lat={quoteattr(str(fix["coordinate"]["latitude"]))} lon={quoteattr(str(fix["coordinate"]["longitude"]))}>'
            f'<time>{datetime.fromtimestamp(fix["timestamp"], timezone.utc).isoformat().replace("+00:00", "Z")}</time></trkpt>'
            for fix in fixes)
        sections.append(f"<trkseg>{points}</trkseg>")
    return (f'<gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>{escape(row["name"])}</name>'
            f'{"".join(sections)}</trk></gpx>').encode()


def create_hike_draft(body, api=None):
    try:
        api = api or Cloudflare()
        row = next((item for item in own_hikes(api) if item["id"] == body.get("id")), None)
        if row is None:
            raise ValueError("That hike is no longer available.")
        track = api.read(file_key(row["owner"], row["track_hash"]))
    except BackupFailed as error:
        raise ValueError(f"Couldn't read the hike from Cloudflare. {error}") from error
    return create_draft({"filename": re.sub(r"[/\\]", "-", row["name"])[:200] + ".gpx", "data": base64.b64encode(gpx(row, track)).decode(),
                         "base_revision": body.get("base_revision"), "hike_id": row["id"]})
