// Compiles Java in the learner's browser, with javac and TeaVM built for the web
// (https://github.com/live-codes/java-wasm). Runs in its own worker and stays alive between submissions.

// TeaVM crashes on some writers of java.io and lacks System.exit. These classes take their place:
// they have no package, so they win over `import java.io.*` and over java.lang.
const REPLACED = 'PrintWriter|BufferedWriter|OutputStreamWriter';
const LIBRARY = {
  'OutputStreamWriter.java': `
public class OutputStreamWriter extends java.io.Writer {
    private final java.io.OutputStream target;
    private final StringBuilder text = new StringBuilder();
    public OutputStreamWriter(java.io.OutputStream target) { this.target = target; }
    public OutputStreamWriter(java.io.OutputStream target, String charset) { this(target); }
    public OutputStreamWriter(java.io.OutputStream target, java.nio.charset.Charset charset) { this(target); }
    public void write(int c) { text.append((char) c); }
    public void write(char[] c, int from, int count) { text.append(c, from, count); }
    public void write(String s) { text.append(s); }
    public void write(String s, int from, int count) { text.append(s, from, from + count); }
    public void flush() {
        if (target instanceof java.io.PrintStream) { ((java.io.PrintStream) target).print(text.toString()); }
        text.setLength(0);
    }
    public void close() { flush(); }
}`,
  'BufferedWriter.java': `
public class BufferedWriter extends java.io.Writer {
    private final java.io.Writer target;
    public BufferedWriter(java.io.Writer target) { this.target = target; }
    public BufferedWriter(java.io.Writer target, int size) { this(target); }
    public void write(int c) throws java.io.IOException { target.write(c); }
    public void write(char[] c, int from, int count) throws java.io.IOException { target.write(c, from, count); }
    public void write(String s) throws java.io.IOException { target.write(s); }
    public void write(String s, int from, int count) throws java.io.IOException { target.write(s, from, count); }
    public void newLine() throws java.io.IOException { target.write("\\n"); }
    public void flush() throws java.io.IOException { target.flush(); }
    public void close() throws java.io.IOException { target.close(); }
}`,
  'PrintWriter.java': `
public class PrintWriter extends java.io.Writer {
    private final java.io.Writer target;
    private final boolean flushLines;
    public PrintWriter(java.io.Writer target, boolean flushLines) { this.target = target; this.flushLines = flushLines; }
    public PrintWriter(java.io.Writer target) { this(target, false); }
    public PrintWriter(java.io.OutputStream target, boolean flushLines) { this(new OutputStreamWriter(target), flushLines); }
    public PrintWriter(java.io.OutputStream target) { this(target, false); }
    public void write(String s) { try { target.write(s); } catch (java.io.IOException e) { throw new RuntimeException(e.toString()); } }
    public void write(int c) { write(String.valueOf((char) c)); }
    public void write(char[] c, int from, int count) { write(new String(c, from, count)); }
    public void write(String s, int from, int count) { write(s.substring(from, from + count)); }
    public void flush() { try { target.flush(); } catch (java.io.IOException e) { throw new RuntimeException(e.toString()); } }
    public void close() { flush(); }
    public void print(String s) { write(String.valueOf(s)); }
    public void print(Object o) { write(String.valueOf(o)); }
    public void print(char c) { write(String.valueOf(c)); }
    public void print(char[] c) { write(new String(c)); }
    public void print(int n) { write(String.valueOf(n)); }
    public void print(long n) { write(String.valueOf(n)); }
    public void print(float n) { write(String.valueOf(n)); }
    public void print(double n) { write(String.valueOf(n)); }
    public void print(boolean b) { write(String.valueOf(b)); }
    public void println() { write("\\n"); if (flushLines) { flush(); } }
    public void println(String s) { print(s); println(); }
    public void println(Object o) { print(o); println(); }
    public void println(char c) { print(c); println(); }
    public void println(char[] c) { print(c); println(); }
    public void println(int n) { print(n); println(); }
    public void println(long n) { print(n); println(); }
    public void println(float n) { print(n); println(); }
    public void println(double n) { print(n); println(); }
    public void println(boolean b) { print(b); println(); }
    public PrintWriter printf(String format, Object... values) { write(String.format(format, values)); return this; }
    public PrintWriter format(String format, Object... values) { return printf(format, values); }
    public PrintWriter append(CharSequence s) { write(String.valueOf(s)); return this; }
}`,
  'System.java': `
public final class System {
    public static final java.io.InputStream in = java.lang.System.in;
    public static java.io.PrintStream out = java.lang.System.out;
    public static java.io.PrintStream err = java.lang.System.err;
    public static class Exit extends Error { public Exit(int code) { super("System.exit(" + code + ")"); } }
    public static void exit(int code) { throw new Exit(code); }
    public static long currentTimeMillis() { return java.lang.System.currentTimeMillis(); }
    public static long nanoTime() { return java.lang.System.nanoTime(); }
    public static void arraycopy(Object from, int start, Object to, int target, int count) { java.lang.System.arraycopy(from, start, to, target, count); }
    public static int identityHashCode(Object o) { return java.lang.System.identityHashCode(o); }
    public static String lineSeparator() { return "\\n"; }
    public static String getProperty(String name) { return java.lang.System.getProperty(name); }
    public static void gc() { }
}`,
};

let compiler;
let found = [];

async function load({ url }) {
  const base = `${url}dist/teavm/`;
  const { load: start } = await import(`${base}compiler.wasm-runtime.js`);
  const get = async (name) => {
    const response = await fetch(base + name);
    if (!response.ok) throw new Error(`${response.status} ${name}`);
    return new Int8Array(await response.arrayBuffer());
  };
  const [program, sdk, library] = await Promise.all([
    start(`${base}compiler.wasm`), get('compile-classlib-teavm.bin'), get('runtime-classlib-teavm.bin'),
  ]);
  compiler = program.exports.createCompiler();
  compiler.setSdk(sdk);
  compiler.setTeaVMClasslib(library);
  compiler.onDiagnostic((item) => found.push({
    severe: String(item.severity).toLowerCase() === 'error',
    text: `${item.fileName ?? ''}${item.lineNumber > 0 ? `:${item.lineNumber}` : ''}: ${item.message}`,
  }));
}

// Line numbers stay as the learner knows them.
function adapt(source) {
  return source.split('\n').map((line) => {
    if (/^\s*package\s/.test(line)) return line.replace(/^\s*package\s[^;]*;?/, '');
    if (/^\s*import\s/.test(line)) {
      return line.replace(new RegExp(`import\\s+java\\.(io\\.(${REPLACED})|lang\\.System)\\s*;`, 'g'), '');
    }
    return line.replace(new RegExp(`\\bjava\\.io\\.(${REPLACED})\\b`, 'g'), '$1').replace(/\bjava\.lang\.System\b/g, 'System');
  }).join('\n');
}

// Starts the program and names the exception that ends it, which the page would not learn otherwise.
const launcher = (mainClass) => `
public class JudgeLauncher {
    public static void main(String[] args) throws Throwable {
        try { ${mainClass}.main(args); }
        catch (System.Exit exit) { throw exit; }
        catch (Throwable error) { throw new Error(error.toString()); }
    }
}`;

function compile({ source }) {
  const name = /\bpublic\s+(?:(?:final|abstract|strictfp)\s+)*(?:class|record|enum|interface)\s+(\w+)/.exec(source)?.[1] ?? 'Main';
  const failed = () => ({
    errors: found.filter((item) => item.severe).slice(0, 5).map((item) => item.text).join('\n') || 'javac failed.',
  });
  found = [];
  compiler.clearSourceFiles();
  compiler.clearOutputFiles();
  compiler.addSourceFile(`${name}.java`, adapt(source));
  Object.entries(LIBRARY).forEach(([file, text]) => compiler.addSourceFile(file, text));
  if (!compiler.compile()) return failed();
  const classes = Array.from(compiler.detectMainClasses());
  if (!classes.length) return { errors: `${name}.java: public static void main(String[] args) ?` };
  compiler.addSourceFile('JudgeLauncher.java', launcher(classes.includes(name) ? name : classes[0]));
  if (!compiler.compile()) return failed();
  const options = { outputName: 'main', mainClass: 'JudgeLauncher', optimizationLevel: 'SIMPLE' };
  if (!compiler.generateWebAssembly(options)) return failed();
  return { program: compiler.getWebAssemblyOutputFile('main.wasm') };
}

self.onmessage = async ({ data }) => {
  try {
    if (data.url) await load(data);
    postMessage(data.url ? { ready: true } : compile(data));
  } catch (error) {
    postMessage({ failure: String(error) });
  }
};
