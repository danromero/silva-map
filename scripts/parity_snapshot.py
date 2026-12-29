#!/usr/bin/env python3
"""Check that a refactor leaves every built output exactly as it was: run every build in a copy of the tree and hash what it
makes, before and after the change.

    .venv/bin/python scripts/parity_snapshot.py record     # at the step's base commit, before changing anything
    .venv/bin/python scripts/parity_snapshot.py compare    # after the change: prints "0 differences", or each file that differs

`record` writes tmp/parity/golden.json (or --out). `compare` reads it (or --golden). Each run copies the working tree with
run_checks.make_copy(), runs the builds below in the copy, and keeps the hash of every file they create or change, so the real
tree's data/map-current.json, revisions and outputs are never touched. Golden files are never committed or carried between
machines: GDAL and Pillow builds, and macOS against Linux, can differ. Plan: plans/open-source-plan.md, step 1.

A run takes over a minute (68 s in a cloud container on December 20, 2026), most of the quick pass's 90 seconds, so it's a
command and not a check. test_parity_snapshot.py checks the normalising and the diff.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / 'tmp/parity/golden.json'
FORMAT = 1
OLD = 946684800  # 2000-01-01, the time every file in a fresh copy is given

# Never hashed: tools linked in from the main checkout, scratch space, the local database, and Python's bytecode caches, which
# importing the build scripts writes and which aren't outputs.
SKIP_DIRS = {'.venv', 'node_modules', '__pycache__'}
SKIP_PREFIXES = ('tmp/', 'data/.application/')
TEXT_SUFFIXES = {'.json', '.geojson', '.js', '.html', '.md'}
# JSON keys that hold the time of the run, by file. The copy has no data/.application/, so app_database.py migrates afresh on
# every run and stamps the report with that moment.
TIMES = {'reports/sqlite-migration.json': ('migrated_at',)}


def python(*args):
    return ('python', *args)


# The builds, in order. Each is (name, working folder under the copy, command); 'python' means the copy's .venv.
STAGES = (
    ('rebuild_map', '.', python('scripts/rebuild_map.py')),
    ('build_ios_map', '.', python('scripts/build_ios_map.py')),
    ('build_ios_map --trees3d', '.', python('scripts/build_ios_map.py', '--trees3d')),
    ('export_pdf', '.', python('scripts/export_pdf.py')),
    ('build_zone_sheets', '.', python('scripts/build_zone_sheets.py')),
    ('relief_canopy', '.', python('scripts/relief_canopy.py')),
    ('build_sample_map', '.', python('scripts/build_sample_map.py')),
    # The Worker's hosts and editors from property.toml, which the Worker's build stops without (cloud/deploy-config.ts).
    ('deploy_config', '.', python('scripts/deploy_config.py')),
    # Needs export_pdf's output/pdf/hosted-sheets.json and the package from build_ios_map, so it comes last.
    ('vite build', 'cloud', ('npx', 'vite', 'build')),
)

# What parity never runs, and why. Listed in every snapshot so a reader knows what it doesn't cover.
SKIPPED = (
    {'what': 'scripts/trees_3d.py', 'reason': "reads the survey grids, which aren't in git"},
    {'what': 'scripts/canopy_height.py download and build', 'reason': 'download fetches lidar from the network; build reads what download fetched'},
    {'what': 'the private modules in modules/', 'reason': "a property's own studies; they read inputs that aren't in git"},
    {'what': 'the illustrated build (scripts/build_illustrated_map.py)', 'reason': 'needs artwork and fonts outside git, and takes minutes'},
)

# A `security` that always fails, first on PATH for every build. build_zone_sheets.py otherwise reads the Cloudflare token from
# the Mac's Keychain and fetches the zones saved in production, which change between runs; without the token it uses the
# committed data/maintenance-zones.json, as it does on any machine without one.
NO_KEYCHAIN = '#!/bin/sh\necho "parity_snapshot: no Keychain in a parity run" >&2\nexit 44\n'


# --- Normalising ---------------------------------------------------------------------------------------------------------

def normalise_text(data: bytes, roots) -> bytes:
    """Replace each absolute path of the copy with <ROOT>, longest first, so a path inside another isn't half replaced."""
    for root in sorted({str(r) for r in roots if str(r)}, key=len, reverse=True):
        data = data.replace(root.encode(), b'<ROOT>')
    return data


def normalise_pdf(data: bytes) -> bytes:
    """The PDF's pages and objects without its creation and change dates or its /ID, which differ on every run."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ArrayObject, ByteStringObject, NameObject

    reader = PdfReader(io.BytesIO(data))
    writer = PdfWriter(clone_from=reader)
    info = writer._info.get_object() if writer._info is not None else None
    if info is not None:
        for key in ('/CreationDate', '/ModDate'):
            info.pop(NameObject(key), None)
    writer._ID = ArrayObject([ByteStringObject(b'\0' * 16), ByteStringObject(b'\0' * 16)])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _wkb(blob):
    """A GeoPackage geometry's WKB, without the GP header and envelope in front of it."""
    if blob is None or blob[:2] != b'GP':
        return blob.hex() if isinstance(blob, bytes) else blob
    envelope = (0, 32, 48, 48, 64)[(blob[3] >> 1) & 0b111]
    return blob[8 + envelope:].hex()


def gpkg_digest(path: Path) -> str:
    """Every feature table's rows, sorted by all columns, with fid dropped and geometry as WKB hex. The GeoPackage's own file
    bytes change with SQLite page layout and gpkg_contents.last_change, which aren't the map."""
    connection = sqlite3.connect(f'file:{path}?mode=ro&immutable=1', uri=True)
    try:
        tables = connection.execute("SELECT table_name, data_type FROM gpkg_contents ORDER BY table_name").fetchall()
        geometry_columns = dict(connection.execute('SELECT table_name, column_name FROM gpkg_geometry_columns').fetchall())
        digest = {}
        for table, kind in tables:
            if kind != 'features':
                continue
            columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")') if row[1] != 'fid']
            geometry = geometry_columns.get(table)
            rows = []
            for row in connection.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in columns)} FROM "{table}"'):
                rows.append([_wkb(value) if column == geometry else (value.hex() if isinstance(value, bytes) else value)
                             for column, value in zip(columns, row)])
            rows.sort(key=lambda r: json.dumps(r, sort_keys=True, default=str))
            digest[table] = {'columns': columns, 'rows': rows}
    finally:
        connection.close()
    return hashlib.sha256(json.dumps(digest, sort_keys=True, default=str).encode()).hexdigest()


def normalise_times(data: bytes, keys) -> bytes:
    """The JSON with each of these top-level keys' values replaced by <TIME>, written out again with sorted keys."""
    document = json.loads(data)
    for key in keys:
        if key in document:
            document[key] = '<TIME>'
    return json.dumps(document, indent=2, sort_keys=True).encode()


def file_hash(path: Path, roots, key: str = '') -> str:
    suffix = path.suffix.lower()
    if suffix == '.gpkg':
        return 'gpkg:' + gpkg_digest(path)
    data = path.read_bytes()
    if suffix == '.pdf':
        data = normalise_pdf(data)
    elif suffix in TEXT_SUFFIXES:
        data = normalise_text(data, roots)
        if key in TIMES:
            data = normalise_times(data, TIMES[key])
    return hashlib.sha256(data).hexdigest()


def walk(root: Path):
    """(relative path, path) for every file under root, skipping linked tools, scratch space and caches. Links aren't followed."""
    for folder, dirs, files in os.walk(root):
        relative = Path(folder).relative_to(root)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (Path(folder) / d).is_symlink()
                         and not skipped(f'{(relative / d).as_posix()}/'))
        for name in sorted(files):
            path = Path(folder) / name
            key = (relative / name).as_posix()
            if not path.is_symlink() and not skipped(key):
                yield key, path


def skipped(relative: str) -> bool:
    relative = relative.removeprefix('./')
    return any(relative.startswith(prefix) for prefix in SKIP_PREFIXES)


def raw_hash(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def settle(root: Path) -> dict[str, str]:
    """Date every file in the fresh copy back to OLD, so a build's writes show by their time even when they write the same
    bytes, and return each file's raw hash."""
    found = {}
    for key, path in walk(root):
        os.utime(path, (OLD, OLD))
        found[key] = raw_hash(path)
    return found


def outputs(root: Path, before: dict[str, str], roots, also=()) -> dict[str, str]:
    """The normalised hash of every file the builds wrote, created or changed, plus any path in `also` that exists."""
    found = {}
    for key, path in walk(root):
        if key in also or key not in before or path.stat().st_mtime != OLD or raw_hash(path) != before[key]:
            found[key] = file_hash(path, roots, key)
    return found


# --- The diff ------------------------------------------------------------------------------------------------------------

def differences(golden: dict[str, str], current: dict[str, str]) -> list[tuple[str, str]]:
    """(kind, path) for each file added, missing or different, sorted by path."""
    found = [('added', p) for p in current if p not in golden]
    found += [('missing', p) for p in golden if p not in current]
    found += [('different', p) for p in golden if p in current and golden[p] != current[p]]
    return sorted(found, key=lambda item: (item[1], item[0]))


# --- Running -------------------------------------------------------------------------------------------------------------

def run(also=(), log=print) -> dict:
    import run_checks

    started = time.monotonic()
    copy = run_checks.make_copy()
    try:
        roots = (copy, copy.resolve())
        log(f'Copied the tree to {copy} in {time.monotonic() - started:.0f} s.')
        before = settle(copy)
        shims = copy / 'tmp/parity-bin'
        shims.mkdir(parents=True, exist_ok=True)
        (shims / 'security').write_text(NO_KEYCHAIN)
        (shims / 'security').chmod(0o755)
        env = {**os.environ, 'PATH': f'{shims}{os.pathsep}{os.environ.get("PATH", "")}', 'PYTHONDONTWRITEBYTECODE': '1'}
        env.pop('SILVA_PROPERTY', None)
        timings = []
        for name, folder, command in STAGES:
            command = [str(copy / '.venv/bin/python'), *command[1:]] if command[0] == 'python' else list(command)
            stage_start = time.monotonic()
            result = subprocess.run(command, cwd=copy / folder, env=env, capture_output=True, text=True)
            seconds = round(time.monotonic() - stage_start, 1)
            timings.append({'stage': name, 'seconds': seconds})
            if result.returncode:
                tail = '\n'.join((result.stdout + result.stderr).strip().splitlines()[-25:])
                raise SystemExit(f'Stage {name} failed after {seconds} s (exit {result.returncode}):\n{tail}')
            log(f'  {name}: {seconds} s')
        files = outputs(copy, before, roots, set(also))
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    return {
        'format': FORMAT,
        'commit': git('rev-parse', 'HEAD'),
        'dirty': bool(git('status', '--porcelain', '--untracked-files=no')),
        'machine': f'{platform.system()} {platform.machine()}, Python {platform.python_version()}',
        'recorded': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
        'seconds': round(time.monotonic() - started),
        'stages': timings,
        'skipped': list(SKIPPED),
        'files': files,
    }


def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def record(out: Path):
    snapshot = run()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, indent=1) + '\n')
    print(f"Recorded {len(snapshot['files'])} files from {len(snapshot['stages'])} stages in {snapshot['seconds']} s, "
          f"{len(snapshot['skipped'])} skipped, into {out}.")


def compare(golden_path: Path) -> int:
    if not golden_path.exists():
        raise SystemExit(f'No golden snapshot at {golden_path}. Run `parity_snapshot.py record` at the base commit first.')
    golden = json.loads(golden_path.read_text())
    if golden.get('machine') != f'{platform.system()} {platform.machine()}, Python {platform.python_version()}':
        print(f"Warning: recorded on {golden.get('machine')}, compared here; golden files don't travel between machines.")
    current = run(also=golden['files'])
    found = differences(golden['files'], current['files'])
    for kind, path in found:
        print(f'{kind:9} {path}')
    print(f"{len(found)} differences ({len(current['files'])} files, recorded at {golden['commit'][:10]}, "
          f"compared at {current['commit'][:10]}{' with edits' if current['dirty'] else ''}, {current['seconds']} s).")
    return 1 if found else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('record').add_argument('--out', type=Path, default=GOLDEN)
    commands.add_parser('compare').add_argument('--golden', type=Path, default=GOLDEN)
    args = parser.parse_args(argv)
    if args.command == 'record':
        record(args.out)
        return 0
    return compare(args.golden)


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())
