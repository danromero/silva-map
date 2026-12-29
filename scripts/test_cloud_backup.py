"""The cloud backup copies everything, restores identically, and refuses a copy it can't vouch for."""
from datetime import datetime, timezone
from pathlib import Path
import contextlib
import gzip
import hashlib
import io
import json
import os
import plistlib
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cloud_backup as backup  # noqa: E402

EMAIL = "someone@example.com"
PHOTO = b"photo bytes"
TRACK = b"track bytes"
OLD = b"old photo"


def named(data):
    return hashlib.sha256(data).hexdigest()


class FakeCloud:
    """Answers with real SQLite, so the schema, triggers and autoincrement are the real thing."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE _cf_KV (key TEXT PRIMARY KEY, value BLOB);
            CREATE TABLE d1_migrations (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT);
            CREATE TABLE waypoints (id TEXT PRIMARY KEY, owner TEXT, latitude REAL, photo_hash TEXT, thumb_hash TEXT, deleted_at INTEGER);
            CREATE TABLE hikes (id TEXT PRIMARY KEY, owner TEXT, track_hash TEXT, deleted_at INTEGER);
            CREATE TABLE history (id INTEGER PRIMARY KEY);
            CREATE INDEX waypoints_owner ON waypoints (owner);
            CREATE TRIGGER no_old_waypoints BEFORE INSERT ON waypoints BEGIN SELECT RAISE(ABORT, 'locked') WHERE NEW.latitude = 44.5; END;
            INSERT INTO d1_migrations (name) VALUES ('one'), ('two');
        """)
        self.db.execute("DROP TRIGGER no_old_waypoints")
        self.db.execute("INSERT INTO waypoints VALUES ('w1', ?, 44.5, ?, NULL, NULL)", (EMAIL, named(PHOTO)))
        self.db.execute("INSERT INTO waypoints VALUES ('w2', ?, 1.25, ?, NULL, 99)", (EMAIL, "f" * 64))
        self.db.execute("INSERT INTO hikes VALUES ('h1', ?, ?, NULL)", (EMAIL, named(TRACK)))
        self.db.execute("CREATE TRIGGER no_old_waypoints BEFORE INSERT ON waypoints BEGIN SELECT RAISE(ABORT, 'locked') WHERE NEW.latitude = 44.5; END")
        self.files = {backup.file_key(EMAIL, named(PHOTO)): PHOTO, backup.file_key(EMAIL, named(TRACK)): TRACK, f"photos/{named(OLD)}": OLD}
        self.reads = 0

    def batch(self, statements):
        return [[dict(row) for row in self.db.execute(statement)] for statement in statements]

    def objects(self):
        return [{"key": key, "size": len(data)} for key, data in self.files.items()]

    def read(self, key):
        self.reads += 1
        return self.files[key]


class CloudBackupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "backups"
        self.cloud = FakeCloud()
        self.now = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)

    def test_copies_everything_and_restores_it_exactly(self):
        summary = backup.run(self.cloud, self.root, self.now)
        self.assertEqual(summary["rows"], {"d1_migrations": 2, "history": 0, "hikes": 1, "waypoints": 2})
        self.assertEqual((summary["files"], summary["files_referenced_and_found"], summary["changed_since_read"]), (3, 2, []))
        dump = json.loads(gzip.decompress((self.root / "database/2026-11-08T120000Z.json.gz").read_bytes()))
        self.assertNotIn("_cf_KV", dump["tables"])
        restored = backup.restore(dump, self.root / "scratch.sqlite3")
        self.assertEqual(restored.execute("SELECT seq FROM sqlite_sequence WHERE name = 'd1_migrations'").fetchone()[0], 2)
        self.assertEqual(restored.execute("SELECT count(*) FROM sqlite_master WHERE type = 'trigger'").fetchone()[0], 1)
        self.assertEqual(restored.execute("SELECT count(*) FROM sqlite_master WHERE name = 'waypoints_owner'").fetchone()[0], 1)

    def test_a_machine_without_a_keychain_says_there_is_no_token(self):
        with unittest.mock.patch.object(backup.subprocess, "run", side_effect=FileNotFoundError("security")):
            with self.assertRaises(backup.BackupFailed):
                backup.Cloudflare()

    def test_backups_are_private_to_this_account(self):
        backup.run(self.cloud, self.root, self.now)
        self.assertEqual(self.root.stat().st_mode & 0o077, 0)
        for path in self.root.rglob("*"):
            self.assertEqual(path.stat().st_mode & 0o077, 0, path)

    def test_a_second_run_fetches_only_new_files(self):
        backup.run(self.cloud, self.root, self.now)
        self.cloud.reads = 0
        extra = b"new photo"
        self.cloud.files[backup.file_key(EMAIL, named(extra))] = extra
        self.assertEqual(backup.run(self.cloud, self.root)["files_fetched"], 1)
        self.assertEqual(self.cloud.reads, 1)

    def test_a_damaged_file_fails_the_backup(self):
        backup.run(self.cloud, self.root, self.now)
        target = self.root / "files" / backup.file_key(EMAIL, named(PHOTO))
        target.write_bytes(b"x" * len(PHOTO))
        with self.assertRaisesRegex(backup.BackupFailed, "match its hash"):
            backup.run(self.cloud, self.root)

    def test_a_saved_record_whose_file_is_gone_fails_the_backup(self):
        del self.cloud.files[backup.file_key(EMAIL, named(TRACK))]
        with self.assertRaisesRegex(backup.BackupFailed, "hikes row"):
            backup.run(self.cloud, self.root, self.now)

    def test_a_change_during_the_backup_is_reported(self):
        real = self.cloud.objects
        def write_during():
            self.cloud.db.execute("INSERT INTO hikes VALUES ('h2', ?, NULL, NULL)", (EMAIL,))
            return real()
        self.cloud.objects = write_during
        self.assertEqual(backup.run(self.cloud, self.root, self.now)["changed_since_read"], ["hikes"])

    def daily(self, connect):
        self.alerts, self.waits = [], []
        with contextlib.redirect_stdout(io.StringIO()):
            backup.daily(self.root, connect=connect, alert=self.alerts.append, wait=self.waits.append)

    def test_a_daily_run_tries_again_when_the_network_is_not_up_yet(self):
        answers = [backup.BackupFailed("no network"), self.cloud]
        def connect():
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        self.daily(connect)
        self.assertEqual((self.waits, self.alerts), ([backup.RETRY_SECONDS], []))
        self.assertEqual(len(list((self.root / "runs").iterdir())), 1)

    def test_a_daily_run_that_keeps_failing_raises_an_alert(self):
        def connect():
            raise RuntimeError("something unexpected")
        with self.assertRaises(SystemExit):
            self.daily(connect)
        self.assertEqual(len(self.waits), backup.ATTEMPTS - 1)
        self.assertEqual(len(self.alerts), 1)
        self.assertIn("something unexpected", self.alerts[0])

    def test_the_schedule_is_daily_private_and_survives_a_mac_that_was_off(self):
        plan = plistlib.loads(plistlib.dumps(backup.schedule(self.root)))
        self.assertEqual(plan["ProgramArguments"][-1], "--daily")
        self.assertEqual(plan["StartCalendarInterval"], {"Hour": 4, "Minute": 0})
        self.assertTrue(plan["RunAtLoad"])
        self.assertEqual(plan["Umask"], 0o077)
        self.assertEqual(plan["EnvironmentVariables"]["SILVA_BACKUP_DIR"], str(self.root))


class BackupWatchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "backups"
        self.tools = Path(folder.name) / "tools"
        self.tools.mkdir()
        self.said = Path(folder.name) / "said"
        stand_in = self.tools / "osascript"
        stand_in.write_text(f'#!/bin/sh\necho alert >> "{self.said}"\n')
        stand_in.chmod(0o755)

    def watch(self):
        program = backup.watch_schedule(self.root)["ProgramArguments"]
        subprocess.run(program, env={"PATH": f"{self.tools}:/usr/bin:/bin"}, check=True)
        return self.said.exists()

    def run_file(self, days_old):
        path = self.root / "runs" / f"{days_old}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
        moment = time.time() - days_old * 86400
        os.utime(path, (moment, moment))

    def test_says_nothing_after_a_recent_backup(self):
        self.run_file(1)
        self.assertFalse(self.watch())

    def test_speaks_up_when_the_newest_backup_is_old(self):
        self.run_file(4)
        self.assertTrue(self.watch())

    def test_an_old_backup_does_not_matter_once_a_newer_one_exists(self):
        self.run_file(9)
        self.run_file(0)
        self.assertFalse(self.watch())

    def test_speaks_up_when_there_has_never_been_a_backup(self):
        self.assertTrue(self.watch())

    def test_needs_nothing_from_the_checkout(self):
        plan = plistlib.loads(plistlib.dumps(backup.watch_schedule(self.root)))
        self.assertEqual(plan["ProgramArguments"][0], "/bin/sh")
        self.assertNotIn(str(backup.REPO), " ".join(plan["ProgramArguments"]))


if __name__ == "__main__":
    unittest.main()
