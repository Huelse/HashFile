// node --test tests/test_cancel.js
const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(require.resolve('../app/www/app.js'), 'utf8');
const reply = (data = {}, status = 200) => ({
  ok: status < 400, status, json: async () => ({ success: true, ...data }),
});
const flush = () => new Promise(resolve => setImmediate(resolve));

// 执行完整页面脚本，用最小 DOM 和虚拟时钟控制请求与重绘的先后顺序。
function page(handle) {
  const nodes = new Map();
  function element() {
    return {
      value: '', hidden: true, dataset: {}, children: [], classList: { toggle() {} },
      setAttribute() {}, closest() { return this; },
      addEventListener(name, fn) { this[name] = fn; },
      querySelector() { return this; }, querySelectorAll() { return []; },
      appendChild(child) { this.children.push(child); },
      set innerHTML(html) { this.html = html; this.children = []; },
    };
  }
  function get(id) {
    if (!nodes.has(id)) nodes.set(id, element());
    return nodes.get(id);
  }
  let now = 0, serial = 0;
  const timers = new Map();
  const doc = {
    ...element(), hidden: false, getElementById: get, createElement: element,
    querySelectorAll: selector => selector.endsWith(':checked') ? [{ value: 'sha256' }] : [],
  };
  const ctx = vm.createContext({
    document: doc, navigator: {}, URLSearchParams, AbortController, console,
    window: { location: { search: '' }, __sdkReady: Promise.resolve({}), addEventListener() {} },
    setTimeout(fn, delay) { timers.set(++serial, { at: now + delay, fn }); return serial; },
    clearTimeout(id) { timers.delete(id); },
    fetch: async (url, opts) => url === 'api/user-access' ? reply({ success: false }) : handle(url, opts),
  });
  vm.runInContext(source, ctx);
  const run = expr => vm.runInContext(expr, ctx);
  run("realPath = '/file'; semDisabled = true");
  async function tick(ms) {
    await flush();
    const end = now + ms;
    while (true) {
      const next = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
      if (!next || next[1].at > end) break;
      timers.delete(next[0]);
      now = next[1].at;
      next[1].fn();
      await flush();
    }
    now = end;
  }
  return { get, doc, run, tick, row: () => get('tasks-list').children[0].children[0].html };
}

const task = { id: 'A', status: 'running', path: '/vol1/1000/dir/', done: 0, total: 1 };
test('列表重绘及重新打开后，拒绝中止仍能恢复按钮并手动重试', async () => {
  let respond, count = 0;
  const p = page((url, opts) => {
    if (opts.method === 'GET') return reply({ tasks: [task] });
    count++;
    return new Promise(resolve => { respond = resolve; });
  });
  p.run("semCache.set('/vol1/1000/dir/', '个人文件/dir'); openTasks()");
  await flush();
  assert.match(p.row(), /title="个人文件\/dir">dir</);
  const request = p.run("requestCancel('A')");
  p.run('closeTasks(); openTasks()');
  await flush();
  assert.match(p.row(), /disabled/);
  respond(reply({ success: false, error: '拒绝' }));
  await request;
  await flush();
  assert.doesNotMatch(p.row(), /disabled/);
  assert.match(p.get('tasks-error').textContent, /拒绝/);
  const retry = p.run("requestCancel('A')");
  respond(reply({}, 404));
  await retry;
  assert.equal(count, 2);
});

test('两个入口共用请求，三次超时后保持轮询并恢复按钮', async () => {
  let attempts = 0;
  const p = page((url, opts) => {
    if (opts.method === 'DELETE') {
      attempts++;
      return new Promise((_, reject) => opts.signal.addEventListener('abort', () => reject(opts.signal.reason)));
    }
    if (url === 'api/hash/tasks') return reply({ tasks: [task] });
    return reply({ task: 'A', status: 'running' });
  });
  p.run('run(); openTasks()');
  await flush();
  p.get('tasks-list').click({ target: { closest: () => ({ dataset: { taskId: 'A' } }) } });
  assert.equal(p.get('abort-btn').disabled, true);
  p.get('abort-btn').click();
  await p.tick(10000);
  assert.equal(attempts, 3);
  assert.equal(p.get('abort-btn').disabled, false);
  assert.doesNotMatch(p.row(), /disabled/);
  assert.match(p.get('error-box').textContent, /超时/);
  assert.equal(p.run('activeController.signal.aborted'), false);
});

test('等待任务 ID 不会掐断提交，网络异常和 503 退避重试，终态确认后提示', async () => {
  let submit, attempts = 0;
  const p = page((url, opts) => {
    if (opts.method === 'DELETE') {
      assert.equal(url, 'api/hash?id=A');
      if (++attempts === 1) throw Error('offline');
      return reply({}, attempts === 2 ? 503 : 200);
    }
    if (url.includes('status')) return reply({ status: 'cancelled' });
    return new Promise(resolve => { submit = resolve; });
  });
  const done = p.run('run()');
  p.get('abort-btn').click();
  await p.tick(11000);
  assert.equal(p.run('activeController.signal.aborted'), false);
  submit(reply({ task: 'A' }));
  await p.tick(750);
  assert.equal(attempts, 3);
  assert.equal(p.get('error-box').hidden, true);
  await p.tick(250);
  await done;
  assert.match(p.get('error-box').textContent, /已中止计算/);
});

test('服务端已确认正在中止时，迟到的 DELETE 失败不触发重试', async () => {
  let attempts = 0;
  const p = page((url, opts) => {
    if (opts.method === 'DELETE') {
      attempts++;
      return new Promise((_, reject) => opts.signal.addEventListener('abort', () => reject(opts.signal.reason)));
    }
    return reply({ task: 'A', status: 'running', cancelling: true });
  });
  p.run('run()');
  await flush();
  p.get('abort-btn').click();
  await p.tick(5000);
  assert.equal(attempts, 1);
  assert.equal(p.get('abort-btn').disabled, true);
  assert.equal(p.get('error-box').hidden, true);
});

test('受理后 10 秒仍未收尾时停止等待，不能误报已中止', async () => {
  const p = page((url, opts) => opts.method === 'DELETE'
    ? reply() : reply({ task: 'A', status: 'running' }));
  const done = p.run('run()');
  await flush();
  p.get('abort-btn').click();
  await p.tick(10000);
  await done;
  assert.match(p.get('error-box').textContent, /等待中止超时/);
  assert.equal(p.get('submit').disabled, false);
});

test('空闲列表降低刷新频率，后台暂停，重新可见立即刷新', async () => {
  let count = 0;
  const p = page(() => {
    count++;
    return reply({ tasks: [] });
  });
  p.run('openTasks()');
  await p.tick(4999);
  assert.equal(count, 1);
  await p.tick(1);
  assert.equal(count, 2);
  p.doc.hidden = true;
  p.doc.visibilitychange();
  await p.tick(20000);
  assert.equal(count, 2);
  p.doc.hidden = false;
  p.doc.visibilitychange();
  await flush();
  assert.equal(count, 3);
});

test('列表先收到终态且主轮询挂起时仍有收尾超时保护', async () => {
  let attempts = 0;
  const p = page((url, opts) => {
    if (url === 'api/hash/tasks') return reply({ tasks: [{ ...task, status: 'cancelled' }] });
    if (url.startsWith('api/hash?') && !opts.method) return reply({ task: 'A' });
    if (opts.method === 'DELETE') attempts++;
    return new Promise((_, reject) => opts.signal.addEventListener('abort', () => reject(opts.signal.reason)));
  });
  p.run('run()');
  await flush();
  p.get('abort-btn').click();
  await p.tick(1000);
  p.run('openTasks()');
  await p.tick(10000);
  assert.equal(attempts, 1);
  assert.equal(p.get('submit').disabled, false);
  assert.match(p.get('error-box').textContent, /等待中止超时/);
});
