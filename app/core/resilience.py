"""Small resilience primitives shared by API and background services."""
from __future__ import annotations
import time
from collections.abc import Callable
from typing import TypeVar
T = TypeVar("T")

class RetryExhausted(RuntimeError):
    pass

def retry_transient(operation: Callable[[], T], *, attempts: int = 3, base_delay: float = 0.15,
                    retry_on: tuple[type[BaseException], ...] = (TimeoutError,)) -> T:
    """Retry only explicitly transient failures; never retry validation/business errors."""
    last: BaseException | None = None
    for attempt in range(max(1, attempts)):
        try:
            return operation()
        except retry_on as exc:
            last = exc
            if attempt + 1 < attempts:
                time.sleep(base_delay * (2 ** attempt))
    raise RetryExhausted("Transient operation failed after retry budget") from last
