'use strict';

// launchd runs this entry point directly. Keep inherited debug flags out of Playwright.
if (require.main === module) process.env = {};

const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const { launch, productURL, query } = require('./browser.cjs');

const MAX_LINE = 128;
const INVALID = {error: 'INVALID'};
const FAILED = {error: 'FAILED'};

function checkRoot(root) {
  const info = fs.lstatSync(root);
  if (!info.isDirectory() || info.uid !== process.getuid() ||
      (info.mode & 0o7777) !== 0o700 || fs.realpathSync(root) !== root) throw new Error();
}

function serviceID(root) {
  checkRoot(root);
  const { O_RDONLY, O_NOFOLLOW, O_NONBLOCK } = fs.constants;
  const fd = fs.openSync(path.join(root, 'config.json'), O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
  try {
    const info = fs.fstatSync(fd);
    if (!info.isFile() || info.uid !== process.getuid() || info.size > 65536) throw new Error();
    const id = JSON.parse(fs.readFileSync(fd, 'utf8')).YINNET_SERVICE_ID;
    if ((typeof id !== 'string' && !Number.isSafeInteger(id)) ||
        !/^0*[1-9][0-9]*$/.test(id) || String(id).length + 7 > MAX_LINE) throw new Error();
    return String(id);
  } finally {
    fs.closeSync(fd);
  }
}

function tabStatus(page, id) {
  if (!page || page.isClosed()) return 'IDLE';
  const url = new URL(page.url());
  const target = new URL(productURL(id));
  if (url.origin !== target.origin || url.username || url.password) return 'IDLE';
  const params = url.searchParams;
  const only = (key, value) => params.getAll(key).length === 1 && params.get(key) === value;
  if (url.pathname === target.pathname && only('action', 'productdetails') && only('id', id) &&
      !params.has('ac')) return 'PRODUCT';
  if (['/login.php', '/login', '/index.php/login'].includes(url.pathname) ||
      (url.pathname === '/index.php' && only('rp', '/login')) ||
      (url.pathname === target.pathname && only('action', 'login'))) return 'LOGIN';
  return 'IDLE';
}

function commands(context, root) {
  const pages = context.pages();
  if (pages.length !== 1 || pages[0].url() !== 'about:blank') throw new Error();
  let manual = pages[0], offline = true;
  return async line => {
    if (line !== 'status\n' && line !== 'login\n' && !/^query [0-9]+\n$/.test(line)) return INVALID;
    let id;
    try { id = serviceID(root); } catch { return {error: 'CONFIG'}; }
    if (line === 'status\n') return {status: tabStatus(manual, id)};
    if (line !== 'login\n' && line !== 'query ' + id + '\n') return INVALID;

    if (offline) {
      await context.setOffline(false);
      offline = false;
    }
    if (line === 'login\n') {
      if (manual.isClosed()) manual = await context.newPage();
      await manual.bringToFront();
      // Preserve an in-progress login, including anything the user has typed.
      if (tabStatus(manual, id) === 'IDLE') {
        await manual.goto(productURL(id), {waitUntil: 'domcontentloaded', timeout: 15000});
      }
      return {status: tabStatus(manual, id)};
    }
    try {
      const data = await query(context, id);
      if (data) return data;
    } catch { /* Never return a browser exception or the response body. */ }
    return {error: 'LOGIN'};
  };
}

function ownedSocket(file) {
  const info = fs.lstatSync(file, {throwIfNoEntry: false});
  if (info && (!info.isSocket() || info.uid !== process.getuid() || info.nlink !== 1)) throw new Error();
  return info;
}

// Only probe after Chrome has exclusively opened the dedicated profile. A successful
// connection, timeout, or any error other than refusal leaves the endpoint intact.
async function clearStale(root, file) {
  checkRoot(root);
  const old = ownedSocket(file);
  if (!old) return;
  await new Promise((resolve, reject) => {
    const probe = net.createConnection({path: file});
    const fail = () => { probe.destroy(); reject(new Error()); };
    probe.setTimeout(1000, fail);
    probe.once('connect', fail);
    probe.once('error', err => {
      probe.destroy();
      if (err.code === 'ECONNREFUSED') resolve();
      else reject(new Error());
    });
  });
  checkRoot(root);
  const current = ownedSocket(file);
  if (!current || current.dev !== old.dev || current.ino !== old.ino) throw new Error();
  fs.unlinkSync(file);
}

// One bounded LF frame and one JSON reply per connection. Queue only complete
// frames, and never start a queued command after its connection has expired.
function serve(run, clients) {
  let tail = Promise.resolve(), pending = 0;
  const server = net.createServer({allowHalfOpen: true}, client => {
    clients.add(client);
    let line = '', complete = false;
    let timer = setTimeout(() => client.destroy(), 3000);
    client.once('error', () => client.destroy());
    client.once('close', () => {
      clearTimeout(timer);
      clients.delete(client);
    });
    client.once('end', () => { if (!complete) client.destroy(); });
    function reply(value) {
      if (!client.destroyed) client.end(JSON.stringify(value) + '\n', () => client.destroy());
    }
    client.on('data', chunk => {
      if (complete) return client.destroy();
      if (line.length + chunk.length > MAX_LINE) {
        complete = true;
        return reply(INVALID);
      }
      line += chunk.toString('latin1');
      const lf = line.indexOf('\n');
      if (lf === -1) return;
      complete = true;
      if (lf !== line.length - 1) return reply(INVALID);
      if (pending >= 8) return reply({error: 'BUSY'});
      clearTimeout(timer);
      timer = setTimeout(() => client.destroy(), 27000);
      pending++;
      tail = tail.then(async () => {
        try {
          if (!client.destroyed) reply(await run(line));
        } catch {
          reply(FAILED);
        } finally {
          pending--;
        }
      });
    });
  });
  server.maxConnections = 8;
  return server;
}

async function main() {
  if (process.platform !== 'darwin') throw new Error();
  const home = os.userInfo().homedir;
  const root = path.join(home, '.config', 'yinnet');
  const file = path.join(root, 'resident.sock');
  // macOS sockaddr_un.sun_path holds 104 bytes including the terminator.
  if (Buffer.byteLength(file) >= 104) throw new Error();
  checkRoot(root);
  process.umask(0o077);
  const context = await launch(home, true);
  if (!context) throw new Error();
  const clients = new Set();
  let server, stopping = false, finish;
  const done = new Promise(resolve => { finish = resolve; });
  const stop = () => { stopping = true; finish(); };
  for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.once(signal, stop);
  context.once('close', stop);
  try {
    const run = commands(context, root);
    await clearStale(root, file);
    if (stopping) return;
    server = serve(run, clients);
    server.on('error', () => { process.exitCode = 1; stop(); });
    server.listen({path: file}, () => {
      try {
        checkRoot(root);
        if (!ownedSocket(file)) throw new Error();
        fs.chmodSync(file, 0o600);
      } catch {
        process.exitCode = 1;
        stop();
      }
    });
    await done;
  } finally {
    // Node unlinks its own Unix socket on server.close(). Release the profile last.
    if (server?.listening) server.close();
    for (const client of clients) client.destroy();
    await context.close();
  }
}

if (require.main === module) {
  main().catch(() => { process.exitCode = 1; });
}
