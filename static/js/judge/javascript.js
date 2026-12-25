// Runs one JavaScript program with the parts of Node.js that read input and print results.
// Every run gets a new worker, so nothing is left over from the one before.
(() => {
  const realTimeout = self.setTimeout.bind(self);
  const realInterval = self.setInterval.bind(self);
  let limit;
  let input = '';
  let output = '';
  let log = '';
  let started = 0;
  let finished = false;
  let file = '';

  class Exit extends Error {}

  const lineOf = (error) => {
    const place = file && String(error?.stack).split(file)[1];
    return place && /^:(\d+)/.exec(place)?.[1];
  };

  function finish(status, error = '') {
    if (finished) return;
    finished = true;
    postMessage({ status, output, log, error, time: performance.now() - started, memory: null });
  }

  function crash(error) {
    if (error instanceof Exit) return;
    const line = lineOf(error);
    const text = error instanceof Error ? `${error.name}: ${error.message}` : `Uncaught ${String(error)}`;
    finish('runtime_error', text + (line ? ` (line ${line})` : ''));
  }

  class Emitter {
    on(name, listener) {
      ((this.listeners ??= {})[name] ??= []).push(listener);
      return this;
    }

    once(name, listener) {
      const wrapped = (...values) => { this.off(name, wrapped); listener.apply(this, values); };
      return this.on(name, wrapped);
    }

    off(name, listener) {
      if (this.listeners?.[name]) this.listeners[name] = this.listeners[name].filter((item) => item !== listener);
      return this;
    }

    emit(name, ...values) {
      const listeners = this.listeners?.[name] ?? [];
      [...listeners].forEach((listener) => listener.apply(this, values));
      return listeners.length > 0;
    }

    addListener(name, listener) { return this.on(name, listener); }
    removeListener(name, listener) { return this.off(name, listener); }
    removeAllListeners(name) { if (this.listeners) delete this.listeners[name]; return this; }
    listenerCount(name) { return this.listeners?.[name]?.length ?? 0; }
  }

  function inspect(value, depth = 0) {
    if (typeof value === 'string') return `'${value.replace(/\\/g, '\\\\').replace(/'/g, "\\'").replace(/\n/g, '\\n')}'`;
    if (typeof value === 'bigint') return `${value}n`;
    if (Object.is(value, -0)) return '-0';
    if (typeof value === 'function') return `[Function: ${value.name || '(anonymous)'}]`;
    if (typeof value !== 'object' || value === null) return String(value);
    if (value instanceof Error) return `${value.name}: ${value.message}`;
    if (value instanceof Date) return value.toISOString();
    if (value instanceof RegExp) return String(value);
    if (depth > 2) return Array.isArray(value) ? '[Array]' : '[Object]';
    const inner = (item) => inspect(item, depth + 1);
    const wrap = (open, items, close) => (items.length ? `${open} ${items.join(', ')} ${close}` : `${open}${close}`);
    if (Array.isArray(value)) return wrap('[', Array.from(value, inner), ']');
    const name = value.constructor?.name;
    if (value instanceof Map) return wrap(`Map(${value.size}) {`, [...value].map(([key, item]) => `${inner(key)} => ${inner(item)}`), '}');
    if (value instanceof Set) return wrap(`Set(${value.size}) {`, [...value].map(inner), '}');
    if (ArrayBuffer.isView(value)) return wrap(`${name}(${value.length}) [`, Array.from(value, inner), ']');
    const fields = Object.entries(value).map(([key, item]) => `${/^[\w$]+$/.test(key) ? key : inspect(key)}: ${inner(item)}`);
    return (name && name !== 'Object' ? `${name} ` : '') + wrap('{', fields, '}');
  }

  function format(first, ...rest) {
    const values = [...rest];
    const show = (value) => (typeof value === 'string' ? value : inspect(value));
    if (typeof first !== 'string' || !values.length) return [first, ...values].map(show).join(' ');
    const text = first.replace(/%([sdifjoOc%])/g, (whole, kind) => {
      if (kind === '%') return '%';
      if (!values.length) return whole;
      const value = values.shift();
      if (kind === 'd') return String(typeof value === 'bigint' ? `${value}n` : Number(value));
      if (kind === 'i') return String(Number.parseInt(value, 10));
      if (kind === 'f') return String(Number.parseFloat(value));
      if (kind === 'j') return JSON.stringify(value);
      if (kind === 'c') return '';
      return kind === 's' ? show(value) : inspect(value);
    });
    return [text, ...values.map(show)].join(' ');
  }

  function write(text) {
    output += text;
    if (output.length > limit) {
      output = output.slice(0, limit);
      finish('output_limit');
      throw new Exit();
    }
    return true;
  }
  const writeLog = (text) => { log = (log + text).slice(-limit); return true; };

  // Everything still to be read. Whoever asks first gets it, as with a real standard input.
  const takeInput = () => { const rest = input; input = ''; return rest; };
  const takeLines = () => {
    const text = takeInput();
    if (!text) return [];
    const lines = text.split(/\r\n|\n|\r/);
    if (lines.at(-1) === '') lines.pop();
    return lines;
  };
  // Lets waiting promises go on. Browsers slow down timers that follow each other, but not messages.
  const { port1, port2 } = new MessageChannel();
  const waiting = [];
  port1.onmessage = () => waiting.shift()();
  const tick = () => new Promise((resolve) => { waiting.push(resolve); port2.postMessage(null); });

  const readers = [];

  class Interface extends Emitter {
    constructor() {
      super();
      this.questions = [];
      readers.push(this);
    }

    question(text, options, callback = options) {
      write(text);
      return new Promise((resolve) => {
        this.questions.push((line) => { if (typeof callback === 'function') callback(line); resolve(line); });
      });
    }

    async deliver() {
      this.lines ??= takeLines();
      while (this.lines.length && !this.closed) {
        const answer = this.questions.shift();
        if (answer) answer(this.lines.shift());
        else if (this.listenerCount('line')) this.emit('line', this.lines.shift());
        else return;
        if (this.questions.length || answer) await tick();
      }
      if (!this.lines.length) this.close();
    }

    close() {
      if (this.closed) return;
      this.closed = true;
      this.emit('close');
    }

    async* [Symbol.asyncIterator]() {
      this.lines ??= takeLines();
      while (this.lines.length) yield this.lines.shift();
      this.close();
    }

    setPrompt(text) { this.promptText = text; }
    prompt() { write(this.promptText ?? '> '); }
    write() {}
    pause() { return this; }
    resume() { return this; }
  }

  const stdin = Object.assign(new Emitter(), {
    fd: 0,
    setEncoding() { return this; },
    resume() { return this; },
    pause() { return this; },
    read() { return takeInput() || null; },
    pipe(target) { this.on('data', (text) => target.write(text)); return target; },
    async* [Symbol.asyncIterator]() { const text = takeInput(); if (text) yield text; },
    deliver() {
      if (this.delivered || !this.listeners) return;
      this.delivered = true;
      if (this.listenerCount('readable')) this.emit('readable');
      const text = this.listenerCount('data') ? takeInput() : '';
      if (text) this.emit('data', text);
      if (this.listenerCount('readable')) this.emit('readable');
      this.emit('end');
      this.emit('close');
    },
  });

  const timers = new Set();
  let checking = false;
  let again = false;
  const settle = () => { tick().then(check); };
  // Hands out the input and ends the program once nothing is left to wait for.
  async function check() {
    again = true;
    if (checking) return;
    checking = true;
    while (again && !finished) {
      again = false;
      stdin.deliver();
      for (const reader of readers) await reader.deliver();
      await tick();
    }
    checking = false;
    if (finished || timers.size) return;
    process.emit('exit', process.exitCode ?? 0);
    finish(process.exitCode ? 'runtime_error' : 'ok', process.exitCode ? `exit code ${process.exitCode}` : '');
  }
  const timer = (start, repeats) => (callback, delay, ...values) => {
    const id = start(() => {
      if (!repeats) timers.delete(id);
      callback(...values);
      settle();
    }, delay);
    timers.add(id);
    return id;
  };
  const cancel = (id) => { timers.delete(id); self.clearInterval(id); };

  const process = Object.assign(new Emitter(), {
    argv: ['node', 'main.js'],
    env: {},
    platform: 'linux',
    stdin,
    stdout: { write, fd: 1, isTTY: false, columns: 80 },
    stderr: { write: writeLog, fd: 2, isTTY: false },
    exit(code = process.exitCode ?? 0) {
      process.emit('exit', code);
      finish(code ? 'runtime_error' : 'ok', code ? `exit code ${code}` : '');
      throw new Exit();
    },
    nextTick(callback, ...values) { queueMicrotask(() => callback(...values)); },
    hrtime: Object.assign(() => [Math.floor(performance.now() / 1e3), Math.floor((performance.now() % 1e3) * 1e6)], {
      bigint: () => BigInt(Math.round(performance.now() * 1e6)),
    }),
    memoryUsage: () => ({ heapUsed: 0, heapTotal: 0, rss: 0 }),
    uptime: () => performance.now() / 1e3,
    cwd: () => '/',
  });

  const readline = { createInterface: () => new Interface(), Interface };
  readline.promises = readline;
  const modules = {
    fs: {
      readFileSync(source) {
        if (![0, '/dev/stdin', stdin.fd].includes(source)) throw new Error(`ENOENT: no such file or directory, open '${source}'`);
        return takeInput();
      },
      writeFileSync(target, text) { return [1, '/dev/stdout'].includes(target) ? write(String(text)) : writeLog(String(text)); },
      writeSync(target, text) { return target === 1 ? write(String(text)) : writeLog(String(text)); },
    },
    readline,
    'readline/promises': readline,
    process,
    os: { EOL: '\n' },
    util: { inspect: (value) => inspect(value), format },
    events: Object.assign(Emitter, { EventEmitter: Emitter }),
  };
  const require = (name) => {
    const found = modules[String(name).replace(/^node:/, '')];
    if (!found) throw new Error(`Cannot find module '${name}'`);
    return found;
  };

  const print = (...values) => { write(`${values.length ? format(...values) : ''}\n`); };
  const printLog = (...values) => { writeLog(`${values.length ? format(...values) : ''}\n`); };
  Object.assign(self, {
    process,
    global: self,
    require,
    console: { ...self.console, log: print, info: print, debug: print, error: printLog, warn: printLog, table: print, dir: print },
    setTimeout: timer(realTimeout, false),
    setInterval: timer(realInterval, true),
    setImmediate: (callback, ...values) => self.setTimeout(callback, 0, ...values),
    clearTimeout: cancel,
    clearInterval: cancel,
    clearImmediate: cancel,
  });

  let running = false;
  self.addEventListener('error', (event) => {
    event.preventDefault();
    if (running) crash(event.error ?? event.message);
    else {
      // Leave out what only this worker's way of loading the program added to the message.
      const message = String(event.message).replace(/^Uncaught /, '').replace(/Failed to execute 'importScripts'[^:]*: /, '');
      postMessage({ errors: `main.js:${event.lineno}: ${message}` });
    }
  });
  self.addEventListener('unhandledrejection', (event) => { event.preventDefault(); crash(event.reason); });

  self.onmessage = ({ data }) => {
    limit = data.limits.output;
    input = data.input;
    // A function around the program, as in Node.js. Loaded as a file, so that errors have line numbers.
    file = URL.createObjectURL(new Blob([
      `self.program = function (exports, require, module, __filename, __dirname) {${data.program}\n};`,
    ], { type: 'text/javascript' }));
    self.importScripts(file);
    const { program } = self;
    delete self.program;
    // Programs get their input and output, but no access to the web or to this site.
    ['fetch', 'XMLHttpRequest', 'WebSocket', 'indexedDB', 'caches', 'Worker', 'importScripts'].forEach((name) => {
      Object.defineProperty(self, name, { value: undefined });
    });
    running = true;
    const module = { exports: {} };
    started = performance.now();
    try {
      program.call(module.exports, module.exports, require, module, '/main.js', '/');
    } catch (error) {
      crash(error);
    }
    settle();
  };
})();
