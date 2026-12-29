/* Applies trail edits with the hosted map's rules, cloud/src/trail-edits.ts, for scripts/test_trail_edit_parity.py.
   Reads {document, edits} as JSON on stdin and writes one result per edit, each applied to the document as given. */
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');

const cloud = path.resolve(__dirname, '../cloud');
const esbuild = require(path.join(cloud, 'node_modules/esbuild'));
const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'trail-edits-'));
const bundle = path.join(folder, 'trail-edits.cjs');
try {
  esbuild.buildSync({ entryPoints: [path.join(cloud, 'src/trail-edits.ts')], bundle: true, format: 'cjs', platform: 'node', outfile: bundle, logLevel: 'error' });
  const { applyEdit, EditRefused } = require(bundle);
  const { document, edits } = JSON.parse(fs.readFileSync(0, 'utf8'));
  const results = edits.map((edit) => {
    try {
      const result = applyEdit(document, edit);
      return { ok: true, names: result.names, removed: result.removed, features: result.document.features };
    } catch (error) {
      return error instanceof EditRefused ? { ok: false, refused: error.message } : { ok: false, error: String(error.stack || error) };
    }
  });
  process.stdout.write(JSON.stringify(results));
} finally {
  fs.rmSync(folder, { recursive: true, force: true });
}
