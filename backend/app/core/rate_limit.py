import ipaddress
import math
import threading
import time
from collections import defaultdict, deque

from fastapi import Request, status

from app.core.config import get_settings
from app.core.errors import AppError

_ProxyNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def _parse_trusted_networks(entries: set[str]) -> tuple[_ProxyNetwork, ...]:
    networks: list[_ProxyNetwork] = []
    for entry in entries:
        try:
            net = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            continue
        min_prefix = 8 if net.version == 4 else 32
        if net.prefixlen < min_prefix:
            continue
        networks.append(net)
    return tuple(networks)


def _normalize_valid_ip(candidate: str) -> str | None:
    cleaned = candidate.strip()
    if not cleaned:
        return None
    try:
        addr = ipaddress.ip_address(cleaned)
    except ValueError:
        host_part: str | None = None
        if cleaned.startswith("[") and "]" in cleaned:
            inner, _, rest = cleaned[1:].partition("]")
            if not rest or (rest.startswith(":") and rest[1:].isdigit()):
                host_part = inner
        elif "." in cleaned and (cleaned.count(":") == 1 or cleaned.lower().startswith("::ffff:")):
            maybe_host, _, maybe_port = cleaned.rpartition(":")
            if maybe_port.isdigit():
                host_part = maybe_host
        if host_part is None:
            return None
        try:
            addr = ipaddress.ip_address(host_part)
        except ValueError:
            return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return str(addr)


def _is_trusted_ip(ip_str: str, networks: tuple[_ProxyNetwork, ...]) -> bool:
    if not networks:
        return False
    normalized = _normalize_valid_ip(ip_str)
    if normalized is None:
        return False
    addr = ipaddress.ip_address(normalized)
    return any(addr in net for net in networks)


def get_client_ip(request: Request) -> str:
    """Resolve client IP without trusting X-Forwarded-For unless direct peer is trusted."""
    raw_direct = request.client.host if request.client else "unknown"
    direct_ip = _normalize_valid_ip(raw_direct) or raw_direct
    trusted_networks = _parse_trusted_networks(get_settings().trusted_proxy_ip_set)
    if not trusted_networks or not _is_trusted_ip(direct_ip, trusted_networks):
        return direct_ip

    xff = request.headers.get("X-Forwarded-For") or request.headers.get("x-forwarded-for") or ""
    if not xff:
        return direct_ip

    hops = [ip for part in xff.split(",") if (ip := _normalize_valid_ip(part)) is not None]
    for hop in reversed(hops):
        if not _is_trusted_ip(hop, trusted_networks):
            return hop
    return hops[0] if hops else direct_ip


class SlidingWindowRateLimiter:
    """Thread-safe, single-process in-memory sliding-window rate limiter.

    Multi-worker or multi-instance deployments must enforce rate limiting at the
    reverse proxy/edge or replace this with a shared store.
    """

    _MAX_TRACKED_KEYS = 10000

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check(self, *, bucket: str, key: str, max_requests: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        composite = (bucket, key)
        with self._lock:
            if len(self._events) > self._MAX_TRACKED_KEYS:
                stale = [k for k, v in self._events.items() if not v or v[-1] <= cutoff]
                for k in stale:
                    del self._events[k]
            q = self._events[composite]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= max_requests:
                retry_after = max(1, math.ceil((q[0] + window_seconds) - now))
                raise AppError(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    "RATE_LIMIT_EXCEEDED",
                    "Too many requests. Please retry later.",
                    headers={"Retry-After": str(retry_after)},
                )
            q.append(now)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


class LoginBackoffTracker:
    """In-memory bounded temporary backoff for repeated failed logins."""

    _MAX_TRACKED_KEYS = 10000

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # (email, client_ip) -> (failure_count, locked_until_monotonic, last_seen_monotonic)
        self._state: dict[tuple[str, str], tuple[int, float, float]] = {}

    def check_not_locked(self, *, email: str, client_ip: str) -> None:
        now = time.monotonic()
        key = (email, client_ip)
        with self._lock:
            entry = self._state.get(key)
            if entry is None:
                return
            _, locked_until, _ = entry
            if locked_until > now:
                retry_after = max(1, math.ceil(locked_until - now))
                raise AppError(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    "ACCOUNT_TEMPORARILY_LOCKED",
                    "Too many failed login attempts. Please wait before retrying.",
                    headers={"Retry-After": str(retry_after)},
                )

    def record_failure(self, *, email: str, client_ip: str) -> None:
        settings = get_settings()
        now = time.monotonic()
        key = (email, client_ip)
        with self._lock:
            if len(self._state) > self._MAX_TRACKED_KEYS:
                idle_cutoff = now - max(3600, settings.login_lockout_seconds)
                stale = [
                    k
                    for k, (_, lu, last_seen) in self._state.items()
                    if lu <= now and last_seen <= idle_cutoff
                ]
                for k in stale:
                    del self._state[k]
            failures, locked_until, last_seen = self._state.get(key, (0, 0.0, now))
            if (locked_until > 0.0 and locked_until <= now) or (
                now - last_seen > settings.login_lockout_seconds
            ):
                failures = 0
            failures += 1
            new_locked_until = 0.0
            if failures >= settings.login_max_failures:
                exponent = min(6, failures - settings.login_max_failures)
                base = max(1, settings.login_lockout_seconds // 4)
                duration = min(settings.login_lockout_seconds, base * (2**exponent))
                new_locked_until = now + duration
            self._state[key] = (failures, new_locked_until, now)

    def record_success(self, *, email: str, client_ip: str) -> None:
        with self._lock:
            self._state.pop((email, client_ip), None)

    def clear(self) -> None:
        with self._lock:
            self._state.clear()


rate_limiter = SlidingWindowRateLimiter()
login_backoff = LoginBackoffTracker()


def enforce_rate_limit(bucket: str):
    """FastAPI dependency factory enforcing per-IP sliding-window limits."""

    def _checker(request: Request) -> None:
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return
        limits = {
            "auth": settings.rate_limit_auth_max,
            "upload": settings.rate_limit_upload_max,
            "search": settings.rate_limit_search_max,
            "webhook": settings.rate_limit_webhook_max,
            "ai_ops": settings.rate_limit_ai_max,
        }
        max_req = limits.get(bucket, settings.rate_limit_search_max)
        client_ip = get_client_ip(request)
        rate_limiter.check(
            bucket=bucket,
            key=client_ip,
            max_requests=max_req,
            window_seconds=settings.rate_limit_window_seconds,
        )

    return _checker
