/* A wide page's layout: two groups of controls at rest, one card for the lists under the search box, and a card at the bottom
   left for what's picked on the map that keeps clear of it. */
const assert = require('node:assert/strict'), path = require('node:path');

module.exports = async function run({ page, open, state, screens }) {
  state.work.me = { ...state.work.me, role: 'assigner' }; // With Tasks, the fullest row of tabs.
  await open();
  await page.waitForFunction(() => document.getElementById('tasks-button')?.onclick && document.getElementById('zones-button').onclick);
  const box = (selector) => page.locator(selector).boundingBox();
  const seen = (selector) => page.locator(selector).isVisible();
  const shot = (name) => screens && page.screenshot({ path: path.join(screens, `wide-${name}.png`) });
  const sheet = () => page.evaluate(() => document.body.dataset.sheet ?? null);

  for (const width of [481, 700, 1080, 1440, 1920]) {
    await page.setViewportSize({ width, height: 700 });
    const [search, bar, locate, zoom, tilt] = [await box('#search'), await box('#controls > div:first-child'), await box('#locate'), await box('#zoom'), await box('#three-d')];
    const at = JSON.stringify({ width, search, bar, locate, zoom, tilt });
    assert(search.x === 16 && search.y === 16 && bar.y === 16 && search.height === 44 && bar.height === 44, `One row along the top: ${at}`);
    assert(Math.abs(bar.x - search.x - search.width - 8) < 0.1 && bar.x + bar.width <= width - 16, `8 px apart, and it fits: ${at}`);
    assert([locate, zoom, tilt].every((item) => item.width === 44 && item.x === width - 60), `One column at the bottom right: ${at}`);
    assert(zoom.y - locate.y - locate.height === 8 && tilt.y - zoom.y - zoom.height === 8 && tilt.y + tilt.height === 684, `8 px apart, 16 px up: ${at}`);
    const shown = await page.locator('button:visible').evaluateAll((all) => all.filter((node) => !node.closest('#map')).map((node) => node.id));
    assert.deepEqual(shown.sort(), ['browse-button', 'layers-button', 'locate', 'menu-button', 'three-d', 'zoom-in', 'zoom-out'], 'Nothing else shows at rest');
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await shot('rest');

  // Browse opens the lists in one card, on Pins the first time and the last one after that. Pressed again, it closes them.
  await page.locator('#browse-button').click();
  assert.deepEqual(await page.locator('#lists button:visible').allTextContents(), ['Pins', 'Routes', 'Hikes', 'Zones', 'Tasks']);
  assert.equal(await page.locator('#list-button').getAttribute('aria-expanded'), 'true');
  for (const [tab, holder] of [['#routes-button', '#panel'], ['#hikes-button', '#panel'], ['#zones-button', '#zones'], ['#tasks-button', '#panel']]) {
    await page.locator(tab).click();
    const [head, body] = [await box('#sheet-head'), await box(holder)];
    assert(body.x === head.x && body.width === head.width && body.y === head.y + head.height, `${tab}: the list hangs from its tabs`);
    assert.equal(await seen('#panel') + await seen('#zones'), 1, 'One list at a time');
  }
  await page.locator('#tasks-button').click();
  assert.equal(await sheet(), 'list', 'The tab that\'s open stays open');
  await page.locator('#browse-button').click();
  assert.equal(await sheet(), null);
  await page.locator('#browse-button').click();
  assert.equal(await page.locator('#tasks-button').getAttribute('aria-expanded'), 'true', 'Browse goes back to the last list');

  // Layers opens beside it, and a trail's card too, with a task being written kept as it was.
  await page.locator('#task-add').click();
  assert.equal(await sheet(), 'detail');
  await page.locator('#task-title').fill('Look at the culvert');
  await page.locator('#layers-button').click();
  const [layers, panel] = [await box('#layers'), await box('#panel')];
  assert(layers.x >= panel.x + panel.width + 8, 'Layers keeps clear of the card');
  await page.locator('#layers-button').click();
  const trail = await page.locator('#search-query').evaluate(async () => (await (await fetch('/api/trails')).json().catch(() => null))?.trails?.features[0]?.properties.name ?? null);
  await page.locator('#search-query').fill(trail ?? 'a');
  await page.locator('#search-list h2', { hasText: 'Trails' }).waitFor();
  await page.locator('#search-list [role=group]', { hasText: 'Trails' }).locator('button').first().click();
  await page.locator('#route').waitFor();
  assert((await box('#route')).x >= panel.x + panel.width + 8, 'So does a trail\'s card');
  assert.equal(await page.locator('#task-title').inputValue(), 'Look at the culvert');
  await shot('task-and-trail');
  await page.locator('#route-close').click();
  await page.locator('#panel-close').click();

  // Zones being edited have their own Done in place of the tabs. Opening a place leaves them.
  await page.locator('#zones-button').click();
  await page.locator('#zones-edit').click();
  await page.waitForFunction(() => document.body.dataset.sheet === 'detail');
  assert(!(await seen('#lists')) && await seen('#zones-close'));
  await page.locator('#zones-close').click();
  assert.equal(await sheet(), 'list', 'Done goes back to the zones');

  // Add Pin is on the Pins list, which stays open while the map waits, with Cancel at the bottom right.
  await page.locator('#list-button').click();
  await page.locator('#panel-add').click();
  assert.equal(await page.locator('#add-button').textContent(), 'Cancel');
  assert(await seen('#add-button') && await sheet() === 'list');
  await page.keyboard.press('Escape');
  assert(!(await seen('#add-button')));
  await page.locator('#sheet-close').click();
  assert.equal(await sheet(), null);

  // In a narrow window a list gives way to a trail's card, and neither the card nor Layers covers the scale.
  await page.setViewportSize({ width: 481, height: 800 });
  await page.locator('#browse-button').click();
  await page.locator('#search-query').fill(trail ?? 'a');
  await page.locator('#search-list [role=group]', { hasText: 'Trails' }).locator('button').first().click();
  await page.locator('#route').waitFor();
  await page.waitForFunction(() => !document.body.dataset.sheet);
  const [card, scale] = [await box('#route'), await box('#scale')];
  assert(card.x + card.width <= scale.x, `The card leaves the scale in view: ${JSON.stringify([card, scale])}`);
  await page.locator('#route-close').click();
  await page.locator('#layers-button').click();
  const open481 = await box('#layers');
  assert(open481.x + open481.width <= scale.x && open481.x >= 16, 'So does Layers');
};
