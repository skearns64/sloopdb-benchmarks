"""Request-scoped previews of the actual SloopDB traffic sent by Daybreak."""

from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter

_current = ContextVar("daybreak_inspection", default=None)
MAX_CALLS = 20
MAX_LIST = 8
MAX_DEPTH = 7


@contextmanager
def inspect(enabled):
    calls = [] if enabled else None
    token = _current.set(calls)
    try:
        yield calls
    finally:
        _current.reset(token)


def clipped(value, depth=0):
    if depth >= MAX_DEPTH and isinstance(value, (dict, list)):
        return "…"
    if isinstance(value, dict):
        return {key: clipped(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        preview = [clipped(item, depth + 1) for item in value[:MAX_LIST]]
        if len(value) > MAX_LIST:
            preview.append(f"… {len(value) - MAX_LIST} more")
        return preview
    if isinstance(value, str) and len(value) > 450:
        return value[:450] + "…"
    return value


def record(method, url, request, response, started, status):
    calls = _current.get()
    if calls is None or len(calls) >= MAX_CALLS:
        return
    calls.append(
        {
            "method": method,
            "path": url,
            "status": status,
            "http_ms": round((perf_counter() - started) * 1000, 2),
            "request": clipped(request),
            "response": clipped(response),
        }
    )
