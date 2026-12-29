"""Copy the hosted database and files to this Mac, then prove the copy restores.

    .venv/bin/python scripts/cloud_backup.py
    .venv/bin/python scripts/cloud_backup.py --install-daily    # run it every day on this Mac

Reads with the deploy token in the Keychain, and changes nothing on Cloudflare. Backups go to [deploy] backup_dir in
property.toml, or SILVA_BACKUP_DIR, outside Git: database/<time>.json.gz for each run, and files/ once per file, since a file's name is its
hash. Every run restores its database into a scratch SQLite file, compares that with what it just read and with a fresh read,
and checks each file against its hash and each saved pin and hike against its files. It prints counts, never contents.
Restoring onto Cloudflare is in docs/cloudflare-infra.md.
"""
from datetime import datetime, timezone
from pathlib import Path
import gzip
import hashlib
import json
import os
import plistlib
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import property_config  # noqa: E402

# property.toml's [deploy]. Without a launchd_prefix, the scheduled jobs are named for the property.
CONFIG = property_config.load()
DEPLOY = CONFIG.deploy
ACCOUNT = DEPLOY.account_id
DATABASE = DEPLOY.d1_id
BUCKET = DEPLOY.r2_bucket
TOKEN_ITEM = DEPLOY.keychain_deploy
REPO = Path(__file__).resolve().parent.parent
PREFIX = DEPLOY.launchd_prefix or f"org.silva.{CONFIG.property.slug}"
BACKUP_DIR = Path(DEPLOY.backup_dir).expanduser()
LABEL = f"{PREFIX}.cloud-backup"
AGENT = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
ATTEMPTS, RETRY_SECONDS = 3, 300
ALERT_SECONDS = 12 * 3600
WATCH_LABEL = f"{PREFIX}.cloud-backup-watch"
WATCH_AGENT = AGENT.with_name(f"{WATCH_LABEL}.plist")
# Runs apart from the backup and needs nothing from this checkout, so it still speaks up if Python or the checkout has gone.
WATCH_SCRIPT = f"""runs="$1/runs"
newest=$(ls -t "$runs" 2>/dev/null | head -1)
if [ -z "$newest" ] || [ -n "$(find "$runs/$newest" -mtime +2)" ]; then
  osascript -e 'display alert "Silva backup has stopped" message "No copy of Silva'"'"'s data has finished in three days. Run .venv/bin/python scripts/cloud_backup.py to see why." as critical giving up after {ALERT_SECONDS}'
fi
"""
HASH = re.compile(r"^[0-9a-f]{64}$")
# Each of these rows names files that must exist while the row isn't deleted.
FILE_COLUMNS = {"waypoints": ("photo_hash", "thumb_hash"), "hikes": ("track_hash",)}


class BackupFailed(Exception):
    pass


class Cloudflare:
    def __init__(self, timeout=120, attempts=3):
        self.timeout, self.attempts = timeout, attempts
        try:
            found = subprocess.run(["security", "find-generic-password", "-s", TOKEN_ITEM, "-w"], capture_output=True, text=True)
        except FileNotFoundError:  # Not a Mac, so no Keychain.
            found = None
        if found is None or found.returncode:
            raise BackupFailed(f"No {TOKEN_ITEM} in the Keychain. See docs/cloudflare-infra.md.")
        self.token = found.stdout.strip()

    def _get(self, path, body=None):
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(self.attempts):
            request = urllib.request.Request(f"https://api.cloudflare.com/client/v4/accounts/{ACCOUNT}{path}", data=data, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return response.read()
            except (urllib.error.URLError, TimeoutError) as error:
                if attempt == self.attempts - 1 or (isinstance(error, urllib.error.HTTPError) and error.code < 500):
                    raise BackupFailed(f"Cloudflare request failed: {error}") from error
                time.sleep(2 * (attempt + 1))
        raise BackupFailed("Cloudflare request failed")

    def batch(self, statements):
        """Every statement in one request, so all the tables come from one moment."""
        answer = json.loads(self._get(f"/d1/database/{DATABASE}/query", {"sql": ";".join(statements)}))
        return [result["results"] for result in answer["result"]]

    def objects(self):
        found, cursor = [], ""
        while True:
            query = "?per_page=1000" + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else "")
            answer = json.loads(self._get(f"/r2/buckets/{BUCKET}/objects{query}"))
            found.extend({"key": item["key"], "size": int(item["size"])} for item in answer["result"])
            info = answer.get("result_info") or {}
            if not info.get("is_truncated") or not info.get("cursor"):
                return found
            cursor = info["cursor"]

    def read(self, key):
        return self._get(f"/r2/buckets/{BUCKET}/objects/{urllib.parse.quote(key, safe='/')}")


def snapshot(api):
    schema = api.batch(["SELECT type, name, tbl_name, sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE '\\_cf\\_%' ESCAPE '\\'"])[0]
    tables = sorted(item["name"] for item in schema if item["type"] == "table" and item["name"] != "sqlite_sequence")
    results = api.batch([f'SELECT * FROM "{table}"' for table in tables] + ["SELECT name, seq FROM sqlite_sequence"])
    return {"schema": schema, "tables": dict(zip(tables, results[:-1])), "sequences": results[-1]}


def digest(rows):
    lines = sorted(json.dumps(row, sort_keys=True, separators=(",", ":")) for row in rows)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def restore(dump, path):
    """Builds a SQLite database from a backup. Triggers come last, so old rows don't set them off."""
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    schema = [item for item in dump["schema"] if item["name"] != "sqlite_sequence"]
    for item in schema:
        if item["type"] == "table":
            connection.execute(item["sql"])
    for table, rows in dump["tables"].items():
        for row in rows:
            columns = ", ".join(f'"{column}"' for column in row)
            connection.execute(f'INSERT INTO "{table}" ({columns}) VALUES ({", ".join("?" * len(row))})', list(row.values()))
    for item in schema:
        if item["type"] != "table":
            connection.execute(item["sql"])
    if dump["sequences"]:
        connection.execute("DELETE FROM sqlite_sequence")
        connection.executemany("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", [(s["name"], s["seq"]) for s in dump["sequences"]])
    connection.commit()
    return connection


def file_key(email, content_hash):
    return f"users/{hashlib.sha256(email.encode()).hexdigest()[:32]}/{content_hash}"


def write_private(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(data)
    partial.replace(path)


def copy_files(api, root):
    listed, fetched = api.objects(), 0
    for item in listed:
        target = root / "files" / item["key"]
        if target.exists() and target.stat().st_size == item["size"]:
            continue
        write_private(target, api.read(item["key"]))
        fetched += 1
    return listed, fetched


def check_files(root, listed):
    for item in listed:
        target = root / "files" / item["key"]
        if not target.exists():
            raise BackupFailed(f"Missing from the backup: {item['key']}")
        if target.stat().st_size != item["size"]:
            raise BackupFailed(f"Wrong size in the backup: {item['key']}")
        name = item["key"].rsplit("/", 1)[-1]
        if not HASH.match(name):
            raise BackupFailed(f"Not named by its hash, so it can't be checked: {item['key']}")
        if hashlib.sha256(target.read_bytes()).hexdigest() != name:
            raise BackupFailed(f"Doesn't match its hash: {item['key']}")


def check_references(root, dump):
    checked = 0
    for table, columns in FILE_COLUMNS.items():
        for row in dump["tables"].get(table, []):
            if row.get("deleted_at") is not None:
                continue
            for column in columns:
                if row.get(column):
                    checked += 1
                    if not (root / "files" / file_key(row["owner"], row[column])).exists():
                        raise BackupFailed(f"{table} row needs a file the backup doesn't have ({column})")
    return checked


def check_restore(dump):
    with tempfile.TemporaryDirectory(prefix="silva-restore-") as folder:
        connection = restore(dump, Path(folder) / "scratch.sqlite3")
        for table, rows in dump["tables"].items():
            restored = [dict(row) for row in connection.execute(f'SELECT * FROM "{table}"')]
            if len(restored) != len(rows) or digest(restored) != digest(rows):
                raise BackupFailed(f"{table} didn't restore identically")
        problem = connection.execute("PRAGMA integrity_check").fetchone()[0]
        connection.close()
    if problem != "ok":
        raise BackupFailed(f"The restored database failed its integrity check: {problem}")


def run(api, root, now=None):
    # Every folder and file made from here on is readable only by this account, since these hold people's photos and addresses.
    previous = os.umask(0o077)
    try:
        return backup(api, root, now or datetime.now(timezone.utc))
    finally:
        os.umask(previous)


def backup(api, root, now):
    root.mkdir(parents=True, exist_ok=True)
    dump = snapshot(api)
    listed, fetched = copy_files(api, root)
    stamp = now.strftime("%Y-%m-%dT%H%M%SZ")
    write_private(root / "database" / f"{stamp}.json.gz", gzip.compress(json.dumps(dump, separators=(",", ":")).encode()))

    check_restore(dump)
    check_files(root, listed)
    references = check_references(root, dump)
    fresh = snapshot(api)
    changed = sorted(table for table, rows in fresh["tables"].items() if digest(rows) != digest(dump["tables"].get(table, [])))

    summary = {
        "at": now.isoformat(), "rows": {table: len(rows) for table, rows in dump["tables"].items()},
        "table_sha256": {table: digest(rows) for table, rows in dump["tables"].items()},
        "files": len(listed), "file_bytes": sum(item["size"] for item in listed), "files_fetched": fetched,
        "files_referenced_and_found": references, "changed_since_read": changed,
    }
    write_private(root / "runs" / f"{stamp}.json", (json.dumps(summary, indent=2) + "\n").encode())
    return summary


def report(summary, root):
    print(f"Backed up {sum(summary['rows'].values())} rows and {summary['files']} files ({summary['file_bytes'] / 1e6:.1f} MB), {summary['files_fetched']} new.")
    print(f"Restored into a scratch database: {len(summary['rows'])} tables identical. Every file matches its hash. {summary['files_referenced_and_found']} files named by saved records found.")
    print("Live data matches the backup." if not summary["changed_since_read"] else f"Changed on the service during the backup: {', '.join(summary['changed_since_read'])}. Those are in the next run.")
    print(f"Saved in {root}")


def show_alert(message):
    script = f'on run argv\ndisplay alert "Silva backup failed" message (item 1 of argv) as critical giving up after {ALERT_SECONDS}\nend run'
    subprocess.run(["osascript", "-e", script, message], capture_output=True)


def daily(root, connect=Cloudflare, alert=show_alert, wait=time.sleep):
    """What the schedule runs. Right after the Mac wakes the network may not be up yet, so it tries again before raising an alert."""
    for attempt in range(1, ATTEMPTS + 1):
        print(datetime.now().isoformat(timespec="seconds"), flush=True)
        try:
            report(run(connect(), root), root)
            return
        except Exception as error:  # Anything at all, because nobody is watching this run and a quiet failure is the one that matters.
            problem = str(error) or type(error).__name__
            print(f"Backup failed: {problem}", flush=True)
            if attempt < ATTEMPTS:
                wait(RETRY_SECONDS)
    alert(f"The daily copy of Silva's data didn't finish: {problem}\n\nThe log is {root / 'daily.log'}.")
    raise SystemExit(1)


def schedule(root):
    return {
        "Label": LABEL,
        "ProgramArguments": [str(REPO / ".venv/bin/python"), "-u", str(Path(__file__).resolve()), "--daily"],
        # A sleeping Mac runs a missed time when it wakes. RunAtLoad covers one that was shut down.
        "StartCalendarInterval": {"Hour": 4, "Minute": 0},
        "RunAtLoad": True,
        "Umask": 0o077,
        "EnvironmentVariables": {"SILVA_BACKUP_DIR": str(root)},
        "StandardOutPath": str(root / "daily.log"),
        "StandardErrorPath": str(root / "daily.log"),
    }


def watch_schedule(root):
    return {
        "Label": WATCH_LABEL,
        "ProgramArguments": ["/bin/sh", "-c", WATCH_SCRIPT, "watch", str(root)],
        # After the 4 AM run, and a sleeping Mac runs a missed time when it wakes.
        "StartCalendarInterval": {"Hour": 12, "Minute": 0},
    }


def install_daily(root):
    previous = os.umask(0o077)
    try:
        root.mkdir(parents=True, exist_ok=True)
    finally:
        os.umask(previous)
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    AGENT.write_bytes(plistlib.dumps(schedule(root)))
    WATCH_AGENT.write_bytes(plistlib.dumps(watch_schedule(root)))
    domain = f"gui/{os.getuid()}"
    for label, agent in ((LABEL, AGENT), (WATCH_LABEL, WATCH_AGENT)):
        subprocess.run(["launchctl", "bootout", f"{domain}/{label}"], capture_output=True)  # Fails harmlessly the first time.
        subprocess.run(["launchctl", "bootstrap", domain, str(agent)], check=True)
    print(f"Runs every day at 4 AM, or when this Mac next wakes, and starts one now. The log is {root / 'daily.log'}.")


def main():
    root = Path(os.environ.get("SILVA_BACKUP_DIR") or BACKUP_DIR)
    if "--install-daily" in sys.argv:
        return install_daily(root)
    if "--daily" in sys.argv:
        return daily(root)
    try:
        summary = run(Cloudflare(), root)
    except BackupFailed as error:
        raise SystemExit(f"Backup failed: {error}")
    report(summary, root)


if __name__ == "__main__":
    from only_arguments import refuse_unknown
    refuse_unknown(__doc__, "--install-daily", "--daily")
    main()
