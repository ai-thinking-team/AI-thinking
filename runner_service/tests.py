import json
import logging
import shutil
import subprocess
import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

from apps.code_runner.results import read_result

from . import server

ADD = {
    'c': '''#include <stdio.h>
int main(void) { long long a, b; scanf("%lld %lld", &a, &b); printf("%lld\\n", a + b); }''',
    'cpp': '''#include <iostream>
int main() { long long a, b; std::cin >> a >> b; std::cout << a + b; }''',
    'java': '''package lessons;
import java.util.*;
class Pair { long a, b; }
class Sum { public static void main(String[] args) {
    Scanner in = new Scanner(System.in); System.out.println(in.nextLong() + in.nextLong()); } }''',
    'python': 'print(sum(map(int, open(0).read().split())))',
    'javascript': '''const [a, b] = require('fs').readFileSync(0, 'utf8').split(' ').map(Number);
console.log(a + b);''',
}
COMPILERS = {'c': 'gcc', 'cpp': 'g++', 'java': 'javac', 'python': 'python3', 'javascript': 'node'}


@skipUnless(sys.platform == 'linux' and shutil.which('time'), 'The harness needs Linux and the program "time".')
class HarnessTests(TestCase):
    def run_program(self, language, source, inputs=('2 3',), seconds=5):
        if not shutil.which(COMPILERS[language]):
            self.skipTest(f'{COMPILERS[language]} is not installed.')
        process = subprocess.run(
            [sys.executable, '-I', Path(__file__).with_name('harness.py')], capture_output=True, check=True,
            input=json.dumps({'language': language, 'source': source, 'inputs': inputs, 'seconds': seconds}).encode(),
        )
        return read_result(json.loads(process.stdout), len(inputs))

    def ending(self, *args, **options):
        case = self.run_program(*args, **options)['cases'][0]
        return case['status'], case['error']

    def test_every_language_reads_and_prints(self):
        for language, source in ADD.items():
            with self.subTest(language=language):
                cases = self.run_program(language, source, ['2 3', '-4 1'])['cases']
                self.assertEqual([(case['status'], case['output'].strip()) for case in cases], [('ok', '5'), ('ok', '-3')])
                self.assertGreater(cases[0]['memory'], 0)

    def test_compiler_messages_start_with_the_place(self):
        for language, source, message in (
            ('c', 'int main(void) { return x; }', 'main.c:1:25: error: '),
            ('cpp', 'int main() { int a = ; }', 'main.cpp:1:22: error: '),
            ('java', 'public class Sum { int a = "x"; }', 'Sum.java:1: error: '),
            ('java', 'class Sum { }', 'Main.java: public static void main'),
            ('python', 'print(1', "main.py:1: SyntaxError: '(' was never closed\nprint(1"),
            ('javascript', 'let a = ;', "main.js:1: SyntaxError: Unexpected token ';'\nlet a = ;"),
        ):
            with self.subTest(language=language, source=source):
                errors = self.run_program(language, source)['errors']
                self.assertEqual(errors[:len(message)], message)

    def test_errors_name_the_line(self):
        for language, source, error in (
            ('c', 'int main(void) { return 3; }', 'exit code 3'),
            ('cpp', 'int main() { volatile int a = 1, b = 0; return a / b; }', 'Floating point exception'),
            ('java', '''public class Main { public static void main(String[] a) {
                System.out.println(a[5]); } }''',
             'java.lang.ArrayIndexOutOfBoundsException: Index 5 out of bounds for length 0 (line 2)'),
            ('python', 'def half(x):\n    return x / 0\nhalf(1)', 'ZeroDivisionError: division by zero (line 2)'),
            ('python', 'raise ValueError("a\\nb")', 'ValueError: a (line 1)'),
            ('python', 'import sys\nsys.exit("no")', 'no'),
            ('javascript', '\nnull.x', "TypeError: Cannot read properties of null (reading 'x') (line 2)"),
        ):
            with self.subTest(language=language, error=error):
                self.assertEqual(self.ending(language, source), ('runtime_error', error))

    def test_too_much_memory_or_output_has_a_name_of_its_own(self):
        for language, source, status in (
            ('c', '#include <stdio.h>\nint a[100000000];\nint main(void) { for (int i = 0; i < 100000000; i++) a[i] = i; }',
             'memory_limit'),
            ('cpp', '#include <vector>\nint main() { std::vector<int> v; while (true) v.push_back(1); }', 'memory_limit'),
            ('python', 'a = []\nwhile True: a.append("x" * 1000000)', 'memory_limit'),
            ('python', 'while True: print("x" * 100)', 'output_limit'),
        ):
            with self.subTest(language=language, status=status):
                self.assertEqual(self.ending(language, source), (status, ''))

    def test_two_endless_tests_are_enough(self):
        cases = self.run_program('python', 'while input() != "1": pass', ['1\n', '0\n' * 9_999_999, '1\n'], seconds=.2)['cases']
        self.assertEqual([case['status'] for case in cases], ['ok', 'timeout', 'ok'])
        cases = self.run_program('python', 'while True: pass', ['', '', ''], seconds=.2)['cases']
        self.assertEqual([(case['status'], case['time']) for case in cases], [('timeout', 200)] * 2 + [('skipped', None)])


class ServerTests(TestCase):
    job = {'language': 'c', 'source': 'int main(void) {}', 'inputs': ['1', '2'], 'seconds': 2}
    result = b'{"errors": "x"}'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        logging.disable(logging.CRITICAL)
        cls.addClassCleanup(logging.disable, logging.NOTSET)
        web = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.addClassCleanup(web.server_close)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        cls.addClassCleanup(web.shutdown)
        cls.port = web.server_address[1]

    def ask(self, body, *, docker=None, method='POST', path='/execute', headers=None):
        """The status and the answer of the service. `docker` is what running Docker gives."""
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        with patch.object(server.subprocess, 'run', side_effect=docker) as self.docker:
            connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
            self.addCleanup(connection.close)
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, json.loads(response.read())

    def done(self, stdout=result, code=0, stderr=b''):
        return subprocess.CompletedProcess([], code, stdout, stderr)

    def test_a_program_runs_in_a_closed_container(self):
        self.assertEqual(self.ask(self.job | {'answers': ['secret']}, docker=[self.done()]), (200, {'errors': 'x'}))

        command = self.docker.call_args.args[0]
        for option, value in (
            ('--network', 'none'), ('--memory', '768m'), ('--memory-swap', '768m'), ('--cpus', '1'),
            ('--pids-limit', '128'), ('--cap-drop', 'ALL'), ('--security-opt', 'no-new-privileges'), ('--pull', 'never'),
        ):
            self.assertEqual(command[command.index(option) + 1], value)
        self.assertLessEqual({'--rm', '--read-only'}, set(command))
        self.assertEqual(json.loads(self.docker.call_args.kwargs['input']), self.job)

    def test_failures_of_docker_are_no_results(self):
        for docker in (
            FileNotFoundError('docker'), [self.done(code=125, stderr=b'no such image')], [self.done(stdout=b'')],
        ):
            with self.subTest(docker=docker):
                self.assertEqual(self.ask(self.job, docker=docker)[0], 503)

    def test_a_container_that_hangs_is_removed(self):
        self.assertEqual(self.ask(self.job, docker=[subprocess.TimeoutExpired('docker', 1), self.done()])[0], 503)
        started, removed = (call.args[0] for call in self.docker.call_args_list)
        self.assertEqual(removed[1:], ['rm', '--force', started[started.index('--name') + 1]])

    def test_what_is_not_a_job_starts_nothing(self):
        for body, status in (
            (b'nope', 400), ([], 400), (self.job | {'source': None}, 400), (self.job | {'inputs': [1]}, 400),
            (self.job | {'seconds': 0}, 400), (self.job | {'seconds': 3600}, 400), (b'x' * (server.MAX_REQUEST + 1), 413),
        ):
            with self.subTest(body=str(body)[:60]):
                self.assertEqual(self.ask(body)[0], status)
                self.docker.assert_not_called()

    def test_a_token_keeps_others_out(self):
        with patch.object(server, 'AUTH_TOKEN', 'runner-token'):
            self.assertEqual(self.ask(self.job)[0], 403)
            self.assertEqual(self.ask(self.job, headers={'X-Runner-Token': 'nope'})[0], 403)
            self.assertEqual(self.ask(self.job, headers={'X-Runner-Token': 'runner-token'}, docker=[self.done()])[0], 200)

    def test_without_a_token_only_this_computer_is_served(self):
        with patch.object(server, 'HOST', '0.0.0.0'), self.assertRaises(SystemExit):
            server.main()

    def test_health(self):
        self.assertEqual(self.ask(b'', method='GET', path='/health'), (200, {'status': 'ok'}))
        self.assertEqual(self.ask(b'', method='GET', path='/execute')[0], 404)
