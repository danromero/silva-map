"""Checks whether a machine builds the same map outputs as another, before map publishing moves to it.

    .venv/bin/python scripts/publisher_parity.py run --out tmp/parity-mac     # rebuild, then two edits, in a throwaway copy
    .venv/bin/python scripts/publisher_parity.py compare tmp/parity-mac tmp/parity-linux

`run` copies the committed tree at HEAD into a temporary folder, so the checkout is never touched, and in that copy:

1. rebuilds the PDF, GIS and phone files for the current revision, as a publish does, and compares them with the committed
   ones, which a Mac built; and
2. applies a combine and a split through the publishing job's own `apply_edit`, builds their outputs, and keeps every file
   they changed, so two machines' results can be compared with `compare`.

Files are compared by content, since the PDFs and GeoPackage embed build times: numbers in JSON, GeoJSON and JS, each PDF
page's drawing commands, GeoPackage features and PNG pixels. See plans/cloud-publisher-plan.md.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NUMBER = re.compile(rb'-?(?:\d+\.\d*|\.\d+|\d+)')
ASSIGNMENT = re.compile(r'window\.(\w+)\s*=\s*')
SKIP = {'data/map-current.json', 'data/map-publications.json'}  # A publish writes these, but they say only which revision.


# Comparing

def js_values(text):
    """The values a generated .js file assigns, by name."""
    values, decoder = {}, json.JSONDecoder()
    for match in ASSIGNMENT.finditer(text):
        values[match.group(1)], _ = decoder.raw_decode(text, match.end())
    return values


def walk(a, b, at, found):
    """Counts numbers that differ, keeping the largest gap, and notes any other difference by where it is."""
    number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool)
    if number(a) and number(b):
        if a != b:
            gap = abs(a - b)
            found['numbers'] += 1
            if gap > found['largest']:
                found['largest'], found['largest_at'] = gap, at
    elif isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                found['other'].append(f'{at}/{key}: only in {"second" if key not in a else "first"}')
            else:
                walk(a[key], b[key], f'{at}/{key}', found)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            found['other'].append(f'{at}: {len(a)} items vs {len(b)}')
        for index, (x, y) in enumerate(zip(a, b)):
            walk(x, y, f'{at}/{index}', found)
    elif type(a) is not type(b) or a != b:
        found['other'].append(f'{at}: {str(a)[:60]!r} vs {str(b)[:60]!r}')


def pdf_pages(path):
    """Each page's drawing commands, uncompressed."""
    from pypdf import PdfReader
    pages = []
    for page in PdfReader(str(path)).pages:
        contents = page.get_contents()
        pages.append(contents.get_data() if contents is not None else b'')
    return pages


def compare_pdfs(a, b, found):
    first, second = pdf_pages(a), pdf_pages(b)
    if len(first) != len(second):
        found['other'].append(f'{len(first)} pages vs {len(second)}')
    for index, (x, y) in enumerate(zip(first, second)):
        if x == y:
            continue
        numbers_x, numbers_y = NUMBER.findall(x), NUMBER.findall(y)
        if NUMBER.sub(b'#', x) != NUMBER.sub(b'#', y) or len(numbers_x) != len(numbers_y):
            found['other'].append(f'page {index + 1}: drawing commands differ, not just numbers')
            continue
        walk([float(n) for n in numbers_x], [float(n) for n in numbers_y], f'page {index + 1}', found)


def gpkg_features(path):
    import fiona
    layers = {}
    for layer in fiona.listlayers(str(path)):
        with fiona.open(str(path), layer=layer) as source:
            layers[layer] = [json.loads(json.dumps(f.__geo_interface__, default=str)) for f in source]
    return layers


def compare_pngs(a, b, found):
    from PIL import Image, ImageChops
    x, y = Image.open(a).convert('RGBA'), Image.open(b).convert('RGBA')
    if x.size != y.size:
        found['other'].append(f'size {x.size} vs {y.size}')
        return
    difference = ImageChops.difference(x, y)
    if difference.getbbox() is None:
        return
    import numpy
    pixels = int(numpy.any(numpy.asarray(difference) != 0, axis=2).sum())
    if pixels:
        found['numbers'] += pixels
        found['largest'] = max(found['largest'], max(high for _, high in difference.getextrema()))
        found['largest_at'] = f'{pixels} of {x.size[0] * x.size[1]} pixels'


def compare_files(a, b):
    """'same' for identical bytes, 'equivalent' when only build times and the like differ, else what differs."""
    a, b = Path(a), Path(b)
    if not a.exists() or not b.exists():
        return {'result': 'missing', 'missing': str(b if a.exists() else a)}
    if a.read_bytes() == b.read_bytes():
        return {'result': 'same'}
    found = {'numbers': 0, 'largest': 0.0, 'largest_at': None, 'other': []}
    suffix = a.suffix
    try:
        if suffix in ('.json', '.geojson'):
            walk(json.loads(a.read_text()), json.loads(b.read_text()), '', found)
        elif suffix == '.js':
            walk(js_values(a.read_text()), js_values(b.read_text()), '', found)
        elif suffix == '.pdf':
            compare_pdfs(a, b, found)
        elif suffix == '.gpkg':
            walk(gpkg_features(a), gpkg_features(b), '', found)
        elif suffix == '.png':
            compare_pngs(a, b, found)
        else:
            x, y = a.read_text().splitlines(), b.read_text().splitlines()
            found['other'] += [f'line {i + 1}' for i, (p, q) in enumerate(zip(x, y)) if p != q][:20]
            if len(x) != len(y):
                found['other'].append(f'{len(x)} lines vs {len(y)}')
    except Exception as error:  # A file that can't be read the expected way is reported, not fatal.
        found['other'].append(f'could not compare: {error}')
    result = 'equivalent' if not found['numbers'] and not found['other'] else 'different'
    return {'result': result, 'numbers_differing': found['numbers'], 'largest_gap': found['largest'],
            'largest_at': found['largest_at'], 'other': found['other'][:12], 'other_count': len(found['other'])}


def compare_trees(first, second, names):
    return {name: compare_files(Path(first) / name, Path(second) / name) for name in sorted(names)}


def summary(results):
    counts = {}
    for item in results.values():
        counts[item['result']] = counts.get(item['result'], 0) + 1
    return counts


def show(title, results):
    print(f'\n{title}: ' + ', '.join(f'{count} {name}' for name, count in sorted(summary(results).items())))
    for name, item in results.items():
        if item['result'] in ('same', 'equivalent'):
            continue
        detail = item.get('missing') or (f"{item['numbers_differing']} numbers differ, largest {item['largest_gap']:.3g} at "
                                         f"{item['largest_at']}; {item['other_count']} other: {'; '.join(item['other'][:3])}")
        print(f'  {item["result"]:9} {name}: {detail}')


# Building

def hashes(root):
    found = {}
    for path in root.rglob('*'):
        if path.is_file() and not path.is_symlink() and not {'.application', '.import-recovery', '__pycache__', '.venv'} & set(path.parts):
            found[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def throwaway_copy():
    copy = Path(tempfile.mkdtemp(prefix='silva-parity-'))
    archive = subprocess.run(['git', 'archive', '--format=tar', 'HEAD'], cwd=ROOT, capture_output=True, check=True).stdout
    subprocess.run(['tar', '-x', '-C', str(copy)], input=archive, check=True)
    (copy / '.venv').symlink_to(ROOT / '.venv', target_is_directory=True)
    shutil.copy2(Path(__file__), copy / 'scripts/publisher_parity.py')  # In case this copy of the script isn't committed yet.
    return copy


def chained_pair(core):
    """The first two trails, by ID, that meet end to end, so every machine combines the same ones."""
    import import_publication as publication
    trails = sorted((f for f in core['features'] if f['geometry']['type'] == 'LineString'
                     and f['properties'].get('category') == 'existing'), key=lambda f: f['id'])
    for i, first in enumerate(trails):
        for second in trails[i + 1:]:
            try:
                publication.chain([first, second])
            except ValueError:
                continue
            return [first['id'], second['id']]
    raise RuntimeError('No two trails meet end to end.')


def split_point(core, skip):
    """The middle vertex of the longest trail not just combined, by vertex count, ties going to the lower ID."""
    trails = [f for f in core['features'] if f['geometry']['type'] == 'LineString'
              and f['properties'].get('category') == 'existing' and f['id'] not in skip]
    trail = min(trails, key=lambda f: (-len(f['geometry']['coordinates']), f['id']))
    coords = trail['geometry']['coordinates']
    name = trail['properties'].get('name') or trail['id']
    return {'feature_id': trail['id'], 'cuts': [coords[len(coords) // 2][:2]], 'keep': 0, 'names': [name, f'{name} parity']}


def inside(out):
    """Runs within the throwaway copy, with its scripts on the path, so everything writes there."""
    sys.path.insert(0, str(ROOT / 'scripts'))
    import map_versions as versions
    from import_publication import prepare_outputs
    import map_edit_worker as worker
    out.mkdir(parents=True, exist_ok=True)
    revision = versions.current()['revision']
    report = {'revision': revision, 'python': sys.version.split()[0], 'platform': sys.platform, 'machine': os.uname().machine}

    stage = Path(tempfile.mkdtemp(prefix='silva-parity-stage-'))
    files = sorted(set(prepare_outputs(stage, revision, 'Parity rebuild')) - SKIP)
    for name in files:
        (out / 'rebuild' / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(stage / name, out / 'rebuild' / name)
    report['rebuild'] = compare_trees(out / 'rebuild', ROOT, files)
    show(f'Rebuild of {revision} against the committed files', report['rebuild'])

    before = hashes(ROOT)
    core = versions.read(versions.revision_dir(revision) / 'core.geojson')
    pair = chained_pair(core)
    combined = worker.apply_edit('combine', {'feature_ids': pair})
    cut = split_point(versions.read(versions.revision_dir(combined) / 'core.geojson'), set(pair))
    split = worker.apply_edit('cut', cut)
    worker.build_outputs()
    after = hashes(ROOT)
    changed = sorted(name for name, digest in after.items() if before.get(name) != digest and name not in SKIP
                     and name != 'reports/sqlite-migration.json')
    # Revisions are numbered from what's committed, so name them by step and compare across machines by content.
    renamed = {}
    for name in changed:
        target = name.replace(f'map-versions/{combined}/', 'map-versions/combined/').replace(f'map-versions/{split}/', 'map-versions/split/')
        (out / 'edit' / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, out / 'edit' / target)
        renamed[name] = target
    report['edit'] = {'combine': pair, 'cut': cut, 'revisions': [combined, split], 'files': sorted(renamed.values())}
    print(f'\nEdits: combined {pair} into {combined}, then split {cut["feature_id"]} into {split}; {len(changed)} files changed.')
    (out / 'report.json').write_text(json.dumps(report, indent=1) + '\n')


def run(out):
    out = out.resolve()
    copy = throwaway_copy()
    try:
        done = subprocess.run([str(copy / '.venv/bin/python'), '-W', 'ignore', str(copy / 'scripts/publisher_parity.py'), 'inside', str(out)],
                              cwd=copy / 'scripts')
        if done.returncode:
            raise SystemExit(done.returncode)
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    print(f'\nWrote {out}')


def compare(first, second):
    a, b = Path(first), Path(second)
    report_a, report_b = (json.loads((p / 'report.json').read_text()) for p in (a, b))
    print(f"First: {report_a['platform']} {report_a['machine']}, Python {report_a['python']}, {report_a['revision']}")
    print(f"Second: {report_b['platform']} {report_b['machine']}, Python {report_b['python']}, {report_b['revision']}")
    if report_a['edit']['combine'] != report_b['edit']['combine'] or report_a['edit']['cut'] != report_b['edit']['cut']:
        print('The two runs made different edits, so their results are not comparable.')
    names = set(report_a['edit']['files']) | set(report_b['edit']['files'])
    results = compare_trees(a / 'edit', b / 'edit', names)
    show('Edit outputs, first against second', results)
    rebuilds = compare_trees(a / 'rebuild', b / 'rebuild', report_a['rebuild'].keys() | report_b['rebuild'].keys())
    show('Rebuilds, first against second', rebuilds)
    return results, rebuilds


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('run').add_argument('--out', type=Path, required=True)
    commands.add_parser('inside').add_argument('out', type=Path)
    both = commands.add_parser('compare')
    both.add_argument('first')
    both.add_argument('second')
    args = parser.parse_args()
    if args.command == 'run':
        run(args.out)
    elif args.command == 'inside':
        inside(args.out)
    else:
        compare(args.first, args.second)


if __name__ == '__main__':
    main()
