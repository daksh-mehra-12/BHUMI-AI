"""
BHUMI AI V4.1 — Real-Time Latency, Queue & Resource Profiler

Tracks genuine measured stage latencies and runtime queue health across wake detection,
ASR transcription, LLM first-token / full response, TTS first audio, end-to-end turn time,
CPU, and memory without fabricating simulated metrics.
"""

import collections
import os
import threading
import time
from typing import Any, Deque, Dict

try:
    import psutil
except Exception:
    psutil = None


class PerformanceMonitor:
    """Thread-safe circular telemetry store recording real elapsed timings per stage."""

    def __init__(self, maxlen: int = 40):
        self._lock = threading.RLock()
        self._started_monotonic = time.monotonic()
        self._startup_ms: float = 0.0
        self._samples: Dict[str, Deque[float]] = collections.defaultdict(lambda: collections.deque(maxlen=maxlen))
        self._latest: Dict[str, Any] = {
            "startup_ms": 0.0,
            "wake_detect_latency_ms": 0.0,
            "asr_latency_ms": 0.0,
            "ai_first_token_ms": 0.0,
            "ai_full_latency_ms": 0.0,
            "tts_first_audio_ms": 0.0,
            "total_response_ms": 0.0,
            "audio_queue_delay_ms": 0.0,
            "worker_queue_size": 0,
            "audio_queue_size": 0,
            "commands_processed": 0,
            "streamed_responses": 0,
            "cancelled_tasks": 0,
        }
        self._proc = psutil.Process(os.getpid()) if psutil else None
        if self._proc:
            try:
                self._proc.cpu_percent(interval=None)
            except Exception:
                pass

    def mark_startup(self, elapsed_ms: float) -> None:
        val = round(max(0.0, float(elapsed_ms)), 2)
        with self._lock:
            self._startup_ms = val
            self._latest["startup_ms"] = val

    def record_metric(self, name: str, ms_val: float) -> None:
        val = round(max(0.0, float(ms_val)), 2)
        with self._lock:
            self._latest[name] = val
            self._samples[name].append(val)

    def set_gauge(self, name: str, value: Any) -> None:
        with self._lock:
            self._latest[name] = value

    def inc_counter(self, name: str, delta: int = 1) -> int:
        with self._lock:
            cur = int(self._latest.get(name, 0)) + int(delta)
            self._latest[name] = cur
            return cur

    def get_snapshot(self) -> Dict[str, Any]:
        cpu_pct = 0.0
        ram_mb = 0.0
        sys_cpu = 0.0
        if self._proc:
            try:
                cpu_pct = round(float(self._proc.cpu_percent(interval=None)), 1)
                ram_mb = round(float(self._proc.memory_info().rss) / (1024.0 * 1024.0), 1)
            except Exception:
                pass
        if psutil:
            try:
                sys_cpu = round(float(psutil.cpu_percent(interval=None)), 1)
            except Exception:
                pass

        with self._lock:
            avgs = {
                f"avg_{k}": round(sum(vals) / len(vals), 2)
                for k, vals in self._samples.items()
                if vals
            }
            return {
                **self._latest,
                **avgs,
                "process_cpu_percent": cpu_pct,
                "system_cpu_percent": sys_cpu,
                "process_ram_mb": ram_mb,
                "uptime_sec": round(time.monotonic() - self._started_monotonic, 1),
            }


perf_monitor = PerformanceMonitor()
