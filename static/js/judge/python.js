// Runs Python programs in the learner's browser with Pyodide (https://pyodide.org).
// The page ends this worker when a program does not stop by itself.
const HARNESS = `
import builtins, io, sys, time, traceback

class TooMuchOutput(BaseException):
    pass

class Output(io.BytesIO):
    """Standard output that stops a program printing without end."""
    def write(self, data):
        if self.tell() + len(data) > LIMIT:
            raise TooMuchOutput
        return super().write(data)

real_open = builtins.open

def open_input(file, mode='r', *args, **options):
    # open(0) is a common way to read all of the input at once.
    if file in (0, '/dev/stdin'):
        return sys.stdin.buffer if 'b' in mode else sys.stdin
    return real_open(file, mode, *args, **options)

def text_of(stream):
    return stream.buffer.getvalue().decode('utf-8', 'replace')

def where(error):
    lines = [frame.lineno for frame in traceback.extract_tb(error.__traceback__) if frame.filename == 'main.py']
    return f' (line {lines[-1]})' if lines else ''

def compile_program(source):
    try:
        return compile(source, 'main.py', 'exec'), None
    except SyntaxError as error:
        line = f'\\n{error.text.rstrip()}' if error.text else ''
        return None, f'main.py:{error.lineno}: {type(error).__name__}: {error.msg}{line}'
    except ValueError as error:
        return None, f'main.py: {error}'

def run_program(program, text):
    streams = sys.stdin, sys.stdout, sys.stderr, builtins.open, sys.getrecursionlimit()
    sys.stdin = io.TextIOWrapper(io.BytesIO(text.encode()), encoding='utf-8')
    sys.stdout = output = io.TextIOWrapper(Output(), encoding='utf-8', write_through=True)
    sys.stderr = log = io.TextIOWrapper(Output(), encoding='utf-8', write_through=True)
    builtins.open = open_input
    status, message = 'ok', ''
    start = time.perf_counter()
    try:
        exec(program, {'__name__': '__main__', '__builtins__': builtins})
    except SystemExit as error:
        if error.code not in (None, 0):
            status, message = 'runtime_error', f'exit code {error.code}'
    except TooMuchOutput:
        status = 'output_limit'
    except KeyboardInterrupt:
        status = 'timeout'
    except MemoryError:
        status = 'memory_limit'
    except BaseException as error:
        status, message = 'runtime_error', f'{type(error).__name__}: {error}{where(error)}'
    finally:
        seconds = time.perf_counter() - start
        sys.stdin, sys.stdout, sys.stderr, builtins.open, limit = streams
        sys.setrecursionlimit(limit)
    return status, message, text_of(output), text_of(log), seconds * 1000

compile_program, run_program
`;

let python;
let compileProgram;
let runProgram;
let limits;
let deadline = Infinity;

async function load(data) {
  ({ limits } = data);
  const { loadPyodide } = await import(`${data.url}pyodide.mjs`);
  python = await loadPyodide({ indexURL: data.url });
  [compileProgram, runProgram] = python.runPython(HARNESS, { globals: python.toPy({ LIMIT: limits.output }) });
  // Python asks this "buffer" now and then whether to stop: 2 is the signal of Ctrl+C.
  // Stopping that way keeps Python loaded, which ending the worker would not.
  python.setInterruptBuffer({
    get 0() {
      if (performance.now() < deadline) return 0;
      // Again a little later, in case the program catches the first signal.
      deadline = performance.now() + 100;
      return 2;
    },
    set 0(value) { /* nothing to reset */ },
  });
  // Programs get their input and output, but no access to the web or to this site.
  ['fetch', 'XMLHttpRequest', 'WebSocket', 'indexedDB', 'caches', 'Worker'].forEach((name) => {
    Object.defineProperty(self, name, { value: undefined });
  });
}

function run({ program: source, input, milliseconds }) {
  const [program, errors] = compileProgram(source);
  if (errors) return { errors };
  deadline = performance.now() + milliseconds;
  try {
    const [status, error, output, log, time] = runProgram(program, input);
    return { status, error, output, log, time, memory: null };
  } finally {
    deadline = Infinity;
  }
}

self.onmessage = async ({ data }) => {
  try {
    if (data.url) await load(data);
    postMessage(data.url ? { ready: true } : run(data));
  } catch (error) {
    postMessage({ failure: String(error) });
  }
};
