import math
import threading
from collections import deque


class OperationalMetricsRegistry:
    """Thread-safe in-memory counters and rolling request latency percentile tracker."""

    def __init__(self, maxlen: int = 500) -> None:
        self._lock = threading.Lock()
        self._latencies: deque[float] = deque(maxlen=maxlen)
        self.total_requests = 0
        self.error_4xx_count = 0
        self.error_5xx_count = 0
        self.rate_limited_count = 0

    def record_request(self, *, status_code: int, latency_ms: float) -> None:
        with self._lock:
            self.total_requests += 1
            self._latencies.append(latency_ms)
            if status_code == 429:
                self.rate_limited_count += 1
            if 400 <= status_code < 500:
                self.error_4xx_count += 1
            elif status_code >= 500:
                self.error_5xx_count += 1

    def snapshot(self) -> dict[str, int | float]:
        with self._lock:
            lats = sorted(self._latencies)
            cnt = len(lats)
            avg_lat = round(sum(lats) / cnt, 2) if cnt else 0.0
            p95_idx = min(cnt - 1, max(0, math.ceil(cnt * 0.95) - 1)) if cnt else 0
            p95_lat = round(lats[p95_idx], 2) if cnt else 0.0
            return {
                "total_requests": self.total_requests,
                "error_4xx_count": self.error_4xx_count,
                "error_5xx_count": self.error_5xx_count,
                "rate_limited_count": self.rate_limited_count,
                "sample_window_size": cnt,
                "avg_latency_ms": avg_lat,
                "p95_latency_ms": p95_lat,
            }

    def clear(self) -> None:
        with self._lock:
            self._latencies.clear()
            self.total_requests = 0
            self.error_4xx_count = 0
            self.error_5xx_count = 0
            self.rate_limited_count = 0


ops_metrics = OperationalMetricsRegistry()
