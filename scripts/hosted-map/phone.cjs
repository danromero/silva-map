/* A phone's layout: two rows of controls at rest, and a sheet for the rest that every list, card and Layers opens or puts away. */
const assert = require('node:assert/strict'), path = require('node:path');

module.exports = async function run({ page, open, state, screens }) {
  state.work.me = { ...state.work.me, role: 'assigner' }; // With Tasks, the fullest row of tabs.
  await open();
  await page.waitForFunction(() => document.getElementById('tasks-button')?.onclick && document.getElementById('zones-button').onclick);
  const box = (selector) => page.locator(selector).boundingBox();
  const seen = (selector) => page.locator(selector).isVisible();
  const shot = (name) => screens && page.screenshot({ path: path.join(screens, `phone-${name}-390.png`) });
  const sheet = () => page.evaluate(() => document.body.dataset.sheet ?? null);
  const row = '#controls > div:first-child';

  for (const width of [320, 390, 430]) {
    await page.setViewportSize({ width, height: width === 320 ? 460 : 844 });
    const [search, menu, locate, bar, tilt] = [await box('#search'), await box('#menu-button'), await box('#locate'), await box(row), await box('#three-d')];
    const at = JSON.stringify({ width, search, menu, locate, bar, tilt });
    assert([search, menu, locate, bar, tilt].every(({ height }) => height === 52), `Every control is one size: ${at}`);
    assert(search.x === 16 && bar.x === 16 && search.width === bar.width && locate.x === tilt.x, `The two rows share their edges: ${at}`);
    assert(locate.x - search.x - search.width === 8 && locate.x + locate.width === width - 16, `8 px apart and 16 px in: ${at}`);
    assert(menu.x === search.x && menu.y === search.y, `The menu is in the search box: ${at}`);
    const shown = await page.locator('button:visible').evaluateAll((all) => all.filter((node) => !node.closest('#map')).map((node) => node.id));
    assert.deepEqual(shown.sort(), ['browse-button', 'layers-button', 'locate', 'menu-button', 'three-d'], 'Nothing else shows at rest');
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await shot('rest');

  // Browse opens the lists as tabs over a map that still shows.
  await page.locator('#browse-button').click();
  assert.equal(await sheet(), 'list');
  assert(await seen('#panel') && await seen('#panel-add') && (await box('#sheet-head')).y > 350, 'Pins, in the lower half');
  const tabs = await page.locator('#lists button').evaluateAll((all) => all.map((node) => node.getBoundingClientRect()).map(({ left, right }) => [left, right]));
  assert(tabs.length === 5 && tabs.every(([left, right], i) => left >= 16 && right <= 390 && (!i || left > tabs[i - 1][1])), `Five tabs, apart: ${JSON.stringify(tabs)}`);
  await page.locator('#list-button').click();
  assert.equal(await sheet(), 'list', 'The open tab stays open');
  await page.locator('#zones-button').click();
  assert(await seen('#zones') && !(await seen('#panel')), 'One thing in the sheet at a time');
  await page.locator('#zones .row').first().click();
  assert(await seen('#zones-title') && !(await seen('#zones-edit')), 'A phone reads the zones but has no Edit');
  await shot('zones');
  await page.locator('#routes-button').click();
  assert(await seen('#panel') && !(await seen('#zones')), 'And back to the panel');
  await page.locator('#sheet-close').click();
  assert.equal(await sheet(), null);
  await page.locator('#browse-button').click();
  assert.equal(await page.locator('#routes-button').getAttribute('aria-expanded'), 'true', 'Browse goes back to the last tab');

  // The handle: a tap for full and half, and a drag down to close.
  const half = (await box('#sheet-head')).y;
  await page.locator('#sheet-handle').click();
  await page.waitForFunction((y) => document.getElementById('sheet-head').offsetTop < y - 200, half);
  assert((await box('#sheet-head')).y >= (await box('#search')).y + 52, 'Full stops under the search box');
  await page.locator('#sheet-handle').click();
  await page.waitForFunction((y) => document.getElementById('sheet-head').offsetTop - y < 1 && document.getElementById('sheet-head').offsetTop - y > -1, half);
  await page.mouse.move(195, half + 10);
  await page.mouse.down();
  await page.mouse.move(195, half + 200, { steps: 4 });
  await page.mouse.move(195, half + 380, { steps: 4 });
  await page.mouse.up();
  await page.waitForFunction(() => !document.body.dataset.sheet);
  assert(await page.locator('#panel').isHidden(), 'Dragged down, it closes');

  // Layers, then a trail from the search box, whose card takes the sheet's place over the bottom row.
  await page.locator('#layers-button').click();
  assert.equal(await sheet(), 'layers');
  await page.locator('label:has(#layer-background-none)').click();
  assert(await page.locator('#layer-background-none').isChecked(), 'A background is one tap');
  await page.locator('label:has(#layer-background-terrain)').click();
  await shot('layers');
  await page.locator('#search-query').click();
  assert.equal((await box('#search')).width, 358, 'Searching takes the whole row');
  await page.locator('#menu-button').click();
  assert(await page.locator('#search-list').isHidden() && await page.locator('#menu').isHidden(), "Back leaves the search and doesn't open the menu");
  await page.locator('#menu-button').click();
  assert(await seen('#menu') && await seen('#pdf-button'), 'Then it is the menu');
  await page.keyboard.press('Escape');
  await page.evaluate(() => { document.querySelector('#search-query').focus(); });
  await page.keyboard.type('trail');
  await page.locator('#search-list [role=group]:has(h2:text-is("Trails")) button').first().click();
  await page.waitForFunction(() => !document.body.dataset.sheet);
  const card = await box('#route'), bar = await box(row);
  assert(card.y + card.height === bar.y - 8 && card.x === 16 && card.width === 358, `The card sits over the bottom row: ${JSON.stringify([card, bar])}`);
  await shot('trail');
  await page.locator('#route-close').click();

  // Add Pin is on the Pins list, and leaves only its Cancel while the map waits.
  await page.locator('#browse-button').click();
  await page.locator('#list-button').click();
  await page.locator('#panel-add').click();
  assert.equal(await page.locator('#add-button').textContent(), 'Cancel');
  assert(await seen('#add-button') && await sheet() === null, 'The map is clear for the tap');
  await page.locator('#message', { hasText: 'Tap the map' }).waitFor();
  await page.locator('#add-button').click();
  assert(await page.locator('#add-button').isHidden());

  // Wider, the lists go back to their row and nothing of the phone's is left.
  await page.locator('#browse-button').click();
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.waitForFunction(() => !document.body.dataset.sheet && document.getElementById('lists').closest('#controls'));
  assert(!(await seen('#sheet-head')) && !(await seen('#browse-button')) && !(await seen('#panel-add')) && await seen('#add-button'));
  assert.deepEqual(await page.locator(`${row} button:visible`).allTextContents(), ['Layers', 'Pins', 'Routes', 'Hikes', 'Zones', 'Tasks']);
};
