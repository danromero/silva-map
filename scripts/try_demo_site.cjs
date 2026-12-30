/* The public demo in a browser: it starts, edits work and last through a reload, another visitor sees none of them, a worker can't
   edit the map, and the page asks for nothing but its own files.

     node scripts/try_demo_site.cjs             # examples/demo-property/build/demo-site, served with its headers
     node scripts/try_demo_site.cjs <address>   # the site at an address */
const assert = require('node:assert/strict'), path = require('node:path');
const { serve } = require('./build_demo_site.cjs');
const { chrome } = require('./chrome.cjs');
const { chromium } = require('playwright');

const READY = () => window.mapIdle && document.getElementById('tasks-button') && document.querySelector('#search-list') && document.getElementById('menu-account').textContent !== '';

async function main() {
  const server = process.argv[2] ? null : await serve(path.resolve(__dirname, '../examples/demo-property/build/demo-site'), 0);
  const address = process.argv[2] ?? `http://localhost:${server.address().port}/`, origin = new URL(address).origin;
  const browser = await chromium.launch({ ...chrome(), headless: true, args: ['--enable-unsafe-swiftshader'] });
  try {
    const wrong = [];
    const visit = async (options) => {
      const page = await (await browser.newContext(options)).newPage();
      page.setDefaultTimeout(15_000);
      page.on('request', (request) => {
        const url = new URL(request.url());
        if (/^(blob|data):$/.test(url.protocol)) return;
        if (url.origin !== origin || request.method() !== 'GET' || url.pathname.startsWith('/api')) wrong.push(`${request.method()} ${request.url()}`);
      });
      page.on('pageerror', (error) => wrong.push(error.message));
      page.on('console', (message) => { if (message.type() === 'error') wrong.push(message.text()); });
      page.on('dialog', (dialog) => void dialog.accept());
      await page.goto(address);
      await page.waitForFunction(READY);
      return page;
    };
    const trails = (page) => page.evaluate(async () => (await (await fetch('/api/trails')).json()).trails.features.map((trail) => trail.properties.id));
    const pins = (page) => page.evaluate(async () => (await (await fetch('/api/sync?since=0')).json()).changes.map((pin) => pin.name));
    const edit = (page, kind, payload) => page.evaluate(async ([kind, payload]) => {
      const body = JSON.stringify({ id: crypto.randomUUID(), kind, payload });
      const answer = await fetch('/api/map-edits', { method: 'POST', headers: { 'content-type': 'application/json' }, body });
      return answer.ok ? (await answer.json()).edit : { status: answer.status };
    }, [kind, payload]);

    const page = await visit({ viewport: { width: 1280, height: 800 } });
    assert.doesNotMatch(await page.evaluate(() => document.title + document.body.innerText), /demo|made-up/i, 'nothing on the page calls it a demo');
    assert.equal(await page.getAttribute('#menu a', 'href'), 'https://github.com/danromero/silva-map');
    const before = await trails(page);
    assert(before.includes('north-shore'));

    // A trail removed and a pin added on the page itself.
    await page.waitForFunction(() => !document.getElementById('edit-labels').hidden);
    await page.fill('#search-query', 'North Shore');
    await page.keyboard.press('Enter');
    await page.click('#route-remove');
    await page.waitForFunction(() => /^Published v0003/.test(document.getElementById('edit-status').innerText));
    await page.click('#browse-button');
    await page.click('#panel-add');
    await page.mouse.click(600, 420);
    await page.fill('#new-pin-name', 'Mine');
    await page.click('#new-pin-save');
    await page.waitForFunction(async () => (await (await fetch('/api/sync?since=0')).json()).changes.some((pin) => pin.name === 'Mine'));
    await page.reload();
    await page.waitForFunction(READY);
    assert(!(await trails(page)).includes('north-shore'), 'the edit lasts through a reload');
    assert((await pins(page)).includes('Mine'), 'and so does the pin');

    const other = await visit();
    assert.deepEqual(await trails(other), before, 'another visitor sees the map as it was');
    assert(!(await pins(other)).includes('Mine'), 'and not the pin');
    await other.context().close();

    await page.click('#edit-status button:text-is("Undo")');
    await page.waitForFunction(async () => (await (await fetch('/api/trails')).json()).trails.features.some((trail) => trail.properties.id === 'north-shore'));
    for (const [kind, payload] of [['combine', { feature_ids: ['dam-walk', 'north-shore'] }], ['cleared', { feature_id: 'potential-north' }],
      ['labels', { positions: { 'cabin-meadow': [-79.583, 38.701], 'cove-trail': [-79.585, 38.7015] } }], ['parcel_name', { feature_id: 'parcel-1', name: 'Next door' }]]) {
      assert.equal((await edit(page, kind, payload)).status, 'published', kind);
    }
    assert.equal((await edit(page, 'remove', { feature_ids: ['not-here'] })).status, 'failed');

    await page.click('#menu-button');
    await page.click('#menu button:text-is("View as Worker")');
    await page.waitForFunction(() => document.getElementById('menu-account').textContent === 'sam@example.com');
    assert.equal((await edit(page, 'remove', { feature_ids: ['dam-walk'] })).status, 403, 'a worker cannot edit the map');
    await page.click('#menu-button');
    await page.click('#menu button:text-is("Start Over")');
    await page.waitForFunction(() => !sessionStorage.getItem('silva-demo') && document.getElementById('menu-account').textContent !== '');
    assert.deepEqual(await trails(page), before, 'Start Over puts the map back');
    assert.deepEqual(wrong, [], 'no errors, and no request but for the site\'s own files');

    // Nothing answers on the network where the page's own server seems to.
    for (const [method, url] of [['GET', 'api/me'], ['POST', 'api/map-edits'], ['GET', 'connect']]) {
      const answer = await fetch(address + url, { method });
      assert([404, 405].includes(answer.status), `${method} ${url}: ${answer.status}`);
    }
    const policy = (await fetch(address)).headers.get('content-security-policy') ?? '';
    assert(policy.includes("default-src 'none'"), 'the content policy is served');
    console.log(`The public demo works at ${address}`);
  } finally {
    await browser.close();
    server?.close();
  }
}

main().catch((error) => { console.error(error); process.exit(1); });
