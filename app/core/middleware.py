"""Request correlation, rate limiting, latency metrics, and baseline HTTP security headers."""
from collections import deque
import os
import re
import threading
import time
import uuid
from fastapi import Request
from fastapi.responses import JSONResponse
from app.core.config import settings
from app.core.logging_config import logger

SLOW_REQUEST_MS = max(100, int(os.getenv("JSW_SLOW_REQUEST_MS", "1000")))
RATE_LIMIT_PER_MIN = max(30, int(os.getenv("JSW_API_RATE_LIMIT_PER_MINUTE", "300")))
_RATE_WINDOW_SEC = 60.0
_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: dict[str, deque[float]] = {}
_METRICS_LOCK = threading.Lock()
_METRICS_TOTAL = 0
_METRICS_ERRORS = 0
_METRICS_SLOW = 0
_METRICS_RATE_LIMITED = 0
_METRICS_DURATIONS_MS: deque[float] = deque(maxlen=1000)


def _check_api_rate_limit(client_ip: str) -> bool:
    """Return True if the request is allowed, False when per-IP limit is exceeded."""
    now = time.monotonic()
    cutoff = now - _RATE_WINDOW_SEC
    with _RATE_LOCK:
        # Periodically drop idle IP buckets so memory stays bounded.
        if len(_RATE_BUCKETS) > 1000:
            stale = [k for k, dq in _RATE_BUCKETS.items() if not dq or dq[-1] < cutoff]
            for k in stale:
                _RATE_BUCKETS.pop(k, None)
        bucket = _RATE_BUCKETS.setdefault(client_ip, deque())
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT_PER_MIN:
            return False
        bucket.append(now)
        return True


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return round(sorted_vals[idx], 1)


def get_runtime_metrics() -> dict:
    """Return bounded in-memory request counters and latency percentiles."""
    with _METRICS_LOCK:
        samples = sorted(_METRICS_DURATIONS_MS)
        return {
            "requests_total": _METRICS_TOTAL,
            "errors_total": _METRICS_ERRORS,
            "slow_requests_total": _METRICS_SLOW,
            "rate_limited_total": _METRICS_RATE_LIMITED,
            "sample_count": len(samples),
            "p50_ms": _percentile(samples, 50),
            "p95_ms": _percentile(samples, 95),
            "p99_ms": _percentile(samples, 99),
            "slow_threshold_ms": SLOW_REQUEST_MS,
            "rate_limit_per_minute": RATE_LIMIT_PER_MIN,
        }


async def request_safety_middleware(request: Request, call_next):
    global _METRICS_TOTAL, _METRICS_ERRORS, _METRICS_SLOW, _METRICS_RATE_LIMITED
    request_id = re.sub(r'[^A-Za-z0-9._-]', '', request.headers.get('X-Request-ID', '').strip())[:100] or uuid.uuid4().hex
    request.state.request_id = request_id
    path = request.url.path
    is_api = path.startswith('/api/')
    if is_api:
        client_ip = (request.client.host if request.client else '') or 'unknown'
        if not _check_api_rate_limit(client_ip):
            with _METRICS_LOCK:
                _METRICS_RATE_LIMITED += 1
            return JSONResponse(
                {'detail': 'Too many requests. Please slow down and try again.', 'request_id': request_id},
                status_code=429,
                headers={'Retry-After': '60', 'X-Request-ID': request_id},
            )
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception('Unhandled request failure request_id=%s method=%s path=%s', request_id, request.method, path)
        response = JSONResponse({'detail':'An unexpected server error occurred.','request_id':request_id}, status_code=500)
    duration_ms = round((time.perf_counter() - started) * 1000, 1)
    if is_api:
        is_slow = duration_ms >= SLOW_REQUEST_MS
        with _METRICS_LOCK:
            _METRICS_TOTAL += 1
            if response.status_code >= 400:
                _METRICS_ERRORS += 1
            if is_slow:
                _METRICS_SLOW += 1
            _METRICS_DURATIONS_MS.append(duration_ms)
    response.headers['X-Request-ID'] = request_id
    response.headers['X-Process-Time-Ms'] = str(duration_ms)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    if settings.cookie_secure:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
    if request.url.path.startswith('/api/') or request.url.path == '/' or request.url.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'private, no-store'
    return response
