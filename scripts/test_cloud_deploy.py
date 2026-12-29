"""A deploy says so when the live database is missing a migration, and doesn't fail when it can't find out."""
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import ast
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sample_pack  # noqa: E402
from only_arguments import refuse_unknown  # noqa: E402
with sample_pack.hosted():
    import cloud_deploy as deploy  # noqa: E402

TOKEN = {"CLOUDFLARE_API_TOKEN": "stand-in"}


def answered(*answers):
    """cf's replies in order: a list of migration names, or None for a refusal."""
    replies = [
        SimpleNamespace(returncode=1, stdout="") if names is None
        else SimpleNamespace(returncode=0, stdout=json.dumps([{"Name": name} for name in names]))
        for names in answers
    ]
    return mock.patch.object(deploy.subprocess, "run", side_effect=replies)


def printed(call, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        call(*args)
    return out.getvalue()


class CheckMigrations(unittest.TestCase):
    def test_passes_when_nothing_is_waiting(self):
        with answered([]):
            self.assertIn("every migration", printed(deploy.check_migrations, None))

    def test_fails_naming_each_missing_file(self):
        with answered(["0008_a.sql", "0009_b.sql"]), self.assertRaises(SystemExit) as stopped:
            deploy.check_migrations(None)
        self.assertIn("0008_a.sql, 0009_b.sql", str(stopped.exception))
        self.assertIn("Deployed", str(stopped.exception))

    def test_tries_the_sign_in_when_the_token_is_refused(self):
        with answered(None, []) as run:
            self.assertIn("every migration", printed(deploy.check_migrations, TOKEN))
        self.assertEqual([call.kwargs["env"] for call in run.call_args_list], [TOKEN, None])

    def test_a_missing_file_found_by_the_sign_in_still_fails(self):
        with answered(None, ["0008_a.sql"]), self.assertRaises(SystemExit):
            deploy.check_migrations(TOKEN)

    def test_only_warns_when_nothing_can_list_them(self):
        with answered(None, None):
            self.assertIn("WARNING", printed(deploy.check_migrations, TOKEN))

    def test_only_warns_on_output_it_cannot_read(self):
        reply = SimpleNamespace(returncode=0, stdout="not json")
        with mock.patch.object(deploy.subprocess, "run", return_value=reply):
            self.assertIn("WARNING", printed(deploy.check_migrations, None))

    def test_asks_about_the_live_database(self):
        with answered([]) as run:
            printed(deploy.check_migrations, None)
        command = run.call_args.args[0]
        self.assertEqual(command[1:], ["d1", "migrations", "list", deploy.DATABASE])
        self.assertNotIn("--local", command)



class StopsOnUnknownArguments(unittest.TestCase):
    """December 27: cloud_deploy.py ignored --help, and deployed."""

    def refused(self, *arguments, known=()):
        said = io.StringIO()
        with contextlib.redirect_stderr(said), self.assertRaises(SystemExit) as raised:
            refuse_unknown("How to use it.", *known, arguments=list(arguments))
        self.assertIn("Nothing was done", said.getvalue())
        return raised.exception.code

    def test_help_and_anything_unknown_stop(self):
        self.assertEqual([self.refused("--help"), self.refused("-h"), self.refused("--once"), self.refused("--once", "--hlep", known=("--once",))], [0, 0, 2, 2])
        refuse_unknown("How to use it.", arguments=[])
        refuse_unknown("How to use it.", "--once", arguments=["--once"])

    def test_every_script_that_acts_at_once_checks_first(self):
        """Read, not run: a script that had lost its check would act."""
        for name in ("cloud_deploy", "cloud_backup", "map_edit_worker", "nightly_build", "ios_green_watcher"):
            tree = ast.parse((Path(__file__).parent / f"{name}.py").read_text())
            first = [ast.unparse(line) for line in tree.body[-1].body]
            self.assertEqual(first[0], "from only_arguments import refuse_unknown", name)
            self.assertTrue(first[1].startswith("refuse_unknown(__doc__"), name)


class ShipsWhatIsPushed(unittest.TestCase):
    """The November 10 audit: five shipped files went unguarded, and nothing compared the package with the selected map."""

    def folder_naming(self, selected, package, sheets):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        for path, text in (("data/map-current.json", json.dumps({"revision": selected})), ("ios/HomeMap/revision.txt", package + "\n"),
                           ("output/pdf/hosted-sheets.json", json.dumps({"revision": sheets}))):
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_text(text)
        return folder

    def test_one_revision_everywhere_passes(self):
        self.assertIn("all v0048", printed(deploy.refuse_mixed_revisions, self.folder_naming("v0048", "v0048", "v0048")))

    def test_a_package_left_behind_stops_the_deploy(self):
        with self.assertRaises(SystemExit) as stopped:
            deploy.refuse_mixed_revisions(self.folder_naming("v0049", "v0048", "v0049"))
        self.assertIn("ios/HomeMap/revision.txt says v0048", str(stopped.exception))
        self.assertIn("Nothing deployed", str(stopped.exception))

    def repository(self):
        """A small checkout with one of each exported path, a file Git ignores, and installed packages."""
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        git = lambda *args: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        for path in (*deploy.EXPORTED_PATHS[1:], "cloud/index.html", "cloud/package-lock.json", "cloud/.gitignore", "scripts/other.py",
                     "data/map-versions/v0001/core.geojson", "data/map-versions/v0000/core.geojson"):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text("public/overlay/\nnode_modules\n" if path.endswith(".gitignore") else path)
        (root / "data/map-current.json").write_text('{"revision": "v0001"}')
        git("add", ".")
        git("commit", "-qm", "pushed")
        for path in ("cloud/public/overlay/old.png", "cloud/node_modules/vite/index.js"):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text("ignored")
        (root / "cloud/index.html").write_text("uncommitted")
        return root

    def export(self, root):
        installs = []
        with mock.patch.object(deploy, "ROOT", root), mock.patch.object(deploy, "CLOUD", root / "cloud"), \
             mock.patch.object(deploy, "run", lambda *args, **kwargs: installs.append(args)), deploy.exported("HEAD") as folder:
            seen = {path: (folder / path).read_text() for path in ("cloud/index.html", "ios/HomeMap", "data/map-current.json",
                    "data/map-versions/v0001/core.geojson", "data/map-versions/v0000/core.geojson") if (folder / path).is_file()}
            found = {"ignored": (folder / "cloud/public/overlay").exists(), "other": (folder / "scripts/other.py").exists(),
                     "linked": (folder / "cloud/node_modules").is_symlink(), "seen": seen}
        self.assertFalse(folder.exists(), "The export is removed afterward")
        return found, installs

    def test_the_export_is_what_was_pushed_and_nothing_else(self):
        root = self.repository()
        found, installs = self.export(root)
        self.assertEqual(found["seen"]["cloud/index.html"], "cloud/index.html", "The committed page, not the uncommitted edit")
        self.assertEqual(found["seen"]["data/map-current.json"], '{"revision": "v0001"}')
        self.assertIn("data/map-versions/v0001/core.geojson", found["seen"], "The selected revision's core, for the trails seed")
        self.assertNotIn("data/map-versions/v0000/core.geojson", found["seen"], "No other revision")
        self.assertFalse(found["ignored"], "Files Git ignores stay out")
        self.assertFalse(found["other"], "Only the paths the deploy reads")
        self.assertTrue(found["linked"])
        self.assertEqual(installs, [])
        self.assertTrue((root / "cloud/node_modules/vite/index.js").is_file(), "Removing the export leaves this checkout's packages")

    def test_a_different_lock_file_installs_its_own_packages(self):
        root = self.repository()
        (root / "cloud/package-lock.json").write_text("installed from another lock")
        found, installs = self.export(root)
        self.assertFalse(found["linked"])
        self.assertEqual(installs[0][:2], ("npm", "ci"))

    def test_uncommitted_files_are_listed_and_left_out(self):
        replies = {("git", "fetch", "-q", "origin"): "", ("git", "branch", "--show-current"): "main",
                   ("git", "rev-parse", "HEAD"): "abc", ("git", "rev-parse", "origin/main"): "abc"}
        answer = lambda *args: replies.get(args, " M cloud/src/index.ts")
        with mock.patch.object(deploy, "output", answer):
            self.assertIn("Left out", printed(deploy.refuse_unless_published))

    def test_a_worktree_matching_main_deploys(self):
        replies = {("git", "fetch", "-q", "origin"): "", ("git", "branch", "--show-current"): "worktree-session",
                   ("git", "rev-parse", "HEAD"): "abc", ("git", "rev-parse", "origin/main"): "abc"}
        with mock.patch.object(deploy, "output", lambda *args: replies.get(args, "")):
            deploy.refuse_unless_published()

    def test_unpushed_work_still_stops_it(self):
        replies = {("git", "branch", "--show-current"): "main", ("git", "rev-parse", "HEAD"): "abc", ("git", "rev-parse", "origin/main"): "def"}
        with mock.patch.object(deploy, "output", lambda *args: replies.get(args, "")), self.assertRaises(SystemExit):
            deploy.refuse_unless_published()

    def test_uncommitted_property_settings_stop_it(self):
        replies = {("git", "fetch", "-q", "origin"): "", ("git", "rev-parse", "HEAD"): "abc", ("git", "rev-parse", "origin/main"): "abc"}
        answer = lambda *args: replies.get(args, " M property.toml")
        with mock.patch.object(deploy, "output", answer), self.assertRaises(SystemExit) as stopped:
            deploy.refuse_unless_published()
        self.assertIn("Nothing deployed", str(stopped.exception))


class DeploySettings(unittest.TestCase):
    """The Worker's hosts and editors reach the build, and the live checks look at the same hosts."""

    def test_the_export_gets_the_settings_file_before_it_builds(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        printed(deploy.write_deploy_settings, folder)
        written = json.loads((folder / "cloud/deploy.generated.json").read_text())
        self.assertEqual(written["map_host"], deploy.CONFIG.deploy.map_host)
        self.assertEqual(written["editors"], list(deploy.CONFIG.deploy.editors))

    def test_live_checks_ask_the_configured_hosts(self):
        settings = SimpleNamespace(map_host="map.example.com", check_host="check.example.com", home_host="")
        asked = []
        codes = {"https://map.example.com/": "302", "https://map.example.com/map/manifest.json": "302", "https://check.example.com/api/sync": "404"}
        with mock.patch.object(deploy, "status", lambda url: asked.append(url) or codes[url]), \
             mock.patch.object(deploy, "output", lambda *args: asked.append(args[-1]) or '{"approved": false}'):
            text = printed(deploy.check_live, settings)
        self.assertEqual(asked[:2], ["https://map.example.com/", "https://map.example.com/map/manifest.json"])
        self.assertIn("https://check.example.com/v1/check", asked)
        self.assertFalse(any("://example.com" in url or "silva" in url for url in asked), "No homepage set, so none is checked")
        self.assertNotIn("homepage", text)


class DeployEnvironment(unittest.TestCase):
    def test_uses_a_token_already_in_the_environment(self):
        with mock.patch.dict(deploy.os.environ, TOKEN), mock.patch.object(deploy.subprocess, "run") as run:
            env = printed_value(deploy.deploy_environment)
        self.assertEqual(env["CLOUDFLARE_API_TOKEN"], "stand-in")
        run.assert_not_called()

    def test_reads_the_keychain_otherwise(self):
        found = SimpleNamespace(returncode=0, stdout="from-keychain\n")
        with mock.patch.dict(deploy.os.environ, {"CLOUDFLARE_API_TOKEN": ""}), mock.patch.object(deploy.subprocess, "run", return_value=found):
            self.assertEqual(printed_value(deploy.deploy_environment)["CLOUDFLARE_API_TOKEN"], "from-keychain")

    def test_off_a_mac_without_a_token_falls_back_to_the_sign_in(self):
        with mock.patch.dict(deploy.os.environ, {"CLOUDFLARE_API_TOKEN": ""}), \
             mock.patch.object(deploy.subprocess, "run", side_effect=FileNotFoundError("security")):
            self.assertIsNone(deploy.deploy_environment())


def printed_value(call):
    with contextlib.redirect_stdout(io.StringIO()):
        return call()


if __name__ == "__main__":
    unittest.main()
