/**
 * The browser the check_*.cjs scripts launch: installed Google Chrome, or Playwright's Chromium where there's no Chrome, as in
 * a cloud container.
 *
 *     browser = await chromium.launch({ ...chrome(), headless: true });
 *
 * Run on its own it prints what it found, or exits 1 when there's neither; scripts/run_checks.py asks it that way.
 */
const { existsSync } = require('node:fs'), { join } = require('node:path');

const INSTALLED = {
  darwin: ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'],
  linux: ['/opt/google/chrome/chrome'],
};

/** Playwright's launch options for the browser, or null when this machine has none. */
function findChrome({ platform = process.platform, env = process.env, exists = existsSync, bundled = playwrightsOwn } = {}) {
  if ((INSTALLED[platform] ?? []).some((path) => exists(path))) return { channel: 'chrome' };
  // The cloud image links its Chromium here, and its build needn't be the one this repo's Playwright would download.
  const linked = join(env.PLAYWRIGHT_BROWSERS_PATH || '/opt/pw-browsers', 'chromium');
  const executablePath = [linked, bundled()].find((path) => path && exists(path));
  return executablePath ? { executablePath } : null;
}

function playwrightsOwn() {
  try {
    return require('playwright').chromium.executablePath();
  } catch {
    return null;
  }
}

function chrome() {
  const found = findChrome();
  if (!found) throw new Error("No browser: install Google Chrome, or Playwright's Chromium.");
  return found;
}

module.exports = { chrome, findChrome };

if (require.main === module) {
  const found = findChrome();
  if (found) console.log(found.executablePath ?? 'Google Chrome');
  process.exit(found ? 0 : 1);
}
