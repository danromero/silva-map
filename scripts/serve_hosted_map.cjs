/* The hosted page, built as it ships, on the checks' stand-in Worker at a fixed port, to look at in a browser while working.

     node scripts/serve_hosted_map.cjs [port]                    # default 8766; .claude/launch.json's "hosted-map" runs it
     node scripts/serve_hosted_map.cjs [port] --property <dir>   # another property pack's built map, PDFs and zones

   `--property <dir>` (or SILVA_PROPERTY, which the flag overrides) serves that pack instead of this repository's own: its package
   (`[paths] package`), PDFs (`pdf_dir`), hosted trees and zones draft, signed in as the first of its `[deploy] editors`, or the
   test fixture's owner (cloud/test/deploy.fixture.json) when it has no [deploy]. The pack has to be built first:
   `build_property.py build --property <dir>`. Without either, nothing changes. scripts/hosted-map/pack.cjs says where it looks.

   It builds once at start, so restart it after changing cloud/. Signed in as a guest with nothing saved, as a check's first
   visit is: scripts/hosted-map/stand-in.cjs. */
const fs = require('node:fs'), http = require('node:http'), os = require('node:os'), path = require('node:path');
const { pathToFileURL } = require('node:url');

/** `[port] [--property <dir>]`, in either order. The flag sets SILVA_PROPERTY before the stand-in reads its files. */
function options(argv) {
  const found = { port: 8766 };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--property' || argv[i].startsWith('--property=')) {
      const value = argv[i].includes('=') ? argv[i].slice('--property='.length) : argv[++i];
      if (!value) throw new Error('--property needs a folder: the property pack to serve.');
      process.env.SILVA_PROPERTY = value;
    } else if (/^\d+$/.test(argv[i])) found.port = Number(argv[i]);
    else throw new Error(`Unknown argument ${argv[i]}. Usage: serve_hosted_map.cjs [port] [--property <dir>]`);
  }
  return found;
}

async function main() {
  const { port } = options(process.argv.slice(2));
  const standIn = require('./hosted-map/stand-in.cjs');
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'silva-hosted-serve-'));
  const { build } = await import(pathToFileURL(path.join(standIn.cloud, 'node_modules/vite/dist/node/index.js')).href);
  await build({ root: standIn.cloud, configFile: false, publicDir: false, logLevel: 'error', build: { outDir: temp, emptyOutDir: true } });
  standIn.reset();
  const inner = await standIn.serve(temp), target = inner.address().port;
  // The stand-in takes any free port; this one stays put, for a preview that can be reopened.
  http.createServer((request, response) => {
    const forward = http.request({ host: '127.0.0.1', port: target, path: request.url, method: request.method, headers: request.headers }, (answer) => {
      response.writeHead(answer.statusCode, answer.headers);
      answer.pipe(response);
    });
    forward.on('error', () => response.writeHead(502).end());
    request.pipe(forward);
  }).listen(port, '127.0.0.1', () => console.log(`The hosted map is at http://localhost:${port}` + (standIn.source.pack ? ` (${standIn.source.pack.name}, from ${standIn.source.pack.pack}; deploy settings from ${standIn.source.deploySource})` : '')));
  const done = () => { fs.rmSync(temp, { recursive: true, force: true }); process.exit(0); };
  process.on('SIGINT', done);
  process.on('SIGTERM', done);
}

main().catch((error) => { console.error(error); process.exit(1); });
