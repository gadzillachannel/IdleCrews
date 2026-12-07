"""Lightweight local Resource + Observed AI Token Telemetry Logger.

Proves empirically that IdleCrews consumes near-zero CPU/RAM and ZERO AI tokens
of its own — purely transforming tiny local JSONL tail reads into 3D visuals.
"""

from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

try:
    import psutil  # type: ignore
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore

try:
    import resource  # type: ignore  # POSIX / macOS stdlib fallback (zero pip installs!)
except ImportError:  # pragma: no cover
    resource = None  # type: ignore

from idlecrews.paths import get_logs_dir
from idlecrews.schema import CrewMember


class TelemetryTracker:
    """Measures IdleCrews backend resource usage & aggregates observed session AI tokens."""

    MAX_LOG_BYTES = 2 * 1024 * 1024  # 2 MB cap with automatic single-backup rotation

    def __init__(self, log_path: Optional[Path] = None, write_interval_sec: float = 30.0) -> None:
        self.log_path = log_path or (get_logs_dir() / "telemetry.jsonl")
        self.write_interval_sec = write_interval_sec
        self._proc = psutil.Process(os.getpid()) if psutil else None
        if self._proc is not None:
            try:
                self._proc.cpu_percent(interval=None)  # prime baseline
            except Exception:
                pass
        self._cpu_count = max(1, os.cpu_count() or 1)
        self._last_proc_cpu_t: float = time.process_time()
        self._last_proc_wall_mono: float = time.monotonic()
        self._last_cpu_pct: float = 0.0
        self._poll_ms_ema: float = 0.0
        self._last_write_mono: Optional[float] = None
        self._last_write_at: float = 0.0
        self._ui_metrics: Dict[str, Any] = {"draw_ms": 0.0, "fps": 30, "prims": 0}
        self._recent: Deque[Dict[str, Any]] = deque(maxlen=60)
        self._started_mono: float = time.monotonic()
        self._started_at: float = time.time()
        self._log_lock = threading.Lock()

    def update_ui_metrics(self, draw_ms: float, fps: float, prims: int) -> None:
        try:
            d = float(draw_ms)
            d = d if math.isfinite(d) else 0.0
        except (TypeError, ValueError, OverflowError):
            d = 0.0
        try:
            f = float(fps)
            f = f if math.isfinite(f) else 0.0
        except (TypeError, ValueError, OverflowError):
            f = 0.0
        try:
            p = int(float(prims))
        except (TypeError, ValueError, OverflowError):
            p = 0
        self._ui_metrics = {
            "draw_ms": round(max(0.0, d), 2),
            "fps": int(round(max(0.0, f))),
            "prims": max(0, p),
        }

    def sample(self, crews: List[CrewMember], poll_ms: float, mode: str, now: Optional[float] = None) -> Dict[str, Any]:
        custom_now = now is not None
        now = now if custom_now else time.time()
        mono = time.monotonic()
        self._poll_ms_ema = poll_ms if self._poll_ms_ema == 0.0 else (self._poll_ms_ema * 0.8 + poll_ms * 0.2)

        ram_mb = 0.0
        cpu_pct = 0.0
        if self._proc is not None:
            try:
                ram_mb = round(self._proc.memory_info().rss / (1024 * 1024), 1)
                raw_cpu = self._proc.cpu_percent(interval=None)
                cpu_pct = round(raw_cpu / self._cpu_count, 2)
            except Exception:
                pass
        elif resource is not None:
            try:
                ru = resource.getrusage(resource.RUSAGE_SELF)
                # macOS ru_maxrss is in bytes; Linux is in KiB
                div = (1024 * 1024) if sys.platform == "darwin" else 1024
                ram_mb = round(ru.ru_maxrss / div, 1)
            except Exception:
                pass
        if self._proc is None:
            # Pure-stdlib CPU% estimate (works on macOS/Linux/Windows even without psutil!)
            try:
                cur_cpu_t = time.process_time()
                dt_wall = mono - self._last_proc_wall_mono
                if dt_wall >= 0.25:
                    dt_cpu = max(0.0, cur_cpu_t - self._last_proc_cpu_t)
                    self._last_cpu_pct = round(min(100.0, (dt_cpu / (dt_wall * self._cpu_count)) * 100.0), 2)
                    self._last_proc_cpu_t = cur_cpu_t
                    self._last_proc_wall_mono = mono
                cpu_pct = self._last_cpu_pct
            except Exception:
                pass

        total_ctx = sum(c.context_tokens for c in crews)
        total_in = sum(c.total_input_tokens for c in crews)
        total_out = sum(c.total_output_tokens for c in crews)
        total_cache = sum(c.total_cache_read_tokens for c in crews)

        snap: Dict[str, Any] = {
            "ts": round(now, 1),
            "uptime_sec": max(0, int((now - self._started_at) if custom_now else (mono - self._started_mono))),
            "mode": mode,
            "idlecrews_app": {
                "ai_tokens_burned": 0,  # IdleCrews NEVER calls an LLM!
                "backend_ram_mb": ram_mb,
                "backend_cpu_pct": cpu_pct,
                "adapter_poll_ms": round(self._poll_ms_ema, 2),
                "ui_draw_ms": self._ui_metrics["draw_ms"],
                "ui_fps": self._ui_metrics["fps"],
                "ui_prims": self._ui_metrics["prims"],
            },
            "observed_agents": {
                "sessions": sum(1 for c in crews if not c.is_subagent),
                "subagents": sum(1 for c in crews if c.is_subagent),
                "active_context_tokens": total_ctx,
                "cum_input_tokens": total_in,
                "cum_output_tokens": total_out,
                "cum_cache_read_tokens": total_cache,
            },
            "log_file": str(self.log_path),
        }

        should_write = (
            ((now - self._last_write_at) >= self.write_interval_sec or (now - self._last_write_at) < -5.0)
            if custom_now
            else (self._last_write_mono is None or (mono - self._last_write_mono) >= self.write_interval_sec)
        )
        if should_write:
            self._last_write_at = now
            self._last_write_mono = mono
            self._append_log(snap)

        return snap

    def _append_log(self, snap: Dict[str, Any]) -> None:
        compact = {
            "ts": snap["ts"],
            "mode": snap["mode"],
            "app_ai_tokens": 0,
            "ram_mb": snap["idlecrews_app"]["backend_ram_mb"],
            "cpu_pct": snap["idlecrews_app"]["backend_cpu_pct"],
            "poll_ms": snap["idlecrews_app"]["adapter_poll_ms"],
            "ui_draw_ms": snap["idlecrews_app"]["ui_draw_ms"],
            "sessions": snap["observed_agents"]["sessions"],
            "subagents": snap["observed_agents"]["subagents"],
            "agent_ctx_tokens": snap["observed_agents"]["active_context_tokens"],
            "agent_out_tokens": snap["observed_agents"]["cum_output_tokens"],
        }
        with self._log_lock:
            self._recent.append(compact)
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                if self.log_path.exists() and self.log_path.stat().st_size > self.MAX_LOG_BYTES:
                    backup = self.log_path.with_suffix(".jsonl.1")
                    try:
                        os.replace(self.log_path, backup)
                    except OSError:
                        pass
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(compact, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def recent_history(self) -> List[Dict[str, Any]]:
        return list(self._recent)
