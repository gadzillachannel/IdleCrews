# SPDX-License-Identifier: GPL-3.0-or-later
"""Ultra-lightweight read-only Local AI server detector.

Detects local GPU AI servers with zero VRAM, zero AI tokens, and zero subprocesses:
- On Windows: inspects listening localhost IPv4 + IPv6 ports in ~0.1 ms via Win32 GetExtendedTcpTable
  (completely avoids Windows' 2-second loopback TCP SYN-retry stall on closed ports!).
- On macOS/Linux: fast loopback connect_ex (< 0.1 ms on ECONNREFUSED).
- Supported runtimes (ONLY probed when their localhost port is actually open):
    * ComfyUI Portable (:8188) & Desktop (:8000) -> /queue (4 MB limit)
    * Automatic1111 / SD WebUI Forge (:7860)     -> /sdapi/v1/progress (real step %!)
    * Ollama (:11434 or OLLAMA_HOST)             -> /api/ps + /api/tags
    * LM Studio (:1234)                          -> /api/v1/models (v0.4+ loaded_instances), /api/v0/models, /v1/models
    * KoboldCPP (:5001)                          -> /api/v1/model + /api/extra/generate/check
    * llama.cpp llama-server (:8080)             -> /props + /slots
- Keeps a resting standby crew in `zone="ready"` while a confirmed server stays open so local
  AI users never hit an empty "No active AI sessions yet" screen between renders!
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import re
import socket
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

from idlecrews.adapters.base import AgentAdapter
from idlecrews.privacy import PrivacyFilter
from idlecrews.schema import CommPulse, CrewActivity, CrewMember

MODEL_HINT_RE = re.compile(
    r"(wan[\s_-]*2[._]?2|wan[\s_-]*2[._]?1|flux[\s_-]*\w*|sdxl|sd3[._]?5|ltx|hunyuan|cogvideo|qwen[\w.-]*|llama[\w.-]*|gemma[\w.-]*|deepseek[\w.-]*|whisper)",
    re.IGNORECASE,
)

_PRIMARY_LOADER_KEYS = {"unet_name", "diffusion_model", "ckpt_name", "checkpoint", "gguf_name", "model"}
_SECONDARY_LOADER_KEYS = {"model_name", "lora_name"}
_LOADER_KEY_NAMES = _PRIMARY_LOADER_KEYS | _SECONDARY_LOADER_KEYS


def _safe_nonneg_int(val: object, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        f = float(val)  # type: ignore[arg-type]
        return max(0, int(f)) if math.isfinite(f) else default
    except (TypeError, ValueError, OverflowError):
        return default


_V6_LOOPBACK_BYTES = (b"\x00" * 16, b"\x00" * 15 + b"\x01")


def _listening_ports_by_family(candidate_ports: Set[int]) -> Optional[Dict[int, Set[str]]]:
    """Return {port: {'127.0.0.1', '::1'}} for candidate_ports listening on loopback/wildcard (~0.1 ms)."""
    if not candidate_ports:
        return {}
    if sys.platform == "win32":
        try:
            iphlpapi = ctypes.windll.iphlpapi
            open_map: Dict[int, Set[str]] = {}
            AF_INET = 2
            TCP_TABLE_BASIC_LISTENER = 0
            size = ctypes.c_ulong(0)
            iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, AF_INET, TCP_TABLE_BASIC_LISTENER, 0)
            if size.value > 4:
                buf = None
                for _ in range(3):
                    size.value = max(size.value + 512, 4096)
                    buf = ctypes.create_string_buffer(size.value)
                    res = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, AF_INET, TCP_TABLE_BASIC_LISTENER, 0)
                    if res == 0:
                        break
                    if res != 122:
                        return None
                else:
                    return None
                raw = buf.raw
                num_entries = struct.unpack_from("<I", raw, 0)[0]
                for i in range(num_entries):
                    off = 4 + i * 20
                    if off + 20 > len(raw):
                        break
                    _, laddr, lport, _, _ = struct.unpack_from("<IIIII", raw, off)
                    # Only include wildcard (0.0.0.0) or IPv4 loopback (127.0.0.1) binds!
                    if laddr not in (0, 0x0100007F):
                        continue
                    port = socket.ntohs(lport & 0xFFFF)
                    if port in candidate_ports:
                        open_map.setdefault(port, set()).add("127.0.0.1")
            # Always query IPv6 listeners even when IPv4 listener table is empty!
            try:
                AF_INET6 = 23
                TCP_TABLE_OWNER_PID_LISTENER = 3
                size6 = ctypes.c_ulong(0)
                iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size6), False, AF_INET6, TCP_TABLE_OWNER_PID_LISTENER, 0)
                if size6.value > 4:
                    buf6 = None
                    for _ in range(3):
                        size6.value = max(size6.value + 512, 4096)
                        buf6 = ctypes.create_string_buffer(size6.value)
                        res6 = iphlpapi.GetExtendedTcpTable(buf6, ctypes.byref(size6), False, AF_INET6, TCP_TABLE_OWNER_PID_LISTENER, 0)
                        if res6 == 0:
                            break
                        if res6 != 122:
                            buf6 = None
                            break
                    if buf6 is not None:
                        raw6 = buf6.raw
                        n6 = struct.unpack_from("<I", raw6, 0)[0]
                        for i in range(n6):
                            off = 4 + i * 56
                            if off + 56 > len(raw6):
                                break
                            addr6 = raw6[off : off + 16]
                            if addr6 not in _V6_LOOPBACK_BYTES:
                                continue
                            lport = struct.unpack_from("<I", raw6, off + 20)[0]
                            port = socket.ntohs(lport & 0xFFFF)
                            if port in candidate_ports:
                                open_map.setdefault(port, set()).add("::1")
            except Exception:
                pass
            return open_map
        except Exception:
            return None

    open_map = {}
    for port in candidate_ports:
        for fam, addr, fam_host in (
            (socket.AF_INET, ("127.0.0.1", port), "127.0.0.1"),
            (socket.AF_INET6, ("::1", port), "::1"),
        ):
            s = None
            try:
                s = socket.socket(fam, socket.SOCK_STREAM)
                s.settimeout(0.03)
                if s.connect_ex(addr) == 0:
                    open_map.setdefault(port, set()).add(fam_host)
            except OSError:
                pass
            finally:
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass
    return open_map


def _listening_ipv4_ports(candidate_ports: Set[int]) -> Optional[Set[int]]:
    """Return subset of candidate_ports currently listening on IPv4/IPv6 loopback (~0.1 ms), or None on error."""
    fam_map = _listening_ports_by_family(candidate_ports)
    if fam_map is None:
        return None
    _HTTP_TLS.port_families = fam_map
    return set(fam_map.keys())


def _parse_env_port(env_name: str, default: int) -> int:
    raw = (os.environ.get(env_name) or "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
        return val if 1 <= val <= 65535 else default
    except ValueError:
        return default


def _parse_ollama_host_port(default_port: int = 11434) -> Tuple[str, int]:
    """Parse optional OLLAMA_HOST (restricted to loopback hosts for security)."""
    raw = (os.environ.get("OLLAMA_HOST") or "").strip()
    if not raw:
        return "127.0.0.1", default_port
    # Handle standard unbracketed IPv6 Ollama values like "::" or "::1" cleanly
    if raw in ("::", "::1", "[::]", "[::1]"):
        return "::1", default_port
    cand = raw if "://" in raw else f"http://{raw}"
    try:
        parsed = urllib.parse.urlparse(cand)
        host = (parsed.hostname or "127.0.0.1").strip("[]").lower()
        if host in ("0.0.0.0", "localhost", ""):
            host = "127.0.0.1"
        elif host == "::":
            host = "::1"
        if host not in ("127.0.0.1", "::1"):
            return "127.0.0.1", default_port
        port = int(parsed.port) if parsed.port else default_port
        if not (1 <= port <= 65535):
            port = default_port
        return host, port
    except Exception:
        return "127.0.0.1", default_port


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block 3xx redirects so local probes can NEVER be redirected off loopback."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
_HTTP_TLS = threading.local()


def _http_get_json(url: str, timeout: float = 1.15, max_bytes: int = 524288) -> Optional[Any]:
    _HTTP_TLS.status = 0
    deadline = time.monotonic() + max(0.3, float(timeout)) + 0.35
    try:
        req = urllib.request.Request(url, method="GET")
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            _HTTP_TLS.status = int(getattr(resp, "status", 200) or 200)
            buf = bytearray()
            while len(buf) < max_bytes:
                if time.monotonic() > deadline:
                    return None
                chunk = resp.read(min(32768, max_bytes - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
            parsed = json.loads(buf.decode("utf-8", errors="ignore"))
            return parsed if isinstance(parsed, (dict, list)) else None
    except urllib.error.HTTPError as exc:
        _HTTP_TLS.status = int(getattr(exc, "code", 400) or 400)
        try:
            exc.close()
        except Exception:
            pass
        return None
    except Exception:
        return None


_DEFAULT_HTTP_GET_JSON = _http_get_json


def _http_get_json_loopback(
    port: int,
    path: str,
    host: str = "127.0.0.1",
    timeout: float = 1.15,
    max_bytes: int = 524288,
) -> Optional[Any]:
    fam_map = getattr(_HTTP_TLS, "port_families", None)
    fams = fam_map.get(port) if isinstance(fam_map, dict) else None
    if fams and host not in fams and _http_get_json is _DEFAULT_HTTP_GET_JSON:
        host = next(iter(fams))
    h_url = f"[{host}]" if ":" in host else host
    res = _http_get_json(f"http://{h_url}:{port}{path}", timeout=timeout, max_bytes=max_bytes)
    if res is not None:
        return res
    if _http_get_json is _DEFAULT_HTTP_GET_JSON and getattr(_HTTP_TLS, "status", 0) == 0:
        alt = "::1" if host == "127.0.0.1" else "127.0.0.1"
        if fams and alt not in fams:
            return None
        alt_url = f"[{alt}]" if ":" in alt else alt
        return _http_get_json(f"http://{alt_url}:{port}{path}", timeout=timeout, max_bytes=max_bytes)
    return None


def _short_model_label(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    s = s.split("/")[-1].split("\\")[-1]
    for ext in (".safetensors", ".ckpt", ".gguf", ".bin", ".pt", ".pth"):
        if s.lower().endswith(ext):
            s = s[: -len(ext)]
            break
    if ":" in s:
        base, tag = s.split(":", 1)
        if tag.lower() == "latest":
            s = base
        else:
            s = f"{base}:{tag[:6]}"
    return s[:16]


def _extract_comfyui_model_hint(running: list) -> str:
    """Prefer primary base-model loader inputs (unet_name/ckpt_name) ahead of LoRA/upscaler keys & prompt text."""
    if not running or not isinstance(running[0], (list, tuple)):
        return ""
    item = running[0]
    graph = item[2] if len(item) >= 3 and isinstance(item[2], dict) else None
    primary: List[str] = []
    secondary: List[str] = []
    if isinstance(graph, dict):
        for node in graph.values():
            if not isinstance(node, dict):
                continue
            inputs = node.get("inputs")
            if not isinstance(inputs, dict):
                continue
            for k, v in inputs.items():
                if not isinstance(v, str):
                    continue
                kl = k.lower()
                if kl in _PRIMARY_LOADER_KEYS:
                    primary.append(v)
                elif kl in _SECONDARY_LOADER_KEYS:
                    secondary.append(v)
    ordered = primary + secondary
    for cand in ordered:
        m = MODEL_HINT_RE.search(cand)
        if m:
            hit = m.group(1).strip()
            low = hit.lower()
            if low.startswith("wan"):
                return "Wan 2.2" if ("2.2" in low or "2_2" in low or "22" in low) else "Wan 2.1"
            return _short_model_label(hit)
    if ordered:
        return _short_model_label(ordered[0])
    # Fallback scan on bounded snippet
    try:
        blob = str(item)[:16000]
        m = MODEL_HINT_RE.search(blob)
        if m:
            hit = m.group(1).strip()
            low = hit.lower()
            if low.startswith("wan"):
                return "Wan 2.2" if ("2.2" in low or "2_2" in low or "22" in low) else "Wan 2.1"
            return _short_model_label(hit)
    except Exception:
        pass
    return ""


@dataclass
class _LocalWorkerState:
    worker_id: str
    raw_name: str
    raw_detail: str
    tool: str
    project: str
    active: bool
    server_up: bool
    started_at: float
    last_active_at: float
    updated_at: float
    activity: CrewActivity = "local_ai"
    role: str = "gpu"
    color_index: int = 3
    miss_strikes: int = 0
    progress_pct: Optional[float] = None
    progress_done: int = 0
    progress_total: int = 0
    turn_steps: int = 0
    tasks_done: int = 0
    model: str = ""
    last_job_id: str = ""


class LocalAIAdapter(AgentAdapter):
    """Non-blocking, read-only local AI server detector (ComfyUI / A1111-Forge / Ollama / LM Studio / KoboldCPP / llama.cpp)."""

    name = "local_ai"

    def __init__(
        self,
        privacy: Optional[PrivacyFilter] = None,
        poll_interval: float = 3.0,
        done_linger_seconds: float = 15.0,
        comfyui_port: Optional[int] = None,
        ollama_port: Optional[int] = None,
        lmstudio_port: Optional[int] = None,
        sdwebui_port: Optional[int] = None,
        kobold_port: Optional[int] = None,
        llamacpp_port: Optional[int] = None,
    ) -> None:
        self.privacy = privacy or PrivacyFilter()
        self.poll_interval = poll_interval
        self.done_linger_seconds = done_linger_seconds
        ollama_env_host, ollama_env_port = _parse_ollama_host_port(11434)
        self.ollama_host = ollama_env_host
        self.comfyui_port = _parse_env_port("IDLECREWS_COMFYUI_PORT", 8188) if comfyui_port is None else comfyui_port
        self.comfyui_desktop_port = 8000 if self.comfyui_port == 8188 else 0
        self.ollama_port = ollama_env_port if ollama_port is None else ollama_port
        self.lmstudio_port = _parse_env_port("IDLECREWS_LMSTUDIO_PORT", 1234) if lmstudio_port is None else lmstudio_port
        self.sdwebui_port = _parse_env_port("IDLECREWS_SDWEBUI_PORT", 7860) if sdwebui_port is None else sdwebui_port
        self.kobold_port = _parse_env_port("IDLECREWS_KOBOLD_PORT", 5001) if kobold_port is None else kobold_port
        self.llamacpp_port = _parse_env_port("IDLECREWS_LLAMACPP_PORT", 8080) if llamacpp_port is None else llamacpp_port

        self._lock = threading.Lock()
        self._workers: Dict[str, _LocalWorkerState] = {}
        self._last_check_at: float = 0.0
        self._last_check_mono: Optional[float] = None
        self._probing: bool = False
        self._probe_gen: int = 0
        self._detected_servers: Dict[str, Dict[str, Any]] = {}
        self._comfy_history_primed: bool = False
        self._comfy_last_history_id: str = ""
        self._comfy_last_history_num: int = -1
        self._non_comfy_port_until: Dict[int, float] = {}
        self._sd_gradio_ok_until: float = 0.0
        self._sd_gradio_neg_until: float = 0.0

    def get_detected_servers(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._detected_servers.items()}

    def _probe_worker_thread(self, open_ports: Set[int], now: float, gen: Optional[int] = None) -> None:
        try:
            # wid -> dict with active/standby details
            detected_active: Dict[str, Dict[str, Any]] = {}
            detected_standby: Dict[str, Dict[str, Any]] = {}
            confirmed_closed: Set[str] = set()
            servers_meta: Dict[str, Dict[str, Any]] = {}

            # 1. ComfyUI Portable (:8188 / custom) OR ComfyUI Desktop (:8000)
            with self._lock:
                comfy_hist_primed = self._comfy_history_primed
                comfy_last_hist_id = self._comfy_last_history_id
                comfy_last_hist_num = self._comfy_last_history_num
                prev_comfy_job = self._workers["local-comfyui"].last_job_id if "local-comfyui" in self._workers else ""
                non_comfy_skip = dict(self._non_comfy_port_until)
                sd_gradio_ok_until = self._sd_gradio_ok_until
                sd_gradio_neg_until = self._sd_gradio_neg_until
            new_comfy_hist_primed: Optional[bool] = None
            new_comfy_last_hist_id: Optional[str] = None
            new_comfy_last_hist_num: Optional[int] = None
            non_comfy_updates: Dict[int, Optional[float]] = {}
            clear_non_comfy = False
            new_sd_gradio_ok_until: Optional[float] = None
            new_sd_gradio_neg_until: Optional[float] = None
            mono_now = time.monotonic()
            comfy_ports = [p for p in (self.comfyui_port, self.comfyui_desktop_port) if p > 0 and p in open_ports]
            if comfy_ports:
                comfy_confirmed = False
                for cport in comfy_ports:
                    if non_comfy_skip.get(cport, 0.0) > mono_now and _http_get_json is _DEFAULT_HTTP_GET_JSON:
                        continue
                    try:
                        q = _http_get_json_loopback(cport, "/queue", timeout=1.15, max_bytes=4_194_304)
                        q_status = int(getattr(_HTTP_TLS, "status", 0) or 0)
                        if isinstance(q, dict) and ("queue_running" in q or "queue_pending" in q):
                            comfy_confirmed = True
                            non_comfy_updates[cport] = None
                            servers_meta["comfyui"] = {"port": cport, "running": True}
                            raw_run = q.get("queue_running")
                            raw_pend = q.get("queue_pending")
                            running = raw_run if isinstance(raw_run, list) else []
                            pending = raw_pend if isinstance(raw_pend, list) else []
                            if running or pending:
                                hint = _extract_comfyui_model_hint(running)
                                job_id = ""
                                job_num = -1
                                if running and isinstance(running[0], (list, tuple)) and len(running[0]) >= 2:
                                    job_id = str(running[0][1] or "")
                                    try:
                                        job_num = int(running[0][0])
                                    except (TypeError, ValueError):
                                        job_num = -1
                                new_comfy_hist_primed = True
                                if job_id:
                                    new_comfy_last_hist_id = job_id
                                if job_num >= 0:
                                    new_comfy_last_hist_num = max(comfy_last_hist_num, job_num)
                                wname = f"ComfyUI · {hint}" if hint else "ComfyUI · GPU"
                                if pending:
                                    detail = f"GPU {len(running)} active (+{len(pending)} q)"
                                else:
                                    detail = f"GPU rendering ({len(running)} job)"
                                detected_active["local-comfyui"] = {
                                    "name": wname,
                                    "detail": detail,
                                    "tool": "comfyui",
                                    "project": "ComfyUI",
                                    "activity": "generating",
                                    "role": "artist",
                                    "color_index": 1,
                                    "model": hint,
                                    "job_id": job_id,
                                }
                            else:
                                # Catch sub-3s Turbo jobs that started and finished between /queue polls via /history?max_items=1
                                fast_job_info: Optional[Dict[str, Any]] = None
                                hist = _http_get_json_loopback(cport, "/history?max_items=1", timeout=0.9, max_bytes=4_194_304)
                                if isinstance(hist, dict):
                                    latest_hid = ""
                                    latest_entry: Any = None
                                    best_num = -1
                                    if hist:
                                        for hk, hv in hist.items():
                                            if not (isinstance(hv, dict) and isinstance(hv.get("prompt"), list) and len(hv["prompt"]) >= 2):
                                                continue
                                            hnum = -1
                                            try:
                                                hnum = int(hv["prompt"][0])
                                            except (TypeError, ValueError):
                                                hnum = -1
                                            if hnum >= best_num:
                                                best_num = hnum
                                                latest_hid = str(hk or "")
                                                latest_entry = hv
                                    new_comfy_hist_primed = True
                                    if not comfy_hist_primed:
                                        new_comfy_last_hist_id = latest_hid
                                        new_comfy_last_hist_num = best_num
                                    elif latest_hid and latest_hid != comfy_last_hist_id and latest_hid != prev_comfy_job:
                                        # Only fire when monotonic queue number increased (deleting history lowers best_num -> never false-fires!)
                                        is_monotonic_new = (best_num < 0) or (comfy_last_hist_num < 0) or (best_num > comfy_last_hist_num)
                                        new_comfy_last_hist_id = latest_hid
                                        if best_num >= 0:
                                            new_comfy_last_hist_num = max(comfy_last_hist_num, best_num)
                                        h_status = latest_entry.get("status") if isinstance(latest_entry, dict) else None
                                        is_failed = isinstance(h_status, dict) and (
                                            str(h_status.get("status_str") or "").lower() == "error"
                                            or h_status.get("completed") is False
                                        )
                                        if is_monotonic_new and not is_failed:
                                            h_prompt = latest_entry.get("prompt") if isinstance(latest_entry, dict) else None
                                            hint = _extract_comfyui_model_hint([h_prompt]) if isinstance(h_prompt, list) else ""
                                            wname = f"ComfyUI · {hint}" if hint else "ComfyUI · GPU"
                                            fast_job_info = {
                                                "name": wname,
                                                "detail": "GPU job completed",
                                                "tool": "comfyui",
                                                "project": "ComfyUI",
                                                "activity": "generating",
                                                "role": "artist",
                                                "color_index": 1,
                                                "model": hint,
                                                "job_id": latest_hid,
                                            }
                                if fast_job_info is not None:
                                    detected_active["local-comfyui"] = fast_job_info
                                else:
                                    detected_standby["local-comfyui"] = {
                                        "name": "ComfyUI",
                                        "detail": "Local GPU standby",
                                        "tool": "comfyui",
                                        "project": "ComfyUI",
                                        "role": "artist",
                                        "color_index": 1,
                                    }
                            break
                        elif q_status > 0 and _http_get_json is _DEFAULT_HTTP_GET_JSON:
                            # Unrelated HTTP service on :8000 (e.g., FastAPI/Django) -> negative-cache 60s to avoid 3s spam!
                            non_comfy_updates[cport] = mono_now + 60.0
                    except Exception:
                        pass
                if not comfy_confirmed:
                    # Port open (e.g. unrelated :8000 web server) or transient timeout -> reset priming if not active
                    new_comfy_hist_primed = False
                    new_comfy_last_hist_id = ""
                    new_comfy_last_hist_num = -1
            else:
                confirmed_closed.add("local-comfyui")
                new_comfy_hist_primed = False
                new_comfy_last_hist_id = ""
                new_comfy_last_hist_num = -1
                clear_non_comfy = True

            # 2. Automatic1111 / SD WebUI Forge (:7860) -> REAL step progress via /sdapi/v1/progress (or Gradio /config standby if --api omitted!)
            if self.sdwebui_port > 0 and self.sdwebui_port in open_ports:
                try:
                    pg = _http_get_json_loopback(
                        self.sdwebui_port,
                        "/sdapi/v1/progress?skip_current_image=true",
                        timeout=1.0,
                    )
                    sd_status = int(getattr(_HTTP_TLS, "status", 0) or 0)
                    if isinstance(pg, dict) and "progress" in pg and isinstance(pg.get("state"), dict):
                        servers_meta["sd_webui"] = {"port": self.sdwebui_port, "running": True}
                        st_obj = pg.get("state") or {}
                        job_cnt = _safe_nonneg_int(st_obj.get("job_count"), 0)
                        step = _safe_nonneg_int(st_obj.get("sampling_step"), 0)
                        steps = _safe_nonneg_int(st_obj.get("sampling_steps"), 0)
                        try:
                            pct_raw = float(pg.get("progress") or 0.0)
                            pct = max(0.0, min(1.0, pct_raw)) if math.isfinite(pct_raw) else 0.0
                        except (TypeError, ValueError):
                            pct = 0.0
                        if job_cnt > 0 or step > 0 or pct > 0.001:
                            detail = f"GPU rendering ({step}/{steps})" if steps > 0 else f"GPU rendering ({int(pct * 100)}%)"
                            detected_active["local-sdwebui"] = {
                                "name": "SD Forge · GPU",
                                "detail": detail,
                                "tool": "sdwebui",
                                "project": "SD Forge",
                                "activity": "generating",
                                "role": "artist",
                                "color_index": 4,
                                "progress_pct": pct if pct > 0 else (step / max(1, steps) if steps > 0 else None),
                                "progress_done": step,
                                "progress_total": steps,
                                "turn_steps": step,
                            }
                        else:
                            detected_standby["local-sdwebui"] = {
                                "name": "SD Forge",
                                "detail": "Local GPU standby",
                                "tool": "sdwebui",
                                "project": "SD Forge",
                                "role": "artist",
                                "color_index": 4,
                            }
                    elif sd_status == 404:
                        # Stock Forge/A1111 launched without --api -> detect cleanly via Gradio /config (cached 30s pos / 60s neg!)
                        now_m = time.monotonic()
                        if sd_gradio_ok_until > now_m:
                            is_sd_gradio = True
                        elif sd_gradio_neg_until > now_m and _http_get_json is _DEFAULT_HTTP_GET_JSON:
                            is_sd_gradio = False
                        else:
                            gcfg = _http_get_json_loopback(self.sdwebui_port, "/config", timeout=0.9, max_bytes=4_194_304)
                            is_sd_gradio = False
                            if isinstance(gcfg, dict) and isinstance(gcfg.get("components"), list):
                                blob = str(gcfg.get("title") or "").lower() + " " + str(gcfg.get("components")[:80]).lower()
                                is_sd_gradio = any(k in blob for k in ("stable diffusion", "forge", "txt2img", "img2img", "sd_model_checkpoint"))
                            if is_sd_gradio:
                                new_sd_gradio_ok_until = now_m + 30.0
                                new_sd_gradio_neg_until = 0.0
                            else:
                                new_sd_gradio_neg_until = now_m + 60.0
                        if is_sd_gradio:
                            servers_meta["sd_webui"] = {"port": self.sdwebui_port, "running": True, "api_disabled": True}
                            detected_standby["local-sdwebui"] = {
                                "name": "SD Forge",
                                "detail": "Local GPU standby",
                                "tool": "sdwebui",
                                "project": "SD Forge",
                                "role": "artist",
                                "color_index": 4,
                            }
                except Exception:
                    pass
            else:
                confirmed_closed.add("local-sdwebui")
                new_sd_gradio_ok_until = 0.0
                new_sd_gradio_neg_until = 0.0

            # 3. Ollama (:11434 / OLLAMA_HOST)
            if self.ollama_port > 0 and self.ollama_port in open_ports:
                try:
                    ps = _http_get_json_loopback(self.ollama_port, "/api/ps", host=self.ollama_host, timeout=1.15)
                    if isinstance(ps, dict) and "models" in ps:
                        servers_meta["ollama"] = {"port": self.ollama_port, "running": True}
                        models = ps.get("models")
                        if isinstance(models, list) and models:
                            first = models[0] if isinstance(models[0], dict) else {}
                            mname = _short_model_label(first.get("name") or first.get("model") or "LLM")
                            vram_bytes = sum(
                                _safe_nonneg_int(m.get("size_vram") or m.get("size"), 0)
                                for m in models
                                if isinstance(m, dict)
                            )
                            vram_str = f" ({vram_bytes / (1024**3):.1f}GB)" if vram_bytes > 0 else ""
                            extra_n = f" +{len(models) - 1}" if len(models) > 1 else ""
                            wname = f"Ollama · {mname}{extra_n}" if mname else "Ollama"
                            detail = f"Local LLM loaded{vram_str}"
                            detected_active["local-ollama"] = {
                                "name": wname,
                                "detail": detail,
                                "tool": "ollama",
                                "project": "Ollama",
                                "activity": "local_ai",
                                "role": "gpu",
                                "color_index": 3,
                                "model": mname,
                            }
                        else:
                            detected_standby["local-ollama"] = {
                                "name": "Ollama",
                                "detail": "Local GPU standby",
                                "tool": "ollama",
                                "project": "Ollama",
                                "role": "gpu",
                                "color_index": 3,
                            }
                except Exception:
                    pass
            else:
                confirmed_closed.add("local-ollama")

            # 4. LM Studio (:1234) — prefer native v0.4+ /api/v1/models (exact loaded_instances), then legacy /api/v0/models, then /v1/models
            if self.lmstudio_port > 0 and self.lmstudio_port in open_ports:
                try:
                    lm_handled = False
                    v1n = _http_get_json_loopback(self.lmstudio_port, "/api/v1/models", timeout=1.15)
                    v1n_status = int(getattr(_HTTP_TLS, "status", 0) or 0)
                    if isinstance(v1n, dict) and isinstance(v1n.get("models"), list):
                        lm_handled = True
                        servers_meta["lmstudio"] = {"port": self.lmstudio_port, "running": True}
                        items = v1n.get("models") or []
                        loaded = [
                            m for m in items
                            if isinstance(m, dict)
                            and isinstance(m.get("loaded_instances"), list)
                            and len(m.get("loaded_instances") or []) > 0
                        ]
                        if loaded:
                            mname = _short_model_label(
                                loaded[0].get("display_name") or loaded[0].get("key") or loaded[0].get("id") or "LLM"
                            )
                            wname = f"LM · {mname}" if mname else "LM Studio"
                            detected_active["local-lmstudio"] = {
                                "name": wname,
                                "detail": f"Local model loaded ({len(loaded)})",
                                "tool": "lmstudio",
                                "project": "LM Studio",
                                "activity": "local_ai",
                                "role": "gpu",
                                "color_index": 0,
                                "model": mname,
                            }
                        else:
                            detected_standby["local-lmstudio"] = {
                                "name": "LM Studio",
                                "detail": "Local GPU standby",
                                "tool": "lmstudio",
                                "project": "LM Studio",
                                "role": "gpu",
                                "color_index": 0,
                            }

                    if not lm_handled and (v1n_status in (404, 405) or (_http_get_json is not _DEFAULT_HTTP_GET_JSON)):
                        ms = _http_get_json_loopback(self.lmstudio_port, "/api/v0/models", timeout=1.15)
                        v0_status = int(getattr(_HTTP_TLS, "status", 0) or 0)
                        if isinstance(ms, dict) and isinstance(ms.get("data"), list):
                            lm_handled = True
                            servers_meta["lmstudio"] = {"port": self.lmstudio_port, "running": True}
                            items = ms.get("data") or []
                            loaded = [
                                m for m in items
                                if isinstance(m, dict) and str(m.get("state") or "").lower() == "loaded"
                            ]
                            if loaded:
                                mname = _short_model_label(loaded[0].get("id") or "LLM")
                                wname = f"LM · {mname}" if mname else "LM Studio"
                                detected_active["local-lmstudio"] = {
                                    "name": wname,
                                    "detail": f"Local model loaded ({len(loaded)})",
                                    "tool": "lmstudio",
                                    "project": "LM Studio",
                                    "activity": "local_ai",
                                    "role": "gpu",
                                    "color_index": 0,
                                    "model": mname,
                                }
                            else:
                                detected_standby["local-lmstudio"] = {
                                    "name": "LM Studio",
                                    "detail": "Local GPU standby",
                                    "tool": "lmstudio",
                                    "project": "LM Studio",
                                    "role": "gpu",
                                    "color_index": 0,
                                }
                        elif v0_status in (404, 405) or (_http_get_json is not _DEFAULT_HTTP_GET_JSON):
                            v1 = _http_get_json_loopback(self.lmstudio_port, "/v1/models", timeout=1.15)
                            if isinstance(v1, dict) and isinstance(v1.get("data"), list):
                                # /v1/models also lists unloaded models on disk -> keep standby instead of false-working!
                                servers_meta["lmstudio"] = {"port": self.lmstudio_port, "running": True}
                                detected_standby["local-lmstudio"] = {
                                    "name": "LM Studio",
                                    "detail": "Local GPU standby",
                                    "tool": "lmstudio",
                                    "project": "LM Studio",
                                    "role": "gpu",
                                    "color_index": 0,
                                }
                except Exception:
                    pass
            else:
                confirmed_closed.add("local-lmstudio")

            # 5. KoboldCPP (:5001) — distinguish active generation vs idle loaded standby via /api/extra/generate/check
            if self.kobold_port > 0 and self.kobold_port in open_ports:
                try:
                    km = _http_get_json_loopback(self.kobold_port, "/api/v1/model", timeout=1.0)
                    if isinstance(km, dict) and isinstance(km.get("result"), str):
                        servers_meta["koboldcpp"] = {"port": self.kobold_port, "running": True}
                        res_m = km["result"].strip()
                        if res_m and res_m.lower() not in ("none", "read only"):
                            mname = _short_model_label(res_m)
                            wname = f"Kobold · {mname}" if mname else "KoboldCPP"
                            gen_chk = _http_get_json_loopback(self.kobold_port, "/api/extra/generate/check", timeout=0.7)
                            if isinstance(gen_chk, dict) and isinstance(gen_chk.get("results"), list):
                                is_busy = any(
                                    isinstance(r, dict) and bool(str(r.get("text") or "").strip())
                                    for r in gen_chk["results"]
                                )
                                if is_busy:
                                    detected_active["local-koboldcpp"] = {
                                        "name": wname,
                                        "detail": "Local LLM loaded",
                                        "tool": "koboldcpp",
                                        "project": "KoboldCPP",
                                        "activity": "local_ai",
                                        "role": "gpu",
                                        "color_index": 2,
                                        "model": mname,
                                    }
                                else:
                                    detected_standby["local-koboldcpp"] = {
                                        "name": wname,
                                        "detail": "Local GPU standby",
                                        "tool": "koboldcpp",
                                        "project": "KoboldCPP",
                                        "role": "gpu",
                                        "color_index": 2,
                                    }
                            else:
                                # Password-protected or disabled /generate/check (401/403) -> stay standby instead of stuck working!
                                detected_standby["local-koboldcpp"] = {
                                    "name": wname,
                                    "detail": "Local GPU standby",
                                    "tool": "koboldcpp",
                                    "project": "KoboldCPP",
                                    "role": "gpu",
                                    "color_index": 2,
                                }
                        else:
                            detected_standby["local-koboldcpp"] = {
                                "name": "KoboldCPP",
                                "detail": "Local GPU standby",
                                "tool": "koboldcpp",
                                "project": "KoboldCPP",
                                "role": "gpu",
                                "color_index": 2,
                            }
                except Exception:
                    pass
            else:
                confirmed_closed.add("local-koboldcpp")

            # 6. llama.cpp llama-server (:8080) — strict signature check + /slots active-vs-standby detection
            if self.llamacpp_port > 0 and self.llamacpp_port in open_ports:
                try:
                    lp = _http_get_json_loopback(self.llamacpp_port, "/props", timeout=1.0)
                    if isinstance(lp, dict) and ("default_generation_settings" in lp or "model_path" in lp):
                        servers_meta["llamacpp"] = {"port": self.llamacpp_port, "running": True}
                        mname = _short_model_label(str(lp.get("model_path") or lp.get("model_alias") or "LLM"))
                        wname = f"llama · {mname}" if mname else "llama.cpp"
                        slots = _http_get_json_loopback(self.llamacpp_port, "/slots", timeout=0.7)
                        if isinstance(slots, list) and slots:
                            is_busy = any(
                                isinstance(s, dict)
                                and (s.get("is_processing") is True or _safe_nonneg_int(s.get("state"), 0) != 0)
                                for s in slots
                            )
                            if is_busy:
                                detected_active["local-llamacpp"] = {
                                    "name": wname,
                                    "detail": "Local LLM loaded",
                                    "tool": "llamacpp",
                                    "project": "llama.cpp",
                                    "activity": "local_ai",
                                    "role": "gpu",
                                    "color_index": 5,
                                    "model": mname,
                                }
                            else:
                                detected_standby["local-llamacpp"] = {
                                    "name": wname,
                                    "detail": "Local GPU standby",
                                    "tool": "llamacpp",
                                    "project": "llama.cpp",
                                    "role": "gpu",
                                    "color_index": 5,
                                }
                        else:
                            # llama-server without --slots (501) -> stay standby instead of pinned working forever!
                            detected_standby["local-llamacpp"] = {
                                "name": wname,
                                "detail": "Local GPU standby",
                                "tool": "llamacpp",
                                "project": "llama.cpp",
                                "role": "gpu",
                                "color_index": 5,
                            }
                except Exception:
                    pass
            else:
                confirmed_closed.add("local-llamacpp")

            with self._lock:
                if gen is not None and gen != self._probe_gen:
                    return
                if clear_non_comfy:
                    self._non_comfy_port_until.clear()
                for ncp, ncu in non_comfy_updates.items():
                    if ncu is None:
                        self._non_comfy_port_until.pop(ncp, None)
                    else:
                        self._non_comfy_port_until[ncp] = ncu
                if new_sd_gradio_ok_until is not None:
                    self._sd_gradio_ok_until = new_sd_gradio_ok_until
                if new_sd_gradio_neg_until is not None:
                    self._sd_gradio_neg_until = new_sd_gradio_neg_until
                if new_comfy_hist_primed is not None:
                    self._comfy_history_primed = new_comfy_hist_primed
                if new_comfy_last_hist_id is not None:
                    self._comfy_last_history_id = new_comfy_last_hist_id
                if new_comfy_last_hist_num is not None:
                    self._comfy_last_history_num = new_comfy_last_hist_num
                # Preserve server metadata for 1st-strike transient misses matching 2-strike worker hysteresis
                merged_meta = dict(servers_meta)
                for srv_k, srv_v in self._detected_servers.items():
                    if srv_k not in merged_meta:
                        wid_map = {
                            "comfyui": "local-comfyui",
                            "sd_webui": "local-sdwebui",
                            "ollama": "local-ollama",
                            "lmstudio": "local-lmstudio",
                            "koboldcpp": "local-koboldcpp",
                            "llamacpp": "local-llamacpp",
                        }
                        w_ref = self._workers.get(wid_map.get(srv_k, ""))
                        if w_ref is not None and w_ref.server_up and wid_map.get(srv_k, "") not in confirmed_closed and w_ref.miss_strikes < 1:
                            merged_meta[srv_k] = srv_v
                self._detected_servers = merged_meta

                # 1) Upsert active workers
                for wid, info in detected_active.items():
                    prev = self._workers.get(wid)
                    new_job_id = str(info.get("job_id") or "")
                    if prev is None:
                        self._workers[wid] = _LocalWorkerState(
                            worker_id=wid,
                            raw_name=info["name"],
                            raw_detail=info["detail"],
                            tool=info["tool"],
                            project=info["project"],
                            active=True,
                            server_up=True,
                            started_at=now,
                            last_active_at=now,
                            updated_at=now,
                            activity=info["activity"],
                            role=info["role"],
                            color_index=info["color_index"],
                            miss_strikes=0,
                            progress_pct=info.get("progress_pct"),
                            progress_done=int(info.get("progress_done") or 0),
                            progress_total=int(info.get("progress_total") or 0),
                            turn_steps=int(info.get("turn_steps") or 0),
                            model=str(info.get("model") or ""),
                            last_job_id=new_job_id,
                        )
                    else:
                        switched_job = bool(new_job_id and prev.last_job_id and new_job_id != prev.last_job_id)
                        if prev.active and switched_job:
                            prev.tasks_done += 1
                        if not prev.active or switched_job:
                            prev.started_at = now
                        prev.raw_name = info["name"]
                        prev.raw_detail = info["detail"]
                        prev.tool = info["tool"]
                        prev.project = info["project"]
                        prev.activity = info["activity"]
                        prev.role = info["role"]
                        prev.color_index = info["color_index"]
                        prev.active = True
                        prev.server_up = True
                        prev.miss_strikes = 0
                        prev.last_active_at = now
                        prev.updated_at = now
                        prev.progress_pct = info.get("progress_pct")
                        prev.progress_done = int(info.get("progress_done") or 0)
                        prev.progress_total = int(info.get("progress_total") or 0)
                        prev.turn_steps = int(info.get("turn_steps") or 0)
                        prev.model = str(info.get("model") or ("" if switched_job else prev.model))
                        if new_job_id:
                            prev.last_job_id = new_job_id

                # 2) Upsert confirmed standby servers (alive with empty queue -> stay ready at HUB/Lounge!)
                for wid, info in detected_standby.items():
                    prev = self._workers.get(wid)
                    if prev is None:
                        self._workers[wid] = _LocalWorkerState(
                            worker_id=wid,
                            raw_name=info["name"],
                            raw_detail=info["detail"],
                            tool=info["tool"],
                            project=info["project"],
                            active=False,
                            server_up=True,
                            started_at=now,
                            last_active_at=now,
                            updated_at=now - 60.0,  # Chill gracefully in Lounge when freshly discovered idle!
                            activity="idle",
                            role=info["role"],
                            color_index=info["color_index"],
                            miss_strikes=0,
                        )
                    else:
                        if prev.active:
                            prev.active = False
                            prev.tasks_done += 1
                            prev.raw_detail = "Local GPU job done"
                            prev.updated_at = now
                        elif (now - prev.updated_at) > 25.0:
                            prev.raw_detail = info["detail"]
                        # Always clear stale active model name once back in standby (e.g. Ollama unloaded all models!)
                        prev.raw_name = info["name"]
                        prev.model = ""
                        prev.server_up = True
                        prev.miss_strikes = 0
                        prev.progress_pct = None
                        prev.progress_done = 0
                        prev.progress_total = 0
                        prev.turn_steps = 0

                # 3) Handle closed ports / transient timeouts (2-strike hysteresis for BOTH active & standby!)
                for wid, st in list(self._workers.items()):
                    if wid in detected_active or wid in detected_standby:
                        continue
                    if wid in confirmed_closed:
                        st.server_up = False
                        if st.active:
                            st.active = False
                            st.tasks_done += 1
                            st.miss_strikes = 0
                            st.raw_detail = "Local GPU job done"
                            st.updated_at = now
                            st.last_active_at = now
                    elif st.active or st.server_up:
                        st.miss_strikes += 1
                        if st.miss_strikes >= 2:
                            if st.active:
                                st.active = False
                                st.tasks_done += 1
                                st.raw_detail = "Local GPU job done"
                                st.updated_at = now
                                st.last_active_at = now
                            st.server_up = False
                            st.miss_strikes = 0
        except Exception:
            pass
        finally:
            with self._lock:
                self._probing = False

    def poll(self, now: Optional[float] = None) -> Tuple[List[CrewMember], List[CommPulse]]:
        custom_now = now is not None
        now = now if custom_now else time.time()
        mono = time.monotonic()

        due = (
            ((now - self._last_check_at) >= self.poll_interval or (now - self._last_check_at) < -5.0)
            if custom_now
            else (self._last_check_mono is None or (mono - self._last_check_mono) >= self.poll_interval)
        )
        if due:
            self._last_check_at = now
            self._last_check_mono = mono
            target_ports = {
                p for p in (
                    self.comfyui_port,
                    self.comfyui_desktop_port,
                    self.ollama_port,
                    self.lmstudio_port,
                    self.sdwebui_port,
                    self.kobold_port,
                    self.llamacpp_port,
                )
                if p > 0
            }
            open_ports = _listening_ipv4_ports(target_ports)
            if open_ports is None:
                pass
            elif open_ports:
                should_spawn = False
                probe_gen = 0
                with self._lock:
                    if not self._probing:
                        self._probing = True
                        self._probe_gen += 1
                        probe_gen = self._probe_gen
                        should_spawn = True
                if should_spawn:
                    port_fams = dict(getattr(_HTTP_TLS, "port_families", {}) or {})
                    def _run_probe(op=open_ports, n=now, pg=probe_gen, pf=port_fams) -> None:
                        _HTTP_TLS.port_families = pf
                        self._probe_worker_thread(op, n, pg)

                    t = threading.Thread(
                        target=_run_probe,
                        name="idlecrews-local-ai-probe",
                        daemon=True,
                    )
                    try:
                        t.start()
                    except RuntimeError:
                        with self._lock:
                            self._probing = False
            else:
                with self._lock:
                    self._probe_gen += 1
                    self._detected_servers = {}
                    self._comfy_history_primed = False
                    self._comfy_last_history_id = ""
                    self._comfy_last_history_num = -1
                    self._non_comfy_port_until.clear()
                    self._sd_gradio_ok_until = 0.0
                    self._sd_gradio_neg_until = 0.0
                    for st in self._workers.values():
                        st.server_up = False
                        if st.active:
                            st.active = False
                            st.tasks_done += 1
                            st.miss_strikes = 0
                            st.raw_detail = "Local GPU job done"
                            st.updated_at = now
                            st.last_active_at = now

        crews: List[CrewMember] = []
        with self._lock:
            for wid, st in list(self._workers.items()):
                linger_delta = now - st.last_active_at
                # Retire ONLY when the server itself closed (keep standby crew alive while server is running!)
                if not st.active and not st.server_up and (linger_delta > self.done_linger_seconds or linger_delta < -5.0):
                    del self._workers[wid]
                    continue

                zone = "working" if st.active else "ready"
                activity: CrewActivity = st.activity if st.active else "idle"
                safe_proj = self.privacy.sanitize_project(st.project or "Local AI")
                safe_name = self.privacy.sanitize_session_name(
                    session_id=wid,
                    raw_title=st.raw_name,
                    project=st.project or "Local AI",
                    is_subagent=False,
                    role=st.role,
                    expanded=False,
                    is_local_station=True,
                )
                safe_full = self.privacy.sanitize_session_name(
                    session_id=wid,
                    raw_title=st.raw_name,
                    project=st.project or "Local AI",
                    is_subagent=False,
                    role=st.role,
                    expanded=True,
                    is_local_station=True,
                )
                safe_detail = self.privacy.sanitize_detail(activity, st.raw_detail)
                crews.append(
                    CrewMember(
                        id=wid,
                        source=self.name,
                        name=safe_name,
                        full_name=safe_full,
                        project=safe_proj,
                        role=st.role,
                        activity=activity,
                        zone=zone,
                        detail=safe_detail,
                        tool=st.tool,
                        color_index=st.color_index,
                        progress_pct=st.progress_pct if st.active else None,
                        progress_done=st.progress_done if st.active else 0,
                        progress_total=st.progress_total if st.active else 0,
                        turn_steps=st.turn_steps if st.active else 0,
                        turn_started_at=st.started_at,
                        model=self.privacy.sanitize_model(st.model),
                        tasks_done=st.tasks_done,
                        updated_at=st.updated_at,
                    )
                )
        return crews, []
