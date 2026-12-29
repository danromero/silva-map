/* The stand-in Worker the hosted map checks run against: the real built page, the phone's map package, and the API answers the
   Worker gives, kept the way the Worker keeps them. One server serves every feature; `reset` puts everything back between them. */
const crypto = require('node:crypto'), fs = require('node:fs'), path = require('node:path'), http = require('node:http');
const { seed, mapManifest } = require('../hosted_map_page.cjs');
const source = require('./pack.cjs');
const { applyTaskChange, canSee } = require('../../cloud/src/task-rules.ts');

// The repository's own map (ios/HomeMap, output/pdf, cloud/public), or the property pack's that SILVA_PROPERTY names (pack.cjs).
const root = path.resolve(__dirname, '../..'), cloud = path.join(root, 'cloud'), mapFiles = source.files.map;
const types = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.json': 'application/json', '.geojson': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml', '.txt': 'text/plain' };
const trails = JSON.parse(fs.readFileSync(path.join(mapFiles, 'native/trails.geojson'))).features;
const potential = JSON.parse(fs.readFileSync(path.join(mapFiles, 'native/potential.geojson')));
// A spot in the middle of the map, for work reported at a point.
const [west, south, east, north] = JSON.parse(fs.readFileSync(path.join(mapFiles, 'native/layout.json'))).fit, middle = [(west + east) / 2, (south + north) / 2];
const packageRevision = fs.readFileSync(path.join(mapFiles, 'revision.txt'), 'utf8').trim();
const listed = trails.filter((f) => f.properties.name && !f.properties.link);
// None on a pack with no trails yet, which serve_hosted_map.cjs still shows.
const sought = listed[Math.floor(listed.length / 2)]?.properties.name;
// Nothing on the map is combined yet, so two trails stand in for ones that are.
for (const trail of listed.length ? [listed[0], listed.find((f) => f.properties.name === sought)] : []) trail.properties.parts = ['North Piece', 'South Piece'];
// And one has an earlier name for search to find it by, whatever the package holds.
if (listed.length) listed.find((f) => f.properties.name === sought).properties.earlier_names = ['Old Skidder Road'];
// The Worker's own content policy, since a page that works without it can still be blocked in production.
const worker = fs.readFileSync(path.join(cloud, 'src/index.ts'), 'utf8');
const TILE_HOSTS = /const TILE_HOSTS = "([^"]+)"/.exec(worker)[1];
const policy = new Function('TILE_HOSTS', `return [${/const CONTENT_POLICY = \[([\s\S]*?)\]\.join/.exec(worker)[1]}].join('; ')`)(TILE_HOSTS);
// Labels and the card are page elements, so they're hidden from the comparison: only what the map itself draws counts.
const onlyTheMap = '.zone-label,#zones,#route,#trail-tip,#parcel-tip{visibility:hidden!important}';

/** The answers the Worker gives someone with nothing saved yet, and the zones draft standing in. */
const answers = () => ({
  '/api/sync': { changes: [], cursor: 0, more: false },
  '/api/hikes': { changes: [], cursor: 0, more: false },
  '/api/routes': { routes: [] },
  '/api/notes': { notes: [] },
  '/api/map-edits': { can_edit: true, edits: [] },
  '/api/zones': { document: seed, version: 0, can_edit: true, ready: true },
});
const api = answers();
const puts = [];
const queued = [];
// A publish swaps these in: the revision the Worker serves and the trails in its map files.
const published = { revision: null, trails: null };
const mapRequests = [];
// Every request for the package's hillshade and slope images, which should wait until a switch wants them.
const overlayImages = [];

// Work on the property, kept the way the Worker keeps it, for whoever the page is signed in as. A plain visit is a guest's.
// `hold`, while a feature sets it to a promise, keeps the answer to a change until it settles, as a slow connection would.
const OWNER = source.owner, WORKER = 'worker@example.com', UPLOADED = 'a'.repeat(64), NOT_UPLOADED = 'b'.repeat(64);
const people = [{ email: OWNER, name: 'Owner', role: 'assigner' }, { email: WORKER, name: 'Sam', role: 'worker' }];
const work = { me: { email: 'guest@example.com', role: 'guest' }, people, tasks: new Map(), done: new Map(), seq: 0, sent: [], asked: 0, scripts: [], hold: null };
const daysAfter = (day, days) => new Date(Date.parse(`${day}T00:00:00Z`) + days * 86400000).toISOString().slice(0, 10);
const localDay = (date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;

function seedWork() {
  const now = Date.now(), nowhere = { place_kind: null, place_id: null, place_name: null, latitude: null, longitude: null };
  const record = (fields) => {
    const task = { id: crypto.randomUUID(), detail: '', kind: 'once', every_days: null, due_on: null, assignee: null, status: 'open', ...nowhere, photo_hash: null,
      created_at: now, created_by: WORKER, updated_at: now, updated_by: WORKER, deleted: false, seq: ++work.seq, ...fields };
    work.tasks.set(task.id, task);
    return task;
  };
  const culvert = record({ title: 'Culvert blocked', detail: 'Leaves and a branch.', status: 'reported', place_kind: 'point', latitude: middle[1], longitude: middle[0], photo_hash: UPLOADED, created_at: now - 3600000 });
  const fence = record({ title: 'Fence down by the gate', status: 'reported', photo_hash: NOT_UPLOADED });
  const firewood = record({ title: 'Stack the firewood', assignee: WORKER, status: 'done', created_by: OWNER, place_name: 'House' });
  const stacked = { id: crypto.randomUUID(), task_id: firewood.id, done_at: now - 7200000, done_on: localDay(new Date(now - 7200000)), done_by: WORKER, note: 'Two cords.', photo_hash: NOT_UPLOADED, was_due_on: null, undone: false, seq: ++work.seq };
  work.done.set(stacked.id, stacked);
  return { culvert, fence, firewood };
}

/** A change, applied by the Worker's own task rules: the file the Worker and the page use, which Node loads as it is. */
function changeWork(change) {
  const { email, role } = work.me;
  const roleOf = (who) => work.people.find((person) => person.email === who)?.role ?? 'guest';
  return applyTaskChange({ tasks: work.tasks, checkOffs: work.done, roleOf }, change, email, role, Date.now(), () => ++work.seq);
}

/** `POST /api/tasks`: the status code and each change's result. A guest's whole request is refused, as the Worker refuses it.
    cloud/test/shared/task-rules.json holds the cases (scripts/test_shared_rules.py runs them here). */
function pushWork(body) {
  if (work.me.role === 'guest') return { status: 403 };
  return { status: 200, results: body.changes.map((change) => ({ id: change.id, status: changeWork(change) })) };
}

function pullWork(since) {
  const { email, role } = work.me;
  if (role === 'guest') return { role, email, people: [], tasks: [], completions: [], cursor: since, more: false };
  const mine = (task) => canSee(task, email, role);
  return {
    role, email, people: work.people, cursor: Math.max(since, work.seq), more: false,
    tasks: [...work.tasks.values()].filter((task) => task.seq > since).map((task) => (mine(task) ? task : { id: task.id, gone: true, seq: task.seq })),
    completions: [...work.done.values()].filter((done) => done.seq > since && (mine(work.tasks.get(done.task_id)) || done.done_by === email)),
  };
}

/** Everything the features read and change. `lateContours` holds back the next contours file two seconds, as on a slow connection. */
const state = { api, puts, queued, published, mapRequests, overlayImages, work, lateContours: false };

/** As a first visit finds it, so each feature starts from the same place. */
function reset() {
  for (const key of Object.keys(api)) delete api[key];
  Object.assign(api, answers());
  for (const list of [puts, queued, mapRequests, overlayImages, work.sent, work.scripts]) list.length = 0;
  Object.assign(published, { revision: null, trails: null });
  work.me = { email: 'guest@example.com', role: 'guest' };
  work.people = people;
  work.tasks.clear();
  work.done.clear();
  Object.assign(work, { seq: 0, asked: 0, hold: null });
  state.lateContours = false;
}

const servedTrails = () => JSON.stringify({ type: 'FeatureCollection', features: published.trails ?? trails });
/** The manifest for the revision and trails served now. */
const servedManifest = () => mapManifest(mapFiles, { revision: published.revision ?? undefined, replaced: published.trails ? { 'native/trails.geojson': Buffer.from(servedTrails()) } : {} });

function serve(built) {
  const server = http.createServer((request, response) => {
    const { pathname } = new URL(request.url, 'http://x');
    if (pathname === '/api/zones' && request.method === 'PUT') {
      let text = '';
      request.on('data', (chunk) => { text += chunk; });
      request.on('end', () => {
        const body = JSON.parse(text);
        puts.push(body);
        api[pathname] = { document: { ...seed, lines: body.lines, zones: body.zones }, version: api[pathname].version + 1, can_edit: true, ready: true };
        response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(api[pathname]));
      });
      return;
    }
    if (pathname === '/api/map-edits' && request.method === 'POST') {
      let text = '';
      request.on('data', (chunk) => { text += chunk; });
      request.on('end', () => {
        const body = JSON.parse(text);
        const edit = { id: body.id, kind: body.kind, status: 'queued', detail: null, revision: null, created_at: Date.now(), updated_at: Date.now(), payload: body.payload };
        queued.push(body);
        api['/api/map-edits'].edits = [edit, ...api['/api/map-edits'].edits];
        response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ edit }));
      });
      return;
    }
    if (pathname.startsWith('/api/notes/') && request.method === 'PUT') {
      let text = '';
      request.on('data', (chunk) => { text += chunk; });
      request.on('end', () => {
        const body = JSON.parse(text), feature_id = decodeURIComponent(pathname.slice('/api/notes/'.length));
        const note = { feature_id, text: body.text, updated_at: 1, version: body.base_version + 1 };
        api['/api/notes'].notes = [...api['/api/notes'].notes.filter((item) => item.feature_id !== feature_id), note];
        response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ note }));
      });
      return;
    }
    if (pathname === '/api/me') return response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(work.me));
    if (pathname === '/api/tasks' && request.method === 'POST') {
      let text = '';
      request.on('data', (chunk) => { text += chunk; });
      request.on('end', async () => {
        const body = JSON.parse(text);
        work.sent.push(body);
        await work.hold;
        const { status, results } = pushWork(body);
        if (status !== 200) return response.writeHead(status).end('Forbidden');
        response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({ results }));
      });
      return;
    }
    if (pathname === '/api/tasks') {
      work.asked++;
      return response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(pullWork(Number(new URL(request.url, 'http://x').searchParams.get('since')))));
    }
    // One photo has reached the server and the other is still on the phone.
    if (pathname === `/api/tasks/files/${UPLOADED}`) return response.writeHead(200, { 'content-type': 'image/png' }).end(fs.readFileSync(path.join(mapFiles, 'woodland.png')));
    if (/\.js$/.test(pathname)) work.scripts.push(pathname);
    // The live trails API as the Worker answers before trails are saved live: the served revision's trails, as version 0.
    if (pathname === '/api/trails') {
      const revision = published.revision ?? packageRevision, tag = `${revision}:0`;
      mapRequests.push(`/api/trails for ${revision}`);
      if (new URL(request.url, 'http://x').searchParams.get('since') === tag) return response.writeHead(204).end();
      const body = { tag, version: 0, revision, live: false, trails: { type: 'FeatureCollection', features: published.trails ?? trails }, potential };
      return response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(body));
    }
    if (api[pathname]) return response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(api[pathname]));
    if (pathname.startsWith('/api/')) return response.writeHead(404).end();
    if (pathname.startsWith('/map/')) mapRequests.push(request.url);
    if (/^\/map\/native\/(hillshade|slope)\.png$/.test(pathname)) overlayImages.push(request.url);
    // The page reads the revision and every file's address from the manifest, which a publish changes.
    if (pathname === '/map/manifest.json') return response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(servedManifest()));
    if (pathname === '/map/revision.txt' && published.revision) return response.writeHead(200, { 'content-type': 'text/plain' }).end(`${published.revision}\n`);
    if (pathname === '/map/native/trails.geojson') return response.writeHead(200, { 'content-type': 'application/json' }).end(servedTrails());
    // The page with the manifest written into it, as the Worker serves it (pageWithManifest in cloud/src/index.ts).
    if (pathname === '/' || pathname === '/index.html') {
      const page = fs.readFileSync(path.join(built, 'index.html'), 'utf8');
      const stamp = `<script type="application/json" id="map-manifest">${JSON.stringify(servedManifest()).replaceAll('<', '\\u003c')}</script>`;
      return response.writeHead(200, { 'content-security-policy': policy, 'content-type': 'text/html' }).end(page.replace('</head>', `${stamp}</head>`));
    }
    const relative = decodeURIComponent(pathname === '/' ? '/index.html' : pathname);
    // Where cloud/vite.config.ts copies each from when it builds the site.
    const file = relative.startsWith('/map/') ? path.join(mapFiles, relative.slice(5)) : relative.startsWith('/print/') ? path.join(source.files.print, relative.slice(7))
      : relative.startsWith('/terrain/') || relative.startsWith('/trees3d/') ? path.join(source.files.hosted, relative) : path.join(built, relative);
    if (!fs.existsSync(file) || !fs.statSync(file).isFile()) return response.writeHead(404).end();
    const send = () => response.writeHead(200, { 'content-security-policy': policy, 'content-type': types[path.extname(file)] || 'application/octet-stream' }).end(fs.readFileSync(file));
    // Contours late when a feature asks, as the bug that kept zones from drawing needed.
    if (file.endsWith('contours.geojson') && state.lateContours) {
      state.lateContours = false;
      setTimeout(send, 2000);
    } else send();
  });
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve(server)));
}

module.exports = { root, cloud, mapFiles, source, trails, listed, sought, onlyTheMap, OWNER, WORKER, UPLOADED, NOT_UPLOADED, daysAfter, localDay, seedWork, pushWork, pullWork, state, reset, serve };
