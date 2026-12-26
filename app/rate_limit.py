"""SQLite-backed shared Groq RPM/RPD/TPM/TPD limiter for API and evaluator calls."""
import asyncio
import os
import time
from dataclasses import dataclass

from . import core

RPM = int(os.getenv("GROQ_RPM", "10"))
RPD = int(os.getenv("GROQ_RPD", "100"))
TPM = int(os.getenv("GROQ_TPM", "8000"))
TPD = int(os.getenv("GROQ_TPD", "200000"))
MIN_INTERVAL = float(os.getenv("GROQ_MIN_INTERVAL_SECONDS", "7"))
MAX_COMPLETION_TOKENS = int(os.getenv("GROQ_MAX_COMPLETION_TOKENS", "768"))

with core.db_lock:
    core.db.executescript("""
    create table if not exists ai_provider_usage(
        id integer primary key autoincrement,
        created_at real not null,
        token_reservation integer not null,
        tokens_in integer not null default 0,
        tokens_out integer not null default 0,
        status integer,
        is_rate_error integer not null default 0
    );
    create index if not exists ai_provider_usage_created on ai_provider_usage(created_at);
    create table if not exists ai_provider_state(name text primary key, value real not null);
    """)

class RateLimitBlocked(RuntimeError):
    def __init__(self, message, retry_after=0, daily=False):
        super().__init__(message)
        self.retry_after = max(0.0, float(retry_after or 0))
        self.daily = daily

class RequestExceedsTokenMinute(RateLimitBlocked):
    pass

@dataclass
class Reservation:
    id: int
    estimated_tokens: int

def estimate_tokens(messages, tools, output_tokens=MAX_COMPLETION_TOKENS):
    """Conservative preflight estimate for the full prompt, schemas and completion budget."""
    import json
    body = json.dumps({"messages": messages, "tools": tools}, ensure_ascii=False, separators=(",", ":"))
    input_estimate = (len(body.encode("utf-8")) + 2) // 3 + 64
    return input_estimate + output_tokens

def parse_duration(value):
    if not value: return 0.0
    try: return max(0.0, float(value))
    except (TypeError, ValueError): pass
    from email.utils import parsedate_to_datetime
    try: return max(0.0, parsedate_to_datetime(str(value)).timestamp()-time.time())
    except (TypeError, ValueError, OverflowError): pass
    import re
    total = 0.0
    parts = re.findall(r"([0-9]+(?:\.[0-9]+)?)(ms|s|m|h|d)", str(value).strip().lower())
    if not parts: return 0.0
    scale = {"ms": .001, "s": 1, "m": 60, "h": 3600, "d": 86400}
    for amount, unit in parts: total += float(amount) * scale[unit]
    return total

class GroqRateLimiter:
    def __init__(self, rpm=RPM, rpd=RPD, tpm=TPM, tpd=TPD, interval=MIN_INTERVAL):
        self.rpm, self.rpd, self.tpm, self.tpd = rpm, rpd, tpm, tpd
        self.interval = interval
        self.header_limits = {}
        self.header_remaining_tokens = None
        self.header_token_reset_at = 0.0
        self.header_remaining_requests = None
        self.header_request_reset_at = 0.0

    def _reserve_now(self, estimate):
        if estimate > self.tpm:
            raise RequestExceedsTokenMinute(
                f"Estimated request ({estimate} tokens) exceeds the {self.tpm}-token/minute limit.", daily=False)
        now = time.time()
        with core.db_lock:
            core.db.execute("begin immediate")
            try:
                rows = core.db.execute(
                    "select id, created_at, token_reservation from ai_provider_usage where created_at>? order by created_at",
                    (now - 86400,)).fetchall()
                recent = [r for r in rows if r["created_at"] > now - 60]
                recent_tokens = sum(r["token_reservation"] for r in recent)
                daily_tokens = sum(r["token_reservation"] for r in rows)
                wait = self.interval - (now - recent[-1]["created_at"]) if recent else 0
                if len(recent) >= self.rpm:
                    wait = max(wait, recent[0]["created_at"] + 60 - now)
                if recent_tokens + estimate > self.tpm:
                    token_wait = next((r["created_at"] + 60 - now for r in recent
                                       if sum(x["token_reservation"] for x in recent if x["created_at"] >= r["created_at"]) + estimate <= self.tpm), 60)
                    wait = max(wait, token_wait)
                if len(rows) >= self.rpd:
                    raise RateLimitBlocked("The local daily request budget is exhausted.",
                                           max(0, rows[0]["created_at"] + 86400 - now), daily=True)
                if daily_tokens + estimate > self.tpd:
                    raise RateLimitBlocked("The local daily token budget is exhausted.", 86400, daily=True)
                stored = {r["name"]: r["value"] for r in core.db.execute("select name,value from ai_provider_state").fetchall()}
                if stored.get("blocked_until"): wait = max(wait, stored["blocked_until"] - now)
                remaining_tokens = stored.get("remaining_tokens")
                token_reset_at = stored.get("token_reset_at", 0)
                if remaining_tokens is not None and now < token_reset_at and estimate > remaining_tokens:
                    wait = max(wait, token_reset_at-now)
                remaining_requests = stored.get("remaining_requests")
                request_reset_at = stored.get("request_reset_at", 0)
                if remaining_requests is not None and remaining_requests <= 0 and now < request_reset_at:
                    raise RateLimitBlocked("Groq's daily request allowance is exhausted.",
                                           request_reset_at-now, daily=True)
                if wait > .02:
                    core.db.execute("rollback")
                    return None, wait
                cur = core.db.execute(
                    "insert into ai_provider_usage(created_at,token_reservation) values(?,?)", (now, estimate))
                if remaining_requests is not None and now < request_reset_at:
                    core.db.execute("update ai_provider_state set value=max(0,value-1) where name='remaining_requests'")
                if remaining_tokens is not None and now < token_reset_at:
                    core.db.execute("update ai_provider_state set value=max(0,value-?) where name='remaining_tokens'", (estimate,))
                reservation = Reservation(cur.lastrowid, estimate)
                core.db.execute("commit")
                return reservation, 0
            except Exception:
                if core.db.in_transaction: core.db.execute("rollback")
                raise

    async def reserve(self, estimate):
        while True:
            reservation, wait = self._reserve_now(estimate)
            if reservation: return reservation
            await asyncio.sleep(max(.05, wait))

    def reserve_sync(self, estimate):
        while True:
            reservation, wait = self._reserve_now(estimate)
            if reservation: return reservation
            time.sleep(max(.05, wait))

    def finish(self, reservation, status=None, usage=None):
        usage = usage or {}
        tokens_in = int(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0)
        tokens_out = int(usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0)
        total = tokens_in + tokens_out
        with core.db_lock:
            core.db.execute("update ai_provider_usage set token_reservation=?,tokens_in=?,tokens_out=?,status=?,is_rate_error=? where id=?",
                            (total if total else reservation.estimated_tokens, tokens_in, tokens_out, status, int(status == 429), reservation.id))

    def apply_headers(self, headers):
        headers = {str(k).lower(): str(v) for k, v in headers.items()}
        for key in ("x-ratelimit-limit-requests", "x-ratelimit-remaining-requests",
                    "x-ratelimit-reset-requests", "x-ratelimit-limit-tokens",
                    "x-ratelimit-remaining-tokens", "x-ratelimit-reset-tokens"):
            if key in headers: self.header_limits[key] = headers[key]
        try:
            if "x-ratelimit-limit-requests" in headers:
                self.rpd = min(self.rpd, int(headers["x-ratelimit-limit-requests"]))
            if "x-ratelimit-limit-tokens" in headers:
                self.tpm = min(self.tpm, int(headers["x-ratelimit-limit-tokens"]))
            if "x-ratelimit-remaining-tokens" in headers:
                self.header_remaining_tokens = int(headers["x-ratelimit-remaining-tokens"])
                self.header_token_reset_at = time.time()+parse_duration(headers.get("x-ratelimit-reset-tokens"))
                self._save_state("remaining_tokens", self.header_remaining_tokens)
                self._save_state("token_reset_at", self.header_token_reset_at)
            if "x-ratelimit-remaining-requests" in headers:
                self.header_remaining_requests = int(headers["x-ratelimit-remaining-requests"])
                self.header_request_reset_at = time.time()+parse_duration(headers.get("x-ratelimit-reset-requests"))
                self._save_state("remaining_requests", self.header_remaining_requests)
                self._save_state("request_reset_at", self.header_request_reset_at)
        except ValueError:
            pass

    @staticmethod
    def _save_state(name, value):
        with core.db_lock:
            core.db.execute("insert into ai_provider_state(name,value) values(?,?) "
                            "on conflict(name) do update set value=excluded.value", (name, value))

    def on_429(self, reservation, headers, provider_detail=""):
        self.apply_headers(headers)
        headers = {str(k).lower(): str(v) for k, v in headers.items()}
        retry_after = parse_duration(headers.get("retry-after"))
        reset_tokens = parse_duration(headers.get("x-ratelimit-reset-tokens"))
        reset_requests = parse_duration(headers.get("x-ratelimit-reset-requests"))
        remaining_requests = headers.get("x-ratelimit-remaining-requests")
        remaining_tokens = headers.get("x-ratelimit-remaining-tokens")
        daily = (remaining_requests == "0" and reset_requests > 60) or any(
            phrase in provider_detail.lower() for phrase in ("per day", "daily limit", "daily request", "daily token"))
        delay = max(retry_after, reset_tokens if remaining_tokens == "0" else 0,
                    reset_requests if remaining_requests == "0" else 0)
        until = time.time() + delay
        with core.db_lock:
            core.db.execute("update ai_provider_usage set status=429,is_rate_error=1 where id=?", (reservation.id,))
            core.db.execute("insert into ai_provider_state(name,value) values('blocked_until',?) "
                            "on conflict(name) do update set value=max(value,excluded.value)", (until,))
        return RateLimitBlocked("Groq returned HTTP 429; request pacing is paused until the supplied reset.", delay, daily)

    def snapshot(self):
        now = time.time()
        with core.db_lock:
            rows = core.db.execute("select created_at,tokens_in,tokens_out,status,is_rate_error from ai_provider_usage where created_at>?", (now - 86400,)).fetchall()
        return {"requests_24h": len(rows), "tokens_in_24h": sum(r["tokens_in"] for r in rows),
                "tokens_out_24h": sum(r["tokens_out"] for r in rows),
                "rate_limit_errors_24h": sum(r["is_rate_error"] for r in rows),
                "remaining_request_budget_local": max(0, self.rpd-len(rows)),
                "remaining_token_budget_local": max(0, self.tpd-sum(r["tokens_in"]+r["tokens_out"] for r in rows)),
                "remaining_requests_header": self.header_limits.get("x-ratelimit-remaining-requests"),
                "remaining_tokens_header": self.header_limits.get("x-ratelimit-remaining-tokens"),
                "request_reset_header": self.header_limits.get("x-ratelimit-reset-requests"),
                "token_reset_header": self.header_limits.get("x-ratelimit-reset-tokens")}

limiter = GroqRateLimiter()
