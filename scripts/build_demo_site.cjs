/* The public demo: a built pack's hosted map as a folder of files, with nothing behind it.

     node scripts/build_demo_site.cjs --property <dir> [--out <dir>]            # default <dir>/build/demo-site
     node scripts/build_demo_site.cjs --property <dir> --serve [port]           # and look at it, default 8789

   Anyone can open the site without signing in. The Worker's own code answers the page inside the page (cloud/demo/server.ts), over
   a database in the tab's memory that starts with the pack's data/records.json. So visitors can try everything, nobody sees what
   anyone else did, and there's no server, database or key for it to reach. What a visitor changes is gone when the tab closes.

   It uses made-up settings (cloud/test/deploy.fixture.json), never a [deploy], and refuses this repository's own property and any
   pack without records.json, whose people are the ones a visitor can look as. Everything in the pack's package is public here.

   The pack has to be built first: `build_property.py build --property <dir>`. Putting it online: docs/engine/hosting.md. */
const crypto = require('node:crypto'), fs = require('node:fs'), http = require('node:http'), os = require('node:os'), path = require('node:path');
const { pathToFileURL } = require('node:url');
const { assemble, statements } = require('./run_local_map.cjs');

const USAGE = 'Usage: build_demo_site.cjs --property <dir> [--out <dir>] [--serve [port]]';
const root = path.resolve(__dirname, '..'), cloud = path.join(root, 'cloud');
const REPO = 'https://github.com/danromero/silva-map';
/** Cloudflare refuses a larger file. */
const LARGEST = 25 * 1024 * 1024;
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.geojson': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml', '.ico': 'image/x-icon', '.txt': 'text/plain', '.pdf': 'application/pdf', '.wasm': 'application/wasm' };

const POLICY = [
  "default-src 'none'", "script-src 'self' 'wasm-unsafe-eval'", "worker-src 'self'", "connect-src 'self' https://basemap.nationalmap.gov",
  "img-src 'self' data: blob: https://basemap.nationalmap.gov", "style-src 'self' 'unsafe-inline'", "form-action 'none'", "base-uri 'none'", "frame-ancestors 'none'",
].join('; ');

/** Cloudflare's headers file for a site of files. Bundles are named by their content; the rest is checked before each use. The page itself
 * says no-transform, or Cloudflare adds its Web Analytics script to it. */
const HEADERS = `/*
  Content-Security-Policy: ${POLICY}
  Referrer-Policy: no-referrer
  X-Content-Type-Options: nosniff
  Strict-Transport-Security: max-age=31536000
  Permissions-Policy: camera=(), microphone=(), payment=(), geolocation=(self)
/
  Cache-Control: public, max-age=0, must-revalidate, no-transform
/assets/*
  Cache-Control: public, max-age=31536000, immutable
`;

function options(argv) {
  const found = { property: null, out: null, port: null };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--property' || argv[i] === '--out') {
      const value = argv[++i];
      if (!value || value.startsWith('--')) throw new Error(`${argv[i - 1]} needs a folder. ${USAGE}`);
      found[argv[i - 1].slice(2)] = path.resolve(value);
    } else if (argv[i] === '--serve') found.port = /^\d+$/.test(argv[i + 1] ?? '') ? Number(argv[++i]) : 8789;
    else throw new Error(`Unknown argument ${argv[i]}. ${USAGE}`);
  }
  if (!found.property) throw new Error(`Which property? ${USAGE}`);
  if (found.property === root) throw new Error("This makes a public site, so it won't take the property at the top of the repository.");
  if (!fs.existsSync(path.join(found.property, 'data/records.json'))) throw new Error(`${found.property} has no data/records.json, so it isn't a demo. This makes a public site.`);
  found.out ??= path.join(found.property, 'build/demo-site');
  return found;
}

const escape = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

/** The hosted page, with the demo's script in place of its own, its note, and a name search engines may list. */
function demoPage(name) {
  const swap = (html, from, to) => {
    if (html.split(from).length !== 2) throw new Error(`cloud/index.html no longer has one ${from}, which the demo replaces.`);
    return html.replace(from, () => to);
  };
  return {
    name: 'demo-page',
    transformIndexHtml: { order: 'pre', handler(html) {
      let page = swap(html, '<script type="module" src="/src/client/main.ts"></script>', '<script type="module" src="/demo/main.ts"></script>');
      page = swap(page, '<meta name="robots" content="noindex">\n', `<meta name="description" content="Try Silva, an open source map of your own land, on ${escape(name)}, a made-up property.">\n`);
      page = swap(page, '<title>Map</title>', `<title>${escape(name)}: Silva Demo</title>`);
      return swap(page, '<div id="controls">', `<aside id="demo-note" aria-label="About this demo" hidden><p>${escape(name)} is a made-up property. Change anything: only you see it, until you close this tab.</p><button type="button">OK</button></aside>\n<div id="controls">`);
    } },
  };
}

const filesIn = (folder) => fs.readdirSync(folder, { recursive: true, withFileTypes: true }).filter((entry) => entry.isFile()).map((entry) => path.join(entry.parentPath, entry.name)).sort();

async function build({ property, out }) {
  process.env.SILVA_PROPERTY = property;
  const source = require('./hosted-map/pack.cjs');
  const load = (file) => import(pathToFileURL(path.join(cloud, file)).href);
  const { build: vite } = await load('node_modules/vite/dist/node/index.js');
  const { deployConfig, zonesSeed } = await load('deploy-config.ts');
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'silva-demo-site-'));
  try {
    const records = JSON.parse(fs.readFileSync(path.join(property, 'data/records.json'), 'utf8'));
    const editor = records.people?.[0]?.email;
    if (!editor || !records.people.every(({ email }) => /@example\.(com|org|net)$/.test(email))) throw new Error('data/records.json has to start with its owner, and everyone in it needs a made-up address at example.com.');
    // The fixture even when the pack has a [deploy]: a public page has no use for a real map's addresses.
    const { center_lat: latitude, brand } = source.pack;
    const settings = path.join(temp, 'deploy.json');
    fs.writeFileSync(settings, JSON.stringify({ ...source.fixture, center_lat: latitude, brand, editors: [editor], github_repo: '', access_retired_issuers: [] }));
    const migrations = path.join(cloud, 'migrations');
    const sql = fs.readdirSync(migrations).filter((file) => file.endsWith('.sql')).sort().flatMap((file) => statements(fs.readFileSync(path.join(migrations, file), 'utf8')));
    const revision = fs.readFileSync(path.join(source.files.map, 'revision.txt'), 'utf8').trim();
    const zones = source.files.zonesSeed ?? path.join(temp, 'none.json');
    const id = crypto.createHash('sha256').update(JSON.stringify([revision, sql, records])).update(fs.readFileSync(path.join(source.files.map, 'native/trails.geojson'))).update(fs.existsSync(zones) ? fs.readFileSync(zones) : '').digest('hex').slice(0, 16);
    const data = `export default ${JSON.stringify({ build: id, statements: sql, records, repo: REPO })};`;
    const page = path.join(temp, 'page');
    await vite({
      root: cloud, configFile: false, publicDir: false, logLevel: 'error',
      plugins: [demoPage(source.pack.name), deployConfig(settings), zonesSeed(zones),
        { name: 'demo-data', resolveId: (name) => (name === 'virtual:demo-data' ? '\0demo-data' : undefined), load: (name) => (name === '\0demo-data' ? data : undefined) }],
      build: { outDir: page, emptyOutDir: true, chunkSizeWarningLimit: 4000 },
    });
    await assemble(source, page, out);
    fs.writeFileSync(path.join(out, '_headers'), HEADERS);
    fs.writeFileSync(path.join(out, 'robots.txt'), 'User-agent: *\nAllow: /$\nDisallow: /\n');
    const files = filesIn(out), large = files.find((file) => fs.statSync(file).size > LARGEST);
    if (large) throw new Error(`${path.relative(out, large)} is over Cloudflare's 25 MB a file.`);
    return { name: source.pack.name, files: files.length, bytes: files.reduce((sum, file) => sum + fs.statSync(file).size, 0) };
  } finally {
    fs.rmSync(temp, { recursive: true, force: true });
  }
}

/** Serves the folder with its headers, as Cloudflare would, to this computer only. */
function serve(out, port) {
  const rules = [];
  for (const line of fs.readFileSync(path.join(out, '_headers'), 'utf8').split('\n')) {
    if (/^\S/.test(line)) rules.push({ applies: line.endsWith('*') ? (name) => name.startsWith(line.slice(0, -1)) : (name) => name === line, headers: {} });
    else if (line.trim()) rules.at(-1).headers[line.trim().split(': ')[0]] = line.trim().slice(line.trim().indexOf(': ') + 2);
  }
  const server = http.createServer((request, response) => {
    let name;
    try { name = decodeURIComponent(new URL(request.url, 'http://localhost').pathname); } catch { return void response.writeHead(400).end(); }
    const file = path.join(out, name.endsWith('/') ? `${name}index.html` : name);
    const headers = Object.assign({ 'Cache-Control': 'public, max-age=0, must-revalidate' }, ...rules.filter((rule) => rule.applies(name)).map((rule) => rule.headers));
    if (!file.startsWith(out + path.sep) || name === '/_headers' || !fs.existsSync(file) || !fs.statSync(file).isFile()) return void response.writeHead(404, headers).end('Not found');
    if (request.method !== 'GET' && request.method !== 'HEAD') return void response.writeHead(405, headers).end();
    response.writeHead(200, { ...headers, 'Content-Type': TYPES[path.extname(file)] ?? 'application/octet-stream' });
    fs.createReadStream(file).pipe(response);
  });
  return new Promise((resolve, reject) => { server.on('error', reject); server.listen(port, '127.0.0.1', () => resolve(server)); });
}

async function main() {
  const wanted = options(process.argv.slice(2));
  const made = await build(wanted);
  console.log(`${made.name}: ${made.files} files, ${(made.bytes / 1e6).toFixed(1)} MB, in ${wanted.out}`);
  if (wanted.port !== null) {
    const server = await serve(wanted.out, wanted.port);
    console.log(`Look at it at http://localhost:${server.address().port}. Stop it with Control-C.`);
  }
}

if (require.main === module) main().catch((error) => { console.error(error.message); process.exit(1); });
module.exports = { HEADERS, options, build, serve };
