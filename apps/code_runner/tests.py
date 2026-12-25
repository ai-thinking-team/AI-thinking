import json
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from django.test import SimpleTestCase, override_settings

from . import isolated
from .isolated import RunnerUnavailable, isolated_runner_configured, run_isolated
from .languages import LANGUAGES
from .results import InvalidResult, read_result

DONE = {'status': 'ok', 'time': 1.6, 'memory': 65, 'output': '3\n', 'log': '', 'error': ''}


class ResultTests(SimpleTestCase):
    def test_measurements_become_whole_numbers(self):
        self.assertEqual(read_result({'cases': [DONE]}, 1), {'cases': [DONE | {'time': 2}]})
        self.assertEqual(read_result({'cases': [{'status': 'skipped'}]}, 1)['cases'][0], {
            'status': 'skipped', 'time': None, 'memory': None, 'output': '', 'log': '', 'error': '',
        })
        for huge in (1e30, 10**400):
            self.assertLess(read_result({'cases': [DONE | {'time': huge}]}, 1)['cases'][0]['time'], 2**31)

    def test_compiler_messages_are_shortened(self):
        self.assertEqual(read_result({'errors': 'line 1'}, 3), {'errors': 'line 1'})
        self.assertLess(len(read_result({'errors': 'x' * 100_000}, 3)['errors']), 10_000)

    def test_anything_else_is_refused(self):
        for data in (
            None, [], 'ok', {}, {'errors': ''}, {'errors': ['x']}, {'cases': None}, {'cases': []},
            {'cases': [DONE, DONE]}, {'cases': ['ok']}, {'cases': [DONE | {'status': 'AC'}]},
            {'cases': [DONE | {'time': -1}]}, {'cases': [DONE | {'time': True}]},
            {'cases': [DONE | {'time': float('nan')}]}, {'cases': [DONE | {'time': float('inf')}]},
            {'cases': [DONE | {'memory': '1'}]},
            {'cases': [DONE | {'output': None}]},
        ):
            with self.subTest(data=data), self.assertRaises(InvalidResult):
                read_result(data, 1)

    def test_texts_fit_into_every_database(self):
        output = read_result(json.loads(r'{"cases": [{"status": "ok", "output": "a\u0000b\ud83d"}]}'), 1)['cases'][0]['output']
        self.assertEqual(output, 'a\N{REPLACEMENT CHARACTER}b?')


@override_settings(
    CODE_RUNNER_URL='https://runner.example.test/', CODE_RUNNER_AUTH_TOKEN='runner-token', CODE_RUNNER_TIMEOUT_SECONDS=17,
)
class IsolatedRunnerTests(SimpleTestCase):
    def run_with(self, answer):
        with patch.object(isolated, 'urlopen', side_effect=[answer]) as self.urlopen:
            return run_isolated(language='cpp', source='int main() {}', inputs=['1 2'], seconds=2)

    def test_the_program_and_every_input_are_sent(self):
        self.assertEqual(self.run_with(BytesIO(json.dumps({'cases': [DONE]}).encode()))['cases'][0]['output'], '3\n')

        request = self.urlopen.call_args.args[0]
        self.assertEqual(request.full_url, 'https://runner.example.test/execute')
        self.assertEqual(request.get_header('X-runner-token'), 'runner-token')
        self.assertEqual(self.urlopen.call_args.kwargs, {'timeout': 17})
        self.assertEqual(
            json.loads(request.data), {'language': 'cpp', 'source': 'int main() {}', 'inputs': ['1 2'], 'seconds': 2},
        )

    def test_every_failure_is_the_same_to_the_website(self):
        refused = HTTPError('https://runner.example.test/execute', 401, 'Unauthorized', {}, BytesIO())
        for answer in (URLError('offline'), TimeoutError(), refused, BytesIO(b'not json'), BytesIO(b'{"cases": []}')):
            with self.subTest(answer=answer), self.assertRaises(RunnerUnavailable):
                self.run_with(answer)

    def test_it_is_optional(self):
        self.assertTrue(isolated_runner_configured())
        with override_settings(CODE_RUNNER_URL=''):
            self.assertFalse(isolated_runner_configured())


@override_settings(CODE_RUNNER_AUTOSTART=True, CODE_RUNNER_AUTOSTART_TIMEOUT_SECONDS=0, IS_PRODUCTION=False)
class LocalRunnerTests(SimpleTestCase):
    def starts(self, url='http://127.0.0.1:8765', port_open=False):
        with (
            patch.object(isolated, '_port_open', return_value=port_open),
            patch.object(isolated.subprocess, 'Popen') as popen, patch.object(isolated, '_local_process', None),
        ):
            isolated.ensure_local_runner_started(url)
        return popen.called

    def test_a_developer_need_not_start_it(self):
        self.assertTrue(self.starts())
        self.assertFalse(self.starts(port_open=True))
        self.assertFalse(self.starts('https://runner.example.test'))

    def test_production_never_starts_programs(self):
        with override_settings(IS_PRODUCTION=True):
            self.assertFalse(self.starts())


class LanguageTests(SimpleTestCase):
    def test_every_template_leaves_room_for_the_note(self):
        for code, language in LANGUAGES.items():
            with self.subTest(language=code):
                self.assertEqual(language.template.count('{note}'), 1)
