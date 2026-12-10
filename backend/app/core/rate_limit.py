"""In-memory sliding-window HTTP rate limiter middleware."""

from collections import defaultdict, deque
from datetime import datetime, timezone
import time

from fastapi import Request, status
from fastapi.responses import JSONResponse

from app.core.logging import get_logger, request_id_ctx
from app.schemas.common import ErrorDetail, ErrorResponse

logger = get_logger("nexus.rate_limit")


class SlidingWindowRateLimiter:
    """Per-client-IP sliding-window rate limiter with stricter auth endpoint limits."""

    def __init__(
        self,
        *,
        requests_per_minute: int = 240,
        auth_requests_per_minute: int = 30,
        window_seconds: int = 60,
    ) -> None:
        self.requests_per_minute = max(1, requests_per_minute)
        self.auth_requests_per_minute = max(1, auth_requests_per_minute)
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def check(self, client_key: str, *, is_auth: bool = False) -> tuple[bool, int, int]:
        """Return `(allowed, limit, retry_after_seconds)` for the given client bucket."""
        now = time.monotonic()
        limit = self.auth_requests_per_minute if is_auth else self.requests_per_minute
        bucket_key = f"{'auth' if is_auth else 'api'}:{client_key}"
        dq = self._buckets[bucket_key]

        cutoff = now - self.window_seconds
        while dq and dq[0] <= cutoff:
            dq.popleft()

        if len(dq) >= limit:
            retry_after = max(1, int(self.window_seconds - (now - dq[0])) + 1)
            return False, limit, retry_after

        dq.append(now)
        return True, limit, 0

    def reset(self) -> None:
        """Clear all tracked client buckets."""
        self._buckets.clear()


def build_rate_limit_response(request: Request, *, limit: int, retry_after: int) -> JSONResponse:
    """Return standardized ErrorResponse for HTTP 429 Too Many Requests."""
    request_id = getattr(request.state, "request_id", request_id_ctx.get("-"))
    payload = ErrorResponse(
        request_id=request_id,
        timestamp=datetime.now(timezone.utc),
        path=str(request.url.path),
        error=ErrorDetail(
            code="RATE_LIMIT_EXCEEDED",
            message=f"Rate limit exceeded ({limit} requests per minute). Retry after {retry_after}s.",
            details={"limit": limit, "retry_after_seconds": retry_after},
        ),
    )
    logger.warning("Rate limit exceeded on %s (retry_after=%ss)", request.url.path, retry_after)
    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content=payload.model_dump(mode="json"),
        headers={
            "Retry-After": str(retry_after),
            "X-Request-ID": request_id,
        },
    )
