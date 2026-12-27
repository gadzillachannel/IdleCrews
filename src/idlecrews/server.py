"""Ultra-lightweight stdlib HTTP + SSE bridge for IdleCrews UI & Telemetry."""

from __future__ import annotations

import ipaddress
import json
import math
import mimetypes
import os
import socket
import sys
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Literal, Optional, Tuple
from urllib.parse import urlparse

from idlecrews.engine import WorldEngine
from idlecrews.paths import get_logs_dir

_CLIPBOARD_LOCK = threading.Lock()
_HOOK_LOCK = threading.Lock()
_WIN_CLIPBOARD_DLLS: Optional[Tuple[Any, Any]] = None


def probe_antigravity_hook_installed(hooks_path: Optional[Path] = None) -> Optional[bool]:
    """Probe whether ~/.gemini/config/hooks.json has an enabled idlecrews-title-sync entry.

    Returns:
      - True:  hooks.json exists and contains an enabled dict entry for 'idlecrews-title-sync'
      - False: hooks.json is missing, empty, invalid JSON, or lacks an enabled entry
      - None:  transient I/O / PermissionError reading an existing hooks.json (indeterminate)
    """
    target = hooks_path if hooks_path is not None else (Path.home() / ".gemini" / "config" / "hooks.json")
    raw_txt: Optional[str] = None
    for attempt in range(3):
        try:
            raw_txt = target.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00")
            break
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            return False
        except PermissionError:
            try:
                if target.is_dir():
                    return False
            except OSError:
                pass
            if attempt == 2:
                return None
            time.sleep(0.02)
        except OSError:
            return None
        except ValueError:
            return False
    if not raw_txt or not raw_txt.strip():
        return False
    try:
        raw_h = json.loads(raw_txt)
    except (ValueError, RecursionError):
        return False
    if not isinstance(raw_h, dict):
        return False
    ent = raw_h.get("idlecrews-title-sync")
    return isinstance(ent, dict) and ent.get("enabled", True) is not False


def _is_antigravity_hook_installed(hooks_path: Path) -> bool:
    """Return True iff ~/.gemini/config/hooks.json has an enabled idlecrews-title-sync entry."""
    return probe_antigravity_hook_installed(hooks_path) is True


def _get_win_clipboard_dlls() -> Tuple[Any, Any]:
    global _WIN_CLIPBOARD_DLLS
    if _WIN_CLIPBOARD_DLLS is None:
        import ctypes

        u32 = ctypes.WinDLL("user32")
        k32 = ctypes.WinDLL("kernel32")
        u32.OpenClipboard.argtypes = [ctypes.c_void_p]
        u32.OpenClipboard.restype = ctypes.c_bool
        u32.EmptyClipboard.restype = ctypes.c_bool
        u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        u32.SetClipboardData.restype = ctypes.c_void_p
        u32.CloseClipboard.restype = ctypes.c_bool
        k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.restype = ctypes.c_bool
        k32.GlobalFree.argtypes = [ctypes.c_void_p]
        _WIN_CLIPBOARD_DLLS = (u32, k32)
    return _WIN_CLIPBOARD_DLLS


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    # On Windows, SO_REUSEADDR permits split-brain dual listeners on the same loopback port!
    # Use SO_EXCLUSIVEADDRUSE on win32 so duplicate binds fail fast and cleanly.
    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True

    def __init__(self, server_address, RequestHandlerClass, bind_and_activate: bool = True) -> None:
        host = str(server_address[0] or "").strip("[]")
        if ":" in host:
            self.address_family = socket.AF_INET6
            server_address = (host, server_address[1])
        super().__init__(server_address, RequestHandlerClass, bind_and_activate=bind_and_activate)

    def server_bind(self) -> None:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()


def _finite_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        f = float(val)
        return int(f) if math.isfinite(f) else default
    except (TypeError, ValueError, OverflowError):
        return default


_EXPLICIT_MIME: dict[str, str] = {
    ".html": "text/html",
    ".htm": "text/html",
    ".js": "application/javascript",
    ".mjs": "application/javascript",
    ".css": "text/css",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


class IdleCrewsServer:
    """Serves the 3D stage UI, privacy controls, resource/token metrics, and SSE stream."""

    def __init__(
        self,
        ui_dir: Path,
        host: str = "127.0.0.1",
        port: int = 47821,
        initial_mode: Literal["live", "demo"] = "live",
        overlay_bridge: Optional[object] = None,
        respect_saved_mode: bool = False,
    ) -> None:
        self.ui_dir = ui_dir.resolve()
        self.host = host
        self.port = port
        self.engine = WorldEngine(initial_mode=initial_mode, respect_saved_mode=respect_saved_mode)
        self.overlay_bridge = overlay_bridge
        self.boot_id: str = uuid.uuid4().hex[:12]
        self._lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._poll_wake = threading.Event()
        self._poller_thread: Optional[threading.Thread] = None
        self._cached_snap: Optional[Any] = None
        self._cached_json: str = ""
        self._cached_digest: str = ""
        self._cached_at_mono: float = 0.0
        self._cache_gen: int = 0
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._serve_thread: Optional[threading.Thread] = None
        self._serve_lock = threading.Lock()
        self._serving: bool = False
        self._active_stamp = get_logs_dir() / ".idlecrews_active"
        self._last_active_touch_mono: Optional[float] = None
        self._sse_lock = threading.Lock()
        self._sse_clients: int = 0
        self._max_sse_clients: int = 16

    def _touch_active_stamp(self, force: bool = False) -> None:
        if self._stop_ev.is_set():
            return
        mono = time.monotonic()
        if not force and self._last_active_touch_mono is not None and (mono - self._last_active_touch_mono) < 30.0:
            return
        self._last_active_touch_mono = mono
        try:
            self._active_stamp.parent.mkdir(parents=True, exist_ok=True)
            self._active_stamp.touch()
        except OSError:
            pass

    def _clear_active_stamp(self) -> None:
        try:
            self._active_stamp.unlink(missing_ok=True)
        except OSError:
            pass

    def _notify_tray(self) -> None:
        bridge = self.overlay_bridge
        if bridge is not None and hasattr(bridge, "sync_tray_menu"):
            try:
                bridge.sync_tray_menu()
            except Exception:
                pass

    def _refresh_snapshot_locked(self) -> Tuple[Any, str, str]:
        """Run one engine.tick() while caller holds _refresh_lock, with generation guard against stale privacy resurrection."""
        self._touch_active_stamp()
        for _ in range(3):
            with self._cache_lock:
                gen_before = self._cache_gen
            with self._lock:
                snap = self.engine.tick()
            d = snap.to_dict()
            d["server_boot_id"] = self.boot_id
            raw_json = json.dumps(d, ensure_ascii=False)
            d_digest = dict(d)
            d_digest.pop("timestamp", None)
            if isinstance(d_digest.get("telemetry"), dict):
                t_copy = dict(d_digest["telemetry"])
                t_copy.pop("ts", None)
                t_copy.pop("uptime_sec", None)
                if isinstance(t_copy.get("idlecrews_app"), dict):
                    app_copy = dict(t_copy["idlecrews_app"])
                    app_copy.pop("uptime_sec", None)
                    app_copy.pop("backend_cpu_pct", None)
                    app_copy.pop("adapter_poll_ms", None)
                    t_copy["idlecrews_app"] = app_copy
                d_digest["telemetry"] = t_copy
            digest = json.dumps(d_digest, ensure_ascii=False)
            with self._cache_lock:
                if self._cache_gen == gen_before:
                    self._cached_snap = snap
                    self._cached_json = raw_json
                    self._cached_digest = digest
                    self._cached_at_mono = time.monotonic()
                    return snap, raw_json, digest
        return snap, raw_json, digest

    def _refresh_snapshot_now(self) -> Tuple[Any, str, str]:
        """Run one engine.tick() serialized under _refresh_lock with generation guard (prevents stale privacy resurrection & N-client SSE stampedes!)."""
        with self._refresh_lock:
            return self._refresh_snapshot_locked()

    def _start_poller(self) -> None:
        if self._poller_thread is not None and self._poller_thread.is_alive():
            return
        # Prime cache synchronously once so first /api/state returns immediately
        try:
            self._refresh_snapshot_now()
        except Exception:
            pass

        def _loop() -> None:
            while not self._stop_ev.is_set():
                self._poll_wake.wait(timeout=0.45)
                self._poll_wake.clear()
                if self._stop_ev.is_set():
                    break
                try:
                    self._refresh_snapshot_now()
                except Exception:
                    pass

        self._poller_thread = threading.Thread(target=_loop, name="idlecrews-poller", daemon=True)
        self._poller_thread.start()

    def _invalidate_snapshot_cache(self) -> None:
        with self._cache_lock:
            self._cache_gen += 1
            self._cached_snap = None

    def _get_cached_snapshot(self, force_fresh: bool = False) -> Tuple[Any, str, str]:
        with self._cache_lock:
            snap = self._cached_snap
            raw_json = self._cached_json
            digest = self._cached_digest
            age = time.monotonic() - self._cached_at_mono
        if not force_fresh and snap is not None and (self._poller_thread is not None or age <= 0.25):
            return snap, raw_json, digest
        # Coalesce concurrent N-client wakeups behind _refresh_lock so only 1 tick executes per invalidation
        with self._refresh_lock:
            with self._cache_lock:
                snap2 = self._cached_snap
                raw2 = self._cached_json
                dig2 = self._cached_digest
                age2 = time.monotonic() - self._cached_at_mono
            if not force_fresh and snap2 is not None and (self._poller_thread is not None or age2 <= 0.25):
                return snap2, raw2, dig2
            return self._refresh_snapshot_locked()

    def snapshot_json(self) -> str:
        _, raw_json, _ = self._get_cached_snapshot()
        return raw_json

    def _make_handler(self):
        srv = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 10.0

            def log_message(self, format: str, *args) -> None:
                return

            def handle(self) -> None:
                try:
                    super().handle()
                except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError, socket.timeout, OSError):
                    return

            def _actual_port(self) -> int:
                try:
                    if srv._httpd is not None:
                        return int(srv._httpd.server_address[1])
                except Exception:
                    pass
                return int(srv.port)

            def _is_loopback_client(self) -> bool:
                addr = str((self.client_address or ("", 0))[0] or "").strip().lower()
                return addr in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

            def _allowed_hosts(self) -> set[str]:
                p = self._actual_port()
                hosts = {
                    f"127.0.0.1:{p}",
                    f"localhost:{p}",
                    f"[::1]:{p}",
                    "127.0.0.1",
                    "localhost",
                    "[::1]",
                }
                h = (srv.host or "").strip().strip("[]").lower()
                if h and h not in ("0.0.0.0", "::", "*"):
                    h_fmt = f"[{h}]" if ":" in h else h
                    hosts.add(f"{h_fmt}:{p}")
                    hosts.add(h_fmt)
                return hosts

            def _is_host_allowed(self) -> bool:
                raw_host = (self.headers.get("Host") or "").strip().lower()
                if not raw_host:
                    return True
                if raw_host in self._allowed_hosts():
                    return True
                # If user explicitly passed --allow-lan (0.0.0.0 / ::), allow ONLY loopback, raw private/local IPs, or local hostname!
                if (srv.host or "").strip().strip("[]") in ("0.0.0.0", "::"):
                    if any(ch in raw_host for ch in "@/?#\\ \t\r\n"):
                        return False
                    p = self._actual_port()
                    try:
                        parsed_h = urlparse(f"http://{raw_host}")
                        if parsed_h.username is not None or parsed_h.password is not None or parsed_h.path:
                            return False
                        hp = parsed_h.port
                        if hp is not None and hp != p:
                            return False
                        hn = (parsed_h.hostname or "").strip().lower()
                    except Exception:
                        return False
                    if not hn:
                        return False
                    if hn in ("localhost", socket.gethostname().lower(), f"{socket.gethostname().lower()}.local"):
                        return True
                    try:
                        ip = ipaddress.ip_address(hn)
                        return (not ip.is_unspecified) and (ip.is_loopback or ip.is_private or ip.is_link_local)
                    except ValueError:
                        return False
                return False

            def _allowed_origins(self) -> set[str]:
                p = self._actual_port()
                origins = {
                    f"http://127.0.0.1:{p}",
                    f"http://localhost:{p}",
                    f"http://[::1]:{p}",
                }
                if p == 80:
                    origins.update({"http://127.0.0.1", "http://localhost", "http://[::1]"})
                h = (srv.host or "").strip().strip("[]").lower()
                if h and h not in ("0.0.0.0", "::", "*"):
                    h_fmt = f"[{h}]" if ":" in h else h
                    origins.add(f"http://{h_fmt}:{p}")
                    if p == 80:
                        origins.add(f"http://{h_fmt}")
                elif h in ("0.0.0.0", "::"):
                    req_h = (self.headers.get("Host") or "").strip().lower()
                    if req_h and self._is_host_allowed():
                        origins.add(f"http://{req_h}")
                return origins

            def _is_same_origin_request(self) -> bool:
                allowed = self._allowed_origins()
                origin = (self.headers.get("Origin") or "").strip().rstrip("/").lower()
                referer = (self.headers.get("Referer") or "").strip().lower()
                fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
                if origin and origin not in allowed:
                    return False
                if not origin and referer:
                    if not any(referer == ao or referer.startswith(ao + "/") for ao in allowed):
                        return False
                if fetch_site and fetch_site not in ("same-origin", "none"):
                    return False
                return True

            def _send_security_headers(self) -> None:
                self.send_header("X-Frame-Options", "DENY")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'",
                )
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")

            def _send_json(self, payload: dict, status: int = 200) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self._send_security_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                if self.close_connection:
                    self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if not self._is_host_allowed():
                    self._send_json({"ok": False, "error": "forbidden host"}, status=403)
                    return
                parsed = urlparse(self.path)
                path = parsed.path

                if path.startswith("/api/"):
                    if not self._is_same_origin_request():
                        self._send_json({"ok": False, "error": "forbidden origin"}, status=403)
                        return

                if path == "/api/state":
                    raw = srv.snapshot_json().encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self._send_security_headers()
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(raw)
                    return

                if path == "/api/overlay/cursor":
                    if not self._is_loopback_client():
                        self._send_json({"ok": False, "error": "loopback only"}, status=403)
                        return
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "get_cursor_relative"):
                        payload = srv.overlay_bridge.get_cursor_relative()
                        payload["server_boot_id"] = srv.boot_id
                        self._send_json(payload)
                    else:
                        self._send_json({"inside": False, "x": -999, "y": -999, "click_through": False, "server_boot_id": srv.boot_id})
                    return

                if path == "/api/overlay/state":
                    if not self._is_loopback_client():
                        self._send_json({"ok": False, "error": "loopback only"}, status=403)
                        return
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "get_overlay_state"):
                        payload = srv.overlay_bridge.get_overlay_state()
                        payload["server_boot_id"] = srv.boot_id
                        self._send_json(payload)
                    else:
                        lg = srv.engine.get_language()
                        self._send_json({
                            "available": False,
                            "auto_blank": False,
                            "consented": False,
                            "platform": "web",
                            "language": lg["language"],
                            "effective_language": lg["effective_language"],
                            "theme": srv.engine.theme,
                            "server_boot_id": srv.boot_id,
                        })
                    return

                if path == "/api/detected-tools":
                    det = srv.engine.get_detected_tools()
                    det["port"] = self._actual_port()
                    self._send_json(det)
                    return

                if path == "/api/hooks/antigravity":
                    if not self._is_loopback_client():
                        self._send_json({"ok": False, "error": "loopback only"}, status=403)
                        return
                    try:
                        from idlecrews.paths import get_config_dir, get_repo_root

                        ag_dirs = getattr(srv.engine.live_adapter, "brain_dirs", None) or [srv.engine.live_adapter.brain_dir]
                        ag_installed = any(d.exists() or d.parent.exists() for d in ag_dirs)
                        cfg_path = get_config_dir(get_repo_root()) / "overlay.json"
                        hooks_path = Path.home() / ".gemini" / "config" / "hooks.json"
                        enabled = False
                        hook_installed = False
                        with _HOOK_LOCK:
                            if cfg_path.is_file():
                                try:
                                    raw_txt = cfg_path.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00")
                                    if raw_txt.strip():
                                        raw_cfg = json.loads(raw_txt)
                                        if isinstance(raw_cfg, dict):
                                            enabled = bool(raw_cfg.get("auto_launch_with_antigravity", False))
                                except Exception:
                                    enabled = False
                            hook_installed = _is_antigravity_hook_installed(hooks_path)
                        self._send_json({
                            "ok": True,
                            "installed": hook_installed,
                            "enabled": bool(enabled and hook_installed),
                            "antigravity_installed": ag_installed,
                        })
                    except Exception:
                        self._send_json({"ok": False, "error": "failed to read hook state"}, status=500)
                    return

                if path == "/api/style":
                    with srv._lock:
                        st_out = srv.engine.get_style()
                    self._send_json(st_out)
                    return

                if path == "/api/language":
                    with srv._lock:
                        lg_out = srv.engine.get_language()
                    self._send_json(lg_out)
                    return

                if path == "/api/metrics":
                    snap, _, _ = srv._get_cached_snapshot()
                    hist = srv.engine.telemetry.recent_history()
                    priv = srv.engine.privacy.to_public_dict()
                    self._send_json({"current": snap.telemetry, "history": hist, "privacy": priv})
                    return

                if path == "/api/stream":
                    with srv._sse_lock:
                        too_many = srv._sse_clients >= srv._max_sse_clients
                        if not too_many:
                            srv._sse_clients += 1
                    if too_many:
                        self.close_connection = True
                        self._send_json({"ok": False, "error": "too many stream clients"}, status=429)
                        return
                    try:
                        # Always close SSE socket on exit so HTTP/1.1 keep-alive never stalls 5s on stop() or client timeout!
                        self.close_connection = True
                        self.send_response(HTTPStatus.OK)
                        self._send_security_headers()
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control", "no-cache")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        try:
                            self.connection.settimeout(5.0)
                        except OSError:
                            pass
                        last_digest = ""
                        idle_ticks = 0
                        try:
                            while not srv._stop_ev.is_set():
                                _, payload, digest = srv._get_cached_snapshot()
                                if digest != last_digest:
                                    frame = f"data: {payload}\n\n".encode("utf-8")
                                    self.wfile.write(frame)
                                    self.wfile.flush()
                                    last_digest = digest
                                    idle_ticks = 0
                                else:
                                    idle_ticks += 1
                                    if idle_ticks >= 4:
                                        self.wfile.write(b": keepalive\n\n")
                                        self.wfile.flush()
                                        idle_ticks = 0
                                if srv._stop_ev.wait(0.5):
                                    break
                        except (BrokenPipeError, ConnectionResetError, TimeoutError, socket.timeout, OSError):
                            return
                    finally:
                        with srv._sse_lock:
                            srv._sse_clients = max(0, srv._sse_clients - 1)
                    return

                rel = "index.html" if path in ("/", "") else path.lstrip("/")
                # Reject backslashes, drive/UNC prefixes, null bytes, and parent traversal BEFORE calling .resolve()!
                if "\\" in rel or ":" in rel or "\x00" in rel or ".." in Path(rel).parts or Path(rel).is_absolute():
                    self._send_json({"ok": False, "error": "not found"}, status=404)
                    return
                ui_root = srv.ui_dir.resolve()
                try:
                    target = (ui_root / rel).resolve()
                    target.relative_to(ui_root)
                    is_inside = True
                except (OSError, ValueError):
                    target = ui_root
                    is_inside = False
                if not is_inside or not target.is_file():
                    self._send_json({"ok": False, "error": "not found"}, status=404)
                    return

                ctype = _EXPLICIT_MIME.get(target.suffix.lower())
                if not ctype:
                    ctype, _ = mimetypes.guess_type(str(target))
                ctype = ctype or "application/octet-stream"
                needs_charset = ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml")
                data = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self._send_security_headers()
                self.send_header("Content-Type", f"{ctype}; charset=utf-8" if needs_charset else ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                # Never allow HTTP/1.1 keep-alive request smuggling when rejecting a POST before draining its body!
                if self.headers.get("Transfer-Encoding"):
                    self.close_connection = True
                    self._send_json({"ok": False, "error": "transfer-encoding not supported"}, status=501)
                    return
                if not self._is_host_allowed():
                    self.close_connection = True
                    self._send_json({"ok": False, "error": "forbidden host"}, status=403)
                    return
                parsed = urlparse(self.path)
                path = parsed.path

                # Strict browser CSRF defense (Origin + Referer + Sec-Fetch-Site + Content-Type) while keeping local scripts/curl working!
                if not self._is_same_origin_request():
                    self.close_connection = True
                    self._send_json({"ok": False, "error": "forbidden origin"}, status=403)
                    return

                # Desktop overlay control endpoints are strictly loopback-only even when --allow-lan is set!
                if path.startswith("/api/overlay/") and not self._is_loopback_client():
                    self.close_connection = True
                    self._send_json({"ok": False, "error": "loopback only"}, status=403)
                    return

                cl_values = self.headers.get_all("Content-Length") or []
                if len(cl_values) > 1:
                    self.close_connection = True
                    self._send_json({"ok": False, "error": "duplicate content-length"}, status=400)
                    return
                raw_cl_str = (cl_values[0] if cl_values else "0").strip()
                try:
                    raw_len = int(raw_cl_str) if raw_cl_str else 0
                except ValueError:
                    self.close_connection = True
                    self._send_json({"ok": False, "error": "invalid content-length"}, status=400)
                    return
                if raw_len < 0:
                    self.close_connection = True
                    self._send_json({"ok": False, "error": "invalid content-length"}, status=400)
                    return
                has_browser_origin = bool(self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site"))
                if raw_len > 0 or has_browser_origin:
                    ct_hdr = (self.headers.get("Content-Type") or "").strip().lower()
                    if (ct_hdr and not ct_hdr.startswith("application/json")) or (has_browser_origin and not ct_hdr):
                        self.close_connection = True
                        self._send_json({"ok": False, "error": "unsupported content-type"}, status=415)
                        return
                if raw_len > 512 * 1024:
                    self.close_connection = True
                    self._send_json({"ok": False, "error": "payload too large"}, status=413)
                    return
                length = raw_len
                body = self.rfile.read(length) if length > 0 else b""
                if length > 0 and len(body) < length:
                    self.close_connection = True
                    self._send_json({"ok": False, "error": "incomplete body"}, status=400)
                    return
                if length > 0:
                    def _reject_nonfinite(tok: str) -> Any:
                        raise ValueError(f"non-finite JSON constant: {tok}")

                    try:
                        raw = json.loads(body.decode("utf-8"), parse_constant=_reject_nonfinite)
                    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
                        self._send_json({"ok": False, "error": "invalid json"}, status=400)
                        return
                    if not isinstance(raw, dict):
                        self._send_json({"ok": False, "error": "expected json object"}, status=400)
                        return
                    data = raw
                else:
                    data = {}

                if path == "/api/mode":
                    mode = data.get("mode")
                    if mode in ("live", "demo"):
                        persist = data.get("persist", True) is True
                        with srv._lock:
                            srv.engine.set_mode(mode, persist=persist)
                            srv._invalidate_snapshot_cache()
                        srv._poll_wake.set()
                        srv._notify_tray()
                        self._send_json({"ok": True, "mode": mode})
                        return
                    self._send_json({"ok": False, "error": "invalid mode"}, status=400)
                    return

                if path == "/api/style":
                    raw_shuffle = data.get("shuffle", False)
                    if not isinstance(raw_shuffle, bool):
                        self._send_json({"ok": False, "error": "invalid shuffle flag"}, status=400)
                        return
                    try:
                        with srv._lock:
                            st = srv.engine.set_style(
                                avatar_theme=data.get("avatar_theme") if "avatar_theme" in data else None,
                                outfit_mode=data.get("outfit_mode") if "outfit_mode" in data else None,
                                wardrobe_seed=data.get("wardrobe_seed") if "wardrobe_seed" in data else None,
                                shuffle=raw_shuffle,
                                theme=data.get("theme") if "theme" in data else None,
                            )
                            srv._invalidate_snapshot_cache()
                        srv._poll_wake.set()
                        srv._notify_tray()
                        self._send_json({"ok": True, **st})
                    except ValueError as exc:
                        self._send_json({"ok": False, "error": str(exc)}, status=400)
                    return

                if path == "/api/privacy":
                    if not self._is_loopback_client():
                        self._send_json({"ok": False, "error": "loopback only"}, status=403)
                        return
                    pmode = data.get("mode")
                    if pmode in ("safe", "minimal", "full"):
                        with srv._lock:
                            srv.engine.set_privacy_mode(pmode)
                            srv._invalidate_snapshot_cache()
                        srv._poll_wake.set()
                        srv._notify_tray()
                        self._send_json({"ok": True, "privacy_mode": pmode})
                        return
                    self._send_json({"ok": False, "error": "invalid privacy mode"}, status=400)
                    return

                if path == "/api/language":
                    try:
                        with srv._lock:
                            lg = srv.engine.set_language(data.get("language"))
                            srv._invalidate_snapshot_cache()
                        srv._poll_wake.set()
                        srv._notify_tray()
                        self._send_json({"ok": True, **lg})
                    except ValueError as exc:
                        self._send_json({"ok": False, "error": str(exc)}, status=400)
                    return

                if path == "/api/rename":
                    if not self._is_loopback_client():
                        self._send_json({"ok": False, "error": "loopback only"}, status=403)
                        return
                    sid = str(data.get("session_id") or "").strip()
                    alias = str(data.get("alias") or "")
                    if sid:
                        with srv._lock:
                            srv.engine.rename_session(sid, alias)
                            srv._invalidate_snapshot_cache()
                        srv._poll_wake.set()
                        self._send_json({"ok": True, "session_id": sid, "alias": alias})
                        return
                    self._send_json({"ok": False, "error": "missing session_id"}, status=400)
                    return

                if path == "/api/ui-metrics":
                    srv.engine.update_ui_metrics(
                        draw_ms=_finite_float(data.get("draw_ms"), 0.0),
                        fps=_finite_float(data.get("fps"), 30.0),
                        prims=_safe_int(data.get("prims"), 0),
                    )
                    self._send_json({"ok": True})
                    return

                if path == "/api/overlay/viewport":
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "handle_viewport_metrics"):
                        res = srv.overlay_bridge.handle_viewport_metrics(data)
                        st = 403 if res.get("error") == "invalid overlay token" else 200
                        self._send_json(res, status=st)
                        return
                    self._send_json({"ok": True})
                    return

                if path == "/api/overlay/focus-session":
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "handle_focus_session"):
                        res = srv.overlay_bridge.handle_focus_session(data)
                        self._send_json(res)
                        return
                    self._send_json({"ok": False, "focused": False})
                    return

                if path == "/api/overlay/size":
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "handle_resize"):
                        res = srv.overlay_bridge.handle_resize(data)
                        self._send_json(res)
                        return
                    self._send_json({"ok": False, "error": "overlay inactive"}, status=400)
                    return

                if path == "/api/overlay/pos":
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "handle_drag"):
                        res = srv.overlay_bridge.handle_drag(data)
                        self._send_json(res)
                        return
                    self._send_json({"ok": False, "error": "overlay inactive"}, status=400)
                    return

                if path == "/api/overlay/blank":
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "handle_blank_config"):
                        res = srv.overlay_bridge.handle_blank_config(data)
                        st = 403 if res.get("error") == "invalid overlay token" else 200
                        self._send_json(res, status=st)
                        return
                    self._send_json({"ok": True, "available": False, "auto_blank": False, "consented": bool(data.get("consent_granted"))})
                    return

                if path == "/api/overlay/settings":
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "handle_settings"):
                        res = srv.overlay_bridge.handle_settings(data)
                        if res.get("error") == "invalid overlay token":
                            status_code = 403
                        elif not res.get("ok") and not res.get("needs_consent"):
                            status_code = 400
                        else:
                            status_code = 200
                        self._send_json(res, status=status_code)
                        return
                    self._send_json({"ok": False, "available": False, "error": "overlay inactive"}, status=400)
                    return

                if path == "/api/overlay/clipboard":
                    if not self._is_loopback_client():
                        self._send_json({"ok": False, "error": "loopback only"}, status=403)
                        return
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "_check_overlay_token"):
                        if not srv.overlay_bridge._check_overlay_token(data):
                            self._send_json({"ok": False, "error": "invalid overlay token"}, status=403)
                            return
                    txt = data.get("text")
                    if not isinstance(txt, str) or not txt or len(txt) > 4096:
                        self._send_json({"ok": False, "error": "invalid text"}, status=400)
                        return
                    copied = False
                    if sys.platform == "win32":
                        try:
                            import ctypes

                            buf_bytes = (txt + "\x00").encode("utf-16-le")
                            with _CLIPBOARD_LOCK:
                                u32, k32 = _get_win_clipboard_dlls()
                                opened = False
                                for _attempt in range(5):
                                    if u32.OpenClipboard(None):
                                        opened = True
                                        break
                                    time.sleep(0.015)
                                if opened:
                                    hmem = None
                                    try:
                                        u32.EmptyClipboard()
                                        hmem = k32.GlobalAlloc(0x0002, len(buf_bytes))  # GMEM_MOVEABLE
                                        if hmem:
                                            ptr = k32.GlobalLock(hmem)
                                            if ptr:
                                                ctypes.memmove(ptr, buf_bytes, len(buf_bytes))
                                                k32.GlobalUnlock(hmem)
                                                if u32.SetClipboardData(13, hmem):  # CF_UNICODETEXT
                                                    hmem = None  # OS owns hmem on success
                                                    copied = True
                                    finally:
                                        if hmem:
                                            k32.GlobalFree(hmem)
                                        u32.CloseClipboard()
                        except Exception:
                            copied = False
                    elif sys.platform == "darwin":
                        try:
                            import subprocess

                            r = subprocess.run(["pbcopy"], input=txt.encode("utf-8"), timeout=2.0)
                            copied = r.returncode == 0
                        except Exception:
                            copied = False
                    self._send_json({"ok": copied})
                    return

                if path == "/api/hooks/cursor":
                    if not self._is_loopback_client():
                        self._send_json({"ok": False, "error": "loopback only"}, status=403)
                        return
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "_check_overlay_token"):
                        if not srv.overlay_bridge._check_overlay_token(data):
                            self._send_json({"ok": False, "error": "invalid overlay token"}, status=403)
                            return
                    want_install = data.get("install")
                    if not isinstance(want_install, bool):
                        self._send_json({"ok": False, "error": "expected boolean install"}, status=400)
                        return
                    try:
                        import importlib.util
                        import site as _site
                        import sysconfig as _sysconfig
                        from idlecrews.paths import get_bundle_root, get_repo_root

                        with _HOOK_LOCK:
                            repo_root = get_repo_root()
                            bundle_root = get_bundle_root()
                            cands = [
                                repo_root / "examples" / "cursor_hook.py",
                                bundle_root / "examples" / "cursor_hook.py",
                            ]
                            for _b in (_sysconfig.get_path("data"), sys.prefix, sys.base_prefix, getattr(_site, "USER_BASE", None)):
                                if _b:
                                    cands.append(Path(_b) / "share" / "idlecrews" / "examples" / "cursor_hook.py")
                            sc_path = next((p for p in cands if p.is_file()), None)
                            if sc_path is None:
                                self._send_json({"ok": False, "error": "cursor_hook.py not found"}, status=500)
                                return
                            spec = importlib.util.spec_from_file_location("_ic_cursor_hook_api", str(sc_path))
                            if spec is None or spec.loader is None:
                                self._send_json({"ok": False, "error": "hook loader error"}, status=500)
                                return
                            mod = importlib.util.module_from_spec(spec)
                            spec.loader.exec_module(mod)
                            ok_h, _msg_h = (
                                mod.install_cursor_hook(script_path=sc_path)
                                if want_install
                                else mod.uninstall_cursor_hook()
                            )
                        safe_msg = (
                            ("Hook installed" if want_install else "Hook removed")
                            if ok_h
                            else "Could not update ~/.cursor/hooks.json"
                        )
                        self._send_json(
                            {"ok": bool(ok_h), "installed": bool(want_install) if ok_h else (not want_install), "message": safe_msg},
                            status=200 if ok_h else 400,
                        )
                    except Exception:
                        self._send_json({"ok": False, "error": "hook setup failed"}, status=500)
                    return

                if path == "/api/hooks/antigravity":
                    if not self._is_loopback_client():
                        self._send_json({"ok": False, "error": "loopback only"}, status=403)
                        return
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "_check_overlay_token"):
                        if not srv.overlay_bridge._check_overlay_token(data):
                            self._send_json({"ok": False, "error": "invalid overlay token"}, status=403)
                            return
                    want_enabled = data.get("enabled") if "enabled" in data else data.get("install")
                    if not isinstance(want_enabled, bool):
                        self._send_json({"ok": False, "error": "expected boolean enabled"}, status=400)
                        return
                    try:
                        import tempfile
                        from idlecrews import sync_titles as _st
                        from idlecrews.paths import get_config_dir, get_repo_root

                        ag_dirs = getattr(srv.engine.live_adapter, "brain_dirs", None) or [srv.engine.live_adapter.brain_dir]
                        ag_installed = any(d.exists() or d.parent.exists() for d in ag_dirs)
                        hooks_path = Path.home() / ".gemini" / "config" / "hooks.json"
                        with _HOOK_LOCK:
                            cfg_path = get_config_dir(get_repo_root()) / "overlay.json"
                            cfg_obj: Dict[str, Any] = {}
                            if cfg_path.is_file():
                                raw_cfg_txt: Optional[str] = None
                                for attempt in range(3):
                                    try:
                                        raw_cfg_txt = cfg_path.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00")
                                        break
                                    except PermissionError:
                                        if attempt == 2:
                                            raise
                                        time.sleep(0.03)
                                if raw_cfg_txt and raw_cfg_txt.strip():
                                    try:
                                        loaded_cfg = json.loads(raw_cfg_txt)
                                        if isinstance(loaded_cfg, dict):
                                            cfg_obj = loaded_cfg
                                    except ValueError:
                                        cfg_obj = {}
                            prev_enabled = bool(cfg_obj.get("auto_launch_with_antigravity", False))
                            ok_h = bool(_st.set_antigravity_hook(want_enabled))
                            # On enable failure, preserve existing overlay.json untouched; on disable, always persist False
                            should_write = ok_h or (not want_enabled)
                            new_enabled = bool(want_enabled) if should_write else prev_enabled
                            if should_write:
                                cfg_obj["auto_launch_with_antigravity"] = new_enabled
                                tmp_cfg: Optional[Path] = None
                                try:
                                    cfg_path.parent.mkdir(parents=True, exist_ok=True)
                                    fd, tmp_s = tempfile.mkstemp(
                                        dir=str(cfg_path.parent),
                                        prefix=f".{cfg_path.name}.",
                                        suffix=".tmp",
                                    )
                                    tmp_cfg = Path(tmp_s)
                                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                                        fh.write(json.dumps(cfg_obj, indent=2, ensure_ascii=False) + "\n")
                                        fh.flush()
                                        try:
                                            os.fsync(fh.fileno())
                                        except OSError:
                                            pass
                                    for attempt in range(3):
                                        try:
                                            os.replace(tmp_cfg, cfg_path)
                                            tmp_cfg = None
                                            break
                                        except PermissionError:
                                            if attempt == 2:
                                                raise
                                            time.sleep(0.03)
                                finally:
                                    if tmp_cfg is not None:
                                        try:
                                            tmp_cfg.unlink(missing_ok=True)
                                        except OSError:
                                            pass
                                if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "auto_launch_with_antigravity"):
                                    try:
                                        srv.overlay_bridge.auto_launch_with_antigravity = new_enabled
                                        if hasattr(srv.overlay_bridge, "_bump_rev"):
                                            srv.overlay_bridge._bump_rev()
                                    except Exception:
                                        pass
                            hook_installed = _is_antigravity_hook_installed(hooks_path)
                        if should_write and srv.overlay_bridge is not None:
                            srv._notify_tray()
                        self._send_json(
                            {
                                "ok": bool(ok_h),
                                "installed": hook_installed,
                                "enabled": bool(new_enabled and hook_installed),
                                "antigravity_installed": ag_installed,
                                "message": ("Auto-Launch enabled" if want_enabled else "Auto-Launch disabled") if ok_h else "Could not update ~/.gemini/config/hooks.json",
                            },
                            status=200 if ok_h else 400,
                        )
                    except Exception:
                        self._send_json({"ok": False, "error": "antigravity hook setup failed"}, status=500)
                    return

                if path == "/api/overlay/shutdown":
                    # Localhost-only clean handoff so a replacement overlay removes the old tray icon cleanly!
                    cb = getattr(srv, "_shutdown_cb", None)
                    if srv.overlay_bridge is not None and hasattr(srv.overlay_bridge, "request_graceful_shutdown"):
                        cb = srv.overlay_bridge.request_graceful_shutdown
                    if callable(cb):
                        self._send_json({"ok": True})
                        threading.Thread(target=cb, daemon=True).start()
                        return
                    self._send_json({"ok": False, "error": "overlay inactive"}, status=400)
                    return

                if path == "/api/event":
                    # Lock-free w.r.t. srv._lock in live mode so slow adapter/disk polls NEVER stall 0.25s IDE hooks!
                    result = srv.engine.webhook_adapter.ingest_event(data)
                    if result.get("ok") is True:
                        if srv.engine.mode == "demo" and srv.engine.should_wake_live_for_event(result, data):
                            with srv._lock:
                                if srv.engine.mode == "demo":
                                    srv.engine.set_mode("live", persist=False, clear_webhook_pulses=False)
                                    result["switched_to_live"] = True
                        srv._invalidate_snapshot_cache()
                        srv._poll_wake.set()
                        if result.get("switched_to_live"):
                            srv._notify_tray()
                    self._send_json(result, status=200 if result.get("ok") else 400)
                    return

                if path == "/api/demo":
                    action = str(data.get("action") or "")
                    with srv._lock:
                        srv.engine.trigger_demo(action)
                        srv._invalidate_snapshot_cache()
                    srv._poll_wake.set()
                    srv._notify_tray()
                    self._send_json({"ok": True, "action": action})
                    return

                self._send_json({"ok": False, "error": "unknown endpoint"}, status=404)

        return Handler

    def start_background(self) -> threading.Thread:
        self._stop_ev.clear()
        httpd = _ReusableThreadingHTTPServer((self.host, self.port), self._make_handler())
        with self._serve_lock:
            self._httpd = httpd
            self._serving = False
        # Touch active stamp ONLY after bind succeeds (never leave stale stamp on bind failure!)
        self._touch_active_stamp(force=True)
        if sys.platform != "win32":
            try:
                (self._active_stamp.parent / ".autolaunch_ls.pending").unlink(missing_ok=True)
            except OSError:
                pass
        self._start_poller()

        def _run_bg() -> None:
            with self._serve_lock:
                if self._stop_ev.is_set() or self._httpd is not httpd:
                    return
                self._serving = True
            try:
                httpd.serve_forever(poll_interval=0.25)
            finally:
                with self._serve_lock:
                    self._serving = False

        th = threading.Thread(target=_run_bg, daemon=True)
        with self._serve_lock:
            self._serve_thread = th
        th.start()
        return th

    def stop(self) -> None:
        self._stop_ev.set()
        self._poll_wake.set()
        poller = self._poller_thread
        if poller is not None and poller.is_alive() and poller is not threading.current_thread():
            try:
                poller.join(timeout=1.5)
            except Exception:
                pass
        with self._serve_lock:
            httpd = self._httpd
            was_serving = self._serving
            serve_th = self._serve_thread
            self._httpd = None
            self._serve_thread = None
        if httpd is not None:
            if was_serving:
                try:
                    httpd.shutdown()
                except Exception:
                    pass
            try:
                httpd.server_close()
            except Exception:
                pass
        if serve_th is not None and serve_th.is_alive() and serve_th is not threading.current_thread():
            try:
                serve_th.join(timeout=1.0)
            except Exception:
                pass
        self.engine.close()
        self._clear_active_stamp()

    def serve_forever(self, on_bound=None) -> None:
        self._stop_ev.clear()
        httpd = _ReusableThreadingHTTPServer((self.host, self.port), self._make_handler())
        with self._serve_lock:
            self._httpd = httpd
            self._serving = False
        self._touch_active_stamp(force=True)
        if sys.platform != "win32":
            try:
                (self._active_stamp.parent / ".autolaunch_ls.pending").unlink(missing_ok=True)
            except OSError:
                pass
        self._start_poller()
        if callable(on_bound):
            try:
                on_bound()
            except Exception:
                pass
        try:
            with self._serve_lock:
                if self._stop_ev.is_set() or self._httpd is not httpd:
                    return
                self._serving = True
            httpd.serve_forever(poll_interval=0.25)
        finally:
            with self._serve_lock:
                self._serving = False
            self.stop()
