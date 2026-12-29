import json
import os

from django.conf import settings

from ..exceptions import AIServiceUnavailable, InvalidAIResponse


class ClaudeProvider:
    """Claude through the official Anthropic SDK. Returns untrusted structured data like the
    other providers; the callers' validators check it."""

    # Study notes and quizzes are long answers; within the usual 8 seconds Claude would lose
    # to the next provider although it works.
    ask_next_after = 20

    def __init__(self, *, api_key=None, model=None, timeout=None, client=None):
        self.api_key = api_key or os.environ.get('ANTHROPIC_API_KEY', '')
        self.model = model or settings.CLAUDE_MODEL
        self.timeout = timeout or settings.CLAUDE_TIMEOUT_SECONDS
        self._client = client

    def _get_client(self):
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise AIServiceUnavailable('Claude is not configured.')
        try:
            import anthropic
        except ImportError as exc:
            raise AIServiceUnavailable('The Anthropic SDK is not installed.') from exc
        # One quick retry for a short overload; then the next provider takes over.
        self._client = anthropic.Anthropic(api_key=self.api_key, timeout=self.timeout, max_retries=1)
        return self._client

    def generate(self, *, system_prompt, user_prompt, response_schema=None):
        client = self._get_client()
        import anthropic

        # Learners wait for every answer, so the model thinks briefly.
        output_config = {'effort': 'low'}
        if response_schema:
            output_config['format'] = {
                'type': 'json_schema',
                'schema': anthropic.transform_schema(response_schema),
            }
        # Safety filters can decline harmless biology or security slides; another Claude model
        # then answers within the same request. Haiku models do not offer that.
        refusal_fallback = {} if 'haiku' in self.model else {
            'betas': ['server-side-fallback-2026-07-01'],
            'fallbacks': 'default',
        }
        try:
            response = client.beta.messages.create(
                model=self.model,
                # Includes thinking. Too few tokens cut the JSON off.
                max_tokens=8192,
                system=system_prompt,
                messages=[{'role': 'user', 'content': user_prompt}],
                output_config=output_config,
                **refusal_fallback,
            )
        except anthropic.APIStatusError as exc:
            wait = exc.response.headers.get('retry-after', '')
            raise AIServiceUnavailable(
                'The Claude request failed.',
                status=exc.status_code,
                retry_after=int(wait) if wait.isdecimal() else None,
            ) from exc
        except anthropic.APIError as exc:  # no connection, timeout or unreadable answer
            raise AIServiceUnavailable('Could not reach Claude.') from exc

        # Anything else means cut off, declined or not matching the schema.
        if response.stop_reason != 'end_turn':
            raise InvalidAIResponse(f'Claude did not complete the response ({response.stop_reason}).')
        texts = [block.text for block in response.content if block.type == 'text']
        if not texts:
            raise InvalidAIResponse('Claude returned no structured response.')
        try:
            return json.loads(texts[-1])
        except json.JSONDecodeError as exc:
            raise InvalidAIResponse('Claude returned invalid JSON.') from exc
