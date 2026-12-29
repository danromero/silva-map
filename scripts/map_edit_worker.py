"""Publishes edits queued on the hosted map, and does nothing when the queue is empty. It runs in one of two places.

On a Mac, in its own clone: launchd starts it every two minutes, and each run checks the queue every 15 seconds until the next start
is near, so an edit starts within seconds. That needs no change to the schedule on the Mac.

    .venv/bin/python scripts/map_edit_worker.py --install    # set up the clone and schedule this on this Mac
    .venv/bin/python scripts/map_edit_worker.py --uninstall

In GitHub Actions, where .github/workflows/map-publisher.yml runs one pass in a fresh checkout when the Worker asks, using the
CLOUDFLARE_API_TOKEN secret. See plans/cloud-publisher-plan.md.

    .venv/bin/python scripts/map_edit_worker.py --once

Edits are claimed in one statement, so two publishers never take the same edit. GitHub claims an edit as soon as its run starts;
a Mac takes only edits left waiting FALLBACK_AFTER_MS, so it's a backup until its job is uninstalled.

Only Python on a Mac can build a map revision. Edits go through the same functions the local map used. The clone keeps this away from any
other work in the shared checkout, so it can reset itself freely. D1 is reached with this Mac's cf sign-in, the one deploys use.
"""
import fcntl
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
import traceback
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import deploy_config  # noqa: E402
import property_config  # noqa: E402

# property.toml's [deploy]. Without a launchd_prefix, the scheduled job is named for the property, as cloud_backup.py's are.
CONFIG = property_config.load(ROOT)
DATABASE = CONFIG.deploy.d1_id
NAME = f"{CONFIG.deploy.worker}-map-publisher"
CLONE = Path.home() / "Library/Application Support" / NAME
LABEL = f"{CONFIG.deploy.launchd_prefix or f'org.silva.{CONFIG.property.slug}'}.map-publisher"
AGENT = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
LOG = Path.home() / "Library/Logs" / f"{NAME}.log"
INTERVAL_SECONDS = 120
CHECK_SECONDS = 15
STUCK_AFTER_MS = 30 * 60_000
FALLBACK_AFTER_MS = 3 * 60_000  # GitHub's run needs about 40 seconds before it claims, so a Mac checking every 15 would win.
PUSH_ATTEMPTS = 3  # Agents push to main too. A rejected push starts the batch again from the new main, at most this many times.


class D1:
    """The live database, through the project's copy of cf. Every cf command loads cloud/cloudflare.config.ts, even a query, and that
    stops without cloud/deploy.generated.json. The file is gitignored, so a fresh checkout lacks it: this writes it first."""

    def __init__(self, root=ROOT):
        self.root = root
        deploy_config.write(CONFIG, root / "cloud" / deploy_config.OUT.name)

    def query(self, sql, *params):
        command = [str(self.root / "cloud/node_modules/.bin/cf"), "d1", "query", DATABASE, "--sql", sql]
        if params:
            command += ["--params", *[str(value) for value in params]]
        done = subprocess.run(command, cwd=self.root / "cloud", capture_output=True, text=True, timeout=120)
        if done.returncode:
            raise RuntimeError(f"cf d1 query failed: {done.stderr[-400:]}")
        text = done.stdout[min(i for i in (done.stdout.find("["), done.stdout.find("{")) if i >= 0):]
        answer = json.JSONDecoder().raw_decode(text)[0]
        answer = answer.get("result", answer) if isinstance(answer, dict) else answer
        return answer[0]["results"]


def now_ms():
    return int(time.time() * 1000)


class PushRejected(RuntimeError):
    """Someone pushed to main after this run synced."""


def claim(db, limit=20, waiting_since=None):
    """Takes the oldest queued edits and marks them applying in one statement, so no other publisher can take them too.
    With waiting_since, only edits queued or retried by then."""
    waited = " AND updated_at <= ?3" if waiting_since is not None else ""
    params = (now_ms(), limit) + ((waiting_since,) if waiting_since is not None else ())
    rows = db.query("UPDATE map_edits SET status = 'applying', detail = 'building the map', updated_at = ?1 WHERE id IN "
                    f"(SELECT id FROM map_edits WHERE status = 'queued'{waited} ORDER BY created_at LIMIT ?2) RETURNING id, kind, payload, created_at",
                    *params)
    return [{**row, "payload": json.loads(row["payload"])} for row in sorted(rows, key=lambda row: row["created_at"])]


def set_status(db, edit_ids, status, detail=None, revision=None):
    for edit_id in edit_ids:
        db.query("UPDATE map_edits SET status = ?1, detail = ?2, revision = ?3, updated_at = ?4 WHERE id = ?5",
                 status, detail or "", revision or "", now_ms(), edit_id)


def batches(edits):
    """Oldest first, with neighboring label moves made into one revision. A later move of the same label wins."""
    grouped = []
    for edit in edits:
        if edit["kind"] == "labels" and grouped and grouped[-1]["kind"] == "labels":
            grouped[-1]["payload"]["positions"].update(edit["payload"]["positions"])
            grouped[-1]["ids"].append(edit["id"])
        else:
            grouped.append({"kind": edit["kind"], "payload": edit["payload"], "ids": [edit["id"]]})
    return grouped


def apply_edit(kind, payload):
    """One edit against whatever map is current, since the queue already fixes the order. Returns the new revision."""
    import import_publication as publication
    import map_versions as versions
    from label_layout import save_layout
    base = versions.current()["revision"]
    if kind == "labels":
        return save_layout(base, payload["positions"], background=True)["revision"]
    if kind == "remove":
        return publication.remove_trails({"base_revision": base, "feature_ids": payload["feature_ids"]})["revision"]
    if kind == "combine":
        named = {"name": payload["name"]} if "name" in payload else {}
        return publication.combine_trails({"base_revision": base, "feature_ids": payload["feature_ids"], **named})["revision"]
    if kind == "split":
        return publication.split_trail({"base_revision": base, "feature_id": payload["feature_id"]})["revision"]
    if kind == "cut":
        given = {key: payload[key] for key in ("cuts", "keep", "names") if key in payload}
        return publication.cut_trail({"base_revision": base, "feature_id": payload["feature_id"], **given})["revision"]
    if kind == "split_all":
        return publication.split_all_trails({"base_revision": base})["revision"]
    if kind == "cleared":
        return publication.mark_cleared({"base_revision": base, "feature_id": payload["feature_id"]})["revision"]
    if kind == "parcel_name":
        return publication.name_parcel({"base_revision": base, "feature_id": payload["feature_id"], "name": payload["name"]})["revision"]
    if kind == "undo":
        return undo(base, payload["revision"])
    raise ValueError(f"Unknown edit: {kind}")


def undo(current, revision):
    import import_publication as publication
    import map_versions as versions
    if current != revision:
        raise ValueError("The map has changed since that edit, so it can't be undone.")
    previous = next((entry["previous_revision"] for entry in reversed(versions.read(versions.ROOT / "data/map-publications.json"))
                     if entry["revision"] == revision and entry.get("previous_revision")), None)
    if not previous:
        raise ValueError("There's no earlier map to go back to.")
    job = {"id": uuid.uuid4().hex, "kind": "undo", "previous_revision": revision, "created_at": publication.now(), "result": {"revision": previous, "undone_revision": revision}}
    publication.publish_selection(previous, f"Undo {revision} from the hosted map", job)
    return previous


def build_outputs():
    """The PDF, GIS and phone files for the map as it now stands."""
    import output_jobs
    while output_jobs.process_next(illustration=False):
        pass
    state = output_jobs.status()
    if state["status"] != "ready":
        raise RuntimeError(f"Exports finished as {state['status']}: {state.get('error')}")


def run(*command, cwd=None, check=True):
    """A failure says what the command printed, since its arguments alone never say why. The bar on the map shows this."""
    done = subprocess.run(command, cwd=cwd or ROOT, capture_output=True, text=True, timeout=900)
    if check and done.returncode:
        words = [Path(command[0]).name] + [Path(word).name for word in command[1:] if not word.startswith("-") and "=" not in word][:1]
        lines = [line.strip() for line in (done.stderr.strip() or done.stdout).splitlines() if line.strip()]
        said = " ".join(lines[-3:])[-300:] or f"exit status {done.returncode}"
        raise RuntimeError(f"{' '.join(words)} failed: {said}")
    return done


def commit_settings():
    """This runs unattended, so it can't sign a commit or stop to ask who it is. Without an identity of its own it uses the last commit's."""
    settings = ["-c", "commit.gpgsign=false"]
    if not run("git", "config", "user.email", check=False).stdout.strip():
        name, email = run("git", "log", "-1", "--format=%an%n%ae").stdout.splitlines()[:2]
        settings += ["-c", f"user.name={name}", "-c", f"user.email={email}"]
    return settings


def refuse_outside_clone(root=None, env=None):
    """Syncing resets this folder to origin/main and deletes data/.application, the only copy of local notes, routes and drafts.
    So it runs only in its own clone or a GitHub Actions checkout, never in the shared folder agents work in."""
    root, env = Path(root or ROOT), os.environ if env is None else env
    if env.get("GITHUB_ACTIONS") == "true" or root.resolve() == CLONE.resolve():
        return
    raise SystemExit(f"This publisher resets its folder and deletes data/.application, so it runs only in {CLONE} or GitHub Actions, "
                     f"not {root}. Nothing done. Set it up with --install.")


def synced_clone():
    """Exactly the pushed main branch, with the app database rebuilt from it, so a failed run leaves nothing behind."""
    refuse_outside_clone()
    lock_before = (ROOT / "cloud/package-lock.json").read_bytes()
    run("git", "fetch", "-q", "origin")
    run("git", "checkout", "-q", "main")
    run("git", "reset", "-q", "--hard", "origin/main")
    run("git", "clean", "-fdq")
    shutil.rmtree(ROOT / "data/.application", ignore_errors=True)
    shutil.rmtree(ROOT / "data/.import-recovery", ignore_errors=True)
    if (ROOT / "cloud/package-lock.json").read_bytes() != lock_before or not (ROOT / "cloud/node_modules").exists():
        run("npm", "ci", cwd=ROOT / "cloud")


def publishable(status_lines):
    """The changed paths worth committing. This clone rebuilds its database each run, which rewrites that report for no reason."""
    paths = [line[3:].strip('"') for line in status_lines]
    return [path for path in paths if path != "reports/sqlite-migration.json"]


def publish(message):
    """Commits what the edits changed in this clone, pushes it, and ships it."""
    changed = publishable(run("git", "status", "--porcelain", "--untracked-files=all").stdout.splitlines())
    if not changed:
        raise RuntimeError("The edits changed no files.")
    run("git", "add", "--", *changed)
    run("git", *commit_settings(), "commit", "-q", "-m", message, "--", *changed)
    pushed = run("git", "push", "-q", "origin", "main", check=False)
    if pushed.returncode:
        said = pushed.stderr + pushed.stdout
        if any(sign in said for sign in ("[rejected]", "fetch first", "non-fast-forward")):
            raise PushRejected("main moved while publishing")
        run("git", "push", "-q", "origin", "main")  # Fails again with git's own words for the bar.
    run(str(ROOT / ".venv/bin/python"), str(ROOT / "scripts/cloud_deploy.py"))


def process(db, edits, apply=apply_edit, build=build_outputs, ship=publish, sync=synced_clone, resync=None):
    """Applies the queue in order. One edit that can't apply fails alone; a failure after that fails everything in the batch.
    If main moved before the push, it starts again from the new main with the edits that applied, since each applies to the current map."""
    sync()
    pending = batches(edits)
    for attempt in range(1, PUSH_ATTEMPTS + 1):
        applied, revision = [], None
        for batch in pending:
            try:
                revision = apply(batch["kind"], batch["payload"])
                applied.append(batch)
            except (ValueError, KeyError, TypeError) as error:
                set_status(db, batch["ids"], "failed", str(error)[:500])
        if not applied:
            return None
        ids = [edit_id for batch in applied for edit_id in batch["ids"]]
        try:
            build()
            set_status(db, ids, "applying", "deploying")  # The bar names the stage.
            ship(f"Publish {revision} from the hosted map: " + ", ".join(batch["kind"] for batch in applied))
        except PushRejected as error:
            if attempt == PUSH_ATTEMPTS:
                set_status(db, ids, "failed", f"{error} {PUSH_ATTEMPTS} times")
                return None
            (resync or synced_clone)()
            set_status(db, ids, "applying", "building the map")
            pending = applied
            continue
        except Exception as error:
            print(traceback.format_exc(), flush=True)
            set_status(db, ids, "failed", str(error)[:500])  # The page puts "Couldn't publish:" in front.
            return None
        set_status(db, ids, "published", revision=revision)
        return revision


def restart_if_updated(sync=synced_clone, source=Path(__file__), restart=lambda: os.execv(sys.executable, sys.orig_argv)):
    """The clone only updates when there's work, so this run may have started from older code than it just pulled."""
    before = source.read_bytes()
    sync()
    if source.read_bytes() != before:
        restart()


def reset_stuck(db):
    db.query("UPDATE map_edits SET status = 'failed', detail = 'Publishing was interrupted.', updated_at = ?1 WHERE status = 'applying' AND updated_at < ?2",
             now_ms(), now_ms() - STUCK_AFTER_MS)


def tick(db=None):
    """One check on a Mac, which takes only edits GitHub has left waiting."""
    db = db or D1()
    waiting_since = now_ms() - FALLBACK_AFTER_MS
    if not db.query("SELECT id FROM map_edits WHERE status = 'queued' AND updated_at <= ?1 LIMIT 1", waiting_since):
        return None
    restart_if_updated()  # Before claiming, so a restart can't leave edits marked applying.
    edits = claim(db, waiting_since=waiting_since)
    if not edits:
        return None  # Another publisher took them.
    return process(db, edits, sync=lambda: None)  # restart_if_updated has just synced the clone.


def once(db=None, sync=synced_clone):
    """One pass, for a GitHub Actions runner: publishes everything queued, then exits. The workflow runs one pass at a time."""
    db = db or D1()
    reset_stuck(db)
    published = None
    while True:
        edits = claim(db)
        if not edits:
            return published
        published = process(db, edits, sync=sync) or published


def watch(db=None, check=tick, clock=time.monotonic, sleep=time.sleep):
    """Checks every CHECK_SECONDS until launchd's next start is near. After a long publish it carries on to the start after that,
    in case launchd skipped one while this was running; the lock in main keeps two from overlapping."""
    db = db or D1()
    reset_stuck(db)
    started = clock()
    while True:
        revision = check(db)
        if revision:
            print(f"{time.strftime('%F %T')} published {revision}", flush=True)
        if INTERVAL_SECONDS - (clock() - started) % INTERVAL_SECONDS <= CHECK_SECONDS:
            return
        sleep(CHECK_SECONDS)


def install():
    origin = run("git", "remote", "get-url", "origin").stdout.strip()
    if not CLONE.exists():
        CLONE.parent.mkdir(parents=True, exist_ok=True)
        run("git", "clone", "-q", str(ROOT), str(CLONE))
        run("git", "remote", "set-url", "origin", origin, cwd=CLONE)
        (CLONE / ".git/info/exclude").open("a").write(".venv\n")
        (CLONE / ".venv").symlink_to(ROOT / ".venv", target_is_directory=True)
    run("git", "fetch", "-q", "origin", cwd=CLONE)
    run("git", "checkout", "-q", "main", cwd=CLONE)
    run("git", "reset", "-q", "--hard", "origin/main", cwd=CLONE)
    run("npm", "ci", cwd=CLONE / "cloud")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    AGENT.write_bytes(plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [str(CLONE / ".venv/bin/python"), "-W", "ignore", str(CLONE / "scripts/map_edit_worker.py")],
        "WorkingDirectory": str(CLONE / "scripts"),
        "EnvironmentVariables": {"PATH": os.environ["PATH"], "HOME": str(Path.home())},
        "StartInterval": INTERVAL_SECONDS,
        "RunAtLoad": True,
        "StandardOutPath": str(LOG),
        "StandardErrorPath": str(LOG),
    }))
    uninstall_agent()
    run("launchctl", "bootstrap", f"gui/{os.getuid()}", str(AGENT))
    print(f"Publishing from {CLONE}, every {INTERVAL_SECONDS} seconds. Log: {LOG}")


def uninstall_agent():
    run("launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}", check=False)


def main():
    if "--install" in sys.argv:
        return install()
    if "--uninstall" not in sys.argv:
        refuse_outside_clone()  # Before claiming anything, so a refusal can't leave edits marked applying.
    if "--once" in sys.argv:
        sys.path.insert(0, str(ROOT / "scripts"))
        revision = once()
        return print(f"{time.strftime('%F %T')} published {revision}" if revision else "Nothing published.", flush=True)
    if "--uninstall" in sys.argv:
        uninstall_agent()
        AGENT.unlink(missing_ok=True)
        return print(f"Stopped. The clone is still at {CLONE}.")
    sys.path.insert(0, str(ROOT / "scripts"))
    with (Path(os.environ.get("TMPDIR", "/tmp")) / f"{NAME}.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        watch()


if __name__ == "__main__":
    from only_arguments import refuse_unknown
    refuse_unknown(__doc__, "--install", "--uninstall", "--once")
    main()
