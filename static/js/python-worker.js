// Runs a learner's Python away from the page, so an endless loop cannot freeze it:
// the page simply terminates this worker. Mirrors runner_service/worker.py.
const HARNESS = `
import contextlib, io, json, traceback

def run_case(source, function, args, expected):
    printed = io.StringIO()
    def report(**outcome):
        return json.dumps({**outcome, 'printed': printed.getvalue()[-2000:]})
    try:
        code = compile(source, 'solution.py', 'exec')
    except SyntaxError as error:
        return report(kind='syntax_error', message=f'line {error.lineno}: {error.msg}'[:160])
    except ValueError as error:
        return report(kind='syntax_error', message=str(error)[:160])
    namespace = {'__name__': 'solution'}
    try:
        with contextlib.redirect_stdout(printed):
            exec(code, namespace)
            target = namespace.get(function)
            if not callable(target):
                return report(kind='missing_function')
            value = target(*json.loads(args))
        json.dumps(value)
        # The server judges submissions; this only tells the learner about the example.
        matches = expected is not None and json.loads(json.dumps(value)) == json.loads(expected)
        return report(kind='ok', value=value, shown=repr(value)[:500], matches=matches)
    except BaseException as error:
        lines = [frame.lineno for frame in traceback.extract_tb(error.__traceback__) if frame.filename == 'solution.py']
        where = f' (line {lines[-1]})' if lines else ''
        return report(kind='runtime_error', error_type=type(error).__name__, message=(str(error) + where)[:160])

run_case
`;

let runCase;

async function load(url) {
  const { loadPyodide } = await import(`${url}pyodide.mjs`);
  const python = await loadPyodide({ indexURL: url });
  runCase = python.runPython(HARNESS);
}

self.onmessage = async ({ data }) => {
  if (data.type === 'load') {
    try {
      await load(data.url);
      self.postMessage({ type: 'ready' });
    } catch (error) {
      self.postMessage({ type: 'failed', message: String(error) });
    }
    return;
  }
  // Python writes the JSON itself, so 2 and 2.0 stay different.
  for (const item of data.cases) {
    const outcome = runCase(data.source, item.function, item.args, item.expected);
    self.postMessage({ type: 'case', run: data.run, id: item.id, outcome });
    // Nothing more to learn from the other cases when the program itself is unusable.
    if (['syntax_error', 'missing_function'].includes(JSON.parse(outcome).kind)) break;
  }
  self.postMessage({ type: 'done', run: data.run });
};
