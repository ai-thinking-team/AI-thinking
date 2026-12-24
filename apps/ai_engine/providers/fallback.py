import logging
import os
import time

from ..exceptions import AIEngineError, AIServiceUnavailable


logger = logging.getLogger(__name__)

# How long a provider that failed is left out, in seconds. Without this, every learner
# would wait for the same timeout again. A rejected key or an unknown model does not
# repair itself, so those rest longer.
REST_AFTER_REJECTION = 600
REST_AFTER_FAILURE = 60
# No further provider is tried once a request has taken this long.
TRY_NEXT_WITHIN_SECONDS = 45

# Provider class name -> monotonic time until which it is left out, in this process.
_resting_until = {}


def _rest(name, error):
    # Not 400: Groq also sends it when a single answer was not valid JSON.
    if error.status in (401, 402, 403, 404):
        seconds = REST_AFTER_REJECTION
    else:
        seconds = min(error.retry_after or REST_AFTER_FAILURE, REST_AFTER_REJECTION)
    _resting_until[name] = time.monotonic() + seconds
    # The status says what to repair; provider messages are left out of the log.
    logger.warning('%s failed (%s); skipped for %s seconds.', name, error.status or 'no answer', seconds)


def _default_providers():
    """The real provider chain, built from whichever API keys are set —
    same priority AI_PROVIDER_CLASS used when only one provider could be
    picked: DeepSeek, then Gemini, then Groq."""
    from .deepseek import DeepSeekProvider
    from .gemini import GeminiProvider
    from .groq import GroqProvider

    candidates = (
        ('DEEPSEEK_API_KEY', DeepSeekProvider),
        ('GEMINI_API_KEY', GeminiProvider),
        ('GROQ_API_KEY', GroqProvider),
    )
    return [provider_cls() for env_var, provider_cls in candidates if os.environ.get(env_var)]


class FallbackProvider:
    """Tries each configured provider in turn, falling through to the
    next on any AIEngineError — a provider being *configured* (a key is
    present) doesn't mean it's currently *working* (out of quota,
    rate-limited, a deprecated model name, network trouble, ...), so a
    failure there shouldn't take AI assistance down entirely when another
    provider is available. Anything else (a bug, not a provider failure)
    still propagates immediately. Mirrors the provider fallback loop
    already used on the mathquiz branch (apps/ai_engine/client.py there).

    A provider that could not be reached is then skipped for a while, so
    only the first request pays for its timeout.

    `providers`, when given, overrides the real key-driven chain — used
    by tests to inject canned providers without touching os.environ.
    """

    def __init__(self, providers=None):
        self._remember_failures = providers is None
        self._providers = providers if providers is not None else _default_providers()

    def generate(self, *, system_prompt, user_prompt, response_schema=None):
        if not self._providers:
            raise AIServiceUnavailable('No external AI provider is configured.')
        started = time.monotonic()
        last_error = AIServiceUnavailable('Every configured AI provider failed recently.')
        for provider in self._providers:
            name = type(provider).__name__
            if self._remember_failures and time.monotonic() < _resting_until.get(name, 0):
                continue
            try:
                return provider.generate(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    response_schema=response_schema,
                )
            except AIEngineError as exc:
                last_error = exc
                if self._remember_failures and isinstance(exc, AIServiceUnavailable):
                    _rest(name, exc)
                if time.monotonic() - started > TRY_NEXT_WITHIN_SECONDS:
                    break
        raise last_error
