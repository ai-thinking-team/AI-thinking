// Runs one compiled C, C++ or Java program after another, each with its own input.
// The page ends this worker when a program does not stop by itself.
let limits;
let startJava;

class Exit extends Error {
  constructor(code) { super(`exit code ${code}`); this.code = code; }
}
class TooMuchOutput extends Error {}

// Collect what a program writes, and stop it when that never ends.
class Bytes {
  constructor() { this.parts = []; this.size = 0; }

  add(part) {
    this.size += part.length;
    if (this.size > limits.output) throw new TooMuchOutput();
    this.parts.push(part);
  }

  toString() {
    const all = new Uint8Array(this.size > limits.output ? limits.output : this.size);
    let position = 0;
    this.parts.forEach((part) => { all.set(part, position); position += part.length; });
    return new TextDecoder().decode(all.subarray(0, position));
  }
}
class Characters {
  constructor() { this.text = ''; }

  add(code) {
    if (this.text.length === limits.output) throw new TooMuchOutput();
    this.text += String.fromCharCode(code & 0xffff);
  }

  toString() { return this.text; }
}

// The few system calls (WASI) that programs with only standard input and output need.
function system(input, output, errors) {
  let memory;
  let position = 0;
  const view = () => new DataView(memory.buffer);
  const pieces = (list, count) => Array.from({ length: count }, (_item, index) => (
    new Uint8Array(memory.buffer, view().getUint32(list + 8 * index, true), view().getUint32(list + 8 * index + 4, true))
  ));
  const number = (address, value) => { view().setUint32(address, value, true); return 0; };
  return {
    attach(exports) { memory = exports.memory; },
    calls: {
      fd_write(file, list, count, written) {
        const target = file === 1 ? output : errors;
        const parts = pieces(list, count);
        parts.forEach((part) => part.length && target.add(part.slice()));
        return number(written, parts.reduce((size, part) => size + part.length, 0));
      },
      fd_read(_file, list, count, read) {
        let size = 0;
        pieces(list, count).forEach((part) => {
          const next = input.subarray(position, position + part.length);
          part.set(next);
          position += next.length;
          size += next.length;
        });
        return number(read, size);
      },
      fd_fdstat_get(file, address) {
        if (file > 2) return 8;
        view().setUint8(address, 2);
        view().setUint16(address + 2, 0, true);
        view().setBigUint64(address + 8, 0xffffffffn, true);
        view().setBigUint64(address + 16, 0n, true);
        return 0;
      },
      clock_time_get(clock, _precision, address) {
        const now = clock ? performance.now() : Date.now();
        view().setBigUint64(address, BigInt(Math.round(now * 1e6)), true);
        return 0;
      },
      random_get(address, size) { crypto.getRandomValues(new Uint8Array(memory.buffer, address, size)); return 0; },
      environ_sizes_get(count, size) { number(count, 0); return number(size, 0); },
      environ_get() { return 0; },
      args_sizes_get(count, size) { number(count, 0); return number(size, 0); },
      args_get() { return 0; },
      proc_exit(code) { throw new Exit(code); },
    },
  };
}

// The stack lies below everything else and grows downwards, so its untouched part is still zero.
// Looking at every 64th number is exact enough and much faster.
function usedMemory(memory) {
  const stack = new Int32Array(memory.buffer, 0, limits.stack / 4);
  let untouched = 0;
  while (untouched < stack.length && !stack[untouched]) untouched += 64;
  return memory.buffer.byteLength - 4 * untouched;
}

async function runNative(program, input, output, errors) {
  const { calls, attach } = system(input, output, errors);
  const imports = {};
  // Files, sockets and the like do not exist here.
  WebAssembly.Module.imports(program).forEach(({ name }) => { imports[name] = calls[name] ?? (() => 8); });
  const { exports } = await WebAssembly.instantiate(program, { wasi_snapshot_preview1: imports });
  attach(exports);
  const start = performance.now();
  let error;
  try {
    exports._start();
  } catch (thrown) {
    error = thrown;
  }
  const time = performance.now() - start;
  const memory = usedMemory(exports.memory);
  const full = exports.memory.buffer.byteLength > 0.9 * limits.memory || /bad_alloc/.test(errors);
  return { time, memory: Math.ceil(memory / 1024), error, full };
}

async function runJava(program, input, output, errors) {
  let position = 0;
  const { exports } = await startJava(program, {
    installImports(imports) {
      imports.teavmConsole.readStdin = () => (position < input.length ? input[position++] : -1);
      imports.teavmConsole.putcharStdout = (code) => output.add(code);
      imports.teavmConsole.putcharStderr = (code) => errors.add(code);
    },
  });
  const start = performance.now();
  let error;
  try {
    await exports.main([]);
  } catch (thrown) {
    const exit = /System\.exit\((-?\d+)\)/.exec(thrown.message);
    error = exit ? new Exit(Number(exit[1])) : thrown;
  }
  return { time: performance.now() - start, memory: null, error };
}

function describe(error, errors) {
  if (error instanceof Exit) return error.message;
  // The last thing a program wrote before it stopped, such as a failed check, says most.
  const written = errors.toString().trim();
  if (/call stack|stack overflow/i.test(error.message)) return 'stack overflow';
  return written || error.message;
}

async function run({ language, program, input }) {
  const [execute, Output] = language === 'java' ? [runJava, Characters] : [runNative, Bytes];
  const output = new Output();
  const errors = new Output();
  const { time, memory, error, full } = await execute(program, new TextEncoder().encode(input), output, errors);
  let status = 'ok';
  if (error instanceof TooMuchOutput) status = 'output_limit';
  else if (error && !(error instanceof Exit && error.code === 0)) status = full ? 'memory_limit' : 'runtime_error';
  return {
    status, time, memory, output: output.toString(), log: errors.toString(),
    error: status === 'runtime_error' ? describe(error, errors) : '',
  };
}

self.onmessage = async ({ data }) => {
  try {
    if (data.limits) {
      ({ limits } = data);
      if (data.url) ({ load: startJava } = await import(`${data.url}dist/teavm/compiler.wasm-runtime.js`));
      postMessage({ ready: true });
      return;
    }
    postMessage(await run(data));
  } catch (error) {
    postMessage({ failure: String(error) });
  }
};
