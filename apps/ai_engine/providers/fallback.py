import logging
import os
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from django.conf import settings

from ..exceptions import AIEngineError, AIServiceUnavailable


logger = logging.getLogger(__name__)

# How long a provider that failed is left out, in seconds. Without this, every learner
# would wait for the same timeout again. A rejected key or an unknown model does not
# repair itself, so those rest longer. Other failures in a row double the time.
REST_AFTER_REJECTION = 600
REST_AFTER_FAILURE = 60
# A provider that has not answered by then is joined by the next one; the first answer counts.
# A provider can set its own `ask_next_after`.
ASK_NEXT_AFTER_SECONDS = 8
# A learner never waits longer than this.
GIVE_UP_AFTER_SECONDS = 30

# Provider and model -> (monotonic time until which it is left out, seconds of that rest),
# in this process. Removed when the provider answers again.
_resting = {}


def _name(provider):
    return f"{type(provider).__name__} {getattr(provider, 'model', '')}".strip()


def _rest(name, error):
    if error.status == 400:
        # About this one request, such as its answer format; the next may well work.
        logger.warning('%s rejected a request (400).', name)
        return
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
    picked, with Claude in front: Claude, DeepSeek, Gemini, Groq. Gemini's main model is often
    overloaded (503), so its lighter one follows with the same key."""
    from .claude import ClaudeProvider
    from .deepseek import DeepSeekProvider
    from .gemini import GeminiProvider
    from .groq import GroqProvider

    candidates = (
        ('ANTHROPIC_API_KEY', ClaudeProvider),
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

    A provider that could not be reached, or was overtaken by the next one,
    is then skipped for a while, so only the first request pays for it.

    `providers`, when given, overrides the real key-driven chain — used
    by tests to inject canned providers without touching os.environ.
    """

    def __init__(self, providers=None):
        self._remember_failures = providers is None
        self._providers = providers if providers is not None else _default_providers()

    def generate(self, *, system_prompt, user_prompt, response_schema=None):
        if not self._providers:
            raise AIServiceUnavailable('No external AI provider is configured.')
        waiting = [
            provider for provider in self._providers
            if not self._remember_failures or time.monotonic() >= _resting.get(_name(provider), (0, 0))[0]
        ]
        last_error = AIServiceUnavailable('Every configured AI provider failed recently.')
        started = time.monotonic()
        deadline = started + GIVE_UP_AFTER_SECONDS
        asked = {}
        executor = ThreadPoolExecutor(max_workers=len(self._providers))
        try:
            while waiting or asked:
                if waiting:
                    provider = waiting.pop(0)
                    ask_next_after = getattr(provider, 'ask_next_after', ASK_NEXT_AFTER_SECONDS)
                    asked[executor.submit(
                        provider.generate,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        response_schema=response_schema,
                    )] = _name(provider)
                left = deadline - time.monotonic()
                done, _ = wait(
                    asked, timeout=max(0, min(left, ask_next_after) if waiting else left),
                    return_when=FIRST_COMPLETED,
                )
                for future in done:
                    name = asked.pop(future)
                    try:
                        response = future.result()
                    except AIEngineError as exc:
                        last_error = exc
                        if self._remember_failures and isinstance(exc, AIServiceUnavailable):
                            _rest(name, exc)
                        continue
                    _resting.pop(name, None)
                    self._rest_the_slow(asked.values())
                    # Shows whoever runs the site which model does the work.
                    logger.info('%s answered after %.1f seconds.', name, time.monotonic() - started)
                    return response
                if time.monotonic() >= deadline:
                    self._rest_the_slow(asked.values())
                    break
        finally:
            # A slow answer may still arrive; nobody waits for it.
            executor.shutdown(wait=False, cancel_futures=True)
        raise last_error

    def _rest_the_slow(self, names):
        if self._remember_failures:
            for name in names:
                _rest(name, AIServiceUnavailable('Too slow.'))
