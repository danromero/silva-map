"""The queue's rules: order, grouping, and what a failure takes down with it. Nothing here touches Cloudflare or builds a map."""
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))

import sample_pack  # noqa: E402
with sample_pack.hosted():
    import map_edit_worker as worker  # noqa: E402


class FakeD1:
    def __init__(self, rows=()):
        self.status = {}
        self.rows = list(rows)

    def query(self, sql, *params):
        if sql.startswith("SELECT"):
            return self.rows
        if "RETURNING" in sql:  # The claim: everything queued, once.
            claimed, self.rows = self.rows, []
            for row in claimed:
                self.status[row["id"]] = {"status": "applying", "detail": "building the map", "revision": ""}
            return claimed
        if "detail = ?2" in sql:
            self.status[params[4]] = {"status": params[0], "detail": params[1], "revision": params[2]}
        return []


def edit(edit_id, kind="remove", **payload):
    return {"id": edit_id, "kind": kind, "payload": payload or {"feature_ids": ["a"]}}


def labels(edit_id, **positions):
    return edit(edit_id, "labels", positions=positions)


class BatchTests(unittest.TestCase):
    def test_neighboring_label_moves_become_one_revision_and_the_later_move_wins(self):
        grouped = worker.batches([labels("1", a=[0, 0]), labels("2", a=[1, 1], b=[2, 2]), edit("3"), labels("4", c=[3, 3])])
        self.assertEqual([batch["kind"] for batch in grouped], ["labels", "remove", "labels"])
        self.assertEqual(grouped[0]["payload"]["positions"], {"a": [1, 1], "b": [2, 2]})
        self.assertEqual(grouped[0]["ids"], ["1", "2"])


class ProcessTests(unittest.TestCase):
    def run_queue(self, edits, apply=None, build=None, ship=None):
        db, calls = FakeD1(), []
        def default_apply(kind, payload):
            calls.append(kind)
            return f"v{sum(call != 'sync' for call in calls):04d}"
        result = worker.process(db, edits, apply=apply or default_apply, build=build or (lambda: calls.append("build")),
                                ship=ship or (lambda message: calls.append(message)), sync=lambda: calls.append("sync"))
        return db, calls, result

    def test_publishes_once_after_every_edit_applies(self):
        db, calls, result = self.run_queue([edit("1"), edit("2", "cleared", feature_id="x")])
        self.assertEqual(calls[0], "sync")
        self.assertEqual(calls[1:4], ["remove", "cleared", "build"])
        self.assertIn("v0002", calls[4])
        self.assertEqual(result, "v0002")
        self.assertEqual({row["status"] for row in db.status.values()}, {"published"})
        self.assertEqual(db.status["1"]["revision"], "v0002")

    def test_one_bad_edit_fails_alone(self):
        def apply(kind, payload):
            if kind == "cleared":
                raise ValueError("Only a potential trail can be marked cleared.")
            return "v0009"
        db, _, _ = self.run_queue([edit("1"), edit("2", "cleared", feature_id="x")], apply=apply)
        self.assertEqual(db.status["1"]["status"], "published")
        self.assertEqual(db.status["2"], {"status": "failed", "detail": "Only a potential trail can be marked cleared.", "revision": ""})

    def test_nothing_ships_when_nothing_applied(self):
        def apply(kind, payload):
            raise ValueError("no")
        shipped = []
        db, _, result = self.run_queue([edit("1")], apply=apply, ship=shipped.append)
        self.assertIsNone(result)
        self.assertEqual(shipped, [])

    def test_a_failed_build_fails_the_batch_and_ships_nothing(self):
        shipped = []
        def build():
            raise RuntimeError("PDF failed")
        db, _, _ = self.run_queue([edit("1"), edit("2")], build=build, ship=shipped.append)
        self.assertEqual(shipped, [])
        self.assertTrue(all(row["status"] == "failed" and "PDF failed" in row["detail"] for row in db.status.values()))

    def test_a_failed_deploy_is_reported_rather_than_shown_as_published(self):
        def ship(message):
            raise RuntimeError("push rejected")
        db, _, result = self.run_queue([edit("1")], ship=ship)
        self.assertIsNone(result)
        self.assertEqual(db.status["1"]["status"], "failed")


    def test_starts_again_from_the_new_main_when_the_push_is_rejected(self):
        calls, shipped = [], []
        def ship(message):
            shipped.append(message)
            if len(shipped) == 1:
                raise worker.PushRejected("main moved while publishing")
        db = FakeD1()
        def apply(kind, payload):
            calls.append(kind)
            return f"v004{len(calls)}"
        result = worker.process(db, [edit("1"), edit("2", "cleared", feature_id="x")], apply=apply, build=lambda: calls.append("build"),
                                ship=ship, sync=lambda: calls.append("sync"), resync=lambda: calls.append("resync"))
        self.assertEqual(calls, ["sync", "remove", "cleared", "build", "resync", "remove", "cleared", "build"])
        self.assertEqual(result, "v0047")
        self.assertEqual(db.status["1"], {"status": "published", "detail": "", "revision": "v0047"})

    def test_an_edit_that_no_longer_applies_after_main_moved_fails_alone(self):
        tries = []
        def apply(kind, payload):
            tries.append(kind)
            if kind == "cleared" and len(tries) > 2:
                raise ValueError("That trail is gone.")
            return "v0050"
        def ship(message):
            if len(tries) == 2:
                raise worker.PushRejected("main moved while publishing")
        db = FakeD1()
        worker.process(db, [edit("1"), edit("2", "cleared", feature_id="x")], apply=apply, build=lambda: None, ship=ship,
                       sync=lambda: None, resync=lambda: None)
        self.assertEqual(db.status["1"]["status"], "published")
        self.assertEqual(db.status["2"], {"status": "failed", "detail": "That trail is gone.", "revision": ""})

    def test_gives_up_after_three_rejected_pushes(self):
        resyncs = []
        def ship(message):
            raise worker.PushRejected("main moved while publishing")
        db = FakeD1()
        result = worker.process(db, [edit("1")], apply=lambda kind, payload: "v0040", build=lambda: None, ship=ship,
                                sync=lambda: None, resync=lambda: resyncs.append(1))
        self.assertIsNone(result)
        self.assertEqual(len(resyncs), 2)
        self.assertEqual(db.status["1"], {"status": "failed", "detail": "main moved while publishing 3 times", "revision": ""})


class PushTests(unittest.TestCase):
    def published(self, push_error):
        ran = []
        def run(*command, check=True, cwd=None):
            ran.append(command[:2] if command[0] == "git" else ("deploy",))
            if command[:2] == ("git", "status"):
                return subprocess.CompletedProcess(command, 0, " M data/map-current.json\n", "")
            if command[:2] == ("git", "push") and push_error:
                if check:
                    raise RuntimeError(f"git push failed: {push_error}")
                return subprocess.CompletedProcess(command, 1, "", push_error)
            return subprocess.CompletedProcess(command, 0, "", "")
        with mock.patch.object(worker, "run", run), mock.patch.object(worker, "commit_settings", lambda: []):
            worker.publish("Publish v0040")
        return ran

    def test_a_push_behind_main_is_reported_as_rejected(self):
        with self.assertRaises(worker.PushRejected):
            self.published(" ! [rejected]        main -> main (fetch first)")

    def test_any_other_push_failure_says_what_git_said(self):
        with self.assertRaises(RuntimeError) as raised:
            self.published("fatal: Authentication failed")
        self.assertNotIsInstance(raised.exception, worker.PushRejected)
        self.assertIn("Authentication failed", str(raised.exception))

    def test_deploys_after_a_clean_push(self):
        self.assertEqual(self.published(None)[-2:], [("git", "push"), ("deploy",)])


class ClaimTests(unittest.TestCase):
    def test_claims_in_one_statement_and_returns_the_oldest_first(self):
        statements = []
        def query(sql, *params):
            statements.append(sql)
            return [{"id": "2", "kind": "remove", "payload": '{"feature_ids": ["b"]}', "created_at": 20},
                    {"id": "1", "kind": "cleared", "payload": '{"feature_id": "a"}', "created_at": 10}]
        claimed = worker.claim(types.SimpleNamespace(query=query))
        self.assertEqual([row["id"] for row in claimed], ["1", "2"])
        self.assertEqual(claimed[0]["payload"], {"feature_id": "a"})
        self.assertEqual(len(statements), 1)
        self.assertIn("WHERE status = 'queued'", statements[0])
        self.assertIn("RETURNING", statements[0])

    def test_a_mac_takes_only_edits_github_has_left_waiting(self):
        seen = []
        def query(sql, *params):
            seen.append((sql, params))
            return []
        with mock.patch.object(worker, "now_ms", lambda: 1_000_000):
            self.assertIsNone(worker.tick(types.SimpleNamespace(query=query)))
            worker.claim(types.SimpleNamespace(query=query), waiting_since=820_000)
        self.assertIn("updated_at <= ?1", seen[0][0])
        self.assertEqual(seen[0][1], (1_000_000 - worker.FALLBACK_AFTER_MS,))
        self.assertIn("updated_at <= ?3", seen[1][0])
        self.assertEqual(seen[1][1], (1_000_000, 20, 820_000))

    def test_github_claims_at_once(self):
        seen = []
        worker.claim(types.SimpleNamespace(query=lambda sql, *params: seen.append(sql) or []))
        self.assertNotIn("updated_at <=", seen[0])

    def test_one_pass_publishes_until_the_queue_is_empty(self):
        db, published = FakeD1([{"id": "1", "kind": "remove", "payload": '{"feature_ids": ["a"]}', "created_at": 1}]), []
        def process(db_, edits, sync):
            published.append([edit["id"] for edit in edits])
            if len(published) == 1:  # Another edit arrives while the first publishes.
                db_.rows = [{"id": "2", "kind": "remove", "payload": '{"feature_ids": ["b"]}', "created_at": 2}]
            return f"v004{len(published)}"
        with mock.patch.object(worker, "process", process):
            self.assertEqual(worker.once(db), "v0042")
        self.assertEqual(published, [["1"], ["2"]])

    def test_one_pass_with_nothing_queued_does_nothing(self):
        with mock.patch.object(worker, "process", lambda *args, **kwargs: self.fail("nothing to process")):
            self.assertIsNone(worker.once(FakeD1()))


class DatabaseTests(unittest.TestCase):
    def test_a_fresh_checkout_gets_its_deploy_settings_before_the_first_query(self):
        # December 21 to 27: every nightly run stopped at its first query, because cf loads cloudflare.config.ts, which needs them.
        with tempfile.TemporaryDirectory() as folder:
            root, found = Path(folder), []
            (root / "cloud").mkdir()

            def cf(command, **options):
                found.append(json.loads((root / "cloud/deploy.generated.json").read_text())["worker"])
                return subprocess.CompletedProcess(command, 0, '[{"results": [{"id": "1"}]}]', "")

            with mock.patch.object(worker.subprocess, "run", cf):
                self.assertEqual(worker.D1(root).query("SELECT 1"), [{"id": "1"}])
        self.assertEqual(found, [worker.CONFIG.deploy.worker])


class PublishableTests(unittest.TestCase):
    def test_leaves_out_the_database_report(self):
        lines = [" M data/map-current.json", "?? data/map-versions/v0039/core.geojson", " M reports/sqlite-migration.json"]
        self.assertEqual(worker.publishable(lines), ["data/map-current.json", "data/map-versions/v0039/core.geojson"])


class CommandTests(unittest.TestCase):
    def test_a_failed_command_says_what_it_printed(self):
        # The first real combine failed at git commit with only the command's arguments on the bar.
        failed = subprocess.CompletedProcess([], 128, "", "\nfatal: unable to auto-detect email address\n")
        with mock.patch.object(worker.subprocess, "run", return_value=failed):
            with self.assertRaises(RuntimeError) as raised:
                worker.run("git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "Publish v0039", "--", "data/map-current.json")
        self.assertEqual(str(raised.exception), "git commit failed: fatal: unable to auto-detect email address")

    def test_a_deploy_failure_is_named_by_its_script(self):
        failed = subprocess.CompletedProcess([], 1, "lots of test output", "HEAD doesn't match origin/main.")
        with mock.patch.object(worker.subprocess, "run", return_value=failed):
            with self.assertRaises(RuntimeError) as raised:
                worker.run("/clone/.venv/bin/python", "/clone/scripts/cloud_deploy.py")
        self.assertEqual(str(raised.exception), "python cloud_deploy.py failed: HEAD doesn't match origin/main.")

    def commit_settings(self, configured_email):
        def run(*command, check=True):
            output = {"config": configured_email, "log": "Dan Owner\ndan@example.com\n"}[command[1]]
            return subprocess.CompletedProcess(command, 0 if output else 1, output, "")
        with mock.patch.object(worker, "run", run):
            return worker.commit_settings()

    def test_commits_unsigned_with_the_clones_own_identity(self):
        self.assertEqual(self.commit_settings("someone@example.com\n"), ["-c", "commit.gpgsign=false"])

    def test_borrows_the_last_commits_identity_when_the_clone_has_none(self):
        self.assertEqual(self.commit_settings(""), ["-c", "commit.gpgsign=false", "-c", "user.name=Dan Owner", "-c", "user.email=dan@example.com"])


class WhereItRunsTests(unittest.TestCase):
    """On November 10 the audit found that --once in the shared folder would reset it and delete data/.application."""

    def test_refuses_in_the_shared_folder(self):
        with self.assertRaises(SystemExit) as stopped:
            worker.refuse_outside_clone(Path("/Users/someone/map 2"), {})
        self.assertIn("Nothing done", str(stopped.exception))

    def test_runs_in_its_clone_or_on_github(self):
        worker.refuse_outside_clone(worker.CLONE, {})
        worker.refuse_outside_clone(Path("/home/runner/work/map/map"), {"GITHUB_ACTIONS": "true"})

    def test_syncing_refuses_before_touching_anything(self):
        with mock.patch.object(worker, "ROOT", Path("/Users/someone/map 2")), \
             mock.patch.dict(worker.os.environ, {"GITHUB_ACTIONS": ""}), \
             mock.patch.object(worker, "run", lambda *a, **k: self.fail(f"ran {a}")), \
             mock.patch.object(worker.shutil, "rmtree", lambda *a, **k: self.fail("deleted a folder")), self.assertRaises(SystemExit):
            worker.synced_clone()

    def test_one_pass_refuses_before_claiming_an_edit(self):
        with mock.patch.object(sys, "argv", ["map_edit_worker.py", "--once"]), \
             mock.patch.object(worker, "refuse_outside_clone", mock.Mock(side_effect=SystemExit("Nothing done."))), \
             mock.patch.object(worker, "once", lambda *a, **k: self.fail("claimed edits")), self.assertRaises(SystemExit):
            worker.main()

    def test_uninstalling_still_works_anywhere(self):
        with mock.patch.object(sys, "argv", ["map_edit_worker.py", "--uninstall"]), \
             mock.patch.object(worker, "refuse_outside_clone", lambda *a, **k: self.fail("refused an uninstall")), \
             mock.patch.object(worker, "uninstall_agent", lambda: None), \
             mock.patch.object(worker, "AGENT", Path(tempfile.gettempdir()) / "no-such-agent.plist"), \
             mock.patch("builtins.print"):
            worker.main()


class TickTests(unittest.TestCase):
    def test_an_empty_queue_does_no_work(self):
        self.assertIsNone(worker.tick(FakeD1()))

    def test_does_nothing_when_another_publisher_claimed_the_edits_first(self):
        db = FakeD1([{"id": "1", "kind": "remove", "payload": '{"feature_ids": ["a"]}', "created_at": 1}])
        def taken():
            db.rows = []  # Claimed elsewhere while this run synced.
        with mock.patch.object(worker, "restart_if_updated", taken), \
             mock.patch.object(worker, "process", lambda *args, **kwargs: self.fail("nothing left to process")):
            self.assertIsNone(worker.tick(db))

    def test_names_each_stage_and_syncs_once(self):
        db, synced, seen = FakeD1([{"id": "1", "kind": "remove", "payload": '{"feature_ids": ["a"]}', "created_at": 1}]), [], []
        def apply(kind, payload):
            seen.append(db.status["1"]["detail"])
            return "v0040"
        def ship(message):
            seen.append(db.status["1"]["detail"])
        original = worker.process
        def process(db_, edits, sync):
            return original(db_, edits, apply=apply, build=lambda: None, ship=ship, sync=sync)
        # restart_if_updated has just synced, so a second full sync would only cost time.
        with mock.patch.object(worker, "restart_if_updated", lambda: synced.append("sync")), \
             mock.patch.object(worker, "synced_clone", lambda: synced.append("sync again")), \
             mock.patch.object(worker, "process", process):
            self.assertEqual(worker.tick(db), "v0040")
        self.assertEqual(synced, ["sync"])
        self.assertEqual(seen, ["building the map", "deploying"])
        self.assertEqual(db.status["1"]["status"], "published")


class WatchTests(unittest.TestCase):
    """launchd starts the job every two minutes. In between, it checks every 15 seconds."""

    def watched(self, durations):
        """Each check takes the next duration in seconds. Returns when each check started."""
        now, starts, durations = [0.0], [], list(durations)
        def check(db):
            starts.append(now[0])
            now[0] += durations.pop(0) if durations else 1
        def sleep(seconds):
            now[0] += seconds
        worker.watch(FakeD1(), check=check, clock=lambda: now[0], sleep=sleep)
        return starts

    def test_checks_every_15_seconds_until_the_next_start_is_near(self):
        starts = self.watched([])
        self.assertEqual(starts[:3], [0, 16, 32])
        stopped = starts[-1] + 1
        self.assertTrue(120 - 15 <= stopped < 120, stopped)

    def test_after_a_long_publish_carries_on_to_the_start_after(self):
        starts = self.watched([1, 130])
        stopped = starts[-1] + 1
        self.assertTrue(240 - 15 <= stopped < 240, stopped)

    def test_clears_edits_left_applying_once_a_run(self):
        db = FakeD1()
        stuck = []
        db.query = lambda sql, *params: stuck.append(sql) or []
        worker.watch(db, check=lambda db: None, clock=iter([0.0, 110.0]).__next__, sleep=lambda seconds: None)
        self.assertEqual(len([sql for sql in stuck if "Publishing was interrupted" in sql]), 1)

    def test_starts_over_when_syncing_changes_the_job_itself(self):
        with tempfile.TemporaryDirectory() as folder:
            source, restarts = Path(folder) / "job.py", []
            source.write_text("old")
            worker.restart_if_updated(sync=lambda: None, source=source, restart=lambda: restarts.append("again"))
            self.assertEqual(restarts, [])
            worker.restart_if_updated(sync=lambda: source.write_text("new"), source=source, restart=lambda: restarts.append("again"))
            self.assertEqual(restarts, ["again"])


class ApplyTests(unittest.TestCase):
    """Each kind reaches the matching publishing function, with the map it applies to."""

    def applied(self, kind, payload):
        calls = []
        def record(name):
            def call(body):
                calls.append((name, body))
                return {"revision": "v0100"}
            return call
        publication = types.SimpleNamespace(combine_trails=record("combine"), split_trail=record("split"), split_all_trails=record("split_all"), cut_trail=record("cut"),
                                            name_parcel=record("parcel_name"))
        versions = types.SimpleNamespace(current=lambda: {"revision": "v0099"})
        with mock.patch.dict(sys.modules, {"import_publication": publication, "map_versions": versions, "label_layout": types.SimpleNamespace(save_layout=None)}):
            self.assertEqual(worker.apply_edit(kind, payload), "v0100")
        return calls

    def test_names_a_neighbor(self):
        self.assertEqual(self.applied("parcel_name", {"feature_id": "parcel-ridgeway-07-10", "name": "Winslow"}),
                         [("parcel_name", {"base_revision": "v0099", "feature_id": "parcel-ridgeway-07-10", "name": "Winslow"})])

    def test_breaks_one_trail(self):
        self.assertEqual(self.applied("split", {"feature_id": "a"}), [("split", {"base_revision": "v0099", "feature_id": "a"})])

    def test_splits_a_trail_at_points(self):
        payload = {"feature_id": "a", "cuts": [[-92.13, 36.78]], "keep": 1, "names": ["A 2", "A"]}
        self.assertEqual(self.applied("cut", payload), [("cut", {"base_revision": "v0099", **payload})])

    def test_breaks_every_trail(self):
        self.assertEqual(self.applied("split_all", {}), [("split_all", {"base_revision": "v0099"})])

    def test_combines_with_a_name(self):
        self.assertEqual(self.applied("combine", {"feature_ids": ["a", "b"], "name": "Loop"}), [("combine", {"base_revision": "v0099", "feature_ids": ["a", "b"], "name": "Loop"})])

    def test_combines_without_one(self):
        self.assertEqual(self.applied("combine", {"feature_ids": ["a", "b"]}), [("combine", {"base_revision": "v0099", "feature_ids": ["a", "b"]})])


if __name__ == "__main__":
    unittest.main()
