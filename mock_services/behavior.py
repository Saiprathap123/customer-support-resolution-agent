from collections.abc import Callable

from app.providers.contracts import ErrorCode, ProviderError
from mock_services.config import MockSettings, Mode


def simulate[Result](
    mode: Mode,
    operation: Callable[[], Result],
    settings: MockSettings,
    sleep: Callable[[float], None],
) -> Result:
    if mode == Mode.ERROR:
        raise ProviderError(ErrorCode.PROVIDER_REJECTED)
    if mode == Mode.TIMEOUT:
        sleep(settings.timeout_seconds)
        raise ProviderError(ErrorCode.TIMEOUT, outcome_unknown=True)
    result = operation()  # The independent store commits before delay or acknowledgment loss.
    if mode == Mode.DUPLICATE:
        operation()
    if mode == Mode.UNCERTAIN:
        raise ProviderError(ErrorCode.OUTCOME_UNKNOWN, outcome_unknown=True)
    if mode == Mode.DELAY:
        sleep(settings.delay_seconds)
    return result
