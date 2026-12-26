import os; os.environ["DB_PATH"] = ":memory:"
import pytest
from app import core
from app.rate_limit import GroqRateLimiter, RequestExceedsTokenMinute, parse_duration

def clean_usage():
    with core.db_lock:
        core.db.execute("delete from ai_provider_usage")
        core.db.execute("delete from ai_provider_state")

def test_requests_are_spaced_and_daily_limits_are_persisted():
    clean_usage()
    limiter = GroqRateLimiter(rpm=10, rpd=100, tpm=8000, tpd=200000, interval=7)
    first, wait = limiter._reserve_now(1000)
    assert first is not None and wait == 0
    second, wait = limiter._reserve_now(1000)
    assert second is None and 6.9 <= wait <= 7.1
    limiter.finish(first, status=200, usage={"prompt_tokens": 400, "completion_tokens": 100})
    snapshot = limiter.snapshot()
    assert snapshot["requests_24h"] == 1
    assert snapshot["tokens_in_24h"] == 400 and snapshot["tokens_out_24h"] == 100

def test_single_request_larger_than_tpm_fails_before_provider_call():
    limiter = GroqRateLimiter(tpm=8000)
    with pytest.raises(RequestExceedsTokenMinute):
        limiter._reserve_now(8001)

def test_groq_headers_and_retry_after_are_respected():
    clean_usage()
    limiter = GroqRateLimiter()
    reservation, _ = limiter._reserve_now(100)
    blocked = limiter.on_429(reservation, {
        "retry-after": "2", "x-ratelimit-limit-requests": "100",
        "x-ratelimit-remaining-requests": "12", "x-ratelimit-reset-requests": "30m",
        "x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "0",
        "x-ratelimit-reset-tokens": "7.66s",
    })
    assert not blocked.daily
    assert blocked.retry_after == pytest.approx(7.66)
    assert limiter.header_limits["x-ratelimit-remaining-tokens"] == "0"
    reservation, wait = limiter._reserve_now(100)
    assert reservation is None and wait >= 7.6
    assert parse_duration("2m59.56s") == pytest.approx(179.56)

def test_daily_request_header_blocks_until_reset():
    clean_usage()
    limiter = GroqRateLimiter()
    reservation, _ = limiter._reserve_now(100)
    blocked = limiter.on_429(reservation, {
        "retry-after": "1", "x-ratelimit-remaining-requests": "0",
        "x-ratelimit-reset-requests": "2h", "x-ratelimit-remaining-tokens": "7000",
        "x-ratelimit-reset-tokens": "4s",
    })
    assert blocked.daily and blocked.retry_after == pytest.approx(7200)
