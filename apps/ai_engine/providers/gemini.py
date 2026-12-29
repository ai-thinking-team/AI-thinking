import json
import os
import re
from copy import deepcopy
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings

from ..exceptions import AIServiceUnavailable, InvalidAIResponse


MAX_RESPONSE_BYTES = 256_000
GEMINI_ENDPOINT = 'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent'

# Limits on lists and texts make the constraint so large that Gemini rejects the whole
# request (400) for longer answers. The answer is validated against them afterwards anyway.
_LEFT_OUT = ('additionalProperties', 'const', 'minItems', 'maxItems', 'minLength', 'maxLength')


def _gemini_compatible_schema(schema):
    compatible = deepcopy(schema or {})

    def simplify(value):
        if isinstance(value, dict):
            for keyword in _LEFT_OUT:
                value.pop(keyword, None)
            for nested in value.values():
                simplify(nested)
        elif isinstance(value, list):
            for nested in value:
                simplify(nested)

    simplify(compatible)
    return compatible


class GeminiProvider:
    """Gemini adapter for the generateContent endpoint. Returns untrusted structured data.

    Google's own library is not used: loading it takes the small server of the free plan
    half a minute, so the first answer after every restart came too late.
    """

    def __init__(self, *, api_key=None, model=None, timeout=None, opener=None):
        self.api_key = api_key or os.environ.get('GEMINI_API_KEY', '')
        self.model = model or getattr(settings, 'GEMINI_MODEL', 'gemini-flash-lite-latest')
        self.timeout = timeout or getattr(settings, 'GEMINI_TIMEOUT_SECONDS', 30)
        self._opener = opener or urlopen

    def generate(self, *, system_prompt, user_prompt, response_schema=None):
        if not self.api_key:
            raise AIServiceUnavailable('Gemini is not configured.')
        schema = {'responseJsonSchema': _gemini_compatible_schema(response_schema)} if response_schema else {}
        try:
            envelope = self._ask(system_prompt, user_prompt, **schema)
        except AIServiceUnavailable as exc:
            if exc.status != 400 or not response_schema:
                raise
            # Perhaps the schema is still too complex: describe it instead of enforcing it.
            envelope = self._ask(
                f'{system_prompt.rstrip()}\n\nReturn exactly one JSON object that follows this schema: '
                f'{json.dumps(response_schema, ensure_ascii=False)}',
                user_prompt,
            )
        try:
            parts = envelope['candidates'][0]['content']['parts']
            text = ''.join(part.get('text', '') for part in parts if not part.get('thought'))
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise InvalidAIResponse('Gemini returned no structured response.') from exc
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise InvalidAIResponse('Gemini returned invalid JSON.') from exc
        if not isinstance(parsed, dict):
            raise InvalidAIResponse('Gemini must return one JSON object.')
        return parsed

    def _thinking(self):
        """Thinking counts towards the output tokens and the timeout, so there is little of it."""
        if self.model.startswith('gemma-4'):  # knows only "minimal" and "high"
            return {'thinkingConfig': {'thinkingLevel': 'MINIMAL'}}
        # Models before Gemini 3 reject the parameter; Flash-Lite hardly thinks by default.
        if re.match(r'gemini-[12]\b', self.model) or 'lite' in self.model:
            return {}
        return {'thinkingConfig': {'thinkingLevel': 'LOW'}}

    def _ask(self, system_prompt, user_prompt, **schema):
        request = Request(
            GEMINI_ENDPOINT.format(model=self.model),
            data=json.dumps({
                'systemInstruction': {'parts': [{'text': system_prompt}]},
                'contents': [{'role': 'user', 'parts': [{'text': user_prompt}]}],
                'generationConfig': {
                    'responseMimeType': 'application/json',
                    # Study notes for one section are the longest answer; too few tokens cut the JSON off.
                    'maxOutputTokens': 8192,
                    'temperature': 0,
                    **self._thinking(),
                    **schema,
                },
            }).encode('utf-8'),
            headers={'x-goog-api-key': self.api_key, 'Content-Type': 'application/json'},
            method='POST',
        )
        try:
            with self._opener(request, timeout=self.timeout) as response:
                raw_response = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            raise AIServiceUnavailable('The Gemini service is unavailable.', status=exc.code) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise AIServiceUnavailable('The Gemini service is unavailable.') from exc
        if len(raw_response) > MAX_RESPONSE_BYTES:
            raise InvalidAIResponse('Gemini returned an oversized response.')
        try:
            return json.loads(raw_response)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise InvalidAIResponse('Gemini returned an invalid response envelope.') from exc
