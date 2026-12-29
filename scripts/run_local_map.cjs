/* The whole hosted map on this computer, with nothing hosted: the real Worker, its database and its files, kept on disk.

     node scripts/run_local_map.cjs --property <dir> [port]     # default 8788
     node scripts/run_local_map.cjs --property <dir> --fresh    # start again from the pack's records.json, or from nothing

   Routes, notes, tasks, pins, zones and names are saved in the pack's data/.application/local-map, which Git ignores, and are
   there next time. A trail edit is made in the pack itself, as a new map revision, and the map is built again.

   Only this computer can open it: it listens on 127.0.0.1. There is no sign-in, so Sign Out asks who to be instead, which shows
   what a worker or a guest sees. The Worker is the one a deploy ships, with its own checks: this signs the proof Cloudflare
   Access would have signed, with a key made at start that nothing else accepts. serve_hosted_map.cjs is the checks' stand-in,
   which saves nothing.

   The pack has to be built first: `build_property.py build --property <dir>`. */
const crypto = require('node:crypto'), fs = require('node:fs'), http = require('node:http'), os = require('node:os'), path = require('node:path');
const { execFile } = require('node:child_process');
const { pathToFileURL } = require('node:url');

const USAGE = 'Usage: run_local_map.cjs --property <dir> [port] [--fresh]';
const root = path.resolve(__dirname, '..'), cloud = path.join(root, 'cloud');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.geojson': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml', '.ico': 'image/x-icon', '.txt': 'text/plain', '.pdf': 'application/pdf' };

function options(argv) {
  const found = { port: 8788, fresh: false };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--property' || argv[i].startsWith('--property=')) {
      const value = argv[i].includes('=') ? argv[i].slice('--property='.length) : argv[++i];
      if (!value) throw new Error(`--property needs a folder. ${USAGE}`);
      process.env.SILVA_PROPERTY = value;
    } else if (argv[i] === '--fresh') found.fresh = true;
    else if (/^\d+$/.test(argv[i])) found.port = Number(argv[i]);
    else throw new Error(`Unknown argument ${argv[i]}. ${USAGE}`);
  }
  if (!process.env.SILVA_PROPERTY) throw new Error(`Which property? ${USAGE}`);
  return found;
}

/** The statements of one migration. A trigger's body has semicolons of its own, so it runs to its END. */
function statements(sql) {
  const found = [];
  let held = '';
  for (const line of sql.split('\n')) {
    if (/^\s*--/.test(line)) continue;
    held += `${line}\n`;
    const done = /^\s*CREATE TRIGGER/i.test(held) ? /\bEND;\s*$/i.test(held) : /;\s*(--.*)?$/.test(line);
    if (done) { found.push(held.trim()); held = ''; }
  }
  if (held.trim()) found.push(held.trim());
  return found;
}

/** Everything a deploy uploads beside the Worker, in the folders cloud/vite.config.ts puts them in. */
async function assemble(source, page, out) {
  const load = (file) => import(pathToFileURL(path.join(cloud, file)).href);
  const { mapManifest } = await load('src/map-manifest.ts');
  const { documentFrom } = await load('src/trail-document.ts');
  const from = source.files.map, read = (file) => JSON.parse(fs.readFileSync(file, 'utf8'));
  const revision = fs.readFileSync(path.join(from, 'revision.txt'), 'utf8').trim();
  fs.rmSync(out, { recursive: true, force: true });
  fs.cpSync(page, out, { recursive: true });
  const names = [...fs.readdirSync(from).filter((file) => /^woodland[\w-]*\.png$/.test(file)), 'revision.txt', ...fs.readdirSync(path.join(from, 'native')).map((file) => `native/${file}`)];
  for (const name of names) fs.cpSync(path.join(from, name), path.join(out, 'map', name));
  const files = Object.fromEntries(names.map((name) => [name, new Uint8Array(fs.readFileSync(path.join(from, name)))]));
  fs.writeFileSync(path.join(out, 'map/manifest.json'), JSON.stringify(await mapManifest(files)));
  // A pack without these is one whose modules are off, and the page offers nothing that needs them.
  for (const [folder, name, to] of [[source.files.print, 'hosted-sheets.pdf', 'print'], [source.files.print, 'hosted-sheets.json', 'print'], [source.files.hosted, 'terrain', ''], [source.files.hosted, 'trees3d', ''],
    [path.join(cloud, 'public'), 'favicon.ico', ''], [path.join(cloud, 'public'), 'favicon.svg', ''], [path.join(cloud, 'public'), 'apple-touch-icon.png', '']]) {
    if (fs.existsSync(path.join(folder, name))) fs.cpSync(path.join(folder, name), path.join(out, to, name), { recursive: true });
  }
  fs.mkdirSync(path.join(out, 'trails'), { recursive: true });
  const core = read(path.join(source.pack.pack, 'data/map-versions', revision, 'core.geojson'));
  fs.writeFileSync(path.join(out, 'trails/seed.json'), JSON.stringify(documentFrom(revision, core, read(path.join(from, 'native/trails.geojson')), read(path.join(from, 'native/potential.geojson')))));
  return revision;
}

/** The page and the Worker, built from cloud/ with this pack's settings and zones. */
async function build(source, temp) {
  const load = (file) => import(pathToFileURL(path.join(cloud, file)).href);
  const { build: vite } = await load('node_modules/vite/dist/node/index.js');
  const { deployConfig, zonesSeed } = await load('deploy-config.ts');
  const settings = path.join(temp, 'deploy.json');
  fs.writeFileSync(settings, JSON.stringify(source.deploy));
  const shared = { root: cloud, configFile: false, publicDir: false, logLevel: 'error' };
  await vite({ ...shared, build: { outDir: path.join(temp, 'page'), emptyOutDir: true } });
  await vite({ ...shared, plugins: [deployConfig(settings), zonesSeed(source.files.zonesSeed ?? path.join(temp, 'none.json'))],
    build: { outDir: path.join(temp, 'worker'), emptyOutDir: true, lib: { entry: path.join(cloud, 'src/index.ts'), formats: ['es'], fileName: () => 'index.mjs' } } });
}

/** What Access does for a deployed map: a key of its own, and a signed proof of who is asking. */
function gate(deploy) {
  const { publicKey, privateKey } = crypto.generateKeyPairSync('rsa', { modulusLength: 2048 });
  const part = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');
  return {
    certificates: { keys: [{ ...publicKey.export({ format: 'jwk' }), kid: 'local', alg: 'RS256', use: 'sig' }] },
    proof(email) {
      const now = Math.floor(Date.now() / 1000);
      const text = `${part({ alg: 'RS256', kid: 'local' })}.${part({ iss: deploy.access_team_domain, aud: [deploy.access_aud], email, iat: now, exp: now + 300 })}`;
      return `${text}.${crypto.sign('sha256', Buffer.from(text), privateKey).toString('base64url')}`;
    },
  };
}

async function migrate(db) {
  await db.prepare('CREATE TABLE IF NOT EXISTS local_migrations (name TEXT PRIMARY KEY)').run();
  const done = new Set((await db.prepare('SELECT name FROM local_migrations').all()).results.map((row) => row.name));
  for (const name of fs.readdirSync(path.join(cloud, 'migrations')).filter((file) => file.endsWith('.sql')).sort()) {
    if (done.has(name)) continue;
    const sql = statements(fs.readFileSync(path.join(cloud, 'migrations', name), 'utf8'));
    await db.batch([...sql.map((text) => db.prepare(text)), db.prepare('INSERT INTO local_migrations (name) VALUES (?)').bind(name)]);
  }
}

/** Runs one of the engine's own scripts on the pack. */
const python = (...args) => new Promise((resolve, reject) => {
  const venv = path.join(root, '.venv/bin/python');
  execFile(fs.existsSync(venv) ? venv : 'python3', args, { cwd: root, env: { ...process.env, SILVA_PROPERTY: path.resolve(process.env.SILVA_PROPERTY) }, maxBuffer: 64 << 20 }, (error, stdout, stderr) => {
    if (error) reject(new Error((stderr.trim() || stdout.trim() || error.message).split('\n').pop().replace(/^\w*(Error|Exception): /, '')));
    else resolve(stdout.trim());
  });
});

async function main() {
  const { port, fresh } = options(process.argv.slice(2));
  const source = require('./hosted-map/pack.cjs');
  if (!source.pack) throw new Error('This runs a property in a folder of its own, not the one at the top of the repository.');
  const { deploy } = source, host = `https://${deploy.map_host}`;
  const { Miniflare, convertV4MiniflareOptions, Response: LocalResponse } = await import(pathToFileURL(path.join(cloud, 'node_modules/miniflare/dist/src/index.js')).href);
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'silva-local-map-')), assets = path.join(temp, 'assets');
  const kept = path.join(source.pack.pack, 'data/.application/local-map');
  if (fresh) fs.rmSync(kept, { recursive: true, force: true });
  await build(source, temp);
  let revision = await assemble(source, path.join(temp, 'page'), assets);
  const access = gate(deploy);
  const settings = () => convertV4MiniflareOptions({
    resourcePersistencePath: kept, cf: false, logRequests: false, telemetry: { enabled: false },
    modules: [{ type: 'ESModule', path: 'index.mjs', contents: fs.readFileSync(path.join(temp, 'worker/index.mjs'), 'utf8') }], compatibilityDate: '2026-11-04',
    d1Databases: ['DB'], r2Buckets: ['FILES'],
    bindings: { ACCESS_TEAM_DOMAIN: deploy.access_team_domain, ACCESS_AUD: deploy.access_aud },
    ratelimits: { CHECK_LIMIT: { namespace_id: '1001', simple: { limit: 10, period: 60 } } },
    serviceBindings: {
      ASSETS: (request) => {
        const name = decodeURIComponent(new URL(request.url).pathname), file = path.join(assets, name.endsWith('/') ? `${name}index.html` : name);
        if (!file.startsWith(assets + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) return new LocalResponse('Not found', { status: 404 });
        return new LocalResponse(fs.readFileSync(file), { headers: { 'content-type': TYPES[path.extname(file)] ?? 'application/octet-stream' } });
      },
    },
    // The Worker's only request of its own that has an answer here. Nothing it does reaches the internet.
    outboundService: (request) => request.url === `${deploy.access_team_domain}/cdn-cgi/access/certs`
      ? LocalResponse.json(access.certificates) : new LocalResponse('Not available on a local map', { status: 503 }),
  });
  const local = new Miniflare(settings());
  let db = await local.getD1Database('DB');
  await migrate(db);
  const call = (who, method, url, body, type, extra = {}) => local.dispatchFetch(`${host}${url}`, {
    method, redirect: 'manual', body: body?.length ? body : undefined,
    headers: { ...extra, 'cf-access-jwt-assertion': access.proof(who), ...(type ? { 'content-type': type } : {}), ...(body?.length ? { 'content-length': String(Buffer.byteLength(body)) } : {}) },
  });

  if (!(await db.prepare('SELECT email FROM allowed_emails LIMIT 1').first())) {
    const file = path.join(source.pack.pack, 'data/records.json');
    const records = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : {};
    const people = records.people ?? [{ email: source.owner, name: 'Owner', role: 'assigner' }];
    await db.batch(people.map(({ email, name, role }) => db.prepare('INSERT INTO allowed_emails (email, name, role, added_at) VALUES (?, ?, ?, ?)').bind(email, name, role, Date.now())));
    try {
      const { seedRecords } = await import(pathToFileURL(path.join(cloud, 'demo/seed.ts')).href);
      const trails = JSON.parse(fs.readFileSync(path.join(source.files.map, 'native/trails.geojson'), 'utf8')).features;
      await seedRecords(records, trails, revision, call);
    } catch (error) {
      await local.dispose();
      fs.rmSync(kept, { recursive: true, force: true }); // Half a set of records would look like a whole one next time.
      throw error;
    }
  }
  const everyone = async () => (await db.prepare('SELECT email, name, role FROM allowed_emails ORDER BY role, email').all()).results;

  // The map publisher's part (scripts/map_edit_worker.py): queued edits, one at a time and in order, each a revision of the pack.
  let publishing = Promise.resolve();
  const mark = (id, status, detail, made = null) => db.prepare('UPDATE map_edits SET status = ?, detail = ?, revision = ?, updated_at = ? WHERE id = ?').bind(status, detail, made, Date.now(), id).run();
  const publish = () => { publishing = publishing.then(async () => {
    for (;;) {
      const edit = await db.prepare("SELECT id, kind, payload FROM map_edits WHERE status IN ('queued', 'applying') ORDER BY created_at LIMIT 1").first();
      if (!edit) return;
      await mark(edit.id, 'applying', 'building the map');
      try {
        const made = (await python('scripts/local_map_edit.py', edit.kind, edit.payload)).split('\n').pop();
        await python('scripts/build_property.py', 'build', '--property', source.pack.pack);
        revision = await assemble(source, path.join(temp, 'page'), assets);
        await local.setOptions(settings()); // The Worker keeps its first manifest, so it starts again to read the new one.
        db = await local.getD1Database('DB');
        await mark(edit.id, 'published', null, made);
        console.log(`Made ${made} (${edit.kind}).`);
      } catch (error) {
        console.error(`${edit.kind}: ${error.message}`);
        await mark(edit.id, 'failed', error.message.slice(0, 500));
      }
    }
  }).catch((error) => console.error(error)); };

  const escape = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  const ROLES = { assigner: 'Runs the work: everything', worker: 'Their own tasks, and reports', guest: 'The map, without the work' };
  const chooser = (people) => `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Who's looking?</title>
<style>:root{color-scheme:light dark}body{font:17px/1.4 system-ui;max-width:24rem;margin:15vh auto;padding:0 1rem}button{display:block;width:100%;margin:.5rem 0;padding:.75rem 1rem;font:inherit;text-align:left;border:1px solid #8886;border-radius:.75rem;background:none;color:inherit;cursor:pointer}small{display:block;opacity:.7}</style>
<h1>Who's looking?</h1><form method="post">${people.map(({ email, name, role }) => `<button name="email" value="${escape(email)}">${escape(name || email)}<small>${ROLES[role] ?? ''}</small></button>`).join('')}</form></html>`;

  const server = http.createServer(async (request, response) => {
    try {
      // A page elsewhere can't reach this by pointing a name of its own at this computer.
      const { port: at } = server.address(), here = [`localhost:${at}`, `127.0.0.1:${at}`];
      if (!here.includes(request.headers.host)) return void response.writeHead(403).end('Forbidden');
      const chunks = [];
      for await (const chunk of request) chunks.push(chunk);
      const body = Buffer.concat(chunks), people = await everyone();
      const elsewhere = request.headers.origin && !here.some((name) => request.headers.origin === `http://${name}`);
      if (new URL(request.url, host).pathname === '/cdn-cgi/access/logout') {
        const chosen = request.method === 'POST' && !elsewhere && people.find(({ email }) => email === new URLSearchParams(body.toString()).get('email'));
        if (chosen) return void response.writeHead(303, { location: '/', 'set-cookie': `local_person=${encodeURIComponent(chosen.email)}; Path=/; HttpOnly; SameSite=Strict` }).end();
        return void response.writeHead(200, { 'content-type': 'text/html', 'cache-control': 'no-store' }).end(chooser(people));
      }
      const asked = /(?:^|;\s*)local_person=([^;]+)/.exec(request.headers.cookie ?? '')?.[1];
      const who = people.find(({ email }) => email === (asked && decodeURIComponent(asked))) ?? people.find(({ email }) => email === source.owner) ?? people[0];
      const headers = Object.fromEntries(Object.entries(request.headers).filter(([name]) => !/^(host|connection|cookie|content-length|transfer-encoding|accept-encoding|cf-access-.*|sec-fetch-.*)$/.test(name)));
      if (request.headers.origin) headers.origin = elsewhere ? request.headers.origin : host;
      const answer = await call(who.email, request.method, request.url, body, request.headers['content-type'], headers);
      const out = Object.fromEntries([...answer.headers].filter(([name]) => !/^(content-encoding|content-length|transfer-encoding|strict-transport-security)$/.test(name)));
      response.writeHead(answer.status, out);
      response.end(Buffer.from(await answer.arrayBuffer()));
      if (request.method === 'POST' && answer.ok && request.url.startsWith('/api/map-edits')) publish();
    } catch (error) {
      console.error(error);
      if (!response.headersSent) response.writeHead(502);
      response.end();
    }
  });
  server.on('error', (error) => { console.error(error.code === 'EADDRINUSE' ? `Port ${port} is taken. Name another: ${USAGE}` : error); process.exit(1); });
  server.listen(port, '127.0.0.1', () => console.log(`${source.pack.name} is at http://localhost:${server.address().port}\nWhat you save stays in ${kept}. Stop it with Control-C.`));
  publish(); // An edit that was waiting when this last stopped.
  const done = async () => { server.close(); await local.dispose(); fs.rmSync(temp, { recursive: true, force: true }); process.exit(0); };
  process.on('SIGINT', done);
  process.on('SIGTERM', done);
}

if (require.main === module) main().catch((error) => { console.error(error.message); process.exit(1); });
module.exports = { assemble, statements, options };
