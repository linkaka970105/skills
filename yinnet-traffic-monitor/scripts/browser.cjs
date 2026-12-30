'use strict';

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const BUSY = 20;
const LOGIN = 21;
const ACCEPT = 'application/json, text/plain, */*';

function amount(value) {
  if (typeof value === 'string' && /^[0-9]+(?:\.[0-9]+)?$/.test(value)) {
    value = Number(value);
  }
  if (!Number.isFinite(value) || value < 0) throw new Error();
  return value;
}

function usage(text) {
  if (Buffer.byteLength(text) > 1048576) throw new Error();
  const payload = JSON.parse(text);
  if (payload?.status !== 'success') throw new Error();
  const { data } = payload;
  const result = { bwlimit: amount(data.bwlimit), bwusage: amount(data.bwusage) };
  if (!result.bwlimit) throw new Error();
  if (Object.hasOwn(data, 'percent')) result.percent = amount(data.percent);
  return result;
}

async function query(context, id) {
  const product = 'https://www.yin-net.com/clientarea.php?action=productdetails&id=' + id;
  const millis = String(Date.now());
  if (!/^[0-9]{13}$/.test(millis)) throw new Error();
  const url = product + '&ac=traffictotal&request_time=' + millis;
  const referer = product + '&tpl=index';
  // Empty local document for a same-origin fetch: no dashboard scripts or network calls.
  // Only the live quota request passes through to Chrome's network stack.
  let page, opened = false, used = false;
  await context.route('**/*', async route => {
    const r = route.request();
    if (page && r.method() === 'GET' && !r.redirectedFrom() && r.frame() === page.mainFrame()) {
      if (!opened && r.isNavigationRequest() && r.url() === referer) {
        opened = true;
        return route.fulfill({contentType: 'text/html', body: '<!doctype html><title>YINNET</title>'});
      }
      if (opened && !used && !r.isNavigationRequest() && r.url() === url) {
        used = true;
        return route.continue();
      }
    }
    return route.abort();
  });
  page = await context.newPage();
  await page.goto(referer, {timeout: 8000});
  const text = await page.evaluate(async ({url, accept}) => {
    try {
      const r = await fetch(url, {method: 'GET', credentials: 'same-origin', mode: 'same-origin',
        redirect: 'error', referrer: location.href, headers: {Accept: accept},
        signal: AbortSignal.timeout(15000)});
      if (r.status === 200) return await r.text();
    } catch { /* No retries or alternative credentials. */ }
    return null;
  }, {url, accept: ACCEPT});
  try { return opened && used && text ? usage(text) : null; } catch { return null; }
}

async function main() {
  const id = process.env.YINNET_SERVICE_ID;
  const fd = Number(process.env.YINNET_RESULT_FD);
  if (process.platform !== 'darwin' || !/^0*[1-9][0-9]*$/.test(id) ||
      !Number.isSafeInteger(fd) || fd < 3 || !fs.fstatSync(fd).isFIFO()) throw new Error();

  const home = os.userInfo().homedir;
  const root = path.join(home, '.config', 'yinnet');
  const profile = path.join(root, 'chrome-profile');
  const info = fs.lstatSync(profile);
  if (!info.isDirectory() || info.uid !== process.getuid() ||
      (info.mode & 0o7777) !== 0o700 || fs.realpathSync(profile) !== profile) throw new Error();
  // lstat also sees Chrome's dangling lock symlink. Never remove a lock.
  const locked = () => fs.lstatSync(path.join(profile, 'SingletonLock'), { throwIfNoEntry: false });
  if (locked()) return BUSY;

  const { chromium } = require(path.join(root, 'runtime', 'node_modules', 'playwright-core'));
  let context;
  try {
    // Playwright uses a debugging pipe by default. Keep Chrome's sandbox enabled.
    context = await chromium.launchPersistentContext(profile, {
      channel: 'chrome', headless: false, args: ['--start-minimized'], chromiumSandbox: true, env: { HOME: home },
      // Keep the same macOS keychain settings as an interactive Chrome login.
      ignoreDefaultArgs: ['--use-mock-keychain', '--password-store=basic'],
      serviceWorkers: 'block', acceptDownloads: false,
      timeout: 15000,
    });
  } catch (error) {
    if (locked()) return BUSY;
    throw error;
  }
  let result;
  try {
    result = await query(context, id);
  } finally {
    await context.close();
  }
  if (!result) return LOGIN;
  fs.writeSync(fd, JSON.stringify(result));
  return 0;
}

main().then(code => { process.exitCode = code; }, () => { process.exitCode = 1; });
