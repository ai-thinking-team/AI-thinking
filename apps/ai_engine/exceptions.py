class AIEngineError(RuntimeError):
    """Base exception for the shared AI boundary."""


class AIServiceUnavailable(AIEngineError):
    """Raised when no configured AI provider can safely answer.

    `status` is the HTTP status of the provider, when it answered at all, and
    `retry_after` the number of seconds it asked callers to wait.
    """

    def __init__(self, *args, status=None, retry_after=None):
        super().__init__(*args)
        self.status = status
        self.retry_after = retry_after


class InvalidAIResponse(AIEngineError):
    """Raised when provider output does not match the requested schema."""
