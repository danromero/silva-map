"""Deploy the Worker in cloud/ from pushed main: refuse unpushed code, test, deploy, then check it's up.

It builds from a clean export of origin/main in a folder of its own, so it ships exactly what's pushed. Uncommitted edits in this
folder, including other threads', are listed and left out rather than deployed.

This is the one command agents may run without asking, through the rule in .claude/settings.json, so it takes no arguments.
Run with CLOUDFLARE_API_TOKEN set, a narrow token in the Keychain, or the cf CLI signed in: .venv/bin/python scripts/cloud_deploy.py
Migrations aren't applied here, as docs/cloudflare-infra.md describes, but a run ends in failure if the live database lacks one.

The Worker's names, hosts, Access team and editors are property.toml's [deploy]: before building, this writes them into the
export's cloud/deploy.generated.json with scripts/deploy_config.py, and it checks the live site on the same hosts. That makes
every deploy path read them, the map publisher's runs on GitHub included (map_edit_worker.py and nightly_build.py run this).
"""
import contextlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import deploy_config  # noqa: E402
import property_config  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
CLOUD = ROOT / "cloud"
CONFIG = property_config.load(ROOT)
TOKEN_ITEM = CONFIG.deploy.keychain_deploy
DATABASE = CONFIG.deploy.d1_id
#: The deploy settings come from this checkout's property.toml, so it has to be the pushed one.
SETTINGS = property_config.FILE_NAME
#: Everything the deploy reads, exported from origin/main. The Worker's build copies in the phone package and the PDF sheets
#: (cloud/vite.config.ts) and bundles the zones' draft (cloud/src/zones.ts); its tests also read export_pdf.py; the revision check reads the selection.
EXPORTED_PATHS = [
    "cloud",
    "ios/HomeMap",
    "ios/Silva/Resources/Sample",  # What the Worker's engine tests read.
    "output/pdf/hosted-sheets.pdf",
    "output/pdf/hosted-sheets.json",
    "scripts/export_pdf.py",
    "data/map-current.json",
    "data/zones-seed.json",
]


def output(*args):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def refuse_unless_published():
    output("git", "fetch", "-q", "origin")
    # Any branch will do, such as a session's own worktree, as long as it's exactly what's pushed to main: the build uses a clean
    # export of origin/main either way. Until December 2 it also had to be the branch named main, which a worktree never is.
    if output("git", "rev-parse", "HEAD") != output("git", "rev-parse", "origin/main"):
        raise SystemExit("HEAD doesn't match origin/main. Merge and push first. Nothing deployed.")
    changed = output("git", "status", "--porcelain", "--", *EXPORTED_PATHS, SETTINGS)
    if any(line[3:].strip('"') == SETTINGS for line in changed.splitlines()):
        raise SystemExit(f"{SETTINGS} has uncommitted changes, and the Worker's hosts, Access team and editors come from it. "
                         "Commit or undo them first. Nothing deployed.")
    if changed:
        print(f"Left out, because the deploy ships origin/main exactly and these aren't committed:\n{changed}", flush=True)


def exported_paths(commit="origin/main"):
    """EXPORTED_PATHS, and the selected revision's core.geojson, which the build makes the live trails seed from."""
    revision = json.loads(output("git", "show", f"{commit}:data/map-current.json"))["revision"]
    return [*EXPORTED_PATHS, f"data/map-versions/{revision}/core.geojson"]


@contextlib.contextmanager
def exported(commit="origin/main"):
    """The pushed files the deploy reads, in a folder of their own, with this checkout's packages when the lock file matches."""
    folder = pathlib.Path(tempfile.mkdtemp(prefix="silva-deploy-"))
    packages = folder / "cloud/node_modules"
    try:
        archive = subprocess.run(["git", "archive", "--format=tar", commit, "--", *exported_paths(commit)], cwd=ROOT, capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", str(folder)], input=archive, check=True)
        if (CLOUD / "node_modules").exists() and (folder / "cloud/package-lock.json").read_bytes() == (CLOUD / "package-lock.json").read_bytes():
            packages.symlink_to(CLOUD / "node_modules", target_is_directory=True)
        else:
            run("npm", "ci", "--no-audit", "--no-fund", cwd=folder / "cloud")
        yield folder
    finally:
        if packages.is_symlink():
            packages.unlink()  # Never through the link into this checkout's packages.
        shutil.rmtree(folder, ignore_errors=True)


def refuse_mixed_revisions(folder):
    """The selected map, the phone package and the PDF sheets name one revision. Otherwise a publish that skipped a build
    would deploy the old map with every check passing."""
    named = {
        "data/map-current.json": json.loads((folder / "data/map-current.json").read_text())["revision"],
        "ios/HomeMap/revision.txt": (folder / "ios/HomeMap/revision.txt").read_text().strip(),
        "output/pdf/hosted-sheets.json": json.loads((folder / "output/pdf/hosted-sheets.json").read_text())["revision"],
    }
    if len(set(named.values())) > 1:
        listing = ", ".join(f"{path} says {revision}" for path, revision in named.items())
        raise SystemExit(f"origin/main mixes map revisions: {listing}. Build what's missing for "
                         f"{named['data/map-current.json']} and push it. Nothing deployed.")
    print(f"ok: map, phone package and PDF sheets are all {named['data/map-current.json']}", flush=True)


def write_deploy_settings(folder, config=None):
    """The export's cloud/deploy.generated.json, from this checkout's property.toml, which matches origin/main's."""
    written = deploy_config.write(config or CONFIG, folder / "cloud" / deploy_config.OUT.name)
    print(f"ok: {written.relative_to(folder)} for {(config or CONFIG).deploy.map_host}", flush=True)


def deploy_environment():
    """A token already in the environment, as in GitHub Actions; else the narrow token from this Mac's Keychain, if it has one.
    Without either, cf uses its wide sign-in."""
    if os.environ.get("CLOUDFLARE_API_TOKEN"):
        print("\nDeploying with CLOUDFLARE_API_TOKEN from the environment.", flush=True)
        return dict(os.environ)
    try:
        found = subprocess.run(["security", "find-generic-password", "-s", TOKEN_ITEM, "-w"], capture_output=True, text=True)
    except FileNotFoundError:  # Not a Mac, so no Keychain.
        return None
    if found.returncode:
        return None
    print("\nDeploying with the narrow token from the Keychain.", flush=True)
    return {**os.environ, "CLOUDFLARE_API_TOKEN": found.stdout.strip()}


def run(*args, env=None, cwd=CLOUD):
    print(f"\n$ {' '.join(args)}", flush=True)
    if subprocess.run(args, cwd=cwd, env=env).returncode:
        raise SystemExit(f"{' '.join(args)} failed.")


def status(url):
    # curl prints 000 and exits non-zero for a name that doesn't resolve yet, which is a failed check rather than a crash.
    return subprocess.run(["curl", "-s", "-m", "20", "-o", "/dev/null", "-w", "%{http_code}", url], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def check_live(deploy=CONFIG.deploy):
    site, check, home = (f"https://{host}" for host in (deploy.map_host, deploy.check_host, deploy.home_host))
    results = {
        "site redirects to the login": status(f"{site}/") == "302",
        "manifest needs a login": status(f"{site}/map/manifest.json") == "302",
    }
    if deploy.check_host:
        answer = output(
            "curl", "-s", "-m", "20", "-X", "POST", "-H", "content-type: application/json",
            "-d", '{"email":"nobody@example.com"}', f"{check}/v1/check",
        )
        results["email check refuses a stranger"] = json.loads(answer).get("approved") is False
        results["check host hides the API"] = status(f"{check}/api/sync") == "404"
    if deploy.home_host:
        results["homepage is public"] = status(f"{home}/") == "200"
        results["homepage hides the API"] = status(f"{home}/api/me") == "404"
    for name, passed in results.items():
        print(f"{'ok' if passed else 'FAILED'}: {name}")
    if not all(results.values()):
        raise SystemExit("Deployed, but a live check failed. Look at this now.")


def unapplied_migrations(env, cloud=CLOUD):
    """The migration files in `cloud` that the live database hasn't run, or None if cf can't say."""
    found = subprocess.run(
        [str(cloud / "node_modules/.bin/cf"), "d1", "migrations", "list", DATABASE],
        cwd=cloud, env=env, capture_output=True, text=True,
    )
    if found.returncode:
        return None
    try:
        return [item["Name"] for item in json.loads(found.stdout)]
    except (ValueError, KeyError, TypeError):
        return None


def check_migrations(env, cloud=CLOUD):
    # 0005_routes.sql reached the live database a day after the code that needed it, and nothing said so.
    missing = unapplied_migrations(env, cloud)
    if missing is None and env is not None:
        missing = unapplied_migrations(None, cloud)  # The narrow token may not be allowed to list them. The sign-in can.
    if missing is None:
        print("WARNING: couldn't list unapplied migrations, so the live database wasn't checked.")
    elif missing:
        raise SystemExit(
            f"Deployed, but the live database hasn't run {', '.join(missing)}. "
            "Anything that needs it fails until it's applied. See docs/cloudflare-infra.md."
        )
    else:
        print("ok: live database has every migration")


def main():
    refuse_unless_published()
    with exported() as folder:
        refuse_mixed_revisions(folder)
        write_deploy_settings(folder)
        cloud = folder / "cloud"
        run("npm", "test", cwd=cloud)
        run("npm", "run", "typecheck", cwd=cloud)
        env = deploy_environment()
        run(str(cloud / "node_modules/.bin/cf"), "deploy", env=env, cwd=cloud)
        check_live()
        check_migrations(env, cloud)  # The pushed migrations, not uncommitted ones in this folder.
    print(f"\nDeployed {output('git', 'rev-parse', '--short', 'origin/main')}.")


if __name__ == "__main__":
    from only_arguments import refuse_unknown
    refuse_unknown(__doc__)
    main()
