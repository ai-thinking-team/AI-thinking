import logging
import os
import time

from django.conf import settings

from ..exceptions import AIEngineError, AIServiceUnavailable


logger = logging.getLogger(__name__)

# How long a provider that failed is left out, in seconds. Without this, every learner
# would wait for the same timeout again. A rejected key or an unknown model does not
# repair itself, so those rest longer. Other failures in a row double the time.
REST_AFTER_REJECTION = 600
REST_AFTER_FAILURE = 60
# No further provider is tried once a request has taken this long.
TRY_NEXT_WITHIN_SECONDS = 45

# Provider and model -> (monotonic time until which it is left out, seconds of that rest),
# in this process. Removed when the provider answers again.
_resting = {}


def _name(provider):
    return f"{type(provider).__name__} {getattr(provider, 'model', '')}".strip()


def _rest(name, error):
    # Not 400: Groq also sends it when a single answer was not valid JSON.
    if error.status in (401, 402, 403, 404):
        seconds = REST_AFTER_REJECTION
    elif error.retry_after:
        seconds = min(error.retry_after, REST_AFTER_REJECTION)
    else:
        previous = _resting.get(name, (0, 0))[1]
        seconds = min(max(REST_AFTER_FAILURE, previous * 2), REST_AFTER_REJECTION)
    _resting[name] = (time.monotonic() + seconds, seconds)
    # The status says what to repair; provider messages are left out of the log.
    logger.warning('%s failed (%s); skipped for %s seconds.', name, error.status or 'no answer', seconds)


def _default_providers():
    """The real provider chain, built from whichever API keys are set —
    same priority AI_PROVIDER_CLASS used when only one provider could be
    picked: DeepSeek, then Gemini, then Groq. Gemini's main model is often
    overloaded (503), so its lighter one follows with the same key."""
    from .deepseek import DeepSeekProvider
    from .gemini import GeminiProvider
    from .groq import GroqProvider

    candidates = (
        ('DEEPSEEK_API_KEY', DeepSeekProvider),
        ('GEMINI_API_KEY', GeminiProvider),
        ('GEMINI_API_KEY', lambda: GeminiProvider(model=settings.GEMINI_BACKUP_MODEL)),
        ('GROQ_API_KEY', GroqProvider),
    )
    return [build() for env_var, build in candidates if os.environ.get(env_var)]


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
            name = _name(provider)
            if self._remember_failures and time.monotonic() < _resting.get(name, (0, 0))[0]:
                continue
            try:
                response = provider.generate(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    response_schema=response_schema,
                )
                _resting.pop(name, None)
                return response
            except AIEngineError as exc:
                last_error = exc
                if self._remember_failures and isinstance(exc, AIServiceUnavailable):
                    _rest(name, exc)
                if time.monotonic() - started > TRY_NEXT_WITHIN_SECONDS:
                    break
        raise last_error
