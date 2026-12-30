/* Reading the hosted map as it's drawn in the browser: shared by the checks that drive the real page. */
const assert = require('node:assert/strict'), crypto = require('node:crypto'), fs = require('node:fs'), path = require('node:path');

const pack = require('./hosted-map/pack.cjs');
/** The zones draft the page starts from: data/zones-seed.json, the pack's own, or none (a pack has no zones until its owner draws them). */
const seed = pack.files.zonesSeed
  ? JSON.parse(fs.readFileSync(pack.files.zonesSeed))
  : { schema: 1, map_revision: fs.readFileSync(path.join(pack.files.map, 'revision.txt'), 'utf8').trim(), lines: [], zones: [] };

const shot = async (page) => (await page.screenshot({ animations: 'disabled' })).toString('base64');

const ringOf = (zone) => zone.ring.flatMap((ref, i) => {
  const coords = ref >= 0 ? seed.lines[ref].coords : [...seed.lines[~ref].coords].reverse();
  return i ? coords.slice(1) : coords;
});
const mercator = ([lng, lat]) => [(180 + lng) / 360, (180 - (180 / Math.PI) * Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360))) / 360];
/** Where map points land after the page fits a zone to the screen, the way fitBounds does it: mapPadding in browse.ts, beside the zones' card. */
function fitted(ring) {
  const [width, height, top, bottom, left, right] = [1440, 900, 92, 56, 416, 92];
  const corners = ring.map(mercator), xs = corners.map((p) => p[0]), ys = corners.map((p) => p[1]);
  const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const scale = Math.min(512 * 2 ** 18, Math.min((width - left - right) / (maxX - minX), (height - top - bottom) / (maxY - minY)));
  return (point) => {
    const [x, y] = mercator(point);
    return { x: width / 2 + (x - (minX + maxX) / 2) * scale + (left - right) / 2, y: height / 2 + (y - (minY + maxY) / 2) * scale + (top - bottom) / 2 };
  };
}
/** A cut across a zone at mid height, from just outside one side to just outside the other, with a bend in between. */
function across(ring) {
  const ys = ring.map((p) => p[1]), y = (Math.min(...ys) + Math.max(...ys)) / 2;
  const crossings = [];
  for (let i = 1; i < ring.length; i++) {
    const [a, b] = [ring[i - 1], ring[i]];
    if (a[1] > y !== b[1] > y) crossings.push(a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0]));
  }
  crossings.sort((p, q) => p - q);
  const reach = crossings[1] - crossings[0];
  return { from: [crossings[0] - reach * 0.1, y], middle: [crossings[0] + reach / 2, y + (Math.max(...ys) - y) * 0.15], to: [crossings[1] + reach * 0.1, y] };
}

/** The share of pixels that differ between two screenshots. */
const difference = (page, a, b) => page.evaluate(async ([a, b]) => {
  const pixels = async (source) => {
    const image = new Image();
    image.src = `data:image/png;base64,${source}`;
    await image.decode();
    const canvas = new OffscreenCanvas(image.width, image.height), context = canvas.getContext('2d');
    context.drawImage(image, 0, 0);
    return context.getImageData(0, 0, image.width, image.height).data;
  };
  const [one, two] = await Promise.all([pixels(a), pixels(b)]);
  let changed = 0;
  for (let i = 0; i < one.length; i += 4) if (Math.abs(one[i] - two[i]) + Math.abs(one[i + 1] - two[i + 1]) + Math.abs(one[i + 2] - two[i + 2]) > 12) changed++;
  return changed / (one.length / 4);
}, [a, b]);

/** Waits for the map to stop changing, and returns what it shows. The hosted page says when MapLibre is idle, which is much
 *  quicker than watching for still frames; then one more pair of shots confirms nothing else, such as a name, is still moving. */
async function settled(page, quiet = 6) {
  if (await page.evaluate(() => typeof window.mapIdle === 'function')) {
    for (let i = 0; i < 40; i++) {
      await page.evaluate(() => Promise.race([window.mapIdle(), new Promise((resolve) => setTimeout(resolve, 5000))]));
      const a = await shot(page);
      await page.waitForTimeout(120);
      const b = await shot(page);
      if (await difference(page, a, b) < 0.0005) return b;
    }
    assert.fail('The map kept changing');
  }
  let last = await shot(page), still = 0;
  for (let i = 0; i < 120 && still < quiet; i++) {
    await page.waitForTimeout(250);
    const next = await shot(page);
    still = await difference(page, last, next) < 0.0005 ? still + 1 : 0;
    last = next;
  }
  assert.equal(still, quiet, 'The map kept changing');
  return last;
}

/** The share of the page that's trail ink, so the check knows the map has really drawn. */
const trailInk = (page, source) => page.evaluate(async (source) => {
  const image = new Image();
  image.src = `data:image/png;base64,${source}`;
  await image.decode();
  const canvas = new OffscreenCanvas(image.width, image.height), context = canvas.getContext('2d');
  context.drawImage(image, 0, 0);
  const data = context.getImageData(0, 0, image.width, image.height).data;
  let ink = 0;
  for (let i = 0; i < data.length; i += 4) if (data[i] < 90 && data[i + 1] < 90 && data[i + 2] < 90) ink++;
  return ink / (data.length / 4);
}, source);

/** A point on a trail near the middle of the page. */
const onATrail = (page, source) => page.evaluate(async (source) => {
  const image = new Image();
  image.src = `data:image/png;base64,${source}`;
  await image.decode();
  const canvas = new OffscreenCanvas(image.width, image.height), context = canvas.getContext('2d');
  context.drawImage(image, 0, 0);
  const { data, width, height } = context.getImageData(0, 0, image.width, image.height);
  for (let y = Math.floor(height * 0.35); y < height * 0.65; y++) for (let x = Math.floor(width * 0.4); x < width * 0.6; x++) {
    const i = (y * width + x) * 4;
    if (data[i] < 90 && data[i + 1] < 90 && data[i + 2] < 90) return { x, y };
  }
  return null;
}, source);

async function drawnMap(page) {
  for (let i = 0; i < 40; i++) {
    const view = await settled(page);
    if (await trailInk(page, view) > 0.005) return view;
    await page.waitForTimeout(500);
  }
  throw new Error('The trails never appeared on the map');
}

const packageFiles = new Map();
/**
 * The manifest cloud/vite.config.ts writes beside the map files, for the checks' servers: the revision, and each file's hash,
 * by which the page addresses it. `replaced` gives files whose bytes a simulated publish changes.
 */
function mapManifest(mapFiles, { revision, replaced = {} } = {}) {
  const entry = (bytes) => ({ sha256: crypto.createHash('sha256').update(bytes).digest('hex'), size: bytes.length });
  if (!packageFiles.size) {
    const grounds = fs.readdirSync(mapFiles).filter((file) => /^woodland[\w-]*\.png$/.test(file));
    for (const name of [...grounds, 'revision.txt', ...fs.readdirSync(path.join(mapFiles, 'native')).map((file) => `native/${file}`)]) {
      packageFiles.set(name, entry(fs.readFileSync(path.join(mapFiles, name))));
    }
  }
  const files = Object.fromEntries(packageFiles);
  for (const [name, bytes] of Object.entries(replaced)) files[name] = entry(bytes);
  return { revision: revision ?? fs.readFileSync(path.join(mapFiles, 'revision.txt'), 'utf8').trim(), format: 1, files };
}

module.exports = { seed, ringOf, fitted, across, difference, settled, onATrail, drawnMap, mapManifest };
