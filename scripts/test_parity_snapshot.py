"""The parity snapshot's normalising and diff, on small fixture files. The full run is `parity_snapshot.py record` and
`compare`, a command and not a check: it takes over a minute."""
from pathlib import Path
from unittest import mock
import contextlib
import hashlib
import io
import json
import os
import sqlite3
import struct
import tempfile
import unittest

import parity_snapshot as parity


def pdf(width=200, created='D:20261201120000', marker=b'a'):
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, ByteStringObject
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=100)
    writer.add_metadata({'/Title': 'Trail map', '/CreationDate': created, '/ModDate': created})
    writer._ID = ArrayObject([ByteStringObject(marker * 16), ByteStringObject(marker * 16)])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def point(x, y):
    """A GeoPackage point: the GP header with no envelope, then little-endian WKB."""
    return b'GP\x00\x01' + struct.pack('<i', 4326) + struct.pack('<bIdd', 1, 1, x, y)


def gpkg(path, rows, last_change='2026-12-20T00:00:00Z'):
    connection = sqlite3.connect(path)
    connection.executescript("""
        CREATE TABLE gpkg_contents (table_name TEXT PRIMARY KEY, data_type TEXT, last_change TEXT);
        CREATE TABLE gpkg_geometry_columns (table_name TEXT, column_name TEXT);
        CREATE TABLE trails (fid INTEGER PRIMARY KEY, name TEXT, geom BLOB);
        CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT);
        INSERT INTO gpkg_geometry_columns VALUES ('trails', 'geom');
        INSERT INTO notes (text) VALUES ('not a feature table');
    """)
    connection.execute("INSERT INTO gpkg_contents VALUES ('trails', 'features', ?), ('notes', 'attributes', ?)", (last_change, last_change))
    connection.executemany('INSERT INTO trails (fid, name, geom) VALUES (?, ?, ?)', rows)
    connection.commit()
    connection.close()


class NormaliseTest(unittest.TestCase):
    def test_the_copys_path_becomes_root_however_it_is_spelled(self):
        roots = ('/tmp/silva-checks-ab', '/private/tmp/silva-checks-ab')
        text = b'{"output": "/private/tmp/silva-checks-ab/output/pdf/map.pdf", "dem": "/tmp/silva-checks-ab/data/x.tif"}'
        self.assertEqual(parity.normalise_text(text, roots),
                         b'{"output": "<ROOT>/output/pdf/map.pdf", "dem": "<ROOT>/data/x.tif"}')
        other = parity.normalise_text(text.replace(b'checks-ab', b'checks-cd'), [r.replace('ab', 'cd') for r in roots])
        self.assertEqual(parity.normalise_text(text, roots), other)

    def test_a_pdfs_dates_and_id_are_ignored_but_its_pages_are_not(self):
        first = parity.normalise_pdf(pdf(created='D:20261201120000', marker=b'a'))
        self.assertEqual(first, parity.normalise_pdf(pdf(created='D:20261220093000', marker=b'b')))
        self.assertNotEqual(first, parity.normalise_pdf(pdf(width=300)))
        self.assertIn(b'Trail map', first)
        self.assertNotIn(b'D:2026', first)

    def test_a_geopackage_is_its_feature_rows_whatever_their_order_fid_or_timestamps(self):
        with tempfile.TemporaryDirectory() as folder:
            a, b, c = (Path(folder) / f'{name}.gpkg' for name in 'abc')
            gpkg(a, [(1, 'North Loop', point(-92.13, 36.75)), (2, 'Brook', point(-92.14, 36.76))])
            gpkg(b, [(7, 'Brook', point(-92.14, 36.76)), (9, 'North Loop', point(-92.13, 36.75))], last_change='2027-01-01T00:00:00Z')
            gpkg(c, [(1, 'North Loop', point(-92.13, 36.75)), (2, 'Brook', point(-92.14, 36.77))])
            self.assertEqual(parity.gpkg_digest(a), parity.gpkg_digest(b))
            self.assertNotEqual(parity.gpkg_digest(a), parity.gpkg_digest(c))

    def test_the_wkb_is_the_geometry_without_its_header(self):
        self.assertEqual(parity._wkb(point(1.0, 2.0)), struct.pack('<bIdd', 1, 1, 1.0, 2.0).hex())
        with_envelope = b'GP\x00\x03' + struct.pack('<i', 4326) + struct.pack('<4d', 1, 1, 2, 2) + b'\x01wkb'
        self.assertEqual(parity._wkb(with_envelope), b'\x01wkb'.hex())

    def test_the_migration_reports_time_is_ignored_and_nothing_else(self):
        report = lambda when, count: json.dumps({'migrated_at': when, 'revision_count': count}).encode()
        keys = parity.TIMES['reports/sqlite-migration.json']
        self.assertEqual(parity.normalise_times(report('2026-12-20T19:00:00', 22), keys),
                         parity.normalise_times(report('2026-12-21T08:00:00', 22), keys))
        self.assertNotEqual(parity.normalise_times(report('x', 22), keys), parity.normalise_times(report('x', 23), keys))

    def test_file_hash_picks_the_normaliser_by_kind_and_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'reports').mkdir()
            report = root / 'reports/sqlite-migration.json'
            report.write_text(json.dumps({'migrated_at': 'now', 'database': f'{root}/data/.application/x.sqlite3'}))
            first = parity.file_hash(report, (root,), 'reports/sqlite-migration.json')
            report.write_text(json.dumps({'migrated_at': 'later', 'database': f'{root}/data/.application/x.sqlite3'}))
            self.assertEqual(first, parity.file_hash(report, (root,), 'reports/sqlite-migration.json'))
            # The same change in another file is a difference.
            self.assertNotEqual(parity.file_hash(report, (root,), 'reports/other.json'), first)
            binary = root / 'canopy.bin'
            binary.write_bytes(f'{root}'.encode())
            self.assertEqual(parity.file_hash(binary, (root,)), hashlib.sha256(f'{root}'.encode()).hexdigest())  # Bytes as they are.


class TreeTest(unittest.TestCase):
    def test_outputs_are_what_the_builds_wrote_created_or_changed_and_skips_tools_scratch_and_caches(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('data/kept.json', 'data/rewritten.json', 'data/changed.json', 'tmp/scratch.json',
                         'data/.application/db.sqlite3', 'scripts/__pycache__/x.pyc', 'cloud/node_modules/a.js'):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text('{}')
            os.symlink(root / 'data', root / 'linked')
            before = parity.settle(root)
            self.assertEqual(sorted(before), ['data/changed.json', 'data/kept.json', 'data/rewritten.json'])
            (root / 'data/rewritten.json').write_text('{}')  # The same bytes, written again: still an output.
            (root / 'data/changed.json').write_text('{"a": 1}')
            (root / 'data/new.json').write_text('{}')
            (root / 'tmp/scratch.json').write_text('{"b": 2}')
            os.utime(root / 'data/changed.json', (parity.OLD, parity.OLD))  # Written with its old time kept, as copy2 does.
            found = parity.outputs(root, before, (root,))
            self.assertEqual(sorted(found), ['data/changed.json', 'data/new.json', 'data/rewritten.json'])
            # compare also hashes what the golden run wrote, so a file this run didn't touch still counts.
            self.assertIn('data/kept.json', parity.outputs(root, before, (root,), also={'data/kept.json'}))


class DiffTest(unittest.TestCase):
    def test_added_missing_and_different_files_are_listed_by_path(self):
        golden = {'a.json': '1', 'b.pdf': '2', 'c.gpkg': '3'}
        current = {'a.json': '1', 'b.pdf': '9', 'd.js': '4'}
        self.assertEqual(parity.differences(golden, current), [('different', 'b.pdf'), ('missing', 'c.gpkg'), ('added', 'd.js')])
        self.assertEqual(parity.differences(golden, dict(golden)), [])

    def test_compare_prints_zero_differences_for_the_same_snapshot_and_fails_otherwise(self):
        snapshot = {'commit': 'abc1234567', 'dirty': False, 'seconds': 1, 'machine': 'here', 'files': {'a.json': '1'}}
        with tempfile.TemporaryDirectory() as folder:
            golden = Path(folder) / 'golden.json'
            golden.write_text(json.dumps(snapshot))
            for files, status, line in (({'a.json': '1'}, 0, '0 differences'), ({'a.json': '2'}, 1, '1 differences')):
                printed = io.StringIO()
                with mock.patch.object(parity, 'run', return_value={**snapshot, 'files': files}) as run, \
                        contextlib.redirect_stdout(printed):
                    self.assertEqual(parity.compare(golden), status)
                self.assertEqual(run.call_args.kwargs['also'], {'a.json': '1'})
                self.assertIn(line, printed.getvalue())

    def test_every_run_lists_what_it_skips_and_why(self):
        skipped = ' '.join(item['what'] for item in parity.SKIPPED)
        for name in ('trees_3d.py', 'canopy_height.py', 'private modules', 'illustrated'):
            self.assertIn(name, skipped)
        self.assertTrue(all(item['reason'] for item in parity.SKIPPED))
        self.assertEqual(parity.STAGES[-1][0], 'vite build')  # After export_pdf, whose hosted-sheets.json it reads.


if __name__ == '__main__':
    unittest.main()
