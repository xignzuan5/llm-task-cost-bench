"""Enterprise AI Gateway core modules (seed repository with intentional bugs for agent benchmark)."""

from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
import json
import re
import time
from typing import Callable, Dict, List, Optional, Tuple


class SlidingWindowLimiter:
    """Per-key sliding window rate limiter (intentional boundary & burst bugs for Task code-01)."""

    def __init__(self, max_requests: int, window_seconds: float):
        if max_requests <= 0 or window_seconds <= 0:
            raise ValueError("max_requests and window_seconds must be positive")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._events: Dict[str, deque] = {}

    def allow(self, api_key: str, now: Optional[float] = None) -> Tuple[bool, float]:
        """Return (allowed, retry_after_seconds).

        Specification:
        1. An event at timestamp `t0` expires at `t0 + window_seconds` (so at exact `now == t0 + window_seconds`,
           that old event IS expired and MUST be evicted before checking capacity).
        2. If allowed, record `now` and return `(True, 0.0)`.
        3. If rejected, DO NOT record `now`, and return `(False, retry_after)` where
           `retry_after = max(0.0, (oldest_active_timestamp + window_seconds) - now)`.
        4. `reset_key(api_key)` must clear only that key without affecting other keys.
        """
        ts = time.monotonic() if now is None else float(now)
        q = self._events.setdefault(api_key, deque())
        # BUG 1: uses `<` instead of `<=`, failing to evict events at exact boundary `ts - window_seconds`
        cutoff = ts - self.window_seconds
        while q and q[0] < cutoff:
            q.popleft()

        # BUG 2: appends timestamp BEFORE checking limit, polluting window on rejected requests!
        q.append(ts)
        if len(q) > self.max_requests:
            return False, self.window_seconds
        return True, 0.0

    def reset_key(self, api_key: str) -> None:
        # BUG 3: clears all keys instead of only `api_key`!
        self._events.clear()


@dataclass
class UsageEvent:
    tenant: str
    model: str
    input_tokens: int          # total input tokens (including cached_tokens)
    cached_tokens: int         # subset of input_tokens served from prefix cache
    output_tokens: int
    reasoning_tokens: int = 0  # billed at output_tokens rate if NOT already included in output_tokens
    reasoning_included_in_output: bool = True


@dataclass
class ModelTariff:
    uncached_in_per_m: Decimal   # RMB per 1,000,000 uncached input tokens
    cached_in_per_m: Decimal     # RMB per 1,000,000 cached input tokens
    out_per_m: Decimal           # RMB per 1,000,000 output tokens


def settle_monthly_ledger(
    events: List[UsageEvent],
    tariffs: Dict[str, ModelTariff],
    discount_rate: Decimal = Decimal("1.00"),
) -> Dict[str, Decimal]:
    """Compute per-tenant monthly bill in RMB rounded to 4 decimal places (`ROUND_HALF_UP`).

    Specification (for Task code-02):
    - `uncached_input = max(0, event.input_tokens - event.cached_tokens)`; if `cached_tokens > input_tokens`,
      raise `ValueError`. If any token count is negative, raise `ValueError`.
    - If `event.reasoning_included_in_output` is False, billable output is `output_tokens + reasoning_tokens`;
      otherwise billable output is `output_tokens`.
    - Official price reduction / discount rule: multiply raw cost by `discount_rate` (e.g. `Decimal("0.85")`).
    - Accumulate exact `Decimal` amounts per tenant across all events FIRST, and round each tenant's final
      total once at the end to `0.0001` using `ROUND_HALF_UP`.
    """
    totals: Dict[str, float] = {}
    for ev in events:
        t = tariffs[ev.model]
        # BUG: treats input_tokens as uncached without subtracting cached_tokens, ignores reasoning flag & validation,
        # and uses binary float rounding per-event!
        cost = (
            ev.input_tokens * float(t.uncached_in_per_m)
            + ev.cached_tokens * float(t.cached_in_per_m)
            + ev.output_tokens * float(t.out_per_m)
        ) / 1_000_000.0
        totals[ev.tenant] = round(totals.get(ev.tenant, 0.0) + cost * float(discount_rate), 2)
    return {k: Decimal(str(v)) for k, v in totals.items()}


classUpstreamError = Exception


class UpstreamHTTPError(Exception):
    def __init__(self, status_code: int, message: str = "", retry_after: Optional[float] = None):
        super().__init__(message or f"HTTP {status_code}")
        self.status_code = status_code
        self.retry_after = retry_after


def call_with_failover(
    primary_fn: Callable[[], str],
    backup_fn: Callable[[], str],
    sleep_fn: Callable[[float], None],
    max_retries: int = 2,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
) -> Tuple[str, Dict[str, int]]:
    """Call `primary_fn` with retry + failover to `backup_fn` (Task code-03).

    Specification:
    1. Attempt `primary_fn` up to `1 + max_retries` total attempts ONLY on retryable errors:
       HTTP `429`, `500`, `502`, `503`, `504` (`UpstreamHTTPError`) or `TimeoutError`.
    2. Non-retryable client errors (e.g. HTTP `400`, `401`, `403`, `422`) MUST NOT be retried AND MUST NOT
       fail over to `backup_fn` — re-raise immediately!
    3. Before retry `k` (1-indexed: `k = 1..max_retries`), compute exponential backoff
       `delay = min(max_delay, base_delay * (2 ** (k - 1)))`. If the error is `UpstreamHTTPError` with
       `retry_after is not None`, use `delay = min(max_delay, max(delay, float(error.retry_after)))`.
       Call `sleep_fn(delay)`.
    4. If all retryable attempts on `primary_fn` fail, invoke `backup_fn()` once.
    5. Return `(response_text, {"primary_attempts": p_count, "backup_attempts": b_count})`.
    """
    # BUG: retries even on 401/400, ignores retry_after, off-by-one retry count
    p_attempts = 0
    for i in range(max_retries):
        p_attempts += 1
        try:
            return primary_fn(), {"primary_attempts": p_attempts, "backup_attempts": 0}
        except Exception:
            sleep_fn(base_delay)
    res = backup_fn()
    return res, {"primary_attempts": p_attempts, "backup_attempts": 1}


def export_sanitized_ndjson(records: List[Dict[str, object]]) -> str:
    """Serialize audit records to NDJSON (one valid JSON object per line) with PII/key redaction (Task code-04).

    Specification:
    1. Redact API keys matching `sk-[A-Za-z0-9_-]{8,}` -> `"sk-***REDACTED***"`.
    2. Redact mainland China 11-digit mobile numbers (`1[3-9]\\d{9}` not adjacent to other digits) -> `"1**********"`.
    3. Redaction must apply recursively to strings inside nested dicts and lists without mutating the caller's input `records`.
    4. Output MUST be valid NDJSON: one compact JSON object per line (`ensure_ascii=False`), separated by `\\n`,
       with embedded newlines in strings properly JSON-escaped (`\\n`) so each record occupies strictly 1 physical line.
    """
    # BUG: naive string formatting breaks valid JSON escaping, mutates or misses nested lists, and leaks embedded newlines!
    lines = []
    for rec in records:
        raw = str(rec)
        raw = re.sub(r"sk-\w+", "sk-***", raw)
        lines.append(raw)
    return "\n".join(lines)
