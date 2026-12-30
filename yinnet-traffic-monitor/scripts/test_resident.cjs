'use strict';

// Exercise both entry points in a VM with in-memory filesystem, sockets and Chrome.
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const vm = require('node:vm');
const read = name => require('node:fs').readFileSync(name, 'utf8');
const browser = read('browser.cjs'), resident = read('resident.cjs');
const home = '/mock', root = home + '/.config/yinnet', profile = root + '/chrome-profile';
const socket = root + '/resident.sock';
const product = 'https://www.yin-net.com/clientarea.php?action=productdetails&id=007';
const usage = {bwlimit: 2048, bwusage: 512};
const tick = () => new Promise(resolve => setImmediate(resolve));
const endpoint = {isSocket: () => true, uid: 42, nlink: 1, dev: 1, ino: 2};

async function start(opts = {}) {
  const state = {events: [], id: '007', url: 'about:blank', requests: 0, tabs: 0, closed: 0};
  const events = state.events;
  const process = Object.assign(new EventEmitter(), {
    platform: 'darwin', getuid: () => 42, umask: () => {},
    env: {YINNET_SERVICE_ID: '8', DEBUG: 'private'},
  });
  let existing = opts.existing;
  const fs = {
    constants: {O_RDONLY: 0, O_NOFOLLOW: 1, O_NONBLOCK: 2},
    realpathSync: name => opts.alias === name ? '/other' : name,
    lstatSync(name) {
      if (name === socket) return existing;
      if (name === profile + '/SingletonLock') return opts.lock;
      assert.ok([root, profile].includes(name));
      return {isDirectory: () => true, uid: opts.uid ?? 42, mode: opts.mode ?? 0o700};
    },
    openSync(name, flags) {
      assert.equal(name, root + '/config.json');
      assert.equal(flags, 3);
      return 10;
    },
    fstatSync: () => ({isFile: () => true, uid: 42, size: 100}),
    readFileSync: () => JSON.stringify({YINNET_SERVICE_ID: state.id}),
    closeSync: fd => assert.equal(fd, 10),
    unlinkSync(name) { assert.equal(name, socket); events.push('unlink'); existing = undefined; },
    chmodSync(name, mode) { assert.equal(name, socket); events.push(mode); },
  };
  const net = {
    createConnection({path}) {
      assert.equal(path, socket);
      events.push('probe');
      const probe = Object.assign(new EventEmitter(), {setTimeout() {}, destroy() {}});
      queueMicrotask(() => {
        if (opts.swap) existing = {...endpoint, ino: 3};
        if (opts.active) probe.emit('connect');
        else probe.emit('error', {code: opts.error || 'ECONNREFUSED'});
      });
      return probe;
    },
    createServer(options, accept) {
      state.accept = accept;
      return Object.assign(new EventEmitter(), {
        listen({path}, ready) {
          assert.equal(path, socket);
          assert.equal(existing, undefined);
          existing = endpoint;
          this.listening = true;
          events.push('listen');
          ready();
        },
        close() { events.push('stop'); },
      });
    },
  };
  const manual = {
    url: () => state.url, isClosed: () => state.closedManual,
    async bringToFront() { events.push('front'); },
    async goto(url) { events.push(url); state.url = url; },
  };
  const context = Object.assign(new EventEmitter(), {
    pages: () => [manual],
    async setOffline(value) { events.push(value); },
    async close() { events.push('close'); },
    async newPage() {
      if (state.closedManual) { state.closedManual = false; return manual; }
      state.tabs++;
      let route;
      const frame = {};
      async function request(url, nav) {
        await route({
          request: () => ({frame: () => frame, redirectedFrom: () => null, method: () => 'GET',
            isNavigationRequest: () => nav, url: () => url, resourceType: () => 'fetch'}),
          fulfill() { assert.equal(url, product + '&tpl=index'); },
          continue() { assert.ok(url.startsWith(product + '&ac=traffictotal&request_time=')); state.requests++; },
        });
      }
      return {
        mainFrame: () => frame,
        async route(pattern, handler) { assert.equal(pattern, '**/*'); route = handler; },
        async goto(url) { await request(url, true); },
        async evaluate(fn, {url}) {
          await request(url, false);
          await state.wait;
          if (state.fail) throw Error('private');
          return state.raw ?? JSON.stringify({status:'success', data:{...usage, secret:'private'}});
        },
        async close() { state.closed++; },
      };
    },
  });
  const chromium = {async launchPersistentContext(dir, options) {
    assert.equal(dir, profile);
    events.push('launch');
    state.options = JSON.parse(JSON.stringify(options));
    if (opts.busy) throw Error('private');
    return context;
  }};
  const modules = {'node:fs': fs, 'node:net': net, 'node:path': require('node:path').posix,
    'node:os': {userInfo: () => ({homedir: home})},
    [root + '/runtime/node_modules/playwright-core']: {chromium}};
  const timers = new Set();
  const sandbox = {process, Buffer, URL, module: {}, require: key => modules[key],
    setTimeout(fn) { timers.add(fn); return fn; }, clearTimeout(fn) { timers.delete(fn); }};
  vm.runInNewContext(browser, {...sandbox});
  modules['./browser.cjs'] = sandbox.module.exports;
  sandbox.require.main = sandbox.module = {};
  const done = vm.runInNewContext(resident, sandbox);
  await tick();
  state.stop = async () => {
    process.emit('SIGTERM');
    await done;
    assert.equal(timers.size, 0);
    return process.exitCode;
  };
  state.connect = (...chunks) => {
    const client = Object.assign(new EventEmitter(), {
      end(reply, done) { this.reply = reply; done(); },
      destroy() { this.destroyed = true; this.emit('close'); },
    });
    state.accept(client);
    for (const chunk of chunks) client.emit('data', Buffer.from(chunk));
    return client;
  };
  state.expire = () => { for (const callback of timers) callback(); };
  state.send = async (...chunks) => {
    const client = state.connect(...chunks);
    await tick();
    assert.ok(client.destroyed);
    assert.match(client.reply, /^[^\n]+\n$/);
    return JSON.parse(client.reply);
  };
  return state;
}

async function test() {
  for (const opts of [{uid: 43}, {mode: 0o750}, {alias: root}, {alias: profile}, {lock: {}}, {busy: true},
                      {existing: {...endpoint, uid: 43}}, {existing: {...endpoint, isSocket: () => false}},
                      {existing: endpoint, active: true}, {existing: endpoint, error: 'EACCES'},
                      {existing: endpoint, swap: true}]) {
    const s = await start({existing: endpoint, ...opts});
    assert.equal(await s.stop(), 1);
    assert.ok(!s.events.includes('unlink') && !s.events.includes('listen'));
    if (opts.lock || opts.busy) assert.ok(!s.events.includes('probe'));
  }
  const s = await start({existing: endpoint});
  const startup = ['launch', 'probe', 'unlink', 'listen', 0o600];
  assert.deepEqual(s.events, startup);
  assert.deepEqual(s.options.env, {HOME: home});
  assert.deepEqual([s.options.channel, s.options.headless, s.options.chromiumSandbox, s.options.offline,
    s.options.acceptDownloads, s.options.serviceWorkers], ['chrome', false, true, true, false, 'block']);
  assert.deepEqual(s.options.args, ['--disable-background-networking']);
  const incomplete = s.connect('login');
  s.expire();
  assert.ok(incomplete.destroyed && !incomplete.reply);
  for (const line of ['login\r\n', 'LOGIN\n', 'login \n', 'login\nstatus\n', 'status\n\n', 'query 8\n',
                      'query 7\n', 'query  007\n', 'query ００７\n', 'query 007\0\n', 'x'.repeat(129)]) {
    assert.deepEqual(await s.send(line), {error:'INVALID'});
  }
  for (const id of [null, 0, '0', -1, '7\n', ['007'], '7&x']) {
    s.id = id;
    assert.deepEqual(await s.send('login\n'), {error:'CONFIG'});
  }
  s.id = 7;
  assert.deepEqual(await s.send('stat', 'us\n'), {status:'IDLE'});
  assert.deepEqual(s.events, startup);
  assert.equal(s.tabs, 0);
  s.id = '007';
  assert.deepEqual(await s.send('login\n'), {status:'PRODUCT'});
  assert.deepEqual(s.events.slice(startup.length), [false, 'front', product]);
  for (const url of [product + '1', product.replace('www.', 'fake.'), product + '&id=8']) {
    s.url = url;
    assert.deepEqual(await s.send('status\n'), {status:'IDLE'});
  }
  s.url = 'https://www.yin-net.com/login.php?private';
  assert.deepEqual(await s.send('status\n'), {status:'LOGIN'});
  assert.deepEqual(await s.send('login\n'), {status:'LOGIN'});
  const before = s.events.slice();
  assert.deepEqual(before.slice(startup.length), [false, 'front', product, 'front']);
  const query = 'query 007\n';
  let release;
  s.wait = new Promise(resolve => { release = resolve; });
  const first = s.connect('query ', '007\n'), second = s.connect(query);
  await tick();
  assert.equal(s.tabs, 1);
  release();
  await tick();
  for (const client of [first, second]) assert.deepEqual(JSON.parse(client.reply), usage);
  s.raw = 'private';
  assert.deepEqual(await s.send(query), {error:'LOGIN'});
  s.fail = true;
  assert.deepEqual(await s.send(query), {error:'LOGIN'});
  assert.deepEqual([s.tabs, s.requests, s.closed], [4, 4, 4]);
  assert.deepEqual(s.events, before);
  assert.deepEqual(await s.send('status\n'), {status:'LOGIN'});
  s.closedManual = true;
  assert.deepEqual(await s.send('status\n'), {status:'IDLE'});
  s.url = 'about:blank';
  assert.deepEqual(await s.send('login\n'), {status:'PRODUCT'});
  const pending = s.connect('stat');
  assert.equal(await s.stop(), undefined);
  assert.ok(pending.destroyed);
  assert.deepEqual(s.events.slice(-2), ['stop', 'close']);
}

test().catch(error => { console.error(error); process.exitCode = 1; });
