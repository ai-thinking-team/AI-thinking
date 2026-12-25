import json
import threading
import time
from io import BytesIO
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from .client import generate_ai_response
from .health import probe_ai_provider
from .exceptions import AIServiceUnavailable, InvalidAIResponse
from .orchestrator import (
    orchestrate_diagnostic,
    orchestrate_diagnosis_evaluation,
    orchestrate_teach_back,
)
from .providers import fallback
from .providers.claude import ClaudeProvider
from .providers.deepseek import DeepSeekProvider
from .providers.fallback import FallbackProvider
from .providers.gemini import GeminiProvider, _gemini_compatible_schema
from .providers.groq import GroqProvider
from .schemas import (
    DiagnosticResponse,
    DiagnosisEvaluationResponse,
    HintResponse,
    TeachBackResponse,
    validate_diagnostic_response,
    validate_diagnosis_evaluation,
    validate_hint_response,
    validate_teach_back_response,
)


VALID_DIAGNOSTIC = {
    'possible_misconception': 'loop-value-misuse',
    'diagnostic_confidence': 0.7,
    'response_type': 'guiding_question',
    'message': 'What value does the loop variable hold?',
    'hint_level': 1,
    'should_reveal_solution': False,
}
TEACH_BACK_FIELDS = ('failure_reason', 'correction', 'concept')
VALID_TEACH_BACK = {
    'field_evaluations': [
        {'field': field, 'understood': True, 'feedback': ''}
        for field in TEACH_BACK_FIELDS
    ],
    'misconception_code': 'none',
    'follow_up_question': '',
}
VALID_DIAGNOSIS_EVALUATION = {
    'understood': False,
    'feedback': 'The answer does not connect the current item to the transformation.',
    'possible_misconception': 'loop-value-misuse',
    'diagnostic_confidence': 0.8,
    'response_type': 'concept_reminder',
    'message': 'Which current item should be transformed during this iteration?',
    'hint_level': 2,
    'should_reveal_solution': False,
}
VALID_HINT = {
    'possible_misconception': 'loop-value-misuse',
    'response_type': 'concept_reminder',
    'message': 'Which current item should be transformed?',
    'hint_level': 2,
    'should_reveal_solution': False,
}


class StaticProvider:
    def __init__(self, payload):
        self.payload = payload

    def generate(self, **kwargs):
        return self.payload


class InvalidThenValidProvider:
    def __init__(self):
        self.calls = 0

    def generate(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return {**VALID_TEACH_BACK, 'mastery': 'MASTERED'}
        return VALID_TEACH_BACK


class InvalidThenValidDiagnosisProvider:
    def __init__(self):
        self.calls = 0

    def generate(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return {**VALID_DIAGNOSIS_EVALUATION, 'mastery': 'MASTERED'}
        return VALID_DIAGNOSIS_EVALUATION


class BrokenProvider:
    def generate(self, **kwargs):
        raise RuntimeError('provider failed')


class UnavailableProvider:
    """Raises a recognized AIEngineError, unlike BrokenProvider's bare
    RuntimeError — for exercising FallbackProvider, which only falls
    through to the next provider on this kind of (expected) failure and
    lets anything else propagate as a real bug."""

    def generate(self, **kwargs):
        raise AIServiceUnavailable('provider unavailable')


class AIClientTests(SimpleTestCase):
    @override_settings(AI_PROVIDER_CLASS='')
    def test_missing_provider_fails_safely(self):
        with self.assertRaises(AIServiceUnavailable):
            generate_ai_response(system_prompt='system', user_prompt='learner')

    def test_unexpected_provider_exception_is_normalized(self):
        with self.assertRaises(AIServiceUnavailable):
            generate_ai_response(
                system_prompt='system',
                user_prompt='signals',
                provider=BrokenProvider(),
            )


class DiagnosticSchemaTests(SimpleTestCase):
    def test_valid_response_is_normalized(self):
        response = validate_diagnostic_response(
            VALID_DIAGNOSTIC,
            allowed_misconception_codes=('loop-value-misuse',),
        )
        self.assertIsInstance(response, DiagnosticResponse)
        self.assertFalse(hasattr(response, 'mastery'))

    def test_mastery_or_transition_fields_are_rejected(self):
        for unauthorized in ({'mastery': 'MASTERED'}, {'next_state': 'TRANSFER_TASK'}):
            with self.subTest(unauthorized=unauthorized):
                with self.assertRaises(InvalidAIResponse):
                    validate_diagnostic_response({**VALID_DIAGNOSTIC, **unauthorized})

    def test_solution_reveal_and_excess_hint_level_are_rejected(self):
        revealing = {**VALID_DIAGNOSTIC, 'should_reveal_solution': True}
        excessive = {
            **VALID_DIAGNOSTIC,
            'response_type': 'partial_method',
            'hint_level': 4,
        }
        for payload in (revealing, excessive):
            with self.subTest(payload=payload):
                with self.assertRaises(InvalidAIResponse):
                    validate_diagnostic_response(payload)

    def test_uncurated_misconception_code_is_rejected(self):
        with self.assertRaises(InvalidAIResponse):
            validate_diagnostic_response(
                {**VALID_DIAGNOSTIC, 'possible_misconception': 'invented-code'},
                allowed_misconception_codes=('loop-value-misuse',),
            )

    def test_multiple_questions_and_related_examples_are_rejected(self):
        invalid_messages = (
            'What value changes? When is it appended?',
            'For example, `for item in values`: what is item?',
        )
        for message in invalid_messages:
            with self.subTest(message=message):
                with self.assertRaises(InvalidAIResponse):
                    validate_diagnostic_response({**VALID_DIAGNOSTIC, 'message': message})


class DiagnosticOrchestratorTests(SimpleTestCase):
    def test_valid_provider_response_is_used(self):
        result = orchestrate_diagnostic(
            system_prompt='system',
            user_prompt='privacy-minimized signals',
            curated_fallback=VALID_DIAGNOSTIC,
            allowed_misconception_codes=('loop-value-misuse',),
            provider=StaticProvider(VALID_DIAGNOSTIC),
        )
        self.assertEqual(result.source, 'AI')
        self.assertEqual(result.response.message, VALID_DIAGNOSTIC['message'])

    def test_invalid_or_unavailable_provider_uses_curated_fallback(self):
        invalid = {**VALID_DIAGNOSTIC, 'mastery': 'MASTERED'}
        for provider in (StaticProvider(invalid), BrokenProvider()):
            with self.subTest(provider=type(provider).__name__):
                result = orchestrate_diagnostic(
                    system_prompt='system',
                    user_prompt='privacy-minimized signals',
                    curated_fallback=VALID_DIAGNOSTIC,
                    allowed_misconception_codes=('loop-value-misuse',),
                    provider=provider,
                )
                self.assertEqual(result.source, 'CURATED_FALLBACK')
                self.assertFalse(result.response.should_reveal_solution)
                self.assertTrue(result.failure_code)


class DiagnosisEvaluationSchemaTests(SimpleTestCase):
    options = {
        'allowed_misconception_codes': ('loop-value-misuse',),
        'response_type': 'concept_reminder',
        'hint_level': 2,
        'should_reveal_solution': False,
    }

    def test_valid_evaluation_is_normalized(self):
        response = validate_diagnosis_evaluation(
            VALID_DIAGNOSIS_EVALUATION,
            **self.options,
        )

        self.assertIsInstance(response, DiagnosisEvaluationResponse)
        self.assertFalse(response.understood)

    def test_understood_evaluation_does_not_require_an_unused_next_question(self):
        response = validate_diagnosis_evaluation(
            {
                **VALID_DIAGNOSIS_EVALUATION,
                'understood': True,
                'message': '',
            },
            **self.options,
        )

        self.assertTrue(response.understood)
        self.assertEqual(response.message, '')

    def test_ai_cannot_change_hint_level_reveal_or_workflow(self):
        invalid_payloads = (
            {**VALID_DIAGNOSIS_EVALUATION, 'hint_level': 4},
            {**VALID_DIAGNOSIS_EVALUATION, 'should_reveal_solution': True},
            {**VALID_DIAGNOSIS_EVALUATION, 'next_state': 'GUIDED_REVISION'},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(InvalidAIResponse):
                    validate_diagnosis_evaluation(payload, **self.options)

    def test_invalid_ai_evaluation_uses_curated_fallback(self):
        result = orchestrate_diagnosis_evaluation(
            system_prompt='evaluate semantically',
            user_prompt='privacy-minimized question and answer',
            curated_fallback=VALID_DIAGNOSIS_EVALUATION,
            provider=StaticProvider({**VALID_DIAGNOSIS_EVALUATION, 'mastery': 'MASTERED'}),
            **self.options,
        )

        self.assertEqual(result.source, 'CURATED_FALLBACK')
        self.assertTrue(result.failure_code)

    def test_invalid_structured_response_is_retried_once(self):
        provider = InvalidThenValidDiagnosisProvider()

        result = orchestrate_diagnosis_evaluation(
            system_prompt='evaluate semantically',
            user_prompt='privacy-minimized question and answer',
            curated_fallback=VALID_DIAGNOSIS_EVALUATION,
            provider=provider,
            **self.options,
        )

        self.assertEqual(result.source, 'AI')
        self.assertEqual(provider.calls, 2)


class HintResponseSchemaTests(SimpleTestCase):
    options = {
        'allowed_misconception_codes': ('loop-value-misuse',),
        'response_type': 'concept_reminder',
        'hint_level': 2,
        'should_reveal_solution': False,
    }

    def test_server_selected_hint_is_valid(self):
        response = validate_hint_response(VALID_HINT, **self.options)

        self.assertIsInstance(response, HintResponse)
        self.assertEqual(response.hint_level, 2)

    def test_ai_cannot_skip_level_or_reveal_solution_early(self):
        invalid_payloads = (
            {**VALID_HINT, 'hint_level': 4},
            {**VALID_HINT, 'should_reveal_solution': True},
            {**VALID_HINT, 'message': '```python\ndef double_numbers(values):\n    return values\n```'},
            {**VALID_HINT, 'next_state': 'TEACH_BACK'},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(InvalidAIResponse):
                    validate_hint_response(payload, **self.options)


class TeachBackSchemaTests(SimpleTestCase):
    def test_valid_response_evaluates_every_field_once(self):
        response = validate_teach_back_response(
            VALID_TEACH_BACK,
            expected_fields=TEACH_BACK_FIELDS,
            allowed_misconception_codes=('loop-value-misuse',),
        )

        self.assertIsInstance(response, TeachBackResponse)
        self.assertTrue(all(item.understood for item in response.field_evaluations))

    def test_missing_duplicate_and_unauthorized_fields_are_rejected(self):
        invalid_payloads = (
            {**VALID_TEACH_BACK, 'field_evaluations': VALID_TEACH_BACK['field_evaluations'][:-1]},
            {
                **VALID_TEACH_BACK,
                'field_evaluations': [
                    VALID_TEACH_BACK['field_evaluations'][0],
                    VALID_TEACH_BACK['field_evaluations'][0],
                    VALID_TEACH_BACK['field_evaluations'][2],
                ],
            },
            {**VALID_TEACH_BACK, 'next_state': 'TRANSFER_TASK'},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(InvalidAIResponse):
                    validate_teach_back_response(
                        payload,
                        expected_fields=TEACH_BACK_FIELDS,
                        allowed_misconception_codes=('loop-value-misuse',),
                    )

    def test_revision_feedback_requires_exactly_one_question(self):
        field_evaluations = [dict(item) for item in VALID_TEACH_BACK['field_evaluations']]
        field_evaluations[0] = {
            'field': 'failure_reason',
            'understood': False,
            'feedback': 'The iteration-to-result connection is missing.',
        }
        with self.assertRaises(InvalidAIResponse):
            validate_teach_back_response(
                {**VALID_TEACH_BACK, 'field_evaluations': field_evaluations},
                expected_fields=TEACH_BACK_FIELDS,
                allowed_misconception_codes=('loop-value-misuse',),
            )


class TeachBackOrchestratorTests(SimpleTestCase):
    def test_valid_ai_response_is_used_and_invalid_response_falls_back(self):
        for provider, expected_source in (
            (StaticProvider(VALID_TEACH_BACK), 'AI'),
            (StaticProvider({**VALID_TEACH_BACK, 'mastery': 'MASTERED'}), 'CURATED_FALLBACK'),
        ):
            with self.subTest(expected_source=expected_source):
                result = orchestrate_teach_back(
                    system_prompt='semantic rubric evaluation',
                    user_prompt='privacy-minimized answers',
                    curated_fallback=VALID_TEACH_BACK,
                    expected_fields=TEACH_BACK_FIELDS,
                    allowed_misconception_codes=('loop-value-misuse',),
                    provider=provider,
                )
                self.assertEqual(result.source, expected_source)

    def test_invalid_structured_teach_back_is_retried_once(self):
        provider = InvalidThenValidProvider()

        result = orchestrate_teach_back(
            system_prompt='semantic rubric evaluation',
            user_prompt='privacy-minimized answers',
            curated_fallback=VALID_TEACH_BACK,
            expected_fields=TEACH_BACK_FIELDS,
            allowed_misconception_codes=('loop-value-misuse',),
            provider=provider,
        )

        self.assertEqual(result.source, 'AI')
        self.assertEqual(provider.calls, 2)


class AIProviderHealthTests(SimpleTestCase):
    @override_settings(AI_PROVIDER_CLASS='')
    def test_unconfigured_provider_reports_fallback_without_network(self):
        result = probe_ai_provider()

        self.assertFalse(result['available'])
        self.assertEqual(result['code'], 'NOT_CONFIGURED')

    def test_structured_probe_reports_available(self):
        result = probe_ai_provider(provider=StaticProvider({'status': 'ok'}))

        self.assertTrue(result['available'])
        self.assertEqual(result['code'], 'OK')

    def test_provider_failure_returns_safe_diagnostics(self):
        result = probe_ai_provider(provider=BrokenProvider())

        self.assertFalse(result['available'])
        self.assertEqual(result['code'], 'AIServiceUnavailable')
        self.assertNotIn('key', result['message'].casefold())


class GeminiProviderTests(SimpleTestCase):
    schema = {'type': 'object', 'required': ['status'], 'properties': {'status': {'type': 'string'}}}

    @staticmethod
    def answer(*parts):
        return BytesIO(json.dumps({'candidates': [{'content': {'parts': list(parts)}}]}).encode())

    def ask(self, *answers, model='gemini-test-model', schema=None):
        """(result, sent requests); the answers are given in turn."""
        self.opener = Mock(side_effect=answers)
        return GeminiProvider(api_key='test-key', model=model, timeout=7, opener=self.opener).generate(
            system_prompt='system', user_prompt='privacy-minimized signals', response_schema=schema,
        )

    def sent(self):
        return [json.loads(call.args[0].data) for call in self.opener.call_args_list]

    def test_gemini_uses_structured_json_without_schema_controlling_mastery(self):
        result = self.ask(
            self.answer({'text': json.dumps(VALID_DIAGNOSTIC)}), schema=DiagnosticResponse.schema_contract(),
        )

        self.assertEqual(result, VALID_DIAGNOSTIC)
        request = self.opener.call_args.args[0]
        self.assertEqual(
            request.full_url,
            'https://generativelanguage.googleapis.com/v1beta/models/gemini-test-model:generateContent',
        )
        self.assertEqual(request.get_header('X-goog-api-key'), 'test-key')
        self.assertEqual(self.opener.call_args.kwargs['timeout'], 7)
        [sent] = self.sent()
        self.assertEqual(sent['systemInstruction'], {'parts': [{'text': 'system'}]})
        self.assertEqual(sent['contents'], [{'role': 'user', 'parts': [{'text': 'privacy-minimized signals'}]}])
        config = sent['generationConfig']
        self.assertEqual(config['responseMimeType'], 'application/json')
        self.assertEqual(config['maxOutputTokens'], 8192)
        encoded_schema = json.dumps(config['responseJsonSchema'])
        self.assertNotIn('additionalProperties', encoded_schema)
        self.assertNotIn('const', encoded_schema)

    def test_schema_leaves_out_the_limits_that_make_gemini_reject_it(self):
        schema = TeachBackResponse.schema_contract(expected_fields=['a'], allowed_misconception_codes=['b'])

        encoded = json.dumps(_gemini_compatible_schema(schema))
        self.assertNotRegex(encoded, 'minItems|maxItems|additionalProperties')
        self.assertIn('"required": ["', encoded)
        self.assertIn('maxItems', json.dumps(schema))

    def test_a_rejected_schema_is_described_in_the_prompt_instead(self):
        def rejected():
            return HTTPError('https://gemini.test', 400, 'schema too complex', {}, BytesIO())

        self.assertEqual(
            self.ask(rejected(), self.answer({'text': '{"status": "ok"}'}), schema=self.schema), {'status': 'ok'},
        )
        first, second = self.sent()
        self.assertIn('responseJsonSchema', first['generationConfig'])
        self.assertNotIn('responseJsonSchema', second['generationConfig'])
        self.assertIn(json.dumps(self.schema), second['systemInstruction']['parts'][0]['text'])

        with self.assertRaises(AIServiceUnavailable) as failure:
            self.ask(rejected(), rejected(), schema=self.schema)
        self.assertEqual(failure.exception.status, 400)

    def test_failures_keep_what_the_fallback_needs(self):
        for error, status in (
            (HTTPError('https://gemini.test', 404, 'secret detail', {}, BytesIO()), 404),
            (HTTPError('https://gemini.test', 503, 'secret detail', {}, BytesIO()), 503),
            (OSError('offline'), None), (TimeoutError('slow'), None),
        ):
            with self.subTest(error=str(error)), self.assertRaises(AIServiceUnavailable) as failure:
                self.ask(error, schema=self.schema)
            self.assertEqual(failure.exception.status, status)
            self.assertNotIn('secret', str(failure.exception))
            self.opener.assert_called_once()

    def test_unusable_answers_are_rejected(self):
        for answer in (
            BytesIO(b'not json'), BytesIO(b'{}'), BytesIO(b'{"candidates": [{"finishReason": "SAFETY"}]}'),
            self.answer(), self.answer({'text': '{"cut": "of'}), self.answer({'text': '[1]'}),
            BytesIO(b' ' * 300_000),
        ):
            with self.subTest(answer=answer.getvalue()[:40]), self.assertRaises(InvalidAIResponse):
                self.ask(answer)

    def test_thoughts_are_not_part_of_the_answer(self):
        answer = self.answer({'text': 'Let me think', 'thought': True}, {'text': '{"status":'}, {'text': ' "ok"}'})
        self.assertEqual(self.ask(answer), {'status': 'ok'})

    @patch.dict('os.environ', {'GEMINI_API_KEY': ''})
    def test_missing_key_fails_safely(self):
        opener = Mock()
        with self.assertRaises(AIServiceUnavailable):
            GeminiProvider(opener=opener).generate(system_prompt='s', user_prompt='u')
        opener.assert_not_called()

    def test_thinking_level_is_only_sent_to_models_that_accept_it(self):
        for model, level in (
            ('gemini-flash-latest', 'LOW'), ('gemini-3.8-flash', 'LOW'), ('gemini-10-flash', 'LOW'),
            ('gemini-2.5-flash', None), ('gemini-2.0-flash', None), ('gemini-flash-lite-latest', None),
            ('gemma-4-26b-a4b-it', 'MINIMAL'),
        ):
            with self.subTest(model=model):
                self.ask(self.answer({'text': '{}'}), model=model)
                self.assertEqual(
                    self.sent()[0]['generationConfig'].get('thinkingConfig'), level and {'thinkingLevel': level},
                )


class ClaudeProviderTests(SimpleTestCase):
    """The real SDK with a fake connection, so the request itself is checked."""

    SCHEMA = {
        'type': 'object',
        'required': ['points'],
        'properties': {'points': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 5}},
    }

    def ask(self, *answers, model='claude-test', schema=SCHEMA):
        import anthropic
        import httpx2

        self.requests = []
        answers = iter(answers)

        def handle(request):
            self.requests.append(request)
            answer = next(answers)
            return answer if isinstance(answer, httpx2.Response) else httpx2.Response(200, json=answer)

        client = anthropic.Anthropic(
            api_key='test-key', max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handle)),
        )
        return ClaudeProvider(model=model, client=client).generate(
            system_prompt='system', user_prompt='learner', response_schema=schema,
        )

    @staticmethod
    def message(*texts, stop_reason='end_turn'):
        return {
            'id': 'msg_1', 'type': 'message', 'role': 'assistant', 'model': 'claude-test',
            'content': [
                {'type': 'thinking', 'thinking': '', 'signature': 's'},
                *({'type': 'text', 'text': text} for text in texts),
            ],
            'stop_reason': stop_reason, 'stop_sequence': None,
            'usage': {'input_tokens': 1, 'output_tokens': 1},
        }

    def test_asks_for_a_structured_answer_with_little_thinking(self):
        self.assertEqual(self.ask(self.message('{"points": ["a"]}')), {'points': ['a']})

        request = self.requests[0]
        body = json.loads(request.content)
        self.assertIn('test-key', request.headers['authorization'])
        self.assertIn('server-side-fallback', request.headers['anthropic-beta'])
        self.assertEqual(body['fallbacks'], 'default')
        self.assertEqual((body['model'], body['system']), ('claude-test', 'system'))
        self.assertEqual(body['messages'], [{'role': 'user', 'content': 'learner'}])
        self.assertEqual(body['output_config']['effort'], 'low')
        schema = body['output_config']['format']['schema']
        self.assertIs(schema['additionalProperties'], False)
        self.assertNotIn('maxItems', schema['properties']['points'])
        self.assertFalse({'temperature', 'thinking', 'tool_choice'} & set(body))

    def test_haiku_is_asked_without_the_refusal_fallback(self):
        self.ask(self.message('{}'), model='claude-haiku-test')
        self.assertNotIn('fallbacks', json.loads(self.requests[0].content))
        self.assertNotIn('anthropic-beta', self.requests[0].headers)

    def test_unusable_answers_are_rejected(self):
        for answer in (
            self.message('{"points": [', stop_reason='max_tokens'),
            self.message('{}', stop_reason='refusal'),
            self.message('{}', stop_reason='schema_enforcement_failed'),
            self.message(),
            self.message('Sorry'),
        ):
            with self.subTest(answer=answer), self.assertRaises(InvalidAIResponse):
                self.ask(answer)

    def test_failures_keep_what_the_fallback_needs(self):
        import httpx2

        error = {'type': 'error', 'error': {'type': 'x', 'message': 'secret detail'}}
        for status, headers, wait in ((401, {}, None), (402, {}, None), (429, {'retry-after': '7'}, 7), (529, {}, None)):
            with self.subTest(status=status), self.assertRaises(AIServiceUnavailable) as failure:
                self.ask(httpx2.Response(status, json=error, headers=headers))
            self.assertEqual((failure.exception.status, failure.exception.retry_after), (status, wait))
            self.assertNotIn('secret', str(failure.exception))

    def test_connection_failure_is_normalized(self):
        import anthropic
        import httpx2

        def fail(request):
            raise httpx2.ReadTimeout('slow', request=request)

        client = anthropic.Anthropic(
            api_key='test-key', max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(fail)),
        )
        with self.assertRaises(AIServiceUnavailable):
            ClaudeProvider(client=client).generate(system_prompt='s', user_prompt='u')

    @patch.dict('os.environ', {'ANTHROPIC_API_KEY': ''})
    def test_missing_key_fails_safely(self):
        with self.assertRaises(AIServiceUnavailable):
            ClaudeProvider().generate(system_prompt='s', user_prompt='u')

    def test_every_schema_of_the_app_is_accepted_by_the_sdk(self):
        from anthropic import transform_schema

        hint = {'response_type': 'guiding_question', 'hint_level': 1, 'should_reveal_solution': False}
        for schema in (
            DiagnosticResponse.schema_contract(allowed_misconception_codes=['a']),
            TeachBackResponse.schema_contract(expected_fields=['a'], allowed_misconception_codes=['b']),
            HintResponse.schema_contract(allowed_misconception_codes=['a'], **hint),
        ):
            sent = transform_schema(schema)
            self.assertEqual(sent['type'], 'object')
            self.assertEqual(set(sent['properties']), set(schema['properties']))


class DeepSeekProviderTests(SimpleTestCase):
    class Response:
        def __init__(self, payload):
            self.payload = json.dumps(payload).encode('utf-8')

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def read(self, size=-1):
            return BytesIO(self.payload).read(size)

    def provider_for(self, envelope):
        opener = Mock(return_value=self.Response(envelope))
        provider = DeepSeekProvider(
            api_key='test-key',
            model='deepseek-test-model',
            base_url='https://deepseek.test',
            timeout=7,
            opener=opener,
        )
        return provider, opener

    def test_deepseek_requests_json_and_returns_parsed_object(self):
        provider, opener = self.provider_for({
            'choices': [{
                'finish_reason': 'stop',
                'message': {'content': json.dumps(VALID_DIAGNOSTIC)},
            }],
        })
        schema = DiagnosticResponse.schema_contract(
            allowed_misconception_codes=('loop-value-misuse',),
        )

        result = provider.generate(
            system_prompt='Ask one focused question.',
            user_prompt='privacy-minimized signals',
            response_schema=schema,
        )

        self.assertEqual(result, VALID_DIAGNOSTIC)
        sent_request = opener.call_args.args[0]
        sent_payload = json.loads(sent_request.data)
        self.assertEqual(sent_request.full_url, 'https://deepseek.test/chat/completions')
        self.assertEqual(sent_payload['model'], 'deepseek-test-model')
        self.assertEqual(sent_payload['thinking'], {'type': 'disabled'})
        self.assertEqual(sent_payload['response_format'], {'type': 'json_object'})
        self.assertEqual(sent_payload['messages'][1]['content'], 'privacy-minimized signals')
        self.assertIn('valid JSON object', sent_payload['messages'][0]['content'])
        self.assertIn('possible_misconception', sent_payload['messages'][0]['content'])
        self.assertEqual(opener.call_args.kwargs['timeout'], 7)

    def test_empty_malformed_and_truncated_responses_fail_closed(self):
        envelopes = (
            {
                'choices': [{
                    'finish_reason': 'stop',
                    'message': {'content': ''},
                }],
            },
            {
                'choices': [{
                    'finish_reason': 'stop',
                    'message': {'content': '{invalid'},
                }],
            },
            {
                'choices': [{
                    'finish_reason': 'length',
                    'message': {'content': json.dumps(VALID_DIAGNOSTIC)},
                }],
            },
        )
        for envelope in envelopes:
            with self.subTest(envelope=envelope):
                provider, _ = self.provider_for(envelope)
                with self.assertRaises(InvalidAIResponse):
                    provider.generate(
                        system_prompt='Return JSON.',
                        user_prompt='signals',
                        response_schema={},
                    )

    @patch.dict('os.environ', {'DEEPSEEK_API_KEY': ''})
    def test_missing_key_fails_safely(self):
        provider = DeepSeekProvider(api_key='', opener=Mock())
        with self.assertRaises(AIServiceUnavailable):
            provider.generate(
                system_prompt='Return JSON.',
                user_prompt='signals',
                response_schema={},
            )

    def test_transport_failure_is_normalized(self):
        provider = DeepSeekProvider(
            api_key='test-key',
            opener=Mock(side_effect=OSError('offline')),
        )

        with self.assertRaises(AIServiceUnavailable):
            provider.generate(
                system_prompt='Return JSON.',
                user_prompt='signals',
                response_schema={},
            )

    def test_unauthorized_fields_are_rejected_by_existing_schema_validator(self):
        provider, _ = self.provider_for({
            'choices': [{
                'finish_reason': 'stop',
                'message': {'content': json.dumps({
                    **VALID_DIAGNOSTIC,
                    'mastery': 'MASTERED',
                })},
            }],
        })
        payload = provider.generate(
            system_prompt='Return JSON.',
            user_prompt='signals',
            response_schema=DiagnosticResponse.schema_contract(),
        )

        with self.assertRaises(InvalidAIResponse):
            validate_diagnostic_response(payload)


class GroqProviderTests(SimpleTestCase):
    """Same OpenAI-compatible Chat Completions contract as DeepSeek — see
    DeepSeekProviderTests above, which this mirrors closely."""

    class Response:
        def __init__(self, payload):
            self.payload = json.dumps(payload).encode('utf-8')

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

        def read(self, size=-1):
            return BytesIO(self.payload).read(size)

    def provider_for(self, envelope):
        opener = Mock(return_value=self.Response(envelope))
        provider = GroqProvider(
            api_key='test-key',
            model='groq-test-model',
            timeout=7,
            opener=opener,
        )
        return provider, opener

    def test_groq_requests_json_and_returns_parsed_object(self):
        provider, opener = self.provider_for({
            'choices': [{
                'finish_reason': 'stop',
                'message': {'content': json.dumps(VALID_DIAGNOSTIC)},
            }],
        })
        schema = DiagnosticResponse.schema_contract(
            allowed_misconception_codes=('loop-value-misuse',),
        )

        result = provider.generate(
            system_prompt='Ask one focused question.',
            user_prompt='privacy-minimized signals',
            response_schema=schema,
        )

        self.assertEqual(result, VALID_DIAGNOSTIC)
        sent_request = opener.call_args.args[0]
        sent_payload = json.loads(sent_request.data)
        self.assertEqual(sent_request.full_url, 'https://api.groq.com/openai/v1/chat/completions')
        self.assertEqual(sent_request.get_header('User-agent'), 'Mozilla/5.0')
        self.assertEqual(sent_payload['model'], 'groq-test-model')
        self.assertNotIn('reasoning_effort', sent_payload)
        self.assertEqual(sent_payload['response_format'], {'type': 'json_object'})
        self.assertEqual(sent_payload['messages'][1]['content'], 'privacy-minimized signals')
        self.assertIn('valid JSON object', sent_payload['messages'][0]['content'])
        self.assertEqual(opener.call_args.kwargs['timeout'], 7)

    def test_empty_malformed_and_truncated_responses_fail_closed(self):
        envelopes = (
            {
                'choices': [{
                    'finish_reason': 'stop',
                    'message': {'content': ''},
                }],
            },
            {
                'choices': [{
                    'finish_reason': 'stop',
                    'message': {'content': '{invalid'},
                }],
            },
            {
                'choices': [{
                    'finish_reason': 'length',
                    'message': {'content': json.dumps(VALID_DIAGNOSTIC)},
                }],
            },
        )
        for envelope in envelopes:
            with self.subTest(envelope=envelope):
                provider, _ = self.provider_for(envelope)
                with self.assertRaises(InvalidAIResponse):
                    provider.generate(
                        system_prompt='Return JSON.',
                        user_prompt='signals',
                        response_schema={},
                    )

    @patch.dict('os.environ', {'GROQ_API_KEY': ''})
    def test_missing_key_fails_safely(self):
        provider = GroqProvider(api_key='', opener=Mock())
        with self.assertRaises(AIServiceUnavailable):
            provider.generate(
                system_prompt='Return JSON.',
                user_prompt='signals',
                response_schema={},
            )

    def test_transport_failure_is_normalized(self):
        provider = GroqProvider(
            api_key='test-key',
            opener=Mock(side_effect=OSError('offline')),
        )

        with self.assertRaises(AIServiceUnavailable):
            provider.generate(
                system_prompt='Return JSON.',
                user_prompt='signals',
                response_schema={},
            )


    def test_default_model_is_asked_to_reason_briefly(self):
        _provider, opener = self.provider_for({
            'choices': [{'finish_reason': 'stop', 'message': {'content': '{"status": "ok"}'}}],
        })
        GroqProvider(api_key='test-key', opener=opener).generate(system_prompt='Return JSON.', user_prompt='signals')

        sent_payload = json.loads(opener.call_args.args[0].data)
        self.assertEqual(sent_payload['model'], 'openai/gpt-oss-120b')
        self.assertEqual(sent_payload['reasoning_effort'], 'low')

    def test_rejection_carries_the_status_and_the_requested_wait(self):
        for provider_class in (GroqProvider, DeepSeekProvider):
            for headers, wait in (({'Retry-After': '7'}, 7), ({'Retry-After': 'soon'}, None), ({}, None), (None, None)):
                with self.subTest(provider=provider_class.__name__, headers=headers):
                    error = HTTPError('https://ai.test', 429, 'Too many requests', headers, None)
                    provider = provider_class(api_key='test-key', opener=Mock(side_effect=error))
                    with self.assertRaises(AIServiceUnavailable) as caught:
                        provider.generate(system_prompt='Return JSON.', user_prompt='signals')
                    self.assertEqual((caught.exception.status, caught.exception.retry_after), (429, wait))


class FallbackProviderTests(SimpleTestCase):
    """FallbackProvider — apps.ai_engine.providers.fallback — tries each
    configured provider in turn, only moving on when one raises an
    AIEngineError (config/transport/invalid-response failure)."""

    def test_first_working_provider_wins_without_touching_the_rest(self):
        first = StaticProvider(VALID_DIAGNOSTIC)
        second = BrokenProvider()
        provider = FallbackProvider(providers=[first, second])

        result = provider.generate(system_prompt='system', user_prompt='learner')

        self.assertEqual(result, VALID_DIAGNOSTIC)

    def test_falls_through_to_the_next_provider_on_failure(self):
        first = UnavailableProvider()
        second = StaticProvider(VALID_DIAGNOSTIC)
        provider = FallbackProvider(providers=[first, second])

        with self.assertLogs('apps.ai_engine.providers.fallback', 'INFO') as logs:
            result = provider.generate(system_prompt='system', user_prompt='learner')

        self.assertEqual(result, VALID_DIAGNOSTIC)
        self.assertRegex(logs.output[0], r'StaticProvider answered after \d')

    def test_does_not_fall_through_on_an_unrecognized_provider_bug(self):
        # Only AIEngineError (a provider genuinely being unavailable/
        # invalid) triggers fallback — anything else is a real bug and
        # must propagate immediately, not get silently swallowed.
        provider = FallbackProvider(providers=[BrokenProvider(), StaticProvider(VALID_DIAGNOSTIC)])

        with self.assertRaises(RuntimeError):
            provider.generate(system_prompt='system', user_prompt='learner')

    def test_raises_the_last_error_when_every_provider_fails(self):
        provider = FallbackProvider(providers=[UnavailableProvider(), UnavailableProvider()])

        with self.assertRaises(AIServiceUnavailable):
            provider.generate(system_prompt='system', user_prompt='learner')

    def test_no_providers_configured_fails_safely(self):
        provider = FallbackProvider(providers=[])

        with self.assertRaises(AIServiceUnavailable):
            provider.generate(system_prompt='system', user_prompt='learner')

    @patch.dict(
        'os.environ',
        {
            'ANTHROPIC_API_KEY': 'sk-test', 'GEMINI_API_KEY': 'gm-test', 'GROQ_API_KEY': 'gsk-test',
            'DEEPSEEK_API_KEY': '',
        },
        clear=True,
    )
    @override_settings(GEMINI_MODEL='main', GEMINI_BACKUP_MODELS=['backup', 'main'])
    def test_default_chain_is_built_from_configured_keys_in_priority_order(self):
        provider = FallbackProvider()
        self.assertEqual(
            [fallback._name(p) for p in provider._providers],
            [
                f'ClaudeProvider {settings.CLAUDE_MODEL}',
                'GeminiProvider main',
                'GeminiProvider backup',
                'GroqProvider openai/gpt-oss-120b',
            ],
        )

    @override_settings(AI_PROVIDER_CLASS='apps.ai_engine.providers.fallback.FallbackProvider')
    @patch.dict('os.environ', {
        'ANTHROPIC_API_KEY': '', 'GEMINI_API_KEY': '', 'GROQ_API_KEY': 'gsk-test', 'DEEPSEEK_API_KEY': '',
    })
    def test_generate_ai_response_uses_the_fallback_chain_end_to_end(self):
        with patch(
            'apps.ai_engine.providers.groq.GroqProvider.generate',
            return_value=VALID_DIAGNOSTIC,
        ) as mock_generate:
            result = generate_ai_response(system_prompt='system', user_prompt='learner')

        self.assertEqual(result, VALID_DIAGNOSTIC)
        mock_generate.assert_called_once()


REAL_MONOTONIC = time.monotonic


class RestingProviderTests(SimpleTestCase):
    """A provider that failed is left out for a while, so learners do not
    wait for the same timeout on every request."""

    class First:
        generate = Mock()

    class Second:
        generate = Mock()

    def setUp(self):
        self.First.generate = Mock(return_value={'from': 'first'})
        self.Second.generate = Mock(return_value={'from': 'second'})
        self.now = 1000
        for patcher in (
            patch.dict(fallback._resting, clear=True),
            patch.object(fallback, '_default_providers', lambda: [self.First(), self.Second()]),
            patch.object(fallback.time, 'monotonic', lambda: self.now),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def ask(self):
        return FallbackProvider().generate(system_prompt='system', user_prompt='learner')

    def test_unreachable_provider_is_skipped_until_it_has_rested(self):
        for error, rest in (
            (AIServiceUnavailable('timeout'), 60),
            (AIServiceUnavailable('busy', status=503), 15),
            (AIServiceUnavailable('limit', status=429, retry_after=5), 5),
            (AIServiceUnavailable('limit', status=429, retry_after=90000), 600),
            (AIServiceUnavailable('unknown model', status=404), 600),
        ):
            with self.subTest(error=str(error), rest=rest):
                self.now += 10_000
                self.First.generate = Mock(side_effect=error)
                with self.assertLogs(fallback.logger, 'WARNING') as logs:
                    self.assertEqual(self.ask(), {'from': 'second'})
                self.assertIn('First failed', logs.output[0])
                self.now += rest - 1
                self.assertEqual(self.ask(), {'from': 'second'})
                self.assertEqual(self.First.generate.call_count, 1)
                self.now += 1
                self.First.generate = Mock(return_value={'from': 'first'})
                self.assertEqual(self.ask(), {'from': 'first'})

    def test_a_rejected_request_does_not_make_a_provider_rest(self):
        self.First.generate = Mock(side_effect=[AIServiceUnavailable('schema', status=400), {'from': 'first'}])
        with self.assertLogs(fallback.logger, 'WARNING') as logs:
            self.assertEqual(self.ask(), {'from': 'second'})
        self.assertIn('First rejected a request (400)', logs.output[0])
        self.assertEqual(self.ask(), {'from': 'first'})

    def test_failures_in_a_row_make_the_rest_longer_until_it_answers(self):
        def refuse_late(**_kwargs):
            self.now += 10
            raise AIServiceUnavailable('busy', status=503)

        refuse_quickly = AIServiceUnavailable('busy', status=503)
        for failure, rests in (
            (AIServiceUnavailable('timeout'), (60, 120, 240, 480, 600, 600)),
            (refuse_late, (60, 120, 240, 480, 600, 600)),
            (refuse_quickly, (15, 30, 60, 60)),
        ):
            with self.subTest(failure=failure):
                fallback._resting.clear()
                for rest in (*rests, None, rests[0]):
                    if rest is None:
                        self.First.generate = Mock(return_value={'from': 'first'})
                        self.assertEqual(self.ask(), {'from': 'first'})
                        continue
                    self.First.generate = Mock(side_effect=failure)
                    with self.assertLogs(fallback.logger, 'WARNING') as logs:
                        self.assertEqual(self.ask(), {'from': 'second'})
                    self.assertIn(f'skipped for {rest} seconds', logs.output[0])
                    self.now += rest

    def test_failures_at_the_same_time_count_once(self):
        for now, asked_at, rest in ((1030, 1000, 60), (1031, 1002, 60), (1032, 1029, 60), (1110, 1100, 120)):
            with self.subTest(asked_at=asked_at):
                self.now = now
                fallback._rest('First', AIServiceUnavailable('Too slow.'), now - asked_at)
                self.assertEqual(fallback._resting['First'][1], rest)
        self.assertEqual(fallback._resting['First'][0], 1110 + 120)

    def test_one_model_resting_leaves_the_same_providers_other_model_available(self):
        main, backup = self.First(), self.First()
        main.model, backup.model = 'main', 'backup'
        main.generate = Mock(side_effect=AIServiceUnavailable('busy', status=503))
        backup.generate = Mock(return_value={'from': 'backup'})
        with patch.object(fallback, '_default_providers', lambda: [main, backup]):
            with self.assertLogs(fallback.logger, 'WARNING'):
                self.assertEqual(self.ask(), {'from': 'backup'})
            self.assertEqual(self.ask(), {'from': 'backup'})
        main.generate.assert_called_once()

    def test_fails_at_once_while_every_provider_rests(self):
        self.First.generate.side_effect = self.Second.generate.side_effect = AIServiceUnavailable('down')
        with self.assertLogs(fallback.logger, 'WARNING'), self.assertRaises(AIServiceUnavailable):
            self.ask()
        with self.assertRaises(AIServiceUnavailable):
            self.ask()
        self.assertEqual((self.First.generate.call_count, self.Second.generate.call_count), (1, 1))

    def test_the_error_says_when_the_first_provider_is_asked_again(self):
        for first, second, expected in (
            (AIServiceUnavailable('busy', status=503), AIServiceUnavailable('key', status=401), 15),
            (AIServiceUnavailable('key', status=401), AIServiceUnavailable('timeout'), 60),
            (AIServiceUnavailable('credit', status=402), AIServiceUnavailable('key', status=401), 600),
            # A rejected request would be rejected again, so there is nothing to wait for.
            (AIServiceUnavailable('schema', status=400), AIServiceUnavailable('schema', status=400), None),
        ):
            with self.subTest(first=str(first), second=str(second)):
                self.now += 10_000
                fallback._resting.clear()
                self.First.generate = Mock(side_effect=first)
                self.Second.generate = Mock(side_effect=second)
                with self.assertLogs(fallback.logger, 'WARNING'), self.assertRaises(AIServiceUnavailable) as failed:
                    self.ask()
                self.assertEqual(failed.exception.retry_after, expected)
                if expected:
                    self.now += 5
                    with self.assertRaises(AIServiceUnavailable) as failed:
                        self.ask()
                    self.assertEqual(failed.exception.retry_after, expected - 5)

    def test_a_provider_that_rested_while_the_next_was_asked_can_be_asked_at_once(self):
        def refuse_late(**_kwargs):
            self.now += 20
            raise AIServiceUnavailable('busy', status=504)

        self.First.generate = Mock(side_effect=AIServiceUnavailable('busy', status=503))
        self.Second.generate = Mock(side_effect=refuse_late)
        with self.assertLogs(fallback.logger, 'WARNING'), self.assertRaises(AIServiceUnavailable) as failed:
            self.ask()
        self.assertEqual(failed.exception.retry_after, 1)

    def test_unusable_answer_does_not_make_a_provider_rest(self):
        self.First.generate.side_effect = [InvalidAIResponse('cut off'), {'from': 'first'}]
        self.assertEqual(self.ask(), {'from': 'second'})
        self.assertEqual(self.ask(), {'from': 'first'})

    def test_the_next_provider_overtakes_a_slow_one(self):
        late = threading.Event()
        self.addCleanup(late.set)
        self.First.generate = Mock(side_effect=lambda **_: late.wait(5) and {'from': 'first'})
        with patch.object(fallback, 'ASK_NEXT_AFTER_SECONDS', .02):
            with self.assertLogs(fallback.logger, 'WARNING') as logs:
                self.assertEqual(self.ask(), {'from': 'second'})
            self.assertIn('First failed (no answer); skipped for 60 seconds', logs.output[0])
            self.assertEqual(self.ask(), {'from': 'second'})
        self.First.generate.assert_called_once()

    def test_a_provider_can_ask_for_more_time(self):
        self.First.ask_next_after = 5
        self.addCleanup(delattr, self.First, 'ask_next_after')
        self.First.generate = Mock(side_effect=lambda **_: time.sleep(.1) or {'from': 'first'})
        with patch.object(fallback, 'ASK_NEXT_AFTER_SECONDS', .02):
            self.assertEqual(self.ask(), {'from': 'first'})
        self.Second.generate.assert_not_called()

    def test_a_slow_provider_still_answers_when_the_next_one_fails(self):
        failed = threading.Event()

        def fail(**_kwargs):
            failed.set()
            raise AIServiceUnavailable('down')

        self.First.generate = Mock(side_effect=lambda **_: failed.wait(5) and {'from': 'first'})
        self.Second.generate = Mock(side_effect=fail)
        with patch.object(fallback, 'ASK_NEXT_AFTER_SECONDS', .02), self.assertLogs(fallback.logger, 'WARNING'):
            self.assertEqual(self.ask(), {'from': 'first'})

    def test_no_learner_waits_for_providers_that_never_answer(self):
        late = threading.Event()
        self.addCleanup(late.set)
        self.First.generate = self.Second.generate = Mock(side_effect=lambda **_: late.wait(5))
        with (
            patch.object(fallback, 'ASK_NEXT_AFTER_SECONDS', .02),
            patch.object(fallback, 'GIVE_UP_AFTER_SECONDS', .05),
            patch.object(fallback.time, 'monotonic', REAL_MONOTONIC),
            self.assertLogs(fallback.logger, 'WARNING') as logs,
            self.assertRaises(AIServiceUnavailable),
        ):
            self.ask()
        self.assertEqual(len(logs.output), 2)

    def test_no_further_provider_after_a_very_slow_one(self):
        def slow(**_kwargs):
            self.now += 50
            raise AIServiceUnavailable('timeout')

        self.First.generate = Mock(side_effect=slow)
        with self.assertLogs(fallback.logger, 'WARNING'), self.assertRaises(AIServiceUnavailable):
            self.ask()
        self.Second.generate.assert_not_called()
