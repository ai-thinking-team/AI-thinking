// Runs programs in the learner's own browser: compiles them if needed, feeds them each input
// and collects what they print. The server compares the output; nothing here knows the answers.

class TimeUp extends Error {}

// A worker that answers one message at a time.
class Helper {
  constructor(url, type, report) {
    this.worker = new Worker(url, { type });
    this.report = report;
  }

  ask(message, milliseconds) {
    return new Promise((resolve, reject) => {
      let timer;
      const wait = () => {
        clearTimeout(timer);
        timer = setTimeout(() => { this.stop(); reject(new TimeUp()); }, milliseconds);
      };
      const settle = (finish, value) => { clearTimeout(timer); finish(value); };
      wait();
      this.worker.onmessage = ({ data }) => {
        // A slow download may take as long as it needs, if only it moves.
        if ('progress' in data) { wait(); this.report?.(data.progress); }
        else if (data.failure) settle(reject, new Error(data.failure));
        else settle(resolve, data);
      };
      this.worker.onerror = (event) => {
        event.preventDefault();
        settle(reject, new Error(event.message || 'The worker could not start.'));
      };
      this.worker.postMessage(message);
    });
  }

  stop() { this.worker.terminate(); }
}

class Judge {
  // How long a tool may take to download and start, counted anew whenever it reports progress.
  static START = 180000;
  // A program is stopped this long after its time is up. The time that counts is measured without
  // the start of the program, which takes a slow device a moment.
  static GRACE = 1500;
  // Two endless tests say enough; the others would only keep the learner waiting.
  static MAX_TIMEOUTS = 2;
  // The workers that stay alive between runs: [script, tool that it downloads].
  static HELPERS = {
    clang: ['c', 'c'], native: ['wasm'], javac: ['java', 'java'], jvm: ['wasm', 'java'], python: ['python', 'python'],
  };
  // Which of them compile and run a language. JavaScript gets a new worker for every test.
  static LANGUAGES = {
    c: ['clang', 'native'], cpp: ['clang', 'native'], java: ['javac', 'jvm'], python: [null, 'python'], javascript: [],
  };

  // config: {workers: {c, java, wasm, javascript, python}, tools: {c, java, python}, limits}
  constructor(config) {
    this.config = config;
    this.helpers = {};
    this.listeners = new Set();
  }

  // A failed start is forgotten, so that the next run tries again.
  start(name) {
    this.helpers[name] ??= (async () => {
      const [script, tool] = Judge.HELPERS[name];
      const helper = new Helper(this.config.workers[script], 'module', (part) => {
        this.listeners.forEach((listener) => listener(part));
      });
      try {
        await helper.ask({ url: this.config.tools[tool], limits: this.config.limits }, Judge.START);
        return helper;
      } catch (error) {
        helper.stop();
        delete this.helpers[name];
        throw error;
      }
    })();
    return this.helpers[name];
  }

  // Downloads what a language needs, before the learner asks to run something.
  prepare(language) {
    Judge.LANGUAGES[language].forEach((name) => { if (name) this.start(name).catch(() => {}); });
  }

  // Resolves to {errors} when the program cannot be compiled, otherwise to {cases}, one
  // {status, time, memory, output, log, error} per input. `report` hears (step, number).
  async run({ language, source, inputs, seconds }, report = () => {}) {
    const [compile, execute] = Judge.LANGUAGES[language];
    const listener = (part) => report('loading', part);
    this.listeners.add(listener);
    try {
      report('loading', 0);
      const [compiler] = await Promise.all([compile, execute].map((name) => name && this.start(name)));
      let program = source;
      if (compiler) {
        report('compiling');
        const compiled = await compiler.ask({ language, source }, Judge.START);
        if (compiled.errors) return compiled;
        program = compiled.program;
      }
      const cases = [];
      let timeouts = 0;
      for (const input of inputs) {
        if (timeouts === Judge.MAX_TIMEOUTS) { cases.push({ status: 'skipped' }); continue; }
        report('running', cases.length + 1);
        const result = await this.execute(execute, { language, program, input, milliseconds: 1000 * seconds });
        if (result.errors) return result;
        if (result.status === 'timeout') timeouts += 1;
        cases.push(result);
      }
      return { cases };
    } finally {
      this.listeners.delete(listener);
    }
  }

  async execute(name, test) {
    const limit = test.milliseconds + Judge.GRACE;
    const helper = name ? await this.start(name) : new Helper(this.config.workers.javascript, 'classic');
    try {
      return await helper.ask(name ? test : { ...test, limits: this.config.limits }, limit);
    } catch (error) {
      // The helper is gone or in an unknown state; the next test gets a new one.
      delete this.helpers[name];
      helper.stop();
      const late = error instanceof TimeUp;
      return {
        status: late ? 'timeout' : 'runtime_error', time: late ? test.milliseconds : null, memory: null,
        output: '', log: '', error: late ? '' : error.message.slice(0, 300),
      };
    } finally {
      if (!name) helper.stop();
    }
  }
}
