/* Where the stand-in finds the map it serves. Without a pack it's this repository's own, as it always was; with SILVA_PROPERTY
   set (serve_hosted_map.cjs sets it from `--property <dir>`) to another property pack's folder, it's that pack's built package,
   PDFs, hosted trees and zones, and the owner its [deploy] names.

     scripts/hosted_pack.py --property <dir>   # the pack's paths and deploy settings, as JSON: the one place that reads property.toml

   Everything here is read once, when the stand-in is first required. */
const fs = require('node:fs'), path = require('node:path'), { execFileSync } = require('node:child_process');

const root = path.resolve(__dirname, '../..');
const requested = process.env.SILVA_PROPERTY ? path.resolve(process.env.SILVA_PROPERTY.replace(/^~(?=\/|$)/, process.env.HOME ?? '~')) : null;
const own = !requested || requested === root;

function describe() {
  const venv = path.join(root, '.venv/bin/python');
  const python = fs.existsSync(venv) ? venv : 'python3';
  try {
    return JSON.parse(execFileSync(python, [path.join(root, 'scripts/hosted_pack.py'), '--property', requested], { cwd: root, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }));
  } catch (error) {
    throw new Error(`Can't read the property pack at ${requested}: ${String(error.stderr || error.message).trim().split('\n').pop()}`);
  }
}

const pack = own ? null : describe();
const fixture = JSON.parse(fs.readFileSync(path.join(root, 'cloud/test/deploy.fixture.json'), 'utf8'));
const files = pack ? {
  map: pack.package,
  print: pack.pdf_dir,
  hosted: pack.hosted,
  zonesSeed: pack.zones_seed,
} : {
  map: path.join(root, 'ios/HomeMap'),
  print: path.join(root, 'output/pdf'),
  hosted: path.join(root, 'cloud/public'),
  zonesSeed: path.join(root, 'data/zones-seed.json'),
};
// The deploy settings the Worker would run with: the pack's [deploy], else the test fixture the Worker's own tests use.
const deploy = pack?.deploy ?? (pack ? { ...fixture, center_lat: pack.center_lat, brand: pack.brand } : fixture);
const deploySource = pack?.deploy ? "the pack's [deploy]" : pack ? `the test fixture (${pack.deploy_note})` : 'the test fixture';

/** The one signed-in owner the stand-in can sign in as: the pack's first editor, else the fixture's. */
const owner = deploy.editors?.[0] ?? fixture.editors[0];

if (pack) {
  for (const [what, folder] of [['package', files.map]]) {
    if (!fs.existsSync(path.join(folder, 'native/trails.geojson'))) {
      throw new Error(`The pack's ${what} at ${folder} is not built. Run: .venv/bin/python scripts/build_property.py build --property ${pack.pack}`);
    }
  }
}

module.exports = { pack, files, deploy, deploySource, owner, fixture };
