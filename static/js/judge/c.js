// Compiles C and C++ in the learner's browser, with Clang built for the web
// (https://github.com/YoWASP/clang). Runs in its own worker and stays alive between submissions.

const HEADERS = [
  'algorithm', 'array', 'bit', 'bitset', 'cassert', 'cctype', 'cfloat', 'chrono', 'climits', 'cmath',
  'complex', 'cstdint', 'cstdio', 'cstdlib', 'cstring', 'ctime', 'deque', 'fstream', 'functional',
  'initializer_list', 'iomanip', 'iostream', 'iterator', 'limits', 'list', 'map', 'memory', 'numeric',
  'optional', 'queue', 'random', 'set', 'sstream', 'stack', 'stdexcept', 'string', 'string_view',
  'tuple', 'type_traits', 'unordered_map', 'unordered_set', 'utility', 'variant', 'vector',
];

// What learners know from g++ and this Clang does not bring along.
const FILES = {
  include: {
    bits: {
      'stdc++.h': `#pragma once
${HEADERS.map((name) => `#include <${name}>`).join('\n')}
namespace std {
inline int __gcd(int a, int b) { return b ? __gcd(b, a % b) : a; }
inline long long __gcd(long long a, long long b) { return b ? __gcd(b, a % b) : a; }
inline int __lg(int n) { return 31 - __builtin_clz(n); }
inline int __lg(long long n) { return 63 - __builtin_clzll(n); }
}
`,
    },
  },
};

// Functions the libraries of this Clang lack. It cannot unwind the stack, so a thrown exception ends
// the program, and there are no other programs that `system("pause")` could start.
const SUPPORT = `#include <stdio.h>
#include <stdlib.h>
extern "C" {
int system(const char *) { return 0; }
void *__cxa_allocate_exception(unsigned long size) { return malloc(size + 64); }
void __cxa_free_exception(void *) {}
[[noreturn]] void __cxa_throw(void *, void *, void (*)(void *)) {
  fputs("terminate called after throwing an exception\\n", stderr);
  abort();
}
}
`;

const COMPILERS = { c: ['clang', '-std=gnu17', 'main.c'], cpp: ['clang++', '-std=gnu++17', 'main.cpp'] };
// -flto: otherwise Clang writes every zero of a large global array into main.o, and never finishes.
const OPTIONS = [
  '-O2', '-flto', '-w', '-Iinclude', '-DONLINE_JUDGE', '-D_WASI_EMULATED_PROCESS_CLOCKS',
  '-ferror-limit=5', '-fshow-overloads=best', '-ftemplate-backtrace-limit=1',
];

let clang;
let link;

// Leaves out Clang's long notes about what its own libraries would have accepted.
const shorten = (errors) => errors.split(/^(?=\S+:\d+:\d+: )/m)
  .filter((part) => !/^\/usr\/\S+ note: /.test(part)).join('').trim();

async function call(args, files) {
  const decoder = new TextDecoder();
  let errors = '';
  try {
    const result = await clang(args, files, {
      stdout: null,
      stderr: (bytes) => { if (bytes) errors += decoder.decode(bytes, { stream: true }); },
    });
    return { files: result };
  } catch (error) {
    // Clang explains what is wrong with the code; anything else is a failure of this worker.
    if (!errors) throw error;
    return { errors: shorten(errors) };
  }
}

async function load({ url, limits }) {
  ({ runClang: clang } = await import(`${url}gen/bundle.js`));
  // Without arguments it only downloads its parts, and tells how far it is.
  let percent = 0;
  await clang(null, {}, {
    fetchProgress({ doneLength, totalLength }) {
      const now = Math.floor((100 * doneLength) / totalLength);
      if (now === percent) return;
      percent = now;
      postMessage({ progress: now / 100 });
    },
  });
  link = [
    `-Wl,-z,stack-size=${limits.stack}`, `-Wl,--max-memory=${limits.memory}`, '-Wl,--stack-first',
    '-lwasi-emulated-process-clocks', '-lc-printscan-long-double', '-lm',
  ];
  const { files } = await call(['clang++', '-O1', '-c', 'support.cpp', '-o', 'support.o'], { 'support.cpp': SUPPORT });
  FILES['support.o'] = files['support.o'];
}

async function compile({ language, source }) {
  const [compiler, standard, name] = COMPILERS[language];
  const { files, errors } = await call(
    [compiler, standard, ...OPTIONS, name, 'support.o', ...link, '-o', 'main.wasm'],
    { ...FILES, [name]: source },
  );
  return errors ? { errors } : { program: await WebAssembly.compile(files['main.wasm']) };
}

self.onmessage = async ({ data }) => {
  try {
    if (data.url) await load(data);
    postMessage(data.url ? { ready: true } : await compile(data));
  } catch (error) {
    postMessage({ failure: String(error) });
  }
};
