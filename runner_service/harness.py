"""Compiles one program and runs it once for every input. This file runs inside the container.

It reads one job from standard input, {"language", "source", "inputs", "seconds"}, and writes what
apps/code_runner/results.py describes. The engine in the learner's browser (static/js/judge.js)
answers in the same way. Nothing here knows the right outputs: the website compares them.
"""
import ctypes
import json
import os
import re
import resource
import select
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MEMORY = 256 * 2**20
STACK = 64 * 2**20
# What a program may print.
OUTPUT = 64 * 2**10
COMPILE_SECONDS = 20
# Two endless tests say enough; the others would only keep the learner waiting.
MAX_ENDLESS = 2

C_OPTIONS = ['-O2', '-w', '-DONLINE_JUDGE', '-fmax-errors=5', '-o', 'main']
ENVIRONMENT = {'PATH': os.environ.get('PATH', os.defpath), 'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1'}
# How every language says that it got no more memory.
FULL = re.compile(r'bad_alloc|^MemoryError|OutOfMemoryError|heap out of memory|buffer allocation failed', re.M)
# Which line of the error output names the error, and where it says the line of the program.
ERRORS = {
    'python': (r'^ .*\n(\S.*)(?![\s\S]*^ )', r'File "main\.py", line (\d+)(?!.*File "main\.py")'),
    'java': (r'^(?:Exception in thread "main" |Error: )(.*)$', r'\(\w+\.java:(\d+)\)'),
    'javascript': (r'^(?:Uncaught )?(\w*(?:Error|Exception)\b.*)$', r'main\.js:(\d+)'),
}


class CannotCompile(Exception):
    """Its text is for the learner."""


def compile_with(command, folder):
    try:
        process = subprocess.run(
            command, cwd=folder, env=ENVIRONMENT, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=COMPILE_SECONDS, check=False,
        )
    except subprocess.TimeoutExpired:
        raise CannotCompile(f'The compiler was stopped after {COMPILE_SECONDS} seconds.') from None
    if process.returncode:
        text = (process.stderr + process.stdout).decode('utf-8', 'replace').replace(f'{folder}/', '')
        # The first line should name an error, not the function in which it is.
        text = re.sub(r'^main\.\w+: (?:In|At) .*:\n', '', text, flags=re.M)
        raise CannotCompile(text.strip() or 'The compiler was stopped.')


def prepare_c(source, folder, *, name='main.c', compiler=('gcc', '-std=gnu17')):
    (folder / name).write_text(source, encoding='utf-8')
    compile_with([*compiler, *C_OPTIONS, name, '-lm'], folder)
    return ['./main']


def prepare_cpp(source, folder):
    return prepare_c(source, folder, name='main.cpp', compiler=('g++', '-std=gnu++17'))


def prepare_java(source, folder):
    public = re.search(r'\bpublic\s+(?:(?:final|abstract|strictfp)\s+)*(?:class|record|enum|interface)\s+(\w+)', source)
    name = public[1] if public else 'Main'
    # Java looks for packages in folders of their own.
    source = re.sub(r'^[ \t]*package\s+[\w.]+\s*;', '', source, flags=re.M)
    (folder / f'{name}.java').write_text(source, encoding='utf-8')
    compile_with(['javac', '-nowarn', '-encoding', 'UTF-8', f'{name}.java'], folder)
    # A compiled class spells out the names and types of its methods.
    startable = [
        path.stem for path in sorted(folder.glob('*.class'))
        if all(part in path.read_bytes() for part in (b'\0\4main', b'([Ljava/lang/String;)V'))
    ]
    if not startable:
        raise CannotCompile(f'{name}.java: public static void main(String[] args) ?')
    return [
        'java', f'-Xmx{MEMORY >> 20}m', f'-Xss{STACK >> 20}m', '-XX:+UseSerialGC', '-XX:-UsePerfData',
        name if name in startable else startable[0],
    ]


def prepare_python(source, folder):
    (folder / 'main.py').write_text(source, encoding='utf-8')
    try:
        compile(source, 'main.py', 'exec')
    except SyntaxError as error:
        line = f'\n{error.text.rstrip()}' if error.text else ''
        raise CannotCompile(f'main.py:{error.lineno}: {type(error).__name__}: {error.msg}{line}') from None
    except (ValueError, MemoryError, RecursionError) as error:
        raise CannotCompile(f'main.py: {error or type(error).__name__}') from None
    return ['python3', 'main.py']


def prepare_javascript(source, folder):
    (folder / 'main.js').write_text(source, encoding='utf-8')
    try:
        compile_with(['node', '--check', 'main.js'], folder)
    except CannotCompile as error:
        found = re.match(r'(main\.js:\d+)\n(.*)\n[\s\S]*?^(\w*Error: .*)$', str(error), re.M)
        raise CannotCompile(f'{found[1]}: {found[3]}\n{found[2]}' if found else str(error)) from None
    return ['node', f'--max-old-space-size={MEMORY >> 20}', f'--stack-size={(STACK >> 10) - 2048}', 'main.js']


PREPARE = {
    'c': prepare_c, 'cpp': prepare_cpp, 'java': prepare_java, 'python': prepare_python, 'javascript': prepare_javascript,
}
# Java and Node.js reserve far more than they use; they get their limit as an option.
OWN_MEMORY_LIMIT = {'java', 'javascript'}


def describe(language, log, stopped_by, code):
    """What ended the program, in one line if possible."""
    if language in ERRORS:
        name, line = ERRORS[language]
        found = re.search(name, log, re.M)
        if found:
            place = re.search(line, log, re.S)
            return f'{found[1].strip()} (line {place[1]})' if place else found[1].strip()
    # The last thing a C program wrote before it stopped, such as a failed check, says most.
    return log.strip() or (signal.strsignal(stopped_by) if stopped_by else f'exit code {code}')


def run_test(language, command, given, seconds, folder):
    def limit():
        resource.setrlimit(resource.RLIMIT_STACK, (STACK, STACK))
        resource.setrlimit(resource.RLIMIT_FSIZE, (OUTPUT + 1, OUTPUT + 1))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if language not in OWN_MEMORY_LIMIT:
            resource.setrlimit(resource.RLIMIT_DATA, (MEMORY, MEMORY))

    report = folder / 'report'
    report.unlink(missing_ok=True)
    with tempfile.TemporaryFile() as stdin, tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        stdin.write(given.encode('utf-8'))
        stdin.seek(0)
        start = time.monotonic()
        # `time` measures the memory. This process cannot: Linux would count its own memory as well.
        process = subprocess.Popen(
            ['time', '--format=%M', f'--output={report}', *command], cwd=folder, env=ENVIRONMENT,
            stdin=stdin, stdout=stdout, stderr=stderr, preexec_fn=limit, start_new_session=True,
        )
        watch = os.pidfd_open(process.pid)
        finished = bool(select.select([watch], [], [], seconds)[0])
        took = time.monotonic() - start
        os.close(watch)
        # Also ends what the program started and left behind.
        os.killpg(process.pid, signal.SIGKILL)
        code = process.wait()
        output, log = (os.pread(file.fileno(), OUTPUT + 1, 0) for file in (stdout, stderr))
    text = report.read_text(encoding='utf-8', errors='replace') if report.exists() else ''
    memory = re.search(r'^(\d+)\s*\Z', text, re.M)
    memory = int(memory[1]) if memory else None
    stopped_by = re.search(r'signal (\d+)', text)
    stopped_by = int(stopped_by[1]) if stopped_by else None
    log = log[:OUTPUT].decode('utf-8', 'replace').replace(f'{folder}/', '')
    # What counts against the limit; Java and Node.js watch theirs themselves.
    used = 1024 * memory if memory and language not in OWN_MEMORY_LIMIT else 0

    if len(output) > OUTPUT:
        status = 'output_limit'
    elif not finished:
        status = 'timeout'
    elif used > MEMORY:
        status = 'memory_limit'
    elif code == 0:
        status = 'ok'
    # The kernel ends the largest program when the container is full. One that asks for memory in vain
    # may just crash, and one whose arrays do not fit does not even load the C library.
    elif stopped_by == signal.SIGKILL or used > 0.9 * MEMORY or 0 < used < 2**19 or FULL.search(log):
        status = 'memory_limit'
    else:
        status = 'runtime_error'
    return {
        'status': status, 'time': 1000 * min(took, seconds), 'memory': memory,
        'output': output[:OUTPUT].decode('utf-8', 'replace'), 'log': log,
        'error': describe(language, log, stopped_by, code) if status == 'runtime_error' else '',
    }


def run(folder, *, language, source, inputs, seconds):
    try:
        command = PREPARE[language](source, folder)
    except CannotCompile as error:
        return {'errors': str(error)}
    cases = []
    endless = 0
    for given in inputs:
        if endless == MAX_ENDLESS:
            cases.append({'status': 'skipped'})
            continue
        cases.append(run_test(language, command, given, seconds, folder))
        endless += cases[-1]['time'] == 1000 * seconds
    return {'cases': cases}


def main():
    # The programs belong to the same user. This keeps them from reading or changing this process.
    pr_set_dumpable = 4
    ctypes.CDLL(None).prctl(pr_set_dumpable, 0)
    job = json.load(sys.stdin)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        json.dump(run(Path(folder), **job), sys.stdout)


if __name__ == '__main__':
    main()
