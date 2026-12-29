import logging
import os
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import partial

from django.conf import settings

from ..exceptions import AIEngineError, AIServiceUnavailable


logger = logging.getLogger(__name__)

# How long a provider that failed is left out, in seconds. Without this, every learner
# would wait for the same timeout again. A rejected key or an unknown model does not
# repair itself, so those rest longer. Other failures in a row double the time.
REST_AFTER_REJECTION = 600
REST_AFTER_FAILURE = 60
# An overloaded provider that says so at once costs the next learner little: ask it again soon.
QUICK_REFUSAL_SECONDS = 3
REST_AFTER_QUICK_REFUSAL = 15
LONGEST_REST_AFTER_QUICK_REFUSALS = 60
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


def _rest(name, error, took):
    if error.status == 400:
        # About this one request, such as its answer format; the next may well work.
        _resting.pop(name, None)
        logger.warning('%s rejected a request (400).', name)
        return
    if error.status in (401, 402, 403, 404):
        seconds = REST_AFTER_REJECTION
    elif error.retry_after:
        seconds = min(error.retry_after, REST_AFTER_REJECTION)
    else:
        first, longest = REST_AFTER_FAILURE, REST_AFTER_REJECTION
        if error.status and took <= QUICK_REFUSAL_SECONDS:
            first, longest = REST_AFTER_QUICK_REFUSAL, LONGEST_REST_AFTER_QUICK_REFUSALS
        until, previous = _resting.get(name, (0, 0))
        if time.monotonic() - took < until:
            # Asked before that rest: the same trouble, met by several learners at once.
            return
        seconds = min(max(first, previous * 2), longest)
    _resting[name] = (time.monotonic() + seconds, seconds)
    # The status says what to repair; provider messages are left out of the log.
    logger.warning('%s failed (%s); skipped for %s seconds.', name, error.status or 'no answer', seconds)


def _default_providers():
    """The real provider chain, built from whichever API keys are set —
    same priority AI_PROVIDER_CLASS used when only one provider could be
    picked, with Claude in front: Claude, DeepSeek, Gemini, Groq. Gemini's models are often
    overloaded (503), one at a time, so its other ones follow with the same key."""
    from .claude import ClaudeProvider
    from .deepseek import DeepSeekProvider
    from .gemini import GeminiProvider
    from .groq import GroqProvider

    candidates = (
        ('ANTHROPIC_API_KEY', ClaudeProvider),
        ('DEEPSEEK_API_KEY', DeepSeekProvider),
        *(
            ('GEMINI_API_KEY', partial(GeminiProvider, model=model))
            for model in dict.fromkeys([settings.GEMINI_MODEL, *settings.GEMINI_BACKUP_MODELS])
        ),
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
    is then skipped for a while, so only the first request pays for it. When
    nobody answers, the error's `retry_after` says when the first one is asked again.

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
                    )] = _name(provider), time.monotonic()
                left = deadline - time.monotonic()
                done, _ = wait(
                    asked, timeout=max(0, min(left, ask_next_after) if waiting else left),
                    return_when=FIRST_COMPLETED,
                )
                for future in done:
                    name, asked_at = asked.pop(future)
                    try:
                        response = future.result()
                    except AIEngineError as exc:
                        last_error = exc
                        if self._remember_failures and isinstance(exc, AIServiceUnavailable):
                            _rest(name, exc, time.monotonic() - asked_at)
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
        if self._remember_failures and isinstance(last_error, AIServiceUnavailable):
            last_error.retry_after = self._seconds_until_one_has_rested()
        raise last_error

    def _rest_the_slow(self, still_asked):
        if self._remember_failures:
            for name, asked_at in still_asked:
                _rest(name, AIServiceUnavailable('Too slow.'), time.monotonic() - asked_at)

    def _seconds_until_one_has_rested(self):
        now = time.monotonic()
        rests = [_resting[name][0] - now for name in map(_name, self._providers) if name in _resting]
        # The rest of one may have ended while the others were asked: it can be asked at once.
        return max(1, min(rests)) if rests else None
