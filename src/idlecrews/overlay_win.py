"""Windows Truly Frameless Transparent Click-Through Overlay Launcher + System Tray.

Fixes both Windows 11 Chromium overlay pitfalls:
1. Pixel-exact DPI-aware titlebar/border clipping via SetWindowRgn + DwmSetWindowAttribute
   (uses exact outerHeight - innerHeight reported by the page + disables DWM border/shadow
    + disables DirectComposition so LWA_COLORKEY chroma transparency works cleanly!)
2. "Park Long-Term Until Blocked" Auto-Blank state machine:
   - Stays parked indefinitely once landed in a clean blank spot (ZERO ping-pong!)
   - Checks only the thin 20px outer halo outside the overlay; relocates ONLY after
     2 consecutive blocked checks (~6s) + 10s move cooldown.
"""

from __future__ import annotations

import ctypes
import json
import math
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, Literal, Optional, Tuple

from idlecrews.blank_finder import (
    BlankPersistenceTracker,
    DEFAULT_HOST_EXES,
    DEFAULT_HOST_TITLES,
    find_best_blank_spot,
    find_best_blank_spot_autofit,
    find_best_dodge_spot,
    find_target_window_rect,
    focus_ai_window,
    get_hwnd_pid,
    get_hwnd_process_name,
    has_any_visible_ai_host,
    is_ai_host_window,
    is_parked_spot_still_clear,
    is_spot_perimeter_clear_in_image,
    is_tray_or_menu_window,
    sample_perimeter_luma,
    should_relocate_parked_spot,
    stage_disk_size,
)
from idlecrews.i18n import resolve_language, tr, tr_menu
from idlecrews.paths import get_config_dir, get_logs_dir, get_profile_dir, get_repo_root, is_debug_logging_enabled
from idlecrews.server import IdleCrewsServer, _HOOK_LOCK, probe_antigravity_hook_installed

if sys.platform != "win32":  # pragma: no cover
    raise RuntimeError("overlay_win.py is Windows-only; on macOS/Linux use Start_Mac.command, Start_Linux.sh, or python3 -m idlecrews")

# Enable Per-Monitor DPI Awareness v2 BEFORE any Win32 rect / ImageGrab calls!
_dpi_set = False
try:
    # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
    _u32_dpi = ctypes.windll.user32
    _u32_dpi.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    _u32_dpi.SetProcessDpiAwarenessContext.restype = ctypes.c_int
    _dpi_set = bool(_u32_dpi.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)))
except Exception:
    _dpi_set = False
if not _dpi_set:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

import pystray  # type: ignore
import win32api  # type: ignore
import win32con  # type: ignore
import win32gui  # type: ignore
import win32process  # type: ignore
from PIL import Image, ImageDraw  # type: ignore

_OVERLAY_BROWSER_EXES = frozenset({"msedge.exe", "chrome.exe", "brave.exe"})
_CRITICAL_LOG_EVENTS = frozenset({"startup_abort", "startup_exception", "startup_edge_miss", "overlay_hwnd_bound"})
_TRAY_ICON_UID_OVERLAY = 0x49444C45  # "IDLE" — unique Win32 NOTIFYICONDATAW.uID


class _FixedUidTrayIcon(pystray.Icon):
    """pystray.Icon subclass that sets NOTIFYICONDATAW.uID explicitly on Windows and serializes HMENU updates.

    1. Upstream pystray passes `hID=id(self)` (a field-name typo for `uID`), leaving `uID=0`
       so Windows 11 couples taskbar overflow visibility (`NotifyIconSettings.IsPromoted`) across
       all Python tray apps sharing the same `pythonw.exe` executable.
    2. Serializing `_update_menu()` under a shared RLock and deferring updates while `_on_notify()`
       is tracking an open popup menu eliminates Win32 HMENU handle leaks and mid-popup DestroyMenu races.
    """

    def __init__(
        self,
        *args,
        tray_uid: int = _TRAY_ICON_UID_OVERLAY,
        menu_lock: Optional[threading.RLock] = None,
        **kwargs,
    ) -> None:
        self._tray_uid = int(tray_uid) & 0xFFFFFFFF
        self._menu_lock = menu_lock if menu_lock is not None else threading.RLock()
        self._popup_depth = 0
        self._menu_dirty_while_open = False
        super().__init__(*args, **kwargs)

    def _update_menu(self):
        with self._menu_lock:
            if not getattr(self, "_running", True):
                return
            if self._popup_depth > 0:
                self._menu_dirty_while_open = True
                return
            return super()._update_menu()

    def _on_notify(self, wparam, lparam):
        # Only WM_RBUTTONUP (0x0205) triggers blocking TrackPopupMenuEx inside pystray (pystray ignores WM_CONTEXTMENU 0x007B).
        # Ref-counting _popup_depth prevents nested re-entrant messages from prematurely clearing the guard!
        is_popup_msg = lparam == 0x0205
        if is_popup_msg:
            with self._menu_lock:
                self._popup_depth += 1
        try:
            return super()._on_notify(wparam, lparam)
        finally:
            if is_popup_msg:
                need_refresh = False
                with self._menu_lock:
                    self._popup_depth = max(0, self._popup_depth - 1)
                    if self._popup_depth == 0 and self._menu_dirty_while_open and getattr(self, "_running", True):
                        self._menu_dirty_while_open = False
                        need_refresh = True
                if need_refresh:
                    try:
                        self._update_menu()
                    except Exception:
                        pass

    def _message(self, code, flags, **kwargs):
        try:
            from pystray._util import win32 as _ps_win32  # type: ignore

            _ps_win32.Shell_NotifyIcon(
                code,
                _ps_win32.NOTIFYICONDATAW(
                    cbSize=ctypes.sizeof(_ps_win32.NOTIFYICONDATAW),
                    hWnd=self._hwnd,
                    uID=self._tray_uid,
                    uFlags=flags,
                    **kwargs,
                ),
            )
            return
        except Exception:
            pass
        return super()._message(code, flags, **kwargs)


def _force_foreground_window(hwnd: int) -> bool:
    """Reliably transfer Win10/11 foreground focus from a background thread using AttachThreadInput."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return False
    attached = False
    cur_tid = 0
    fg_tid = 0
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u32.GetWindowThreadProcessId.restype = ctypes.c_uint32
        cur_tid = int(k32.GetCurrentThreadId())
        fg_hwnd = int(win32gui.GetForegroundWindow() or 0)
        if fg_hwnd and fg_hwnd != hwnd:
            fg_tid = int(u32.GetWindowThreadProcessId(ctypes.c_void_p(fg_hwnd), None))
        if fg_tid and fg_tid != cur_tid:
            attached = bool(u32.AttachThreadInput(cur_tid, fg_tid, True))
    except Exception:
        attached = False
    try:
        try:
            win32gui.BringWindowToTop(hwnd)
        except Exception:
            pass
        win32gui.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False
    finally:
        if attached and cur_tid and fg_tid:
            try:
                ctypes.windll.user32.AttachThreadInput(cur_tid, fg_tid, False)
            except Exception:
                pass


def _find_edge_exe() -> Optional[str]:
    """Locate a Chromium-based browser (Edge -> Chrome -> Brave) for frameless --app overlay mode."""
    pf86 = os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
    pf = os.environ.get("ProgramFiles") or r"C:\Program Files"
    local = os.environ.get("LOCALAPPDATA") or ""
    candidates = [
        os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(pf, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
        os.path.join(pf86, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
    ]
    if local:
        candidates.extend([
            os.path.join(local, "Microsoft", "Edge", "Application", "msedge.exe"),
            os.path.join(local, "Google", "Chrome", "Application", "chrome.exe"),
            os.path.join(local, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
        ])
    for cand in candidates:
        if cand and os.path.exists(cand):
            return cand
    return None


def _make_tray_icon(click_through: bool) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    bg = (52, 211, 153, 255) if not click_through else (56, 189, 248, 255)
    d.ellipse((6, 6, 58, 58), fill=(15, 23, 42, 245), outline=bg, width=5)
    d.ellipse((20, 16, 44, 40), fill=(96, 165, 250, 255), outline=(30, 58, 138, 255), width=2)
    d.ellipse((26, 25, 30, 30), fill=(15, 23, 42, 255))
    d.ellipse((34, 25, 38, 30), fill=(15, 23, 42, 255))
    d.line((32, 40, 32, 52), fill=(96, 165, 250, 255), width=5)
    return img


def _win64_user32():
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.OpenInputDesktop.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
    u32.OpenInputDesktop.restype = ctypes.c_void_p
    u32.CloseDesktop.argtypes = [ctypes.c_void_p]
    u32.CloseDesktop.restype = ctypes.c_int
    if hasattr(u32, "GetDpiForWindow"):
        u32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
        u32.GetDpiForWindow.restype = ctypes.c_uint
    return u32


_U32_SAFE = _win64_user32() if sys.platform == "win32" else None


def _get_dpi_for_window(hwnd: int) -> int:
    """Return live Win32 DPI for hwnd using explicit 64-bit c_void_p binding (zero HWND overflow!)."""
    if not hwnd or _U32_SAFE is None or not hasattr(_U32_SAFE, "GetDpiForWindow"):
        return 0
    try:
        dpi = int(_U32_SAFE.GetDpiForWindow(ctypes.c_void_p(int(hwnd))))
        return dpi if dpi >= 96 else 0
    except Exception:
        return 0


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("flags", ctypes.c_uint),
        ("hwndActive", ctypes.c_void_p),
        ("hwndFocus", ctypes.c_void_p),
        ("hwndCapture", ctypes.c_void_p),
        ("hwndMenuOwner", ctypes.c_void_p),
        ("hwndMoveSize", ctypes.c_void_p),
        ("hwndCaret", ctypes.c_void_p),
        ("rcCaret", ctypes.c_long * 4),
    ]


def _is_tray_popup_menu_open(tray: Any) -> bool:
    """Return True ONLY when an actual Win32 popup menu (GUI_INMENUMODE / #32768) is currently open."""
    try:
        fg = win32gui.GetForegroundWindow()
        if fg and (win32gui.GetClassName(fg) or "") == "#32768":
            return True
    except Exception:
        pass
    if _U32_SAFE is None or tray is None:
        return False
    try:
        thwnd = getattr(tray, "_hwnd", None) or getattr(tray, "_menu_hwnd", None)
        if not thwnd:
            return False
        tid, _ = win32process.GetWindowThreadProcessId(int(thwnd))
        if not tid:
            return False
        gti = _GUITHREADINFO()
        gti.cbSize = ctypes.sizeof(_GUITHREADINFO)
        if _U32_SAFE.GetGUIThreadInfo(ctypes.c_uint(int(tid)), ctypes.byref(gti)):
            # GUI_INMENUMODE = 0x00000004, GUI_POPUPMENUMODE = 0x00000010
            return bool(gti.flags & 0x00000014)
    except Exception:
        pass
    return False


def _is_input_desktop_accessible() -> bool:
    """Return False when Windows Lock Screen (Win+L) or UAC Secure Desktop is active (avoids Win32 thrash & black grabs)."""
    if _U32_SAFE is None:
        return True
    try:
        hdesk = _U32_SAFE.OpenInputDesktop(0, 0, 0x0100)  # DESKTOP_SWITCHDESKTOP
        if hdesk:
            _U32_SAFE.CloseDesktop(ctypes.c_void_p(hdesk))
            return True
        return False
    except Exception:
        return True


def _is_fullscreen_app_active() -> bool:
    """Return True when a D3D fullscreen game or presentation mode is active (avoid fighting fullscreen Z-order!)."""
    try:
        state = ctypes.c_int(0)
        hr = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
        # QUNS_BUSY = 2, QUNS_RUNNING_D3D_FULL_SCREEN = 3, QUNS_PRESENTATION_MODE = 4
        return hr == 0 and state.value in (3, 4)
    except Exception:
        return False


def _disable_dwm_frame_and_shadow(hwnd: int) -> None:
    """Strip Windows 11 DWM rounded border, shadow, and non-client chrome cleanly (64-bit safe HWND!)."""
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        dwmapi.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
        h = ctypes.c_void_p(int(hwnd))
        # DWMWA_NCRENDERING_POLICY = 2, DWMNCRP_DISABLED = 1
        policy = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(h, 2, ctypes.byref(policy), ctypes.sizeof(policy))
        # DWMWA_BORDER_COLOR = 34, DWMWA_COLOR_NONE = 0xFFFFFFFE
        none_col = ctypes.c_uint(0xFFFFFFFE)
        dwmapi.DwmSetWindowAttribute(h, 34, ctypes.byref(none_col), ctypes.sizeof(none_col))
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_DONOTROUND = 1 (we control shape via SetWindowRgn!)
        no_round = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(h, 33, ctypes.byref(no_round), ctypes.sizeof(no_round))
    except Exception:
        pass


class WindowsOverlayApp:
    """Hosts IdleCrewsServer + truly frameless transparent Edge overlay + Park-Until-Blocked engine."""

    def __init__(
        self,
        ui_dir: Path,
        host: str = "127.0.0.1",
        port: int = 47821,
        initial_mode: Literal["live", "demo"] = "live",
        width: int = 660,
        height: int = 480,
        respect_saved_mode: bool = False,
    ) -> None:
        self.ui_dir = ui_dir
        self.repo_root = get_repo_root() if getattr(sys, "frozen", False) else ui_dir.parent
        self.cfg_path = get_config_dir(self.repo_root) / "overlay.json"
        self.pid_path = get_logs_dir(self.repo_root) / "overlay.pid"
        self.profile_dir = get_profile_dir()
        self._overlay_token: str = secrets.token_urlsafe(12)
        self.host = host
        self.port = port

        self.hwnd: Optional[int] = None
        self.proc: Optional[subprocess.Popen] = None
        self.click_through: bool = False
        self._input_focus: bool = False
        self.chroma_transparent: bool = True
        self._stop_ev = threading.Event()
        self._tray: Optional[pystray.Icon] = None

        # Exact Edge client-area crop metrics (Win11 Edge default + dynamically updated & persisted via JS viewport report!)
        self._top_crop: int = 33
        self._side_crop: int = 10
        self._bot_crop: int = 10
        self._dpr: float = 1.0

        self._cfg = self._load_config()
        self._cfg_lock = threading.Lock()
        self._quit_lock = threading.Lock()
        self._blank_lock = threading.Lock()
        self._drag_lock = threading.Lock()
        self._style_lock = threading.RLock()
        self._tray_menu_lock = threading.RLock()
        self._baseline_lock = threading.Lock()
        self._consent_dialog_lock = threading.Lock()
        self._motion_lock = threading.Lock()
        self._snap_lock = threading.Lock()
        self._snap_inflight: bool = False
        self._tray_sync_lock = threading.Lock()
        self._tray_sync_pending: bool = False
        self._tray_sync_retries: int = 0
        self._style_dirty: bool = False
        self._state_rev: int = 1
        self._drag_seq: int = 0
        self._resize_seq: int = 0
        self._menu_seq: int = 0
        self._last_init_mono: float = 0.0
        self._page_id: str = ""
        self._last_blank_sample_at: float = 0.0
        def _cfg_int(key: str, fallback: int) -> int:
            try:
                v = self._cfg.get(key, fallback)
                if v is None or isinstance(v, bool):
                    return fallback
                fv = float(v)
                return int(fv) if math.isfinite(fv) else fallback
            except (TypeError, ValueError, OverflowError):
                return fallback

        self.width = max(360, min(2040, _cfg_int("width", width)))
        self.height = max(280, min(1600, _cfg_int("height", height)))
        self._top_crop = max(0, min(140, _cfg_int("top_crop", self._top_crop)))
        self._side_crop = max(0, min(36, _cfg_int("side_crop", self._side_crop)))
        self._bot_crop = max(0, min(36, _cfg_int("bot_crop", self._bot_crop)))
        self.auto_fit_size: bool = bool(self._cfg.get("auto_fit_size", True))
        self.only_on_ai_apps: bool = bool(self._cfg.get("only_on_ai_apps", False))
        self.dodge_cursor: bool = bool(self._cfg.get("dodge_cursor", False))
        self.auto_launch_with_antigravity: bool = bool(self._cfg.get("auto_launch_with_antigravity", False))
        self._reconcile_auto_launch_hook(notify=False)
        self.host_titles: Tuple[str, ...] = tuple(self._cfg.get("host_apps") or DEFAULT_HOST_TITLES)
        self.auto_blank: bool = bool(self._cfg.get("auto_blank", False) and self._cfg.get("blank_scan_consented", False))
        self.consented: bool = bool(self._cfg.get("blank_scan_consented", False))
        self._cur_x: int = _cfg_int("x", -1)
        self._cur_y: int = _cfg_int("y", -1)
        self._is_visible: bool = True

        # Auto-Blank 2.0 (Live Sensor + Settled Median Baselines + Ranked Home Anchors + Exponential Backoff)
        self._blank_tracker = BlankPersistenceTracker()
        self._parked_luma: Optional[float] = None
        self._parked_ring_baseline: Optional[float] = None
        self._parked_side_baselines: Optional[Tuple[float, float, float, float]] = None
        self._baseline_ring_buf: list[float] = []
        self._baseline_sides_buf: list[Tuple[float, float, float, float]] = []
        self._parked_proven: bool = False
        self._user_placed: bool = bool(self._cfg.get("user_placed", False))
        self._away_from_home: bool = False
        self._blocked_strikes: int = 0
        self._strike_reason: str = ""
        self._last_relocate_at: float = 0.0
        self._recent_reloc_times: list[float] = []
        self._last_dodge_at: float = 0.0
        self._recent_dodge_spots: list[Tuple[int, int]] = []
        self._bounce_fx: Dict[str, Any] = {"seq": 0, "kind": "", "vx": 0.0, "vy": 0.0, "amp": 0.0}
        self._bounce_events: list[Dict[str, Any]] = []
        self._menu_open: bool = False
        self._user_dragging: bool = False
        self._last_drag_activity_mono: float = 0.0
        self._in_transition: bool = False
        self._resize_start_wh: Optional[Tuple[int, int]] = None
        self._last_heartbeat_log_at: float = 0.0
        self._last_vis_heal_log_at: float = 0.0
        self._last_reassert_at: float = 0.0
        self._vis_heal_backoff_until: float = 0.0
        self._vis_heal_strikes: int = 0
        self._last_swp_diag: Dict[str, Any] = {}
        self._last_dpi: int = 96
        self._off_monitor_strikes: int = 0
        self._desktop_was_locked: bool = False
        self._bound_at_mono: float = 0.0
        self._launch_mutex: Optional[int] = None
        self._log_lock = threading.Lock()
        self._debug_log_path = get_logs_dir(self.repo_root) / "autoblank_debug.jsonl"

        self.server = IdleCrewsServer(
            ui_dir=ui_dir,
            host=host,
            port=port,
            initial_mode=initial_mode,
            overlay_bridge=self,
            respect_saved_mode=respect_saved_mode,
        )

    def _local_url(self, port: Optional[int] = None, path: str = "/") -> str:
        """Build a valid browser/HTTP loopback URL (brackets IPv6 ::1 and maps 0.0.0.0/:: safely)."""
        h = (self.host or "127.0.0.1").strip().strip("[]")
        if h in ("0.0.0.0", "*"):
            h = "127.0.0.1"
        elif h == "::":
            h = "::1"
        h_fmt = f"[{h}]" if ":" in h else h
        p = int(port if port is not None else self.port)
        return f"http://{h_fmt}:{p}{path}"

    def _refresh_surface_luma_async(self, delay: float = 0.25) -> None:
        """Sample background brightness around the overlay (only when consented!) so Auto theme matches the real app beneath."""
        if not self.consented:
            return

        def _worker() -> None:
            if delay > 0:
                time.sleep(delay)
            if self._stop_ev.is_set() or not self.consented or not self._is_visible:
                return
            try:
                vis = self._visible_rect()
                luma = sample_perimeter_luma(vis, halo_px=18)
                if luma is not None and math.isfinite(luma):
                    self._parked_luma = float(luma)
                    self._bump_rev()
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _load_config(self) -> Dict[str, Any]:
        default = {
            "x": -1,
            "y": -1,
            "width": 660,
            "height": 480,
            "auto_fit_size": True,
            "only_on_ai_apps": False,
            "dodge_cursor": False,
            "auto_launch_with_antigravity": False,
            "host_apps": list(DEFAULT_HOST_TITLES),
            "auto_blank": False,
            "blank_scan_consented": False,
        }
        try:
            if self.cfg_path.exists():
                raw = json.loads(self.cfg_path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    default.update(raw)
                    # Merge newly added default host titles (e.g. ComfyUI/Ollama/SD Forge) into legacy configs!
                    saved_hosts = raw.get("host_apps")
                    if isinstance(saved_hosts, list) and saved_hosts:
                        seen_low = {str(x).strip().lower() for x in saved_hosts if isinstance(x, str)}
                        merged = [str(x) for x in saved_hosts if isinstance(x, str) and x.strip()]
                        for kw in DEFAULT_HOST_TITLES:
                            if kw.lower() not in seen_low:
                                merged.append(kw)
                                seen_low.add(kw.lower())
                        default["host_apps"] = merged
        except Exception:
            pass
        return default

    @staticmethod
    def _safe_float(val: Any, default: float = 0.0) -> float:
        try:
            f = float(val)
            return f if math.isfinite(f) else default
        except (TypeError, ValueError, OverflowError):
            return default

    def _save_config(self) -> None:
        with self._cfg_lock:
            try:
                self.cfg_path.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "x": self._cur_x,
                    "y": self._cur_y,
                    "width": self.width,
                    "height": self.height,
                    "top_crop": self._top_crop,
                    "side_crop": self._side_crop,
                    "bot_crop": self._bot_crop,
                    "auto_fit_size": self.auto_fit_size,
                    "only_on_ai_apps": self.only_on_ai_apps,
                    "dodge_cursor": self.dodge_cursor,
                    "auto_launch_with_antigravity": self.auto_launch_with_antigravity,
                    "host_apps": list(self.host_titles),
                    "auto_blank": self.auto_blank,
                    "blank_scan_consented": self.consented,
                    "user_placed": self._user_placed,
                }
                fd, tmp_name = tempfile.mkstemp(
                    prefix=f".{self.cfg_path.stem}_",
                    suffix=".tmp",
                    dir=str(self.cfg_path.parent),
                )
                tmp_path = Path(tmp_name)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(json.dumps(payload, indent=2) + "\n")
                        fh.flush()
                        try:
                            os.fsync(fh.fileno())
                        except OSError:
                            pass
                    for attempt in range(3):
                        try:
                            os.replace(tmp_path, self.cfg_path)
                            break
                        except PermissionError:
                            if attempt == 2:
                                raise
                            time.sleep(0.03 * (attempt + 1))
                finally:
                    if tmp_path.exists():
                        try:
                            tmp_path.unlink()
                        except OSError:
                            pass
            except OSError:
                pass

    def _blank_diag_meta(self, vis: Optional[Tuple[int, int, int, int]] = None, include_pockets: bool = True) -> Dict[str, Any]:
        """Compact, 100% privacy-safe numeric geometry summary (host rect, live pockets & top-3 anchors; ZERO titles/text!)."""
        sig = getattr(self._blank_tracker, "_win_sig", None)
        anchors = getattr(self._blank_tracker, "ranked_anchors", None) or []
        out: Dict[str, Any] = {
            "win_rect": list(sig) if sig is not None else None,
            "anchors_info": [
                [a.x, a.y, a.width, a.height, round(float(a.cost), 3), round(float(a.longevity), 2)]
                for a in anchors[:3]
            ],
        }
        if include_pockets and hasattr(self._blank_tracker, "summarize_live_pockets"):
            try:
                summary = self._blank_tracker.summarize_live_pockets(cur_overlay_rect=vis, max_pockets=4)
                out["blank_pct"] = summary.get("blank_pct", 0.0)
                out["live_pockets"] = summary.get("pockets", [])
            except Exception:
                pass
        return out

    @staticmethod
    def _size_change_meta(old_w: int, old_h: int, new_w: int, new_h: int) -> Dict[str, Any]:
        ow, oh = max(1, int(old_w)), max(1, int(old_h))
        nw, nh = max(1, int(new_w)), max(1, int(new_h))
        ratio = round((nw * nh) / float(ow * oh), 2)
        if ratio >= 1.05:
            action = "grow"
        elif ratio <= 0.95:
            action = "shrink"
        else:
            action = "same"
        return {
            "size_action": action,
            "old_wh": [ow, oh],
            "new_wh": [nw, nh],
            "area_ratio": ratio,
        }

    @staticmethod
    def _eval_prev_verdict(
        reason: str,
        dwell_sec: float,
        old_sides: Optional[Tuple[float, float, float, float]] = None,
    ) -> Dict[str, Any]:
        """Score how well the previous parking spot performed before this transition."""
        edge_dirty_on_land = bool(old_sides and any(v >= 0.35 for v in old_sides if v >= 0.0))
        if reason == "initial_autofit_shrink":
            verdict = "bad_startup_oversize"
        elif reason in ("side_invaded", "encroached_locked") and dwell_sec < 45.0:
            verdict = "bad_quick_bounce"
        elif dwell_sec >= 120.0:
            verdict = "good_calm"
        else:
            verdict = "ok_moderate"
        return {"prev_verdict": verdict, "edge_dirty_on_land": edge_dirty_on_land}

    def _log_autoblank(self, event: str, **info: Any) -> None:
        """Append 1 diagnostic JSONL line (rotates at 512 KB, routine events gated behind IDLECREWS_DEBUG=1)."""
        if event not in _CRITICAL_LOG_EVENTS and not is_debug_logging_enabled():
            return
        with self._log_lock:
            try:
                self._debug_log_path.parent.mkdir(parents=True, exist_ok=True)
                if self._debug_log_path.exists() and self._debug_log_path.stat().st_size > 512_000:
                    prev_path = self._debug_log_path.with_suffix(".prev.jsonl")
                    try:
                        os.replace(self._debug_log_path, prev_path)
                    except OSError:
                        self._debug_log_path.write_text("", encoding="utf-8")
                rec: Dict[str, Any] = {
                    "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "epoch": round(time.time(), 2),
                    "event": event,
                }
                rec.update(info)
                with self._debug_log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def _visible_rect(self) -> Tuple[int, int, int, int]:
        """Return exact on-screen visible bounds of the clipped overlay (excluding cropped Edge titlebar)."""
        try:
            if self.hwnd and win32gui.IsWindow(self.hwnd):
                l, t, r, b = win32gui.GetWindowRect(self.hwnd)
                return (l + self._side_crop, t + self._top_crop, r - self._side_crop, b - self._bot_crop)
        except Exception:
            pass
        return (self._cur_x, self._cur_y, self._cur_x + self.width, self._cur_y + self.height)

    def _live_dpr(self) -> float:
        """Query live Per-Monitor Win32 DPI for self.hwnd so mixed-DPI monitor moves NEVER leave stale DPR!"""
        try:
            if self.hwnd and win32gui.IsWindow(self.hwnd):
                dpi = _get_dpi_for_window(self.hwnd)
                if dpi >= 96:
                    return max(1.0, min(3.0, dpi / 96.0))
        except Exception:
            pass
        return max(1.0, self._dpr)

    def _target_dpr_for_rect(self, rect: Optional[Tuple[int, int, int, int]]) -> float:
        """Query live Per-Monitor Win32 DPI for a target host window rect (mixed-DPI accurate)."""
        if rect is not None:
            try:
                cx = int((rect[0] + rect[2]) // 2)
                cy = int((rect[1] + rect[3]) // 2)
                hmon = win32api.MonitorFromPoint((cx, cy), win32con.MONITOR_DEFAULTTONEAREST)
                dx_m = ctypes.c_uint(96)
                dy_m = ctypes.c_uint(96)
                if ctypes.windll.shcore.GetDpiForMonitor(ctypes.c_void_p(int(hmon)), 0, ctypes.byref(dx_m), ctypes.byref(dy_m)) == 0 and dx_m.value >= 96:
                    return max(1.0, min(3.0, dx_m.value / 96.0))
            except Exception:
                pass
        return self._live_dpr()

    def _check_stale_user_drag(self) -> None:
        """Auto-clear stuck _user_dragging if focus/pointerup was lost (Alt+Tab, Win+L, right-click context menu)."""
        if not self._user_dragging:
            return
        if self._last_drag_activity_mono > 0.0 and (time.monotonic() - self._last_drag_activity_mono) > 2.5:
            try:
                u32 = ctypes.windll.user32
                any_btn = any((u32.GetAsyncKeyState(vk) & 0x8000) for vk in (0x01, 0x02, 0x04))
                if not any_btn:
                    with self._drag_lock:
                        self._user_dragging = False
                        self._resize_start_wh = None
            except Exception:
                with self._drag_lock:
                    self._user_dragging = False
                    self._resize_start_wh = None

    def _eff_lang(self) -> str:
        with self.server._lock:
            return resolve_language(self.server.engine.language)

    def _t(self, key: str) -> str:
        return tr(self._eff_lang(), key)

    def _tm(self, key: str) -> str:
        return tr_menu(self._eff_lang(), key)

    def _bump_rev(self) -> int:
        self._state_rev += 1
        return self._state_rev

    def _dispatch_snap_async(self, exclude_current: bool = False) -> None:
        with self._snap_lock:
            if self._snap_inflight:
                return
            self._snap_inflight = True

        def _worker() -> None:
            try:
                self.snap_to_blank_space(prompt_if_needed=False, exclude_current=exclude_current)
            finally:
                with self._snap_lock:
                    self._snap_inflight = False

        threading.Thread(target=_worker, daemon=True).start()

    def _set_language(self, lang: str) -> None:
        with self.server._lock:
            try:
                self.server.engine.set_language(lang)
            except ValueError:
                return
            self.server._invalidate_snapshot_cache()
        self.server._poll_wake.set()
        self._bump_rev()
        self.sync_tray_menu()

    def _reconcile_auto_launch_hook(self, *, notify: bool = False) -> bool:
        """Reconcile in-memory auto_launch_with_antigravity against ~/.gemini/config/hooks.json.

        Never writes/clobbers overlay.json; preserves state when hooks.json is transiently unreadable (PermissionError).
        """
        changed = False
        with _HOOK_LOCK:
            if not self.auto_launch_with_antigravity:
                return False
            hook_state = probe_antigravity_hook_installed()
            if hook_state is False:
                self.auto_launch_with_antigravity = False
                changed = True
            eff = self.auto_launch_with_antigravity
        if changed and notify:
            self._bump_rev()
            self.sync_tray_menu()
        return eff

    # --- HTTP Overlay Bridge methods (called from ui/index.html) ---
    def get_overlay_state(self) -> Dict[str, Any]:
        eff_auto_launch = self._reconcile_auto_launch_hook(notify=True)
        with self.server._lock:
            lg = self.server.engine.get_language()
            theme = self.server.engine.theme
        out = {
            "available": True,
            "platform": "win32",
            "rev": self._state_rev,
            "visible": bool(self._is_visible),
            "auto_blank": self.auto_blank,
            "user_placed": self._user_placed,
            "consented": self.consented,
            "click_through": self.click_through,
            "dodge_cursor": self.dodge_cursor,
            "auto_fit_size": self.auto_fit_size,
            "only_on_ai_apps": self.only_on_ai_apps,
            "auto_launch_with_antigravity": eff_auto_launch,
            "antigravity_installed": any(
                d.exists() or d.parent.exists()
                for d in (getattr(self.server.engine.live_adapter, "brain_dirs", None) or [self.server.engine.live_adapter.brain_dir])
            ),
            "language": lg["language"],
            "effective_language": lg["effective_language"],
            "theme": theme,
            "parked_luma": self._parked_luma,
            "width": self.width,
            "height": self.height,
            "dpr": round(self._live_dpr(), 2),
            "menu_open": self._menu_open,
            "input_focus": self._input_focus,
            "x": self._cur_x,
            "y": self._cur_y,
        }
        if is_debug_logging_enabled():
            out["win_diag"] = self._collect_win_diag()
        return out

    def get_cursor_relative(self) -> Dict[str, Any]:
        """Read global Win32 cursor even while Click-Through (WS_EX_TRANSPARENT) is ON!"""
        self._check_stale_user_drag()
        base_flags = {
            "rev": self._state_rev,
            "consented": self.consented,
            "click_through": self.click_through,
            "auto_blank": self.auto_blank,
            "user_placed": self._user_placed,
            "dodge_cursor": self.dodge_cursor,
            "auto_fit_size": self.auto_fit_size,
            "only_on_ai_apps": self.only_on_ai_apps,
            "auto_launch_with_antigravity": self.auto_launch_with_antigravity,
            "menu_open": self._menu_open,
            "input_focus": self._input_focus,
            "parked_luma": self._parked_luma,
            "width": self.width,
            "height": self.height,
            "bounce": dict(self._bounce_fx),
            "bounce_events": list(self._bounce_events),
        }
        if not (self._is_visible and self.hwnd and win32gui.IsWindow(self.hwnd)):
            return {"inside": False, "x": -999, "y": -999, **base_flags}
        try:
            cx, cy = win32api.GetCursorPos()
            l, t, r, b = self._visible_rect()
            if l <= cx <= r and t <= cy <= b:
                dpr = self._live_dpr()
                return {
                    "inside": True,
                    "x": round((cx - l) / dpr, 1),
                    "y": round((cy - t) / dpr, 1),
                    "dpr": round(dpr, 2),
                    **base_flags,
                }
        except Exception:
            pass
        return {"inside": False, "x": -999, "y": -999, **base_flags}

    def _check_overlay_token(self, data: Dict[str, Any]) -> bool:
        """Constant-time validation of per-launch cryptographic overlay token."""
        if not self._overlay_token:
            return True
        tok = data.get("overlay_token")
        return isinstance(tok, str) and secrets.compare_digest(tok, self._overlay_token)

    def handle_viewport_metrics(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Receive exact Edge chrome dimensions (outerHeight - innerHeight) * dpr -> slice off 100% of frame!"""
        if not self._check_overlay_token(data):
            return {"ok": False, "error": "invalid overlay token"}
        is_init = data.get("init") is True
        if is_init:
            had_focus = False
            with self._drag_lock:
                # Unconditionally clear transient UI locks on fresh page load/reload (zero stuck _menu_open/_input_focus deadlock!)
                self._menu_open = False
                had_focus = bool(self._input_focus)
                self._input_focus = False
                self._user_dragging = False
                self._resize_start_wh = None
                self._drag_seq = 0
                self._resize_seq = 0
                self._menu_seq = 0
                self._last_init_mono = time.monotonic()
                raw_pid = data.get("page_id")
                self._page_id = str(raw_pid)[:64] if isinstance(raw_pid, str) else ""
                self._bump_rev()
            if had_focus:
                self._apply_window_style()
        dpr = max(1.0, min(3.0, self._safe_float(data.get("dpr"), 1.0)))
        self._dpr = dpr
        outer_h = self._safe_float(data.get("outer_h"), 0.0)
        inner_h = self._safe_float(data.get("inner_h"), 0.0)
        outer_w = self._safe_float(data.get("outer_w"), 0.0)
        inner_w = self._safe_float(data.get("inner_w"), 0.0)
        applied_style = False
        if outer_h > inner_h and inner_h > 60:
            side_px = max(0, int(round(((outer_w - inner_w) * 0.5) * dpr)))
            bot_px = max(0, side_px)
            # Top titlebar = total vertical chrome minus bottom border!
            top_px = max(0, int(round((outer_h - inner_h) * dpr)) - bot_px)
            with self._style_lock:
                self._side_crop = min(36, side_px + 2)
                self._bot_crop = min(36, bot_px + 2)
                self._top_crop = min(140, top_px + 2)
                # Sync _last_dpi & actual window rect so mixed-DPI WM_DPICHANGED never leaves stale width/height!
                live_dpi = _get_dpi_for_window(self.hwnd) if self.hwnd else 0
                self._last_dpi = live_dpi if live_dpi >= 96 else int(round(dpr * 96))
                if self.hwnd and win32gui.IsWindow(self.hwnd) and not win32gui.IsIconic(self.hwnd):
                    try:
                        rl, rt, rr, rb = win32gui.GetWindowRect(self.hwnd)
                        if (rr - rl) >= 200 and (rb - rt) >= 160:
                            self.width = int(rr - rl)
                            self.height = int(rb - rt)
                    except Exception:
                        pass
            # Never race with an in-flight Ghost-Fade Portal, glide, or active user resize!
            if not self._in_transition and not self._user_dragging:
                self._style_dirty = False
                if is_init and self.hwnd:
                    self._apply_window_style(reassert_show=True)
                else:
                    self._apply_window_style()
                applied_style = True
            else:
                self._style_dirty = True
        if is_init and (not applied_style) and (not self._in_transition) and self.hwnd:
            # Force one clean Win11 SW_HIDE -> style -> SW_SHOWNOACTIVATE cycle after Edge finishes first load
            # so WS_EX_TOOLWINDOW + WS_EX_TOPMOST + LWA_COLORKEY ALWAYS surface above Antigravity immediately!
            self._apply_window_style(reassert_show=True)
        return {"ok": True, "top_crop": self._top_crop, "side_crop": self._side_crop}

    def handle_drag(self, data: Dict[str, Any]) -> Dict[str, Any]:
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return {"ok": False, "error": "no window"}
        done_flag = False
        with self._drag_lock:
            done = bool(data.get("done", False))
            seq = int(self._safe_float(data.get("seq"), 0.0))
            if seq > 0:
                if seq < self._drag_seq:
                    return {"ok": True, "x": self._cur_x, "y": self._cur_y}
                self._drag_seq = seq
            self._user_dragging = not done
            self._last_drag_activity_mono = time.monotonic()
            dpr = self._live_dpr()
            try:
                if "dx" in data or "dy" in data:
                    l, t, _, _ = win32gui.GetWindowRect(self.hwnd)
                    nx = int(round(l + self._safe_float(data.get("dx"), 0.0) * dpr))
                    ny = int(round(t + self._safe_float(data.get("dy"), 0.0) * dpr))
                else:
                    nx = int(round(self._safe_float(data.get("x"), float(self._cur_x))))
                    ny = int(round(self._safe_float(data.get("y"), float(self._cur_y))))
            except Exception:
                return {"ok": False, "error": "window unavailable"}
            # Clamp drag strictly within virtual desktop bounds so overlay can never vanish off-screen!
            try:
                vx = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
                vy = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
                vw = max(800, win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN))
                vh = max(600, win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN))
                nx = max(vx - self.width + 120, min(vx + vw - 120, nx))
                ny = max(vy - self._top_crop, min(vy + vh - 120, ny))
            except Exception:
                pass
            self._move_window(nx, ny, save=False)
            if done:
                done_flag = True
                # Stay parked & locked permanently where user dropped it (including Monitor 2!)
                # Keep previous _parked_luma during async re-sample to avoid flashing Dark on Light IDEs!
                self._reset_baselines()
                self._parked_proven = True
                self._user_placed = True
                self._away_from_home = False
                self._blocked_strikes = 0
                now_d = time.time()
                self._last_relocate_at = now_d
                # 1.1s Smart Dodge grace after user finishes dragging so overlay never rockets off the cursor!
                self._last_dodge_at = max(self._last_dodge_at, now_d + 0.65)
        if done_flag:
            # Re-apply SetWindowRgn AND sync actual window width/height if dragged across mixed-DPI monitors (100% <-> 150%)!
            try:
                cur_dpi = _get_dpi_for_window(self.hwnd)
                if self._style_dirty or (cur_dpi >= 96 and self._last_dpi >= 96 and cur_dpi != self._last_dpi):
                    self._style_dirty = False
                    if cur_dpi >= 96 and self._last_dpi >= 96 and cur_dpi != self._last_dpi:
                        ratio = cur_dpi / float(self._last_dpi)
                        with self._style_lock:
                            self._last_dpi = cur_dpi
                            self._dpr = max(1.0, min(3.0, cur_dpi / 96.0))
                            self._side_crop = max(4, min(36, int(round(self._side_crop * ratio))))
                            self._bot_crop = max(4, min(36, int(round(self._bot_crop * ratio))))
                            self._top_crop = max(16, min(140, int(round(self._top_crop * ratio))))
                    self._apply_window_style()
                if self.hwnd and win32gui.IsWindow(self.hwnd) and not win32gui.IsIconic(self.hwnd):
                    rl, rt, rr, rb = win32gui.GetWindowRect(self.hwnd)
                    if (rr - rl) >= 200 and (rb - rt) >= 160:
                        self.width = int(rr - rl)
                        self.height = int(rb - rt)
            except Exception:
                pass
            # Perform disk & tray sync OUTSIDE _drag_lock so slow I/O never lock-chains with tray/server!
            self._save_config()
            self.sync_tray_menu()
            self._refresh_surface_luma_async(delay=0.22)
            self._log_autoblank("manual_drag", x=self._cur_x, y=self._cur_y, w=self.width, h=self.height)
        return {"ok": True, "x": self._cur_x, "y": self._cur_y}

    def handle_blank_config(self, data: Dict[str, Any]) -> Dict[str, Any]:
        if data.get("consent_granted") is True:
            if not self._check_overlay_token(data):
                return {"ok": False, "error": "invalid overlay token", "rev": self._state_rev}
            self.consented = True
            self._refresh_surface_luma_async(delay=0.15)
        if "enabled" in data:
            want = bool(data["enabled"])
            if want and not self.consented:
                return {"ok": False, "needs_consent": True, "auto_blank": False, "rev": self._state_rev}
            self.auto_blank = want
            if want:
                self._user_placed = False
                self._away_from_home = False
        self._bump_rev()
        self._save_config()
        self.sync_tray_menu()
        if data.get("snap_now") and self.consented:
            self._dispatch_snap_async(exclude_current=bool(data.get("exclude_current", False)))
        return {
            "ok": True,
            "rev": self._state_rev,
            "auto_blank": self.auto_blank,
            "consented": self.consented,
            "user_placed": self._user_placed,
        }

    def handle_settings(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Atomic validate-then-apply multi-toggle settings bridge for the in-overlay Quick Menu."""
        from idlecrews.i18n import SUPPORTED_LANGS

        # 1. Validate ALL gated/strict fields BEFORE mutating any state (zero partial mutation on error!)
        want_consent = data.get("consent_granted") is True
        want_revoke = data.get("revoke_consent") is True
        if want_consent and want_revoke:
            return {"ok": False, "error": "conflicting consent flags", **self.get_overlay_state()}
        needs_token = (
            (want_consent and not self.consented)
            or (data.get("action") == "open_logs")
            or ("auto_launch_with_antigravity" in data)
        )
        if needs_token and not self._check_overlay_token(data):
            return {"ok": False, "error": "invalid overlay token", **self.get_overlay_state()}
        eff_consented = (self.consented and not want_revoke) or want_consent
        if "language" in data:
            raw_lang = data.get("language")
            if not isinstance(raw_lang, str) or raw_lang.strip().lower() not in SUPPORTED_LANGS:
                return {"ok": False, "error": "invalid language", **self.get_overlay_state()}
        if "theme" in data:
            raw_theme = data.get("theme")
            if not isinstance(raw_theme, str) or raw_theme.strip().lower() not in ("auto", "dark", "light"):
                return {"ok": False, "error": "invalid theme", **self.get_overlay_state()}
        if data.get("auto_blank") is True and not eff_consented:
            return {"ok": False, "needs_consent": True, **self.get_overlay_state()}
        if data.get("snap_another") is True and not eff_consented:
            return {"ok": False, "needs_consent": True, **self.get_overlay_state()}

        # 2. Apply validated changes cleanly
        is_pagehide = bool(data.get("pagehide") is True)
        ignore_pagehide = False
        with self._drag_lock:
            if is_pagehide:
                req_pid = str(data.get("page_id") or "")[:64] if isinstance(data.get("page_id"), str) else ""
                if req_pid and self._page_id:
                    # Only ignore stale pagehide beacons from a PREVIOUS page instance; legitimate current-page beacons ALWAYS apply!
                    ignore_pagehide = (req_pid != self._page_id)
                else:
                    ignore_pagehide = bool(self._last_init_mono > 0.0 and (time.monotonic() - self._last_init_mono) < 5.0)
            if "menu_open" in data and isinstance(data["menu_open"], bool):
                mseq = int(self._safe_float(data.get("menu_seq"), 0.0))
                # Ignore stale pagehide beacons from a superseded page while letting legitimate current-page beacons clear locks!
                allow_menu = (not ignore_pagehide) and (
                    (mseq > 0 and mseq >= self._menu_seq) or (mseq == 0)
                )
                if allow_menu:
                    if mseq > 0:
                        self._menu_seq = mseq
                    was_open = self._menu_open
                    self._menu_open = data["menu_open"]
                    # Grace window after closing menu so overlay doesn't rocket away 110ms after clicking X!
                    if was_open and not self._menu_open:
                        self._last_dodge_at = max(self._last_dodge_at, time.time() + 0.35)

        changed_cfg = False
        need_snap_after = False
        need_snap_excl = False

        if want_revoke:
            self.consented = False
            self.auto_blank = False
            self._parked_luma = None
            with self._blank_lock:
                self._blank_tracker.reset()
            self._reset_baselines()
            changed_cfg = True

        if want_consent and not self.consented:
            self.consented = True
            changed_cfg = True
            self._refresh_surface_luma_async(delay=0.15)

        if "auto_blank" in data and isinstance(data["auto_blank"], bool):
            want = data["auto_blank"]
            if want and self.auto_blank and self._user_placed:
                self._user_placed = False
                self._away_from_home = False
                need_snap_after = True
            else:
                self.auto_blank = want
                if want:
                    self._user_placed = False
                    self._away_from_home = False
                    need_snap_after = True
            changed_cfg = True

        if data.get("unpin") is True:
            self._user_placed = False
            self._away_from_home = False
            changed_cfg = True
            if self.auto_blank and self.consented:
                need_snap_after = True

        if "dodge_cursor" in data and isinstance(data["dodge_cursor"], bool):
            if data["dodge_cursor"] and not self.dodge_cursor:
                self._last_dodge_at = max(self._last_dodge_at, time.time() + 0.35)
            self.dodge_cursor = data["dodge_cursor"]
            changed_cfg = True

        if "only_on_ai_apps" in data and isinstance(data["only_on_ai_apps"], bool):
            self.only_on_ai_apps = data["only_on_ai_apps"]
            if not self.only_on_ai_apps:
                self._set_visible(True)
            changed_cfg = True

        hook_error = False
        if "auto_launch_with_antigravity" in data and isinstance(data["auto_launch_with_antigravity"], bool):
            want_hook = data["auto_launch_with_antigravity"]
            hook_ok = False
            with _HOOK_LOCK:
                try:
                    from idlecrews.sync_titles import set_antigravity_hook
                    hook_ok = bool(set_antigravity_hook(want_hook))
                except Exception:
                    hook_ok = False
                if hook_ok:
                    self.auto_launch_with_antigravity = want_hook
                    changed_cfg = True
                else:
                    hook_error = True

        if "input_focus" in data and isinstance(data["input_focus"], bool) and not ignore_pagehide:
            want_focus = data["input_focus"] and not (self.click_through or data.get("click_through") is True)
            if want_focus != self._input_focus:
                if want_focus and self.hwnd and win32gui.IsWindow(self.hwnd):
                    try:
                        prev_fg = win32gui.GetForegroundWindow()
                        self._prev_fg_hwnd = prev_fg if (prev_fg and prev_fg != self.hwnd) else None
                    except Exception:
                        self._prev_fg_hwnd = None
                self._input_focus = want_focus
                self._apply_window_style()
                if not want_focus and self.hwnd and win32gui.IsWindow(self.hwnd):
                    try:
                        prev_fg = getattr(self, "_prev_fg_hwnd", None)
                        self._prev_fg_hwnd = None
                        if prev_fg and win32gui.GetForegroundWindow() == self.hwnd and win32gui.IsWindow(prev_fg):
                            _force_foreground_window(prev_fg)
                    except Exception:
                        pass
            if want_focus and self.hwnd and win32gui.IsWindow(self.hwnd):
                try:
                    _force_foreground_window(self.hwnd)
                except Exception:
                    pass

        if "click_through" in data and isinstance(data["click_through"], bool):
            self.click_through = data["click_through"]
            if self.click_through:
                self._menu_open = False
                self._input_focus = False
            self._apply_window_style()
            if self._tray:
                with self._tray_menu_lock:
                    try:
                        self._tray.icon = _make_tray_icon(self.click_through)
                    except Exception:
                        pass

        if "auto_fit_size" in data and isinstance(data["auto_fit_size"], bool):
            self.auto_fit_size = data["auto_fit_size"]
            changed_cfg = True
            if self.auto_fit_size and self.consented:
                self._parked_proven = False
                self._reset_baselines()
                self._user_placed = False
                self._away_from_home = False
                need_snap_after = True

        preset = data.get("size_preset")
        presets_map = {"compact": (480, 360), "medium": (660, 480), "large": (840, 600)}
        if isinstance(preset, str) and preset in presets_map:
            pw, ph = presets_map[preset]
            dpr = self._live_dpr()
            self.auto_fit_size = False
            with self._blank_lock:
                self._blank_tracker.ranked_anchors = []
            self._away_from_home = False
            self._resize_window(int(round(pw * dpr)), int(round(ph * dpr)), save=False)
            changed_cfg = True

        if data.get("snap_another") is True:
            need_snap_after = True
            need_snap_excl = True

        action = data.get("action")
        if action == "open_preview":
            self._open_full_preview()
        elif action == "open_logs":
            self._open_logs()

        snap_dirty = False
        if "language" in data or "theme" in data:
            with self.server._lock:
                if "language" in data:
                    self.server.engine.set_language(data.get("language"))
                    snap_dirty = True
                if "theme" in data:
                    self.server.engine.set_style(theme=data.get("theme"))
                    snap_dirty = True
                if snap_dirty:
                    self.server._invalidate_snapshot_cache()
        if snap_dirty:
            self.server._poll_wake.set()

        self._bump_rev()
        if changed_cfg:
            self._save_config()
            if any(k in data for k in ("auto_blank", "auto_fit_size", "unpin", "dodge_cursor", "size_preset")):
                self._log_autoblank(
                    "mode_change",
                    source="quick_menu",
                    auto_blank=self.auto_blank,
                    auto_fit=self.auto_fit_size,
                    user_placed=self._user_placed,
                    dodge_cursor=self.dodge_cursor,
                    size=[self.width, self.height],
                )
        self.sync_tray_menu()

        if need_snap_after and self.consented:
            self._dispatch_snap_async(exclude_current=need_snap_excl)

        out = {"ok": True, **self.get_overlay_state()}
        if hook_error:
            out["hook_error"] = True
        return out

    def sync_tray_menu(self) -> None:
        """Refresh pystray's cached Win32 HMENU checkmarks & tooltip safely without destroying an open popup menu."""
        tray = self._tray
        if tray is None or self._stop_ev.is_set():
            return
        if _is_tray_popup_menu_open(tray):
            # Never call DestroyMenu on an active TrackPopupMenuEx! Defer cleanly until popup closes (capped at 15 retries).
            with self._tray_sync_lock:
                if not self._tray_sync_pending and self._tray_sync_retries < 15:
                    self._tray_sync_pending = True
                    self._tray_sync_retries += 1

                    def _retry() -> None:
                        with self._tray_sync_lock:
                            self._tray_sync_pending = False
                        self.sync_tray_menu()

                    t = threading.Timer(0.40, _retry)
                    t.daemon = True
                    t.start()
            return
        with self._tray_sync_lock:
            self._tray_sync_retries = 0
        with self._tray_menu_lock:
            if self._stop_ev.is_set() or self._tray is None:
                return
            try:
                tray.title = self._t("tooltip")
            except Exception:
                pass
            try:
                tray.update_menu()
            except Exception:
                pass

    # --- Native Win32 helpers ---
    def _ensure_consent_dialog(self) -> bool:
        if self.consented:
            return True
        if not self._consent_dialog_lock.acquire(blocking=False):
            return False
        try:
            if self.consented:
                return True
            MB_YESNO = 0x04
            MB_ICONINFORMATION = 0x40
            MB_TOPMOST = 0x40000
            IDYES = 6
            res = ctypes.windll.user32.MessageBoxW(
                0, self._t("consent_text"), self._t("consent_title"), MB_YESNO | MB_ICONINFORMATION | MB_TOPMOST
            )
            if res == IDYES:
                self.consented = True
                self._bump_rev()
                self._save_config()
                self.sync_tray_menu()
                self._refresh_surface_luma_async(delay=0.15)
                return True
            return False
        finally:
            self._consent_dialog_lock.release()

    @staticmethod
    def _enum_top_windows() -> list[int]:
        """Enumerate top-level HWNDs safely (falls back to GetTopWindow/GetWindow if EnumWindows fails)."""
        found: list[int] = []

        def _cb(hwnd: int, _extra: object) -> bool:
            found.append(hwnd)
            return True

        try:
            win32gui.EnumWindows(_cb, None)
            if found:
                return found
        except Exception:
            pass
        try:
            get_top = getattr(win32gui, "GetTopWindow", None)
            get_win = getattr(win32gui, "GetWindow", None)
            if get_top and get_win:
                seen: set[int] = set()
                cur = get_top(0)
                while cur and cur not in seen and len(seen) < 2048:
                    seen.add(cur)
                    found.append(cur)
                    cur = get_win(cur, win32con.GW_HWNDNEXT)
        except Exception:
            pass
        return found

    def _proc_tree_pids(self) -> set[int]:
        """Return PIDs belonging to our spawned Edge process and its children."""
        root_pid = int(self.proc.pid) if (self.proc is not None and getattr(self.proc, "pid", None)) else 0
        if root_pid <= 0:
            return set()
        pids = {root_pid}
        try:
            import psutil  # type: ignore

            p = psutil.Process(root_pid)
            for ch in p.children(recursive=True):
                if ch.pid:
                    pids.add(int(ch.pid))
        except Exception:
            pass
        return pids

    def _collect_win_diag(self, fg_hwnd: int = 0) -> Dict[str, Any]:
        """Collect safe, non-PII Win32 window-state diagnostics for visibility debugging."""
        hwnd = int(self.hwnd or 0)
        edge_pid = int(self.proc.pid) if (self.proc is not None and getattr(self.proc, "pid", None)) else 0
        diag: Dict[str, Any] = {
            "hwnd": hwnd,
            "edge_pid": edge_pid,
            "is_vis_flag": bool(self._is_visible),
            "in_transition": bool(self._in_transition),
        }
        if not hwnd:
            return diag
        try:
            valid = bool(win32gui.IsWindow(hwnd))
        except Exception:
            valid = False
        diag["valid"] = valid
        if not valid:
            return diag
        try:
            diag["hwnd_pid"] = int(get_hwnd_pid(hwnd))
        except Exception:
            pass
        try:
            diag["hwnd_exe"] = str(get_hwnd_process_name(hwnd) or "")
        except Exception:
            pass
        try:
            diag["cls"] = str(win32gui.GetClassName(hwnd) or "")
        except Exception:
            pass
        try:
            diag["vis"] = bool(win32gui.IsWindowVisible(hwnd))
        except Exception:
            pass
        try:
            diag["ico"] = bool(win32gui.IsIconic(hwnd))
        except Exception:
            pass
        try:
            ex = int(win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE))
            diag["ex"] = hex(ex)
            diag["topmost"] = bool(ex & win32con.WS_EX_TOPMOST)
            diag["tool"] = bool(ex & win32con.WS_EX_TOOLWINDOW)
            diag["appwin"] = bool(ex & win32con.WS_EX_APPWINDOW)
            diag["noact"] = bool(ex & win32con.WS_EX_NOACTIVATE)
            diag["layered"] = bool(ex & win32con.WS_EX_LAYERED)
        except Exception:
            pass
        try:
            st = int(win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE))
            diag["style"] = hex(st)
            diag["disabled"] = bool(st & getattr(win32con, "WS_DISABLED", 0x08000000))
        except Exception:
            pass
        try:
            diag["owner"] = int(win32gui.GetWindow(hwnd, win32con.GW_OWNER) or 0)
        except Exception:
            pass
        try:
            get_anc = getattr(win32gui, "GetAncestor", None)
            if get_anc:
                diag["root"] = int(get_anc(hwnd, getattr(win32con, "GA_ROOT", 2)) or 0)
        except Exception:
            pass
        try:
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            diag["rect"] = [int(l), int(t), int(r), int(b)]
        except Exception:
            pass
        try:
            cloaked = ctypes.c_int(0)
            hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
                ctypes.c_void_p(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
            )
            if hr == 0:
                diag["cloaked"] = int(cloaked.value)
        except Exception:
            pass
        try:
            fg = int(fg_hwnd or win32gui.GetForegroundWindow() or 0)
            if fg:
                diag["fg"] = fg
                diag["fg_exe"] = str(get_hwnd_process_name(fg) or "")
                fg_ex = int(win32gui.GetWindowLong(fg, win32con.GWL_EXSTYLE))
                diag["fg_ex"] = hex(fg_ex)
                diag["fg_topmost"] = bool(fg_ex & win32con.WS_EX_TOPMOST)
        except Exception:
            pass
        if self._last_swp_diag:
            diag["last_swp"] = dict(self._last_swp_diag)
        return diag

    def _profile_match_tokens(self) -> Tuple[str, ...]:
        """Exact normalized user-data-dir paths belonging exclusively to IdleCrews (never loose substring matching)."""
        tokens = [str(self.profile_dir.resolve()).lower()]
        legacy = str((self.repo_root / ".overlay_profile").resolve()).lower()
        if legacy not in tokens:
            tokens.append(legacy)
        return tuple(tokens)

    def _pid_uses_overlay_profile(self, pid: int) -> bool:
        """Verify that a PID belongs to OUR exact overlay browser profile (never hijacks user's personal browser!)."""
        if pid <= 0:
            return False
        try:
            import psutil  # type: ignore

            tokens = self._profile_match_tokens()
            cmd = " ".join(psutil.Process(pid).cmdline()).lower()
            return any(tok in cmd for tok in tokens)
        except Exception:
            return False

    def _any_overlay_profile_edge_alive(self) -> bool:
        """Return True if ANY overlay Chromium process running our exact profile is alive (handles post-update handoff!)."""
        try:
            import psutil  # type: ignore

            tokens = self._profile_match_tokens()
            for proc in psutil.process_iter(["name", "cmdline"]):
                try:
                    name = (proc.info.get("name") or "").lower()
                    if name not in _OVERLAY_BROWSER_EXES:
                        continue
                    cmd = " ".join(proc.info.get("cmdline") or ()).lower()
                    if any(tok in cmd for tok in tokens):
                        return True
                except Exception:
                    continue
        except Exception:
            pass
        return False

    def _find_overlay_hwnd(self, timeout_sec: float = 15.0) -> Optional[int]:
        """Find our spawned Edge overlay's top-level HWND, strictly prioritizing our Edge PID tree & .overlay_profile."""
        start = time.time()
        deadline = start + timeout_sec
        port_tag = f"127.0.0.1:{self.port}"
        while time.time() < deadline:
            if self._stop_ev.is_set():
                return None
            elapsed = time.time() - start
            own_pids = self._proc_tree_pids()
            tier1: list[int] = []   # Exact own PID tree + title match
            tier2: list[int] = []   # Exact own PID tree + Chrome_WidgetWin_1 non-tiny rect
            tier3: list[int] = []   # Fallback: msedge.exe with exact .overlay_profile cmdline + title match
            tier3b: list[int] = []  # Post-update Edge handoff: msedge.exe with .overlay_profile + non-tiny Chrome_WidgetWin_1
            tier4: list[int] = []   # Last-resort fallback (mocked unit tests without PIDs)

            for raw_hwnd in self._enum_top_windows():
                try:
                    if not win32gui.IsWindowVisible(raw_hwnd):
                        continue
                    hwnd = raw_hwnd
                    get_anc = getattr(win32gui, "GetAncestor", None)
                    if get_anc:
                        try:
                            root = get_anc(raw_hwnd, getattr(win32con, "GA_ROOT", 2))
                            if root and win32gui.IsWindow(root):
                                hwnd = root
                        except Exception:
                            pass
                    try:
                        if win32gui.GetWindow(hwnd, win32con.GW_OWNER):
                            continue
                    except Exception:
                        pass

                    title = win32gui.GetWindowText(hwnd) or ""
                    title_match = ("IdleCrews Overlay ·" in title) or ("IdleCrews ·" in title) or (port_tag in title)
                    cls = ""
                    try:
                        cls = win32gui.GetClassName(hwnd) or ""
                    except Exception:
                        pass
                    pid = get_hwnd_pid(hwnd)
                    exe = get_hwnd_process_name(hwnd) if pid > 0 else ""

                    if own_pids and pid in own_pids:
                        if title_match and (not cls or cls == "Chrome_WidgetWin_1"):
                            tier1.append(hwnd)
                            continue
                        if cls == "Chrome_WidgetWin_1":
                            try:
                                l, t, r, b = win32gui.GetWindowRect(hwnd)
                                if (r - l) >= 120 and (b - t) >= 120:
                                    tier2.append(hwnd)
                            except Exception:
                                pass
                        continue

                    if exe in _OVERLAY_BROWSER_EXES and (not cls or cls == "Chrome_WidgetWin_1"):
                        # CRITICAL: Verify exact overlay profile path so we NEVER hijack the user's regular browser!
                        if self._pid_uses_overlay_profile(pid):
                            if title_match:
                                tier3.append(hwnd)
                            elif cls == "Chrome_WidgetWin_1":
                                try:
                                    l, t, r, b = win32gui.GetWindowRect(hwnd)
                                    if (r - l) >= 120 and (b - t) >= 120:
                                        tier3b.append(hwnd)
                                except Exception:
                                    pass
                    elif title_match and not own_pids and not exe:
                        tier4.append(hwnd)
                except Exception:
                    continue

            if tier1:
                return tier1[0]
            if tier2 and elapsed >= 1.5:
                return tier2[0]
            if tier3 and (elapsed >= 2.0 or not own_pids):
                return tier3[0]
            if tier3b and elapsed >= 2.5:
                return tier3b[0]
            if tier4 and not own_pids:
                return tier4[0]
            # Only abort early if our Edge stub exited AND no handed-off .overlay_profile Edge process is booting!
            poll_fn = getattr(self.proc, "poll", None)
            if callable(poll_fn) and poll_fn() is not None and elapsed >= 4.0 and not tier3 and not tier3b:
                if not self._any_overlay_profile_edge_alive():
                    return None
            time.sleep(0.25)
        return None

    def _swp_set_zorder(self, hwnd: int, insert_after: int, flags: int) -> Tuple[bool, int]:
        """Call Win32 SetWindowPos with explicit error capture (supports mocked win32gui cleanly)."""
        try:
            win32gui.SetWindowPos(hwnd, insert_after, 0, 0, 0, 0, flags)
            return True, 0
        except Exception as exc:
            err_code = int(getattr(exc, "winerror", 0) or (exc.args[0] if getattr(exc, "args", None) and isinstance(exc.args[0], int) else -1))
            # Fallback to direct ctypes SetWindowPos with explicit 64-bit c_void_p HWND_TOPMOST/NOTOPMOST
            try:
                u32 = ctypes.WinDLL("user32", use_last_error=True)
                u32.SetWindowPos.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.c_uint,
                ]
                u32.SetWindowPos.restype = ctypes.c_int
                ok = bool(u32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(insert_after), 0, 0, 0, 0, int(flags)))
                return ok, 0 if ok else int(ctypes.get_last_error())
            except Exception:
                return False, err_code

    def _apply_layered_and_rgn(self) -> None:
        """Apply chroma-key/alpha layered attributes and rounded frameless window region (zero GDI HRGN leak)."""
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return
        try:
            if self.chroma_transparent:
                # Make #010203 background 100% see-through via Win32 chroma-key!
                win32gui.SetLayeredWindowAttributes(
                    self.hwnd,
                    win32api.RGB(1, 2, 3),
                    245,
                    win32con.LWA_COLORKEY | win32con.LWA_ALPHA,
                )
            else:
                win32gui.SetLayeredWindowAttributes(self.hwnd, 0, 232, win32con.LWA_ALPHA)
        except Exception:
            pass

        # Slice off 100% of Edge's client-drawn titlebar & border via SetWindowRgn!
        # NEVER call SetWindowRgn while minimized/iconic (Win32 returns (-32000,-32000) tiny rect!).
        try:
            if win32gui.IsIconic(self.hwnd):
                return
        except Exception:
            pass
        rgn = None
        try:
            l, t, r, b = win32gui.GetWindowRect(self.hwnd)
            ww, wh = max(120, r - l), max(120, b - t)
            x0 = self._side_crop
            y0 = self._top_crop
            x1 = max(x0 + 80, ww - self._side_crop)
            y1 = max(y0 + 80, wh - self._bot_crop)
            rgn = win32gui.CreateRoundRectRgn(x0, y0, x1, y1, 34, 34)
            win32gui.SetWindowRgn(self.hwnd, rgn, True)
            rgn = None  # Ownership transferred to Windows on success!
        except Exception:
            if rgn is not None:
                try:
                    win32gui.DeleteObject(rgn)
                except Exception:
                    pass

    def _flush_dirty_style(self) -> None:
        """Apply deferred viewport/DPI style update once motion transitions & user drags complete."""
        if self._style_dirty and not self._in_transition and not self._user_dragging and not self._stop_ev.is_set():
            self._style_dirty = False
            self._apply_window_style()

    def _apply_window_style(self, reassert_show: bool = False) -> None:
        with self._style_lock:
            if not self.hwnd or not win32gui.IsWindow(self.hwnd):
                return
            try:
                do_reassert = bool(reassert_show and self._is_visible and not self._in_transition)
                if do_reassert:
                    try:
                        # Win11 DWM/Shell reliably applies WS_EX_TOOLWINDOW + WS_EX_TOPMOST + LWA_COLORKEY on hidden -> shown!
                        win32gui.ShowWindow(self.hwnd, win32con.SW_HIDE)
                        time.sleep(0.03)
                    except Exception:
                        pass

                _disable_dwm_frame_and_shadow(self.hwnd)

                ex_before = win32gui.GetWindowLong(self.hwnd, win32con.GWL_EXSTYLE)
                # Clear WS_EX_APPWINDOW when setting WS_EX_TOOLWINDOW; NEVER force WS_EX_TOPMOST via SetWindowLong (MSDN rule!)
                # Temporarily drop WS_EX_NOACTIVATE only while an in-overlay text input modal (e.g. Rename) is open!
                ex = (ex_before | win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW) & ~win32con.WS_EX_APPWINDOW
                if self._input_focus and not self.click_through:
                    ex &= ~win32con.WS_EX_NOACTIVATE
                else:
                    ex |= win32con.WS_EX_NOACTIVATE
                if self.click_through:
                    ex |= win32con.WS_EX_TRANSPARENT
                else:
                    ex &= ~win32con.WS_EX_TRANSPARENT
                win32gui.SetWindowLong(self.hwnd, win32con.GWL_EXSTYLE, ex)
                self._apply_layered_and_rgn()

                swp_flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_FRAMECHANGED
                if do_reassert:
                    swp_flags |= win32con.SWP_SHOWWINDOW

                # Step A: Atomically promote (and explicitly send WM_SHOWWINDOW via SW_SHOWNOACTIVATE on reassert
                # so Chromium/Edge's HWNDMessageHandler NEVER leaves the renderer stuck occluded/frozen!)
                if do_reassert:
                    try:
                        win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)
                    except Exception:
                        pass
                ok, err = self._swp_set_zorder(self.hwnd, win32con.HWND_TOPMOST, swp_flags)
                step = "A_direct"
                if do_reassert:
                    try:
                        win32gui.RedrawWindow(
                            self.hwnd,
                            None,
                            None,
                            win32con.RDW_INVALIDATE | win32con.RDW_UPDATENOW | win32con.RDW_ALLCHILDREN,
                        )
                    except Exception:
                        pass

                ex_after = win32gui.GetWindowLong(self.hwnd, win32con.GWL_EXSTYLE)

                # Step B: If WS_EX_TOPMOST still did not stick, force NOTOPMOST -> TOPMOST Z-band transition!
                if not (ex_after & win32con.WS_EX_TOPMOST):
                    self._swp_set_zorder(
                        self.hwnd,
                        win32con.HWND_NOTOPMOST,
                        win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
                    )
                    ok, err = self._swp_set_zorder(self.hwnd, win32con.HWND_TOPMOST, swp_flags)
                    step = "B_toggle_notopmost"
                    ex_after = win32gui.GetWindowLong(self.hwnd, win32con.GWL_EXSTYLE)

                # Step C: If STILL non-topmost during a reassert cycle, hide + briefly clear WS_EX_NOACTIVATE while setting TOPMOST
                if do_reassert and not (ex_after & win32con.WS_EX_TOPMOST):
                    try:
                        win32gui.ShowWindow(self.hwnd, win32con.SW_HIDE)
                        time.sleep(0.03)
                        ex_temp = ex & ~win32con.WS_EX_NOACTIVATE
                        win32gui.SetWindowLong(self.hwnd, win32con.GWL_EXSTYLE, ex_temp)
                        win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)
                        ok, err = self._swp_set_zorder(
                            self.hwnd,
                            win32con.HWND_TOPMOST,
                            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_FRAMECHANGED | win32con.SWP_SHOWWINDOW,
                        )
                        # Restore WS_EX_NOACTIVATE cleanly without stripping TOPMOST (unless inline rename input is active)
                        ex_now = win32gui.GetWindowLong(self.hwnd, win32con.GWL_EXSTYLE)
                        ex_rest = (
                            (ex_now & ~win32con.WS_EX_NOACTIVATE)
                            if (self._input_focus and not self.click_through)
                            else (ex_now | win32con.WS_EX_NOACTIVATE)
                        )
                        win32gui.SetWindowLong(self.hwnd, win32con.GWL_EXSTYLE, ex_rest & ~win32con.WS_EX_APPWINDOW)
                        self._apply_layered_and_rgn()
                        win32gui.RedrawWindow(
                            self.hwnd,
                            None,
                            None,
                            win32con.RDW_INVALIDATE | win32con.RDW_UPDATENOW | win32con.RDW_ALLCHILDREN,
                        )
                        step = "C_hide_noact_cycle"
                        ex_after = win32gui.GetWindowLong(self.hwnd, win32con.GWL_EXSTYLE)
                    except Exception:
                        pass

                self._last_swp_diag = {
                    "ok": bool(ok),
                    "err": int(err),
                    "step": step,
                    "reassert": bool(do_reassert),
                    "ex_before": hex(int(ex_before)),
                    "ex_after": hex(int(ex_after)),
                    "topmost_after": bool(ex_after & win32con.WS_EX_TOPMOST),
                }
            except Exception:
                pass

    def _startup_style_check(self) -> None:
        """Delayed startup guard: re-apply style & escalate reassert if Edge stripped TOPMOST after first paint."""
        if self._stop_ev.is_set() or not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return
        if self._in_transition or not self._is_visible:
            return
        need_reassert = False
        try:
            ex = win32gui.GetWindowLong(self.hwnd, win32con.GWL_EXSTYLE)
            if (not (ex & win32con.WS_EX_TOPMOST)) or (not win32gui.IsWindowVisible(self.hwnd)):
                need_reassert = True
        except Exception:
            pass
        self._apply_window_style(reassert_show=need_reassert)

    def _move_window(self, x: int, y: int, save: bool = False) -> None:
        self._cur_x, self._cur_y = int(x), int(y)
        try:
            if self.hwnd and win32gui.IsWindow(self.hwnd):
                win32gui.SetWindowPos(
                    self.hwnd,
                    win32con.HWND_TOPMOST,
                    self._cur_x,
                    self._cur_y,
                    0,
                    0,
                    win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
                )
        except Exception:
            pass
        if save:
            self._save_config()

    def handle_resize(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Resize overlay smoothly from corner grip or size preset and re-apply frameless SetWindowRgn."""
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return {"ok": False, "error": "no window"}
        done_meta: Optional[Tuple[int, int]] = None
        with self._drag_lock:
            done = bool(data.get("done", False))
            seq = int(self._safe_float(data.get("seq"), 0.0))
            if seq > 0:
                if seq < self._resize_seq:
                    return {"ok": True, "width": self.width, "height": self.height}
                self._resize_seq = seq
            if self._resize_start_wh is None:
                self._resize_start_wh = (self.width, self.height)
            self._user_dragging = not done
            self._last_drag_activity_mono = time.monotonic()
            dpr = self._live_dpr()
            try:
                l, t, r, b = win32gui.GetWindowRect(self.hwnd)
            except Exception:
                return {"ok": False, "error": "window unavailable"}
            if "dw" in data or "dh" in data:
                nw = int(round((r - l) + self._safe_float(data.get("dw"), 0.0) * dpr))
                nh = int(round((b - t) + self._safe_float(data.get("dh"), 0.0) * dpr))
            else:
                nw = int(round(self._safe_float(data.get("width"), float(self.width))))
                nh = int(round(self._safe_float(data.get("height"), float(self.height))))
            self._resize_window(nw, nh, save=False)
            if done:
                done_meta = self._resize_start_wh or (self.width, self.height)
                self._resize_start_wh = None
                self.auto_fit_size = False
                self._reset_baselines()
                with self._blank_lock:
                    self._blank_tracker.ranked_anchors = []
                self._user_placed = True
                self._away_from_home = False
                self._blocked_strikes = 0
                now_r = time.time()
                self._last_relocate_at = now_r
                # 1.1s Smart Dodge grace after user finishes resizing!
                self._last_dodge_at = max(self._last_dodge_at, now_r + 0.65)
        if done_meta is not None:
            start_w, start_h = done_meta
            self._save_config()
            self.sync_tray_menu()
            self._log_autoblank(
                "manual_resize",
                x=self._cur_x,
                y=self._cur_y,
                **self._size_change_meta(start_w, start_h, self.width, self.height),
            )
        return {"ok": True, "width": self.width, "height": self.height}

    def _resize_window(self, w: int, h: int, save: bool = False) -> None:
        dpr = self._live_dpr()
        min_w = int(round(360 * dpr))
        min_h = int(round(280 * dpr))
        max_w = int(round(1360 * max(1.0, min(1.5, dpr))))
        max_h = int(round(1100 * max(1.0, min(1.5, dpr))))
        work_rect: Optional[Tuple[int, int, int, int]] = None
        try:
            if self.hwnd and win32gui.IsWindow(self.hwnd):
                hmon = win32api.MonitorFromWindow(self.hwnd, win32con.MONITOR_DEFAULTTONEAREST)
                wl, wt, wr, wb = win32api.GetMonitorInfo(hmon)["Work"]
                work_rect = (int(wl), int(wt), int(wr), int(wb))
                min_w = min(min_w, max(240, int((wr - wl) * 0.92)))
                min_h = min(min_h, max(200, int((wb - wt) * 0.92)))
                max_w = min(max_w, max(min_w, int((wr - wl) * 0.92)))
                max_h = min(max_h, max(min_h, int((wb - wt) * 0.92)))
        except Exception:
            pass
        self.width = max(min_w, min(max_w, int(w)))
        self.height = max(min_h, min(max_h, int(h)))
        try:
            if self.hwnd and win32gui.IsWindow(self.hwnd):
                flags = win32con.SWP_NOACTIVATE
                tx, ty = self._cur_x, self._cur_y
                if work_rect is not None and not self._user_dragging:
                    wl, wt, wr, wb = work_rect
                    try:
                        cur_l, cur_t, _, _ = win32gui.GetWindowRect(self.hwnd)
                    except Exception:
                        cur_l, cur_t = self._cur_x, self._cur_y
                    min_x = wl - self._side_crop
                    max_x = max(min_x, wr - self.width + self._side_crop)
                    min_y = wt - self._top_crop
                    max_y = max(min_y, wb - self.height + self._bot_crop)
                    nx = max(min_x, min(max_x, int(cur_l)))
                    ny = max(min_y, min(max_y, int(cur_t)))
                    if nx != cur_l or ny != cur_t:
                        self._cur_x, self._cur_y = nx, ny
                        tx, ty = nx, ny
                    else:
                        flags |= win32con.SWP_NOMOVE
                else:
                    flags |= win32con.SWP_NOMOVE
                win32gui.SetWindowPos(
                    self.hwnd,
                    win32con.HWND_TOPMOST,
                    tx, ty,
                    self.width,
                    self.height,
                    flags,
                )
                self._apply_window_style()
        except Exception:
            pass
        if save:
            self._save_config()

    def _set_size_preset(self, w: int, h: int) -> None:
        dpr = self._live_dpr()
        self.auto_fit_size = False
        with self._blank_lock:
            self._blank_tracker.ranked_anchors = []
        self._away_from_home = False
        self._bump_rev()
        self._resize_window(int(round(w * dpr)), int(round(h * dpr)), save=True)

    def _toggle_auto_fit(self, _icon=None, _item=None) -> None:
        self.auto_fit_size = not self.auto_fit_size
        self._bump_rev()
        self._save_config()
        if self.auto_fit_size and self.consented:
            self._parked_proven = False
            self._reset_baselines()
            self._user_placed = False
            self._away_from_home = False
            self._dispatch_snap_async(exclude_current=False)

    def snap_to_blank_space(self, prompt_if_needed: bool = True, exclude_current: bool = True) -> None:
        if prompt_if_needed and not self._ensure_consent_dialog():
            return
        with self._blank_lock:
            now = time.time()
            vis = self._visible_rect()
            excl = vis if exclude_current else None
            spot = None
            vis_w = max(240, vis[2] - vis[0])
            vis_h = max(200, vis[3] - vis[1])
            # Drop stale heatmap if Auto-Blank was paused >12s so we NEVER snap to old IDE coordinates!
            if (now - self._last_blank_sample_at) > 12.0:
                self._blank_tracker.reset()
            if self.auto_fit_size:
                target_sig = getattr(self._blank_tracker, "_win_sig", None)
                if target_sig is None:
                    try:
                        win_info = find_target_window_rect(self.host_titles)
                        if win_info is not None:
                            target_sig = (int(win_info[0]), int(win_info[1]), int(win_info[2]), int(win_info[3]))
                    except Exception:
                        target_sig = None
                af_dpr = self._target_dpr_for_rect(target_sig)
                af_min_w = max(352, int(round(360 * af_dpr)) - self._side_crop * 2)
                af_min_h = max(268, int(round(280 * af_dpr)) - self._top_crop - self._bot_crop)
                if self._blank_tracker.samples >= 2:
                    spot = self._blank_tracker.pick_best_persistent_pocket(
                        cur_overlay_rect=excl,
                        min_w=af_min_w,
                        min_h=af_min_h,
                        now=now,
                        min_samples=2,
                        force_move=True,
                        allow_overlap_current=not exclude_current,
                    )
                if spot is None:
                    spot = find_best_blank_spot_autofit(
                        exclude_rect=excl,
                        title_keywords=self.host_titles,
                        min_w=af_min_w,
                        min_h=af_min_h,
                    )
            else:
                if self._blank_tracker.samples >= 2:
                    spot = self._blank_tracker.pick_persistent_spot(
                        overlay_w=vis_w,
                        overlay_h=vis_h,
                        cur_overlay_rect=excl,
                        now=now,
                        min_samples=2,
                        force_move=True,
                    )
                if spot is None:
                    spot = find_best_blank_spot(
                        overlay_w=vis_w, overlay_h=vis_h, exclude_rect=excl, title_keywords=self.host_titles
                    )
            if spot is not None:
                new_w = (spot.width + self._side_crop * 2) if self.auto_fit_size else None
                new_h = (spot.height + self._top_crop + self._bot_crop) if self.auto_fit_size else None
                tx = spot.x - self._side_crop
                ty = spot.y - self._top_crop
                if self._transition_window_to(tx, ty, new_w=new_w, new_h=new_h, require_dodge=False):
                    self._blank_tracker.record_move(vis, now)
                    self._parked_luma = spot.mean_luma
                    self._reset_baselines()
                    self._parked_proven = (self._blank_tracker.samples >= 4 and spot.std_dev <= 12.0)
                    self._user_placed = False
                    self._away_from_home = False
                    self._blocked_strikes = 0
                    self._last_relocate_at = time.time()
                    self._save_config()
                    self.sync_tray_menu()
                    self._log_autoblank(
                        "manual_snap",
                        auto_fit=self.auto_fit_size,
                        exclude_current=exclude_current,
                        samples=self._blank_tracker.samples,
                        proven=self._parked_proven,
                        old_vis=list(vis),
                        spot=[spot.x, spot.y, spot.width, spot.height],
                        std=spot.std_dev,
                        luma=spot.mean_luma,
                        **self._size_change_meta(vis_w, vis_h, spot.width if self.auto_fit_size else vis_w, spot.height if self.auto_fit_size else vis_h),
                        **self._blank_diag_meta(vis=vis),
                    )

    def handle_focus_session(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Focus the matching Antigravity/AI window for the clicked crew (and note honest session-tab limit)."""
        project = str(data.get("project") or "")
        sid = str(data.get("id") or data.get("session_id") or "").strip()
        if sid:
            try:
                with self.server._lock:
                    eng = self.server.engine
                    real_sid = eng._minimal_id_rev.get(sid, sid) if hasattr(eng, "_minimal_id_rev") else sid
                    raw_proj = ""
                    if real_sid in eng.live_adapter._tracks:
                        raw_proj = eng.live_adapter._tracks[real_sid].inferred_project()
                    elif real_sid in eng.claude_code_adapter._tracks:
                        raw_proj = eng.claude_code_adapter._tracks[real_sid].project
                    elif real_sid in eng.codex_cli_adapter._tracks:
                        raw_proj = eng.codex_cli_adapter._tracks[real_sid].project
                    elif hasattr(eng.webhook_adapter, "get_raw_project"):
                        raw_proj = eng.webhook_adapter.get_raw_project(real_sid)
                    elif real_sid in eng.webhook_adapter._entries:
                        raw_proj = eng.webhook_adapter._entries[real_sid].raw_project
                    if raw_proj:
                        project = raw_proj
            except Exception:
                pass
        win_title = focus_ai_window(project_hint=project, host_titles=self.host_titles, host_exes=DEFAULT_HOST_EXES)
        with self.server._lock:
            is_full = (self.server.engine.privacy.mode == "full")
        return {"ok": True, "focused": bool(win_title), "window": (win_title or "") if is_full else ""}

    def _check_overlay_visibility_anomaly(self, fg_hwnd: int, check_fg_z: bool) -> Optional[str]:
        """Detect Win32 state desync where `_is_visible` is True but HWND is hidden, minimized, non-topmost, or buried behind fg."""
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return None
        try:
            if not win32gui.IsWindowVisible(self.hwnd):
                return "hidden"
            if win32gui.IsIconic(self.hwnd):
                return "iconic"
            ex = win32gui.GetWindowLong(self.hwnd, win32con.GWL_EXSTYLE)
            if not (ex & win32con.WS_EX_TOPMOST):
                return "lost_topmost"
            if check_fg_z and fg_hwnd and fg_hwnd != self.hwnd:
                # Walk upward in Win32 Z-order from our overlay (usually 0..5 topmost windows above us -> <0.02ms).
                # If we encounter the active AI host window ABOVE us, our overlay is buried behind it!
                cur = win32gui.GetWindow(self.hwnd, win32con.GW_HWNDPREV)
                hops = 0
                while cur and hops < 48:
                    if cur == fg_hwnd:
                        return "buried_behind_fg"
                    cur = win32gui.GetWindow(cur, win32con.GW_HWNDPREV)
                    hops += 1
        except Exception:
            return None
        return None

    def _set_visible(self, show: bool, force: bool = False) -> None:
        with self._style_lock:
            if not self.hwnd or not win32gui.IsWindow(self.hwnd):
                return
            if show == self._is_visible and not force:
                return
            self._is_visible = show
            try:
                if show:
                    # Use SW_SHOWNOACTIVATE (never SW_RESTORE!) so restoring/showing NEVER steals focus from IDE!
                    win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)
                    self._swp_set_zorder(
                        self.hwnd,
                        win32con.HWND_TOPMOST,
                        win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
                    )
                    try:
                        win32gui.RedrawWindow(
                            self.hwnd,
                            None,
                            None,
                            win32con.RDW_INVALIDATE | win32con.RDW_UPDATENOW | win32con.RDW_ALLCHILDREN,
                        )
                    except Exception:
                        pass
                else:
                    win32gui.ShowWindow(self.hwnd, win32con.SW_HIDE)
            except Exception:
                pass

    def _heal_visibility_anomaly(self, anom: str, fg_hwnd: int = 0) -> None:
        """Self-heal hidden/iconic/lost_topmost/buried_behind_fg with rate-limited escalation & exponential backoff."""
        now_h = time.time()
        if now_h < self._vis_heal_backoff_until and anom in ("lost_topmost", "buried_behind_fg"):
            return
        self._vis_heal_strikes += 1
        want_reassert = anom in ("hidden", "iconic")
        if (not want_reassert) and self._vis_heal_strikes >= 2 and (now_h - self._last_reassert_at) >= 5.0:
            want_reassert = True
        if want_reassert:
            self._last_reassert_at = now_h
        # Restore iconic/minimized window without activating/stealing focus BEFORE computing SetWindowRgn!
        if self.hwnd and win32gui.IsWindow(self.hwnd):
            try:
                if win32gui.IsIconic(self.hwnd):
                    win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)
            except Exception:
                pass
        self._apply_window_style(reassert_show=want_reassert)
        self._set_visible(True, force=True)
        # Re-verify actual anomaly after healing (catches persistent buried_behind_fg against elevated/topmost apps!)
        post_anom = self._check_overlay_visibility_anomaly(fg_hwnd, check_fg_z=bool(fg_hwnd))
        still_bad = bool(post_anom) or bool(self._last_swp_diag and not self._last_swp_diag.get("topmost_after", True))
        if still_bad:
            # Exponential backoff (3s -> 10s -> 30s) so persistent OS restrictions NEVER thrash Win32 4.5x/sec!
            delay = 3.0 if self._vis_heal_strikes <= 2 else (10.0 if self._vis_heal_strikes <= 4 else 30.0)
            self._vis_heal_backoff_until = now_h + delay
        else:
            self._vis_heal_backoff_until = 0.0
        if (now_h - self._last_vis_heal_log_at) >= 10.0:
            self._last_vis_heal_log_at = now_h
            self._log_autoblank(
                "visibility_healed",
                anomaly=anom,
                escalated=want_reassert,
                strikes=self._vis_heal_strikes,
                **self._collect_win_diag(fg_hwnd=fg_hwnd),
            )

    def _ensure_on_visible_monitor_and_dpi(self) -> None:
        """Recover cleanly if a secondary monitor is unplugged OR if Per-Monitor DPI changed."""
        if not self.hwnd or not win32gui.IsWindow(self.hwnd) or self._user_dragging or self._in_transition:
            return
        try:
            if win32gui.IsIconic(self.hwnd):
                return
            # 1. Monitor hot-unplug / resolution change recovery (require 3 consecutive checks ~6s so DisplayPort wake never clobbers Monitor 2!):
            hmon_null = win32api.MonitorFromWindow(self.hwnd, getattr(win32con, "MONITOR_DEFAULTTONULL", 0))
            if not hmon_null:
                self._off_monitor_strikes += 1
                if self._off_monitor_strikes >= 3:
                    hmon = win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY)
                    wl, wt, wr, wb = win32api.GetMonitorInfo(hmon)["Work"]
                    max_w = max(360, int((wr - wl) * 0.92))
                    max_h = max(280, int((wb - wt) * 0.92))
                    if self.width > max_w or self.height > max_h:
                        self._resize_window(min(self.width, max_w), min(self.height, max_h), save=False)
                    nx = max(wl + 12, min(wr - self.width - 12, self._cur_x))
                    ny = max(wt + 12, min(wb - self.height - 12, self._cur_y))
                    self._move_window(nx, ny, save=(not self._user_placed))
                    self._off_monitor_strikes = 0
                    self._log_autoblank("monitor_recover", x=nx, y=ny, work=[wl, wt, wr, wb])
            else:
                self._off_monitor_strikes = 0
            # 2. Mixed-DPI monitor move or Windows scale change -> rescale crops, sync width/height & re-apply SetWindowRgn!
            dpi = _get_dpi_for_window(self.hwnd)
            if dpi >= 96 and self._last_dpi >= 96 and dpi != self._last_dpi:
                ratio = dpi / float(self._last_dpi)
                with self._style_lock:
                    self._last_dpi = dpi
                    self._dpr = max(1.0, min(3.0, dpi / 96.0))
                    self._side_crop = max(4, min(36, int(round(self._side_crop * ratio))))
                    self._bot_crop = max(4, min(36, int(round(self._bot_crop * ratio))))
                    self._top_crop = max(16, min(140, int(round(self._top_crop * ratio))))
                try:
                    rl, rt, rr, rb = win32gui.GetWindowRect(self.hwnd)
                    if (rr - rl) >= 200 and (rb - rt) >= 160:
                        self.width = int(rr - rl)
                        self.height = int(rb - rt)
                except Exception:
                    pass
                self._style_dirty = False
                self._apply_window_style()
            elif dpi >= 96 and self._last_dpi <= 0:
                self._last_dpi = dpi
            else:
                self._flush_dirty_style()
        except Exception:
            pass

    def _visibility_watchdog_loop(self) -> None:
        """Auto-hide IdleCrews immediately on Alt+Tab to non-AI apps or Win+D Show Desktop,
        stay visible on taskbar/tray menus, recover from monitor unplug/DPI change,
        AND self-heal if Chromium/Win11 drops TOPMOST or buries the overlay."""
        own_pid = os.getpid()
        tick_n = 0
        hwnd_missing_since = 0.0
        while not self._stop_ev.wait(0.22):
            try:
                tick_n += 1
                self._check_stale_user_drag()
                # If user closed Edge directly (Alt+F4 / taskbar close), exit Python + tray cleanly (zero zombie!)
                if self.proc is not None and self.proc.poll() is not None:
                    # Also verify no handed-off .overlay_profile Edge window/process is still alive before quitting!
                    if not (self.hwnd and win32gui.IsWindow(self.hwnd)) and not self._any_overlay_profile_edge_alive():
                        self._quit(self._tray)
                        return
                if not self.hwnd or not win32gui.IsWindow(self.hwnd):
                    rebound = None
                    if (self.proc is not None and self.proc.poll() is None) or self._any_overlay_profile_edge_alive():
                        rebound = self._find_overlay_hwnd(timeout_sec=0.5)
                        if rebound:
                            self.hwnd = rebound
                            hwnd_missing_since = 0.0
                            rebound_dpi = _get_dpi_for_window(rebound)
                            if rebound_dpi >= 96:
                                self._last_dpi = rebound_dpi
                            self._apply_window_style(reassert_show=True)
                    if not rebound:
                        now_m = time.monotonic()
                        if hwnd_missing_since <= 0.0:
                            hwnd_missing_since = now_m
                        elif (now_m - hwnd_missing_since) >= 6.0:
                            # Browser window closed while only a lingering crashpad/utility process stayed open -> quit cleanly!
                            self._quit(self._tray)
                            return
                    continue
                hwnd_missing_since = 0.0
                # Pause visibility/monitor checks cleanly while Windows Lock Screen (Win+L) or UAC Secure Desktop is active
                if not _is_input_desktop_accessible():
                    self._desktop_was_locked = True
                    continue
                if self._desktop_was_locked:
                    self._desktop_was_locked = False
                    if self._is_visible and not self._in_transition:
                        self._apply_window_style(reassert_show=True)
                is_fs_active = _is_fullscreen_app_active()
                if tick_n % 9 == 0 and not is_fs_active:
                    self._ensure_on_visible_monitor_and_dpi()
                if tick_n % 10 == 0 and self.auto_launch_with_antigravity:
                    self._reconcile_auto_launch_hook(notify=True)
                if not self.only_on_ai_apps or (self._bound_at_mono > 0.0 and (time.monotonic() - self._bound_at_mono) < 4.5):
                    if is_fs_active:
                        continue
                    # Respect user Win+M (desktop minimized): don't force-restore while Desktop shell or NULL fg is active!
                    if win32gui.IsIconic(self.hwnd):
                        fg_chk = 0
                        try:
                            fg_chk = win32gui.GetForegroundWindow()
                            cls_chk = win32gui.GetClassName(fg_chk) if fg_chk else ""
                        except Exception:
                            cls_chk = ""
                        if (not fg_chk) or cls_chk in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                            continue
                    self._set_visible(True)
                    if not self._in_transition:
                        with self._style_lock:
                            anom = self._check_overlay_visibility_anomaly(0, check_fg_z=False)
                        if anom:
                            self._heal_visibility_anomaly(anom, fg_hwnd=0)
                        else:
                            self._vis_heal_strikes = 0
                            self._vis_heal_backoff_until = 0.0
                    continue
                fg = win32gui.GetForegroundWindow()
                if not fg:
                    # If D3D fullscreen / Presentation Mode is active with NULL/non-AI fg, hide cleanly!
                    if is_fs_active:
                        self._set_visible(False)
                    continue
                if is_fs_active:
                    # Only-on-AI-Apps MUST hide over D3D exclusive fullscreen games & Presentation Mode unless fg is an AI host!
                    if not is_ai_host_window(fg, host_titles=self.host_titles, host_exes=DEFAULT_HOST_EXES):
                        self._vis_heal_strikes = 0
                        self._vis_heal_backoff_until = 0.0
                        self._set_visible(False)
                    continue
                is_own_overlay = fg == self.hwnd
                if not is_own_overlay:
                    try:
                        owner = win32gui.GetWindow(fg, win32con.GW_OWNER)
                        root_owner = win32gui.GetAncestor(fg, getattr(win32con, "GA_ROOTOWNER", 3))
                        is_own_overlay = (owner == self.hwnd or root_owner == self.hwnd)
                    except Exception:
                        pass
                fg_is_ai_host = False
                if is_own_overlay:
                    # User is interacting with our overlay (or Edge-owned prompt dialog) -> stay visible while AI host is visible
                    should_show = has_any_visible_ai_host(host_titles=self.host_titles, host_exes=DEFAULT_HOST_EXES)
                elif get_hwnd_pid(fg) == own_pid or is_tray_or_menu_window(fg):
                    # Taskbar / mini-tray (^ overflow) / IdleCrews tray menu -> keep current state
                    # (never hides while user is viewing AI apps, never pops up over Chrome if already hidden!)
                    should_show = self._is_visible and has_any_visible_ai_host(
                        host_titles=self.host_titles, host_exes=DEFAULT_HOST_EXES
                    )
                else:
                    fg_is_ai_host = is_ai_host_window(fg, host_titles=self.host_titles, host_exes=DEFAULT_HOST_EXES)
                    should_show = fg_is_ai_host
                if should_show and self._is_visible and not self._in_transition:
                    with self._style_lock:
                        anom = self._check_overlay_visibility_anomaly(fg, check_fg_z=fg_is_ai_host)
                    if anom:
                        self._heal_visibility_anomaly(anom, fg_hwnd=fg)
                    else:
                        self._vis_heal_strikes = 0
                        self._vis_heal_backoff_until = 0.0
                else:
                    self._vis_heal_strikes = 0
                    self._vis_heal_backoff_until = 0.0
                    self._set_visible(should_show)
            except Exception:
                pass

    def _toggle_only_ai_apps(self, _icon=None, _item=None) -> None:
        self.only_on_ai_apps = not self.only_on_ai_apps
        self._bump_rev()
        self._save_config()
        if not self.only_on_ai_apps:
            self._set_visible(True)

    def _toggle_dodge_cursor(self, _icon=None, _item=None) -> None:
        self.dodge_cursor = not self.dodge_cursor
        if self.dodge_cursor:
            self._last_dodge_at = max(self._last_dodge_at, time.time() + 0.35)
        self._bump_rev()
        self._save_config()

    def _toggle_auto_launch(self, _icon=None, _item=None) -> None:
        changed = False
        reconciled_drop = False
        with _HOOK_LOCK:
            if self.auto_launch_with_antigravity and probe_antigravity_hook_installed() is False:
                self.auto_launch_with_antigravity = False
                reconciled_drop = True
            want = not self.auto_launch_with_antigravity
            hook_ok = False
            try:
                from idlecrews.sync_titles import set_antigravity_hook

                hook_ok = bool(set_antigravity_hook(want))
            except Exception:
                hook_ok = False
            if hook_ok:
                self.auto_launch_with_antigravity = want
                changed = True
        if changed:
            self._bump_rev()
            self._save_config()
            self.sync_tray_menu()
        elif reconciled_drop:
            self._bump_rev()
            self.sync_tray_menu()

    def _pick_dodge_corner(self, mx: int, my: int) -> Optional[Tuple[int, int, Tuple[int, int, int, int], int]]:
        """Pick the cleanest safe dodge spot: ALWAYS escapes cursor first, minimizes UI clutter, and avoids rigid A<->B!"""
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return None
        try:
            hmon = win32api.MonitorFromWindow(self.hwnd, win32con.MONITOR_DEFAULTTONEAREST)
            wl, wt, wr, wb = win32api.GetMonitorInfo(hmon)["Work"]
        except Exception:
            wl, wt = 0, 0
            wr, wb = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1) - 48

        try:
            l, t, r, b = win32gui.GetWindowRect(self.hwnd)
        except Exception:
            return None

        spot = find_best_dodge_spot(
            work_rect=(wl, wt, wr, wb),
            cur_rect=(l, t, r, b),
            mouse_pos=(mx, my),
            side_crop=self._side_crop,
            top_crop=self._top_crop,
            bot_crop=self._bot_crop,
            allow_screen_scan=self.consented,
            recent_spots=list(self._recent_dodge_spots),
        )
        if spot is None:
            return None
        return (spot.wx, spot.wy, (wl, wt, wr, wb), int(spot.tier))

    def _emit_bounce_fx(self, kind: str, vx: float, vy: float, amp: float = 1.0) -> None:
        """Broadcast a lightweight bounce impact pulse (buffered last 4 events so 80ms polling never drops impacts!)."""
        seq = int(self._bounce_fx.get("seq", 0)) + 1
        ev = {
            "seq": seq,
            "kind": kind,
            "vx": round(float(vx), 1),
            "vy": round(float(vy), 1),
            "amp": round(max(0.15, min(1.3, float(amp))), 3),
        }
        self._bounce_fx = ev
        self._bounce_events = (self._bounce_events + [ev])[-4:]

    def _set_window_alpha(self, alpha: int) -> None:
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return
        a = max(0, min(255, int(alpha)))
        try:
            if self.chroma_transparent:
                win32gui.SetLayeredWindowAttributes(
                    self.hwnd,
                    win32api.RGB(1, 2, 3),
                    a,
                    win32con.LWA_COLORKEY | win32con.LWA_ALPHA,
                )
            else:
                win32gui.SetLayeredWindowAttributes(self.hwnd, 0, a, win32con.LWA_ALPHA)
        except Exception:
            pass

    def _portal_window_to(
        self,
        tx: int,
        ty: int,
        new_w: Optional[int] = None,
        new_h: Optional[int] = None,
    ) -> bool:
        """Ghost-Fade Portal for long cross-screen moves or size changes (ZERO 5,000 px/s smear, ZERO snap-resize pop!).

        1. Smoothly fades opacity 245 -> 0 over 180ms
        2. Atomically moves & resizes + reapplies frameless region while 100% invisible (0ms visual flash!)
        3. Smoothly fades opacity 0 -> 245 over 260ms at the clean destination anchor!
        """
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return False
        if not self._motion_lock.acquire(blocking=False):
            return False
        full_alpha = 245 if self.chroma_transparent else 232
        self._in_transition = True
        timer_boosted = False
        try:
            if ctypes.windll.winmm.timeBeginPeriod(1) == 0:
                timer_boosted = True
        except Exception:
            pass

        try:
            # Phase 1: Soft fade-out (180ms, zero-jerk smootherstep)
            t0 = time.perf_counter()
            fade_out_dur = 0.18
            while True:
                if self._stop_ev.is_set() or self._user_dragging:
                    return False
                u = min(1.0, max(0.0, (time.perf_counter() - t0) / fade_out_dur))
                s = u * u * u * (u * (u * 6.0 - 15.0) + 10.0)
                self._set_window_alpha(int(round(full_alpha * (1.0 - s))))
                if u >= 1.0:
                    break
                time.sleep(0.013)

            if self._stop_ev.is_set() or self._user_dragging:
                return False

            # Phase 2: Atomic invisible move (+ optional resize clamped to DESTINATION monitor work area & DPI!)
            dest_dpi = self._last_dpi
            if new_w is not None and new_h is not None:
                dest_dpr = self._live_dpr()
                work_rect_dest = None
                try:
                    dest_cx = int(tx) + max(1, int(new_w) // 2)
                    dest_cy = int(ty) + max(1, int(new_h) // 2)
                    hmon = win32api.MonitorFromPoint((dest_cx, dest_cy), win32con.MONITOR_DEFAULTTONEAREST)
                    work_rect_dest = win32api.GetMonitorInfo(hmon)["Work"]
                    shcore = ctypes.windll.shcore
                    dx_u = ctypes.c_uint(96)
                    dy_u = ctypes.c_uint(96)
                    if shcore.GetDpiForMonitor(ctypes.c_void_p(int(hmon)), 0, ctypes.byref(dx_u), ctypes.byref(dy_u)) == 0 and dx_u.value >= 96:
                        dest_dpi = int(dx_u.value)
                        dest_dpr = max(1.0, min(3.0, dx_u.value / 96.0))
                except Exception:
                    pass
                if dest_dpi >= 96 and self._last_dpi >= 96 and dest_dpi != self._last_dpi:
                    ratio = dest_dpi / float(self._last_dpi)
                    with self._style_lock:
                        self._last_dpi = dest_dpi
                        self._dpr = dest_dpr
                        self._side_crop = max(4, min(36, int(round(self._side_crop * ratio))))
                        self._bot_crop = max(4, min(36, int(round(self._bot_crop * ratio))))
                        self._top_crop = max(16, min(140, int(round(self._top_crop * ratio))))
                max_w = int(round(1360 * min(1.5, dest_dpr)))
                max_h = int(round(1100 * min(1.5, dest_dpr)))
                min_w = max(360, int(round(360 * dest_dpr)))
                min_h = max(280, int(round(280 * dest_dpr)))
                if work_rect_dest is not None:
                    wl, wt, wr, wb = work_rect_dest
                    min_w = min(min_w, max(240, int((wr - wl) * 0.92)))
                    min_h = min(min_h, max(200, int((wb - wt) * 0.92)))
                    max_w = min(max_w, max(min_w, int((wr - wl) * 0.92)))
                    max_h = min(max_h, max(min_h, int((wb - wt) * 0.92)))
                self.width = max(min_w, min(max_w, int(new_w)))
                self.height = max(min_h, min(max_h, int(new_h)))
                clamped_tx, clamped_ty = int(tx), int(ty)
                if work_rect_dest is not None:
                    wl, wt, wr, wb = work_rect_dest
                    min_x = wl - self._side_crop
                    max_x = max(min_x, wr - self.width + self._side_crop)
                    min_y = wt - self._top_crop
                    max_y = max(min_y, wb - self.height + self._bot_crop)
                    clamped_tx = max(min_x, min(max_x, clamped_tx))
                    clamped_ty = max(min_y, min(max_y, clamped_ty))
                self._cur_x, self._cur_y = clamped_tx, clamped_ty
                win32gui.SetWindowPos(
                    self.hwnd,
                    win32con.HWND_TOPMOST,
                    self._cur_x,
                    self._cur_y,
                    self.width,
                    self.height,
                    win32con.SWP_NOACTIVATE,
                )
                rgn = None
                try:
                    l, t, r, b = win32gui.GetWindowRect(self.hwnd)
                    ww, wh = max(120, r - l), max(120, b - t)
                    self.width, self.height = int(ww), int(wh)
                    rgn = win32gui.CreateRoundRectRgn(
                        self._side_crop,
                        self._top_crop,
                        max(self._side_crop + 80, ww - self._side_crop),
                        max(self._top_crop + 80, wh - self._bot_crop),
                        34,
                        34,
                    )
                    win32gui.SetWindowRgn(self.hwnd, rgn, True)
                    rgn = None
                except Exception:
                    if rgn is not None:
                        try:
                            win32gui.DeleteObject(rgn)
                        except Exception:
                            pass
                # Brief invisible settle so Edge finishes reallocating canvas before fading back in!
                time.sleep(0.045)
            else:
                self._move_window(tx, ty, save=False)
                try:
                    cur_dpi = _get_dpi_for_window(self.hwnd)
                    if cur_dpi >= 96 and self._last_dpi >= 96 and cur_dpi != self._last_dpi:
                        ratio = cur_dpi / float(self._last_dpi)
                        with self._style_lock:
                            self._last_dpi = cur_dpi
                            self._dpr = max(1.0, min(3.0, cur_dpi / 96.0))
                            self._side_crop = max(4, min(36, int(round(self._side_crop * ratio))))
                            self._bot_crop = max(4, min(36, int(round(self._bot_crop * ratio))))
                            self._top_crop = max(16, min(140, int(round(self._top_crop * ratio))))
                        rl, rt, rr, rb = win32gui.GetWindowRect(self.hwnd)
                        if (rr - rl) >= 200 and (rb - rt) >= 160:
                            self.width, self.height = int(rr - rl), int(rb - rt)
                        rgn_dpi = None
                        try:
                            rgn_dpi = win32gui.CreateRoundRectRgn(
                                self._side_crop,
                                self._top_crop,
                                max(self._side_crop + 80, self.width - self._side_crop),
                                max(self._top_crop + 80, self.height - self._bot_crop),
                                34,
                                34,
                            )
                            win32gui.SetWindowRgn(self.hwnd, rgn_dpi, True)
                            rgn_dpi = None
                        except Exception:
                            if rgn_dpi is not None:
                                try:
                                    win32gui.DeleteObject(rgn_dpi)
                                except Exception:
                                    pass
                except Exception:
                    pass
                time.sleep(0.018)

            self._save_config()

            # Phase 3: Calm fade-in at destination (260ms, zero-jerk smootherstep)
            t1 = time.perf_counter()
            fade_in_dur = 0.26
            while True:
                if self._stop_ev.is_set() or self._user_dragging:
                    return False
                u = min(1.0, max(0.0, (time.perf_counter() - t1) / fade_in_dur))
                s = u * u * u * (u * (u * 6.0 - 15.0) + 10.0)
                self._set_window_alpha(int(round(full_alpha * s)))
                if u >= 1.0:
                    return True
                time.sleep(0.013)
        except Exception:
            return False
        finally:
            self._set_window_alpha(full_alpha)
            self._in_transition = False
            self._motion_lock.release()
            if timer_boosted:
                try:
                    ctypes.windll.winmm.timeEndPeriod(1)
                except Exception:
                    pass
            self._flush_dirty_style()

    def _transition_window_to(
        self,
        tx: int,
        ty: int,
        new_w: Optional[int] = None,
        new_h: Optional[int] = None,
        require_dodge: bool = False,
        playful: bool = False,
    ) -> bool:
        """Choose calmest motion choreography:
        - Short local nudges (<= 380px, no resize): zero-jerk quintic smootherstep glide!
        - Long cross-screen moves (> 380px) or resizes: Ghost-Fade Portal (0 smear, 0 snap-resize pop!)
        """
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return False
        try:
            sx, sy, sr, sb = win32gui.GetWindowRect(self.hwnd)
        except Exception:
            return False
        dist = math.hypot(float(tx - sx), float(ty - sy))
        size_changed = (
            new_w is not None
            and new_h is not None
            and (abs(int(new_w) - (sr - sx)) > 8 or abs(int(new_h) - (sb - sy)) > 8)
        )
        if playful or (dist <= 380.0 and not size_changed):
            if self._glide_window_to(tx, ty, require_dodge=require_dodge, playful=playful):
                self._move_window(tx, ty, save=True)
                return True
            return False
        return self._portal_window_to(tx, ty, new_w=new_w, new_h=new_h)

    def _glide_window_to(
        self,
        tx: int,
        ty: int,
        duration: Optional[float] = None,
        require_dodge: bool = True,
        playful: bool = False,
    ) -> bool:
        """Silky 60+ fps wall-clock perf_counter glide via SWP_NOACTIVATE (zero focus steal!).

        For Auto-Blank nudges (`playful=False`), uses pure quintic smootherstep (`6u^5 - 15u^4 + 10u^3`,
        `e'(0)=0, e''(0)=0`) over 0.48–0.62s so there is ZERO frame-1 peripheral startle kick!
        """
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return False
        try:
            sx, sy, _, _ = win32gui.GetWindowRect(self.hwnd)
        except Exception:
            return False
        dx, dy = float(tx - sx), float(ty - sy)
        dist = math.hypot(dx, dy)
        if dist < 4.0:
            return True
        if not self._motion_lock.acquire(blocking=False):
            return False
        if playful:
            base_dur = max(0.24, min(0.38, 0.22 + dist / 6000.0))
        else:
            base_dur = max(0.46, min(0.64, 0.40 + dist / 1800.0))
        dur = float(duration) if duration is not None else base_dur
        arc_px = min(26.0, max(10.0, dist * 0.024)) if playful else 0.0

        self._in_transition = True
        timer_boosted = False
        try:
            if ctypes.windll.winmm.timeBeginPeriod(1) == 0:
                timer_boosted = True
        except Exception:
            pass

        try:
            t0 = time.perf_counter()
            last_x, last_y = sx, sy
            frame_dt = 0.013  # ~75 Hz target for buttery 60fps+ pacing
            next_tick = t0
            while True:
                if self._stop_ev.is_set() or self._user_dragging or (require_dodge and not self.dodge_cursor):
                    return False
                now = time.perf_counter()
                u = min(1.0, max(0.0, (now - t0) / dur))
                smooth = u * u * (3.0 - 2.0 * u)
                if playful:
                    # Soft-launch 1-beat easeOutBack (tiny <=22px settle bounce) + gentle upward hop arc!
                    ui = 0.35 * smooth + 0.65 * u
                    w = ui - 1.0
                    s_back = 1.05
                    e = 1.0 + (s_back + 1.0) * (w ** 3) + s_back * (w ** 2)
                    if e > 1.0 and dist > 0.0:
                        e = 1.0 + min(e - 1.0, 22.0 / dist)
                    arc_y = -arc_px * math.sin(u * math.pi)
                else:
                    # Pure zero-jerk quintic smootherstep (e'(0)=0, e''(0)=0 -> calm coaster drift!)
                    e = u * u * u * (u * (u * 6.0 - 15.0) + 10.0)
                    arc_y = 0.0
                nx = int(round(sx + dx * e))
                ny = int(round(sy + dy * e + arc_y))
                if nx != last_x or ny != last_y or u >= 1.0:
                    self._move_window(nx, ny, save=False)
                    last_x, last_y = nx, ny
                if u >= 1.0:
                    return True
                now2 = time.perf_counter()
                if next_tick < now2:
                    next_tick = now2
                next_tick += frame_dt
                sleep_for = next_tick - now2
                if sleep_for > 0.001:
                    time.sleep(sleep_for)
        finally:
            self._in_transition = False
            self._motion_lock.release()
            if timer_boosted:
                try:
                    ctypes.windll.winmm.timeEndPeriod(1)
                except Exception:
                    pass
            self._flush_dirty_style()

    def _bounce_window_to(
        self,
        tx: int,
        ty: int,
        work_rect: Optional[Tuple[int, int, int, int]] = None,
        require_dodge: bool = True,
    ) -> bool:
        """True 2D bouncy-ball physics glide (~75 Hz wall-clock perf_counter, zero focus steal!):

        - Headroom-aware parabolic leap + 3–4 crisp rubber-ball bounces (restitution e=0.58)
        - Zero W-shaped fake reflections, zero 2px headroom cliff, safe on tiny/oversized screens (1100x860 @ 1366x768)
        - Exact floor/ceiling contact kiss frame at every bounce transition (sharp V-cusp, zero flat contact shelf!)
        - Smooth C1 launch + Newton 1st-law constant air horizontal speed + Hold Shift to catch mid-bounce!
        """
        if not self.hwnd or not win32gui.IsWindow(self.hwnd):
            return False
        try:
            sx, sy, sr, sb = win32gui.GetWindowRect(self.hwnd)
        except Exception:
            return False
        win_w = max(120, sr - sx)
        win_h = max(120, sb - sy)

        if work_rect is None:
            try:
                hmon = win32api.MonitorFromWindow(self.hwnd, win32con.MONITOR_DEFAULTTONEAREST)
                wl, wt, wr, wb = win32api.GetMonitorInfo(hmon)["Work"]
            except Exception:
                wl, wt = 0, 0
                wr, wb = win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1) - 48
        else:
            wl, wt, wr, wb = work_rect

        # Keep the entire visible canvas strictly inside the current monitor's work area on every bounce frame
        # (matches blank_finder._generate_dodge_candidates(): zero bleed into adjacent monitors or Taskbar!).
        inset_x = 0
        inset_y = 0
        min_x = wl - self._side_crop - inset_x
        max_x = max(min_x, wr - win_w + self._side_crop + inset_x)
        min_y = wt - self._top_crop - inset_y
        max_y = max(min_y, wb - win_h + self._bot_crop + inset_y)

        tx = max(min_x, min(max_x, int(tx)))
        ty = max(min_y, min(max_y, int(ty)))
        dx, dy = float(tx - sx), float(ty - sy)
        dist = math.hypot(dx, dy)
        if dist < 4.0:
            return True
        if not self._motion_lock.acquire(blocking=False):
            return False

        # Proportional duration & hop schedule for short (200px) vs full-screen (1400px) dodges (zero pogo-stick!)
        dur = max(0.46, min(0.96, 0.44 + dist / 2400.0))
        if dist < 320.0:
            hops = (
                (0.000, 0.560, 1.00, 1.000),
                (0.560, 0.840, 0.40, 0.540),
                (0.840, 1.000, 0.14, 0.280),
            )
        else:
            hops = (
                (0.000, 0.474, 1.00, 1.000),
                (0.474, 0.749, 0.42, 0.560),
                (0.749, 0.908, 0.17, 0.314),
                (0.908, 1.000, 0.06, 0.175),
            )
        n_hops = len(hops)
        total_x_int = sum((u1 - u0) * spd for u0, u1, _, spd in hops)
        x_cum = [0.0]
        for u0, u1, _, spd in hops:
            x_cum.append(x_cum[-1] + ((u1 - u0) * spd) / total_x_int)

        # Headroom-aware bounce direction & strictly bounded height (NEVER penetrates min_y/max_y -> ZERO W-reflection!)
        vert_span = max(0.0, float(max_y - min_y))
        headroom_up = max(0.0, float(min(sy, ty) - min_y))
        headroom_dn = max(0.0, float(max_y - max(sy, ty)))
        # Prefer natural upward arc when there's solid headroom; rebound downward off top rail when near top!
        if headroom_up >= 95.0 or (headroom_up >= headroom_dn and headroom_up >= 24.0):
            bounce_dir = -1.0
            dir_headroom = headroom_up
        else:
            bounce_dir = 1.0
            dir_headroom = headroom_dn

        h1_want = max(48.0, min(260.0, dist * 0.23))
        if vert_span < 40.0:
            h1 = min(h1_want, dir_headroom * 0.85, vert_span * 0.42)
        else:
            h1 = min(h1_want, dir_headroom * 0.88)
        fx_scale = min(1.0, h1 / 80.0) if h1 >= 12.0 else 0.0

        self._in_transition = True
        timer_boosted = False
        try:
            if ctypes.windll.winmm.timeBeginPeriod(1) == 0:
                timer_boosted = True
        except Exception:
            pass

        if fx_scale > 0.0:
            self._emit_bounce_fx("launch", dx / dur, bounce_dir * 420.0, max(0.35, fx_scale))
        moved_any = False
        try:
            t0 = time.perf_counter()
            last_x, last_y = sx, sy
            last_hop_idx = 0
            frame_dt = 0.013  # ~75 Hz target
            next_tick = t0
            while True:
                shift_held = False
                if require_dodge:
                    try:
                        shift_held = bool(win32api.GetAsyncKeyState(win32con.VK_SHIFT) & 0x8000)
                    except Exception:
                        shift_held = False
                if (
                    self._stop_ev.is_set()
                    or self._user_dragging
                    or self._menu_open
                    or shift_held
                    or (require_dodge and not self.dodge_cursor)
                ):
                    if moved_any and not self._stop_ev.is_set() and not self._user_dragging:
                        self._save_config()
                    return False
                now = time.perf_counter()
                u = min(1.0, max(0.0, (now - t0) / dur))

                hop_idx = n_hops - 1
                for idx_h, (u0, u1, _, _) in enumerate(hops):
                    if u < u1 or idx_h == n_hops - 1:
                        hop_idx = idx_h
                        break
                u0, u1, h_ratio, _ = hops[hop_idx]
                s = min(1.0, max(0.0, (u - u0) / max(1e-6, u1 - u0)))

                # On bounce impact transition: emit ONE exact floor/ceiling contact kiss frame (sharp V-cusp!)
                kiss_contact = False
                if hop_idx > last_hop_idx:
                    kiss_contact = True
                    if fx_scale > 0.0:
                        imp_kind = "ceil" if bounce_dir > 0.0 else "floor"
                        imp_amp = (1.0, 0.65, 0.36)[min(2, hop_idx - 1)] * fx_scale
                        self._emit_bounce_fx(imp_kind, (dx / dur) * hops[hop_idx][3], 0.0, max(0.22, imp_amp))
                    last_hop_idx = hop_idx

                # Horizontal coordinate: C1-smooth gentle soft-start on first 5% + exact constant air speed per hop!
                if hop_idx == 0 and u < 0.055:
                    # Smoothstep velocity ramp matching slope smoothly into hop 0!
                    z = u / 0.055
                    u_eff = 0.055 * (z * z * (1.5 - 0.5 * z))
                    s_x = u_eff / max(1e-6, u1)
                    x_frac = x_cum[0] + (x_cum[1] - x_cum[0]) * s_x
                elif kiss_contact:
                    x_frac = x_cum[hop_idx]
                else:
                    x_frac = x_cum[hop_idx] + (x_cum[hop_idx + 1] - x_cum[hop_idx]) * s
                x_final = sx + dx * x_frac

                # Vertical coordinate: clean strictly-in-bounds parabola (`4*s*(1-s)`), kissing exact `ty` on bounce!
                if kiss_contact:
                    y_final = float(ty)
                elif hop_idx == 0:
                    y_base = sy + dy * (1.0 - (1.0 - s) * (1.0 - s))
                    y_final = y_base + bounce_dir * h1 * 4.0 * s * (1.0 - s)
                else:
                    y_final = float(ty) + bounce_dir * (h1 * h_ratio) * 4.0 * s * (1.0 - s)

                nx = tx if u >= 1.0 else int(round(max(min_x, min(max_x, x_final))))
                ny = ty if u >= 1.0 else int(round(max(min_y, min(max_y, y_final))))
                if nx != last_x or ny != last_y or u >= 1.0:
                    self._move_window(nx, ny, save=False)
                    last_x, last_y = nx, ny
                    moved_any = True
                if u >= 1.0:
                    self._move_window(tx, ty, save=(not require_dodge))
                    return True
                now2 = time.perf_counter()
                if next_tick < now2:
                    next_tick = now2
                next_tick += frame_dt
                sleep_for = next_tick - now2
                if sleep_for > 0.001:
                    time.sleep(sleep_for)
        finally:
            self._in_transition = False
            self._motion_lock.release()
            if timer_boosted:
                try:
                    ctypes.windll.winmm.timeEndPeriod(1)
                except Exception:
                    pass
            self._flush_dirty_style()

    def _dodge_cursor_loop(self) -> None:
        """Playfully bounces IdleCrews like a lively rubber mochi ball away from cursor (Hold Shift to catch!)."""
        dwell_started = 0.0
        last_tier2_mouse: Optional[Tuple[int, int]] = None
        while not self._stop_ev.is_set():
            try:
                if not (self.dodge_cursor and self._is_visible and self.hwnd and win32gui.IsWindow(self.hwnd)):
                    dwell_started = 0.0
                    last_tier2_mouse = None
                    self._stop_ev.wait(0.45)
                    continue
                if not _is_input_desktop_accessible() or _is_fullscreen_app_active():
                    dwell_started = 0.0
                    self._stop_ev.wait(0.50)
                    continue
                if self._user_dragging or self._menu_open or self._in_transition or (time.time() - self._last_dodge_at) < 0.45:
                    dwell_started = 0.0
                    self._stop_ev.wait(0.06)
                    continue
                # Hold Shift anytime to freeze & interact/hover without dodging!
                if win32api.GetAsyncKeyState(win32con.VK_SHIFT) & 0x8000:
                    dwell_started = 0.0
                    self._stop_ev.wait(0.08)
                    continue
                mx, my = win32api.GetCursorPos()
                if last_tier2_mouse is not None and math.hypot(mx - last_tier2_mouse[0], my - last_tier2_mouse[1]) < 36.0:
                    # Previous dodge could not escape cursor (Tier 2 tight screen/huge overlay) -> wait for user to move mouse!
                    dwell_started = 0.0
                    self._stop_ev.wait(0.10)
                    continue
                l, t, r, b = self._visible_rect()
                vw = max(120, r - l)
                vh = max(120, b - t)
                dcx = (l + r) * 0.5
                dcy = t + vh * 0.52
                disk_w, disk_h = stage_disk_size(vw, vh)
                drx = max(60.0, disk_w * 0.48)
                dry = max(60.0, disk_h * 0.48)
                inside_disk = (((mx - dcx) / drx) ** 2 + ((my - dcy) / dry) ** 2) <= 1.0
                if inside_disk:
                    now = time.time()
                    if dwell_started <= 0.0:
                        dwell_started = now
                    elif (now - dwell_started) >= 0.11:
                        dwell_started = 0.0
                        cur_x, cur_y = self._cur_x, self._cur_y
                        dest = self._pick_dodge_corner(mx, my)
                        if dest is not None:
                            tx, ty, work_rect, tier = dest
                            if tier >= 2:
                                # Check if Tier-2 candidate actually moves meaningfully further from cursor; never ping-pong!
                                cur_dist = math.hypot(dcx - mx, dcy - my)
                                new_dcx = tx + self.width * 0.5
                                new_dcy = ty + self._top_crop + vh * 0.52
                                new_dist = math.hypot(new_dcx - mx, new_dcy - my)
                                last_tier2_mouse = (int(mx), int(my))
                                if new_dist <= cur_dist + 24.0:
                                    self._last_dodge_at = time.time()
                                    continue
                            else:
                                last_tier2_mouse = None
                            self._last_dodge_at = time.time()
                            moved_ok = self._bounce_window_to(tx, ty, work_rect=work_rect, require_dodge=True)
                            dist_moved = math.hypot(self._cur_x - cur_x, self._cur_y - cur_y)
                            if moved_ok or dist_moved >= 40.0:
                                self._recent_dodge_spots.append((cur_x, cur_y))
                                if len(self._recent_dodge_spots) > 3:
                                    self._recent_dodge_spots = self._recent_dodge_spots[-3:]
                                self._log_autoblank(
                                    "dodge_cursor_move",
                                    old_pos=[cur_x, cur_y],
                                    new_pos=[self._cur_x, self._cur_y],
                                    dist_px=round(dist_moved, 1),
                                    tier=tier,
                                    completed=moved_ok,
                                )
                            self._reset_baselines()
                            self._last_dodge_at = time.time()
                            self._refresh_surface_luma_async(delay=0.35)
                        else:
                            # No valid dodge destination on a tight screen: back off until cursor moves so ImageGrab doesn't thrash!
                            last_tier2_mouse = (int(mx), int(my))
                            self._last_dodge_at = time.time()
                else:
                    dwell_started = 0.0
                    last_tier2_mouse = None
            except Exception:
                dwell_started = 0.0
            self._stop_ev.wait(0.05)

    def _reset_baselines(self) -> None:
        with self._baseline_lock:
            self._parked_ring_baseline = None
            self._parked_side_baselines = None
            self._baseline_ring_buf = []
            self._baseline_sides_buf = []

    def _capture_settled_baselines(self, ring: Any) -> None:
        """Capture a settled 3-sample median baseline right after landing and FREEZE it!

        Eliminates the one-way downward ratchet bug where a brief 3s scroll gap permanently collapsed
        a static divider's baseline to 0.00 and armed a hair-trigger false `side_invaded`!
        """
        if ring.off_window:
            return
        with self._baseline_lock:
            if len(self._baseline_ring_buf) < 3:
                self._baseline_ring_buf.append(float(ring.median_busy))
                self._baseline_sides_buf.append(ring.side_busy)
                s_ring = sorted(self._baseline_ring_buf)
                self._parked_ring_baseline = s_ring[len(s_ring) // 2]
                med_sides = []
                for i in range(4):
                    vals = sorted(b[i] for b in self._baseline_sides_buf if b[i] >= 0.0)
                    med_sides.append(vals[len(vals) // 2] if vals else -1.0)
                self._parked_side_baselines = (med_sides[0], med_sides[1], med_sides[2], med_sides[3])

    def _auto_blank_loop(self) -> None:
        """Auto-Blank 2.0: Live Intrusion Sensor + Ranked Long-Term Anchors (#1 Home -> #2 -> #3) + Local Nudge + Ghost-Fade Portal.

        - Manual user drags/resizes (`_user_placed=True`) are 100% SACRED (never overridden!).
        - Learns long-term empty regions (Clean-First -> Longevity -> UPPER-First, strictly inside single monitor!).
        - Uses pure LIVE current-frame intrusion sensing + settled 3-sample median baselines (zero 21s EMA ghost strikes,
          zero downward ratchet!).
        - Requires 4 consecutive live ticks (~12s) of real sustained encroachment + exponential backoff (45s -> 90s -> 180s).
        - Escapes calmly: Tier-1 Local Nudge (120–300px smootherstep) -> Tier-2 Clean Anchor (Ghost-Fade Portal,
          dest_cost <= 4.5% & cursor-free) -> Tier-3 Retreat Shrink -> else stay calmly put!
        - Returns calmly to Primary Home #1 ONCE if we temporarily dodged away and Home #1 stayed spotless again!
        """
        while not self._stop_ev.wait(3.0):
            try:
                if not (self.auto_blank and self.consented and self._is_visible and self.hwnd and win32gui.IsWindow(self.hwnd)):
                    continue
                if self._user_dragging or self._menu_open or self.dodge_cursor:
                    continue
                if not _is_input_desktop_accessible() or _is_fullscreen_app_active():
                    continue
                with self._blank_lock:
                    self._auto_blank_tick()
            except Exception:
                pass

    def _auto_blank_tick(self) -> None:
                vis = self._visible_rect()
                sample = self._blank_tracker.sample_live_window(cur_overlay_rect=vis, title_keywords=self.host_titles)
                if sample is None:
                    return
                self._last_blank_sample_at = time.time()
                _, win_title = sample
                ring = self._blank_tracker.last_ring_health

                # Settle static baseline over first 3 samples after landing, then FREEZE (zero downward ratchet!)
                self._capture_settled_baselines(ring)

                now = time.time()
                if (now - self._last_dodge_at) < 12.0:
                    self._blocked_strikes = 0
                    return

                vis_w = max(240, vis[2] - vis[0])
                vis_h = max(200, vis[3] - vis[1])

                # Refresh Ranked Long-Term Anchors (#1 Primary Home -> #2 -> #3) every 3 ticks (~0.4 ms)
                if self._blank_tracker.samples >= 4 and (self._blank_tracker.samples % 3 == 0 or not self._blank_tracker.ranked_anchors):
                    af_ank_dpr = self._target_dpr_for_rect(getattr(self._blank_tracker, "_win_sig", None))
                    af_ank_min_w = max(352, int(round(360 * af_ank_dpr)) - self._side_crop * 2)
                    af_ank_min_h = max(268, int(round(280 * af_ank_dpr)) - self._top_crop - self._bot_crop)
                    self._blank_tracker.update_ranked_anchors(
                        overlay_w=vis_w,
                        overlay_h=vis_h,
                        auto_fit=self.auto_fit_size,
                        target_window=win_title,
                        min_w=af_ank_min_w,
                        min_h=af_ank_min_h,
                    )

                # Manual placement (e.g., user placed on Monitor 2 or tucked corner) is 100% locked!
                if self._user_placed:
                    self._blocked_strikes = 0
                    return

                cursor_pos: Optional[Tuple[int, int]] = None
                try:
                    mx, my = win32api.GetCursorPos()
                    cursor_pos = (int(mx), int(my))
                except Exception:
                    cursor_pos = None

                # Calm Return-to-Home #1: ONLY if we dodged onto a cramped/lower/noisy backup spot AND Primary Home #1
                # stayed spotless for >= 120s (NEVER yank out of an already spotless, comfortable, upper-half refuge!).
                self._recent_reloc_times = [ts for ts in self._recent_reloc_times if (now - ts) <= 300.0]
                n_recent_now = len(self._recent_reloc_times)
                ret_home_cd = max(120.0, 180.0 if n_recent_now >= 2 else 120.0)
                if (
                    self._away_from_home
                    and self._parked_proven
                    and (not ring.off_window)
                    and (now - self._last_relocate_at) >= ret_home_cd
                ):
                    home_spot = self._blank_tracker.pick_home_return_spot(
                        cur_overlay_rect=vis, now=now, cursor_pos=cursor_pos
                    )
                    cur_comfortable_refuge = (
                        vis_w >= 540
                        and vis_h >= 440
                        and ring.median_busy <= 0.04
                        and ring.max_side_busy <= 0.24
                        and (home_spot is None or vis[1] <= home_spot.y + 180)
                    )
                    if home_spot is not None and cur_comfortable_refuge:
                        # Current refuge is already comfortable, spotless & upper-half -> adopt it calmly, zero bounce!
                        self._away_from_home = False
                        dwell_sec = round(max(0.0, now - self._last_relocate_at), 1) if self._last_relocate_at > 0 else 0.0
                        self._log_autoblank(
                            "refuge_adopted",
                            dwell_sec=dwell_sec,
                            vis=list(vis),
                            skipped_home=[home_spot.x, home_spot.y, home_spot.width, home_spot.height],
                            ring_med=round(ring.median_busy, 3),
                            sides=[round(v, 2) for v in ring.side_busy],
                            verdict="good_stay_calm",
                            **self._blank_diag_meta(vis=vis),
                        )
                        home_spot = None
                    if home_spot is not None and (not self.auto_fit_size):
                        # Never return a fixed-preset window to a stale smaller/larger anchor!
                        if abs(home_spot.width - vis_w) > 64 or abs(home_spot.height - vis_h) > 64:
                            home_spot = None
                    if home_spot is not None:
                        old_sides_ret = self._parked_side_baselines
                        new_w = (home_spot.width + self._side_crop * 2) if self.auto_fit_size else None
                        new_h = (home_spot.height + self._top_crop + self._bot_crop) if self.auto_fit_size else None
                        tx = home_spot.x - self._side_crop
                        ty = home_spot.y - self._top_crop
                        if self._transition_window_to(tx, ty, new_w=new_w, new_h=new_h, require_dodge=False):
                            self._blank_tracker.record_move(vis, now)
                            dwell_sec = round(max(0.0, now - self._last_relocate_at), 1) if self._last_relocate_at > 0 else 0.0
                            move_dist = round(
                                math.hypot(
                                    (home_spot.x + home_spot.width * 0.5) - ((vis[0] + vis[2]) * 0.5),
                                    (home_spot.y + home_spot.height * 0.5) - ((vis[1] + vis[3]) * 0.5),
                                ),
                                1,
                            )
                            self._parked_luma = home_spot.mean_luma
                            self._reset_baselines()
                            self._parked_proven = True
                            self._away_from_home = False
                            now_ret = time.time()
                            self._last_relocate_at = now_ret
                            self._last_heartbeat_log_at = now_ret
                            self._recent_reloc_times.append(now_ret)
                            self._log_autoblank(
                                "return_home",
                                auto_fit=self.auto_fit_size,
                                samples=self._blank_tracker.samples,
                                dwell_sec=dwell_sec,
                                move_dist_px=move_dist,
                                cursor_pos=list(cursor_pos) if cursor_pos else None,
                                old_vis=list(vis),
                                new_spot=[home_spot.x, home_spot.y, home_spot.width, home_spot.height],
                                dest_cost=home_spot.std_dev,
                                **self._size_change_meta(vis_w, vis_h, home_spot.width if self.auto_fit_size else vis_w, home_spot.height if self.auto_fit_size else vis_h),
                                **self._eval_prev_verdict("return_home", dwell_sec, old_sides_ret),
                                **self._blank_diag_meta(vis=vis),
                            )
                        self._blocked_strikes = 0
                        return

                # Only take secondary perimeter halo grab when needed (saves CPU when calmly parked!)
                need_perim_check = (
                    (not self._parked_proven and self._blank_tracker.samples >= 5)
                    or ring.median_busy >= 0.14
                    or ring.max_side_busy >= 0.24
                    or ring.change_rate >= 0.06
                    or ring.max_side_chg >= 0.06
                )
                perim_clear = True
                if need_perim_check and not ring.off_window:
                    # Reuse the grayscale capture from sample_live_window() instead of a 2nd full-desktop ImageGrab!
                    cap = getattr(self._blank_tracker, "_last_gray_capture", None)
                    if cap is not None:
                        perim_clear = is_spot_perimeter_clear_in_image(
                            gray_img=cap[0],
                            origin_x=cap[1],
                            origin_y=cap[2],
                            parked_rect=vis,
                            expected_luma=self._parked_luma,
                            halo_px=20,
                        )
                    else:
                        perim_clear = is_parked_spot_still_clear(
                            parked_rect=vis, expected_luma=self._parked_luma, title_keywords=self.host_titles
                        )

                auto_fit_oversized = (
                    self.auto_fit_size
                    and (not self._parked_proven)
                    and (
                        vis_w > 1300
                        or vis_h > 1020
                        or ((vis_w > 900 or vis_h > 680) and (ring.median_busy >= 0.12 or ring.max_side_busy >= 0.28 or not perim_clear))
                    )
                )
                # Only treat Auto-Fit as genuinely cramped when squeezed below comfortable viewing size (< 540x440)!
                # Once >= 540x440 (e.g. 620x540 or 676x676), stay calmly parked instead of chasing giant pockets!
                cramped_autofit = self.auto_fit_size and self._parked_proven and (vis_w < 540 or vis_h < 440)

                needs_move, reason, promote_proven = should_relocate_parked_spot(
                    ring=ring,
                    baseline_busy=self._parked_ring_baseline,
                    parked_proven=self._parked_proven,
                    samples=self._blank_tracker.samples,
                    perim_clear=perim_clear,
                    auto_fit_oversized=auto_fit_oversized,
                    baseline_sides=self._parked_side_baselines,
                    user_placed=self._user_placed,
                    cramped_autofit=cramped_autofit,
                )

                if promote_proven and not self._parked_proven:
                    self._parked_proven = True
                    self._blocked_strikes = 0
                    self._last_heartbeat_log_at = now
                    self._log_autoblank(
                        "locked_in",
                        reason=reason,
                        samples=self._blank_tracker.samples,
                        vis=list(vis),
                        wh=[vis_w, vis_h],
                        cramped=cramped_autofit,
                        perim_clear=perim_clear,
                        ring_med=round(ring.median_busy, 3),
                        ring_chg=round(ring.change_rate, 3),
                        sides=[round(v, 2) for v in ring.side_busy],
                        anchors=len(self._blank_tracker.ranked_anchors),
                        **self._blank_diag_meta(vis=vis),
                    )
                    return

                if not needs_move:
                    self._blocked_strikes = 0
                    self._strike_reason = ""
                    if self._parked_proven and (now - self._last_heartbeat_log_at) >= 120.0:
                        self._last_heartbeat_log_at = now
                        dwell_sec = round(max(0.0, now - self._last_relocate_at), 1) if self._last_relocate_at > 0 else 0.0
                        self._log_autoblank(
                            "calm_heartbeat",
                            samples=self._blank_tracker.samples,
                            dwell_sec=dwell_sec,
                            verdict="good_calm" if dwell_sec >= 120.0 else "ok_settling",
                            vis=list(vis),
                            wh=[vis_w, vis_h],
                            cramped=cramped_autofit,
                            away_home=self._away_from_home,
                            ring_med=round(ring.median_busy, 3),
                            ring_chg=round(ring.change_rate, 3),
                            sides=[round(v, 2) for v in ring.side_busy],
                            **self._blank_diag_meta(vis=vis),
                        )
                    return

                # Never let low-priority `upgrade_spotless` strikes spill into a 1-frame invasion blip!
                reason_cat = "upgrade" if reason == "upgrade_spotless" else ("off" if reason == "off_window" else "invade")
                if reason_cat != self._strike_reason:
                    self._blocked_strikes = 0
                    self._strike_reason = reason_cat

                # Responsive first-dodge (18s / 3 live strikes = ~9s sustained cover!) + exponential anti-ping-pong backoff!
                # 0 recent moves -> 18s | 1 -> 45s | 2 -> 90s | 3+ -> 180s (resets after 5 min calm!)
                self._recent_reloc_times = [ts for ts in self._recent_reloc_times if (now - ts) <= 300.0]
                n_recent = len(self._recent_reloc_times)
                backoff_cd = 18.0 if n_recent == 0 else (45.0 if n_recent == 1 else (90.0 if n_recent == 2 else 180.0))

                if reason == "off_window":
                    cooldown = 0.0
                    req_strikes = 2
                elif reason in ("side_invaded", "encroached_locked"):
                    cooldown = backoff_cd
                    req_strikes = 3  # 3 consecutive LIVE ticks (~9s sustained cover -> 0 tooltip false triggers, responsive escape!)
                elif reason == "upgrade_spotless":
                    cooldown = max(90.0, backoff_cd)
                    req_strikes = 3
                else:
                    cooldown = 12.0
                    req_strikes = 2

                if (now - self._last_relocate_at) < cooldown:
                    self._blocked_strikes = 0
                    return

                self._blocked_strikes += 1
                if self._blocked_strikes >= req_strikes and self._blank_tracker.samples >= 4:
                    is_upgrade = (reason == "upgrade_spotless")
                    dirty_sides = sum(1 for v in ring.side_busy if v >= 0.24)
                    size_only_upgrade = (
                        is_upgrade
                        and cramped_autofit
                        and ring.median_busy < 0.14
                        and not (dirty_sides >= 2 and ring.mean_busy >= 0.16)
                        and not ((not perim_clear) and ring.mean_busy >= 0.14)
                    )
                    cur_pressure = ring.effective_pressure
                    spot = None
                    move_kind = "portal"
                    trace: Dict[str, str] = {"t1_nudge": "skip", "t2_pocket": "skip", "t3_shrink": "skip"}

                    # Tier 1: Calm Local Directional Nudge (120–300px) BEFORE ever jumping across the screen!
                    if reason == "side_invaded" and not ring.off_window:
                        spot = self._blank_tracker.pick_local_nudge(
                            cur_overlay_rect=vis,
                            ring=ring,
                            cursor_pos=cursor_pos,
                            target_window=win_title,
                        )
                        if spot is not None:
                            move_kind = "local_nudge"
                            trace["t1_nudge"] = "picked"
                        else:
                            trace["t1_nudge"] = "none"

                    # Tier 2: Full Clean Anchor Search (strict dest_cost <= 4.5%, UPPER-First, cursor-free!)
                    if spot is None:
                        if self.auto_fit_size:
                            af_dpr = self._target_dpr_for_rect(getattr(self._blank_tracker, "_win_sig", None))
                            af_min_w = max(352, int(round(360 * af_dpr)) - self._side_crop * 2)
                            af_min_h = max(268, int(round(280 * af_dpr)) - self._top_crop - self._bot_crop)
                            spot = self._blank_tracker.pick_best_persistent_pocket(
                                cur_overlay_rect=vis,
                                cur_ring_busy=cur_pressure,
                                min_w=af_min_w,
                                min_h=af_min_h,
                                now=now,
                                min_samples=8 if is_upgrade else 4,
                                force_move=ring.off_window,
                                allow_overlap_current=auto_fit_oversized,
                                allow_inplace_grow=size_only_upgrade,
                                parked_proven=self._parked_proven,
                                require_spotless=is_upgrade,
                                min_area_gain=1.45 if size_only_upgrade else 1.0,
                                cursor_pos=cursor_pos,
                                target_window=win_title,
                            )
                            trace["t2_pocket"] = "picked" if spot is not None else "none"
                            if spot is None and reason in ("side_invaded", "encroached_locked"):
                                spot = self._blank_tracker.pick_retreat_shrink_spot(
                                    cur_overlay_rect=vis,
                                    ring=ring,
                                    min_w=max(380, af_min_w),
                                    min_h=max(300, af_min_h),
                                    cursor_pos=cursor_pos,
                                    target_window=win_title,
                                )
                                if spot is not None:
                                    move_kind = "retreat_shrink"
                                    trace["t3_shrink"] = "picked"
                                else:
                                    trace["t3_shrink"] = "none"
                        else:
                            spot = self._blank_tracker.pick_persistent_spot(
                                overlay_w=vis_w,
                                overlay_h=vis_h,
                                cur_overlay_rect=vis,
                                cur_ring_busy=cur_pressure,
                                now=now,
                                min_samples=8 if is_upgrade else 4,
                                force_move=ring.off_window,
                                require_spotless=is_upgrade,
                                cursor_pos=cursor_pos,
                                target_window=win_title,
                            )
                            trace["t2_pocket"] = "picked" if spot is not None else "none"

                    if spot is not None:
                        old_base = self._parked_ring_baseline
                        old_sides = self._parked_side_baselines
                        apply_resize = self.auto_fit_size and move_kind != "local_nudge"
                        new_w = (spot.width + self._side_crop * 2) if apply_resize else None
                        new_h = (spot.height + self._top_crop + self._bot_crop) if apply_resize else None
                        tx = spot.x - self._side_crop
                        ty = spot.y - self._top_crop
                        if self._transition_window_to(tx, ty, new_w=new_w, new_h=new_h, require_dodge=False):
                            self._blank_tracker.record_move(vis, now)
                            self._parked_luma = spot.mean_luma
                            self._reset_baselines()
                            self._parked_proven = True
                            self._user_placed = False
                            now_done = time.time()
                            dwell_sec = round(max(0.0, now - self._last_relocate_at), 1) if self._last_relocate_at > 0 else 0.0
                            move_dist = round(
                                math.hypot(
                                    (spot.x + spot.width * 0.5) - ((vis[0] + vis[2]) * 0.5),
                                    (spot.y + spot.height * 0.5) - ((vis[1] + vis[3]) * 0.5),
                                ),
                                1,
                            )
                            dest_vis_w = spot.width if apply_resize else vis_w
                            dest_vis_h = spot.height if apply_resize else vis_h
                            self._last_relocate_at = now_done
                            self._last_heartbeat_log_at = now_done
                            # Count ALL automatic relocations (including upgrade_spotless!) in anti-ping-pong backoff!
                            if reason in ("side_invaded", "encroached_locked", "upgrade_spotless"):
                                self._recent_reloc_times.append(now_done)
                            if reason in ("side_invaded", "encroached_locked"):
                                # If we moved away from Primary Home #1, remember so we can calmly return once it clears!
                                if self._blank_tracker.ranked_anchors:
                                    home = self._blank_tracker.ranked_anchors[0]
                                    if math.hypot((spot.x + spot.width * 0.5) - (home.x + home.width * 0.5), (spot.y + spot.height * 0.5) - (home.y + home.height * 0.5)) > 200.0:
                                        self._away_from_home = True
                            self._log_autoblank(
                                "relocate",
                                reason=reason,
                                move_kind=move_kind,
                                auto_fit=self.auto_fit_size,
                                samples=self._blank_tracker.samples,
                                dwell_sec=dwell_sec,
                                move_dist_px=move_dist,
                                cursor_pos=list(cursor_pos) if cursor_pos else None,
                                decision_trace=trace,
                                cramped=cramped_autofit,
                                size_only=size_only_upgrade,
                                perim_clear=perim_clear,
                                backoff_cd=cooldown,
                                n_recent=n_recent,
                                strikes=self._blocked_strikes,
                                away_home=self._away_from_home,
                                old_vis=list(vis),
                                new_spot=[spot.x, spot.y, spot.width, spot.height],
                                ring_med=round(ring.median_busy, 3),
                                ring_chg=round(ring.change_rate, 3),
                                sides=[round(v, 2) for v in ring.side_busy],
                                side_chg=[round(v, 2) for v in ring.side_chg],
                                old_base=None if old_base is None else round(old_base, 3),
                                old_sides=None if old_sides is None else [round(v, 2) for v in old_sides],
                                dest_cost=spot.std_dev,
                                anchors=len(self._blank_tracker.ranked_anchors),
                                **self._size_change_meta(vis_w, vis_h, dest_vis_w, dest_vis_h),
                                **self._eval_prev_verdict(reason, dwell_sec, old_sides),
                                **self._blank_diag_meta(vis=vis),
                            )
                    elif (not self._parked_proven) and (not ring.off_window):
                        self._parked_proven = True
                        self._last_heartbeat_log_at = now
                        self._log_autoblank(
                            "locked_in_best_available",
                            reason=reason,
                            samples=self._blank_tracker.samples,
                            vis=list(vis),
                            wh=[vis_w, vis_h],
                            decision_trace=trace,
                            cramped=cramped_autofit,
                            perim_clear=perim_clear,
                            ring_med=round(ring.median_busy, 3),
                            ring_chg=round(ring.change_rate, 3),
                            sides=[round(v, 2) for v in ring.side_busy],
                            **self._blank_diag_meta(vis=vis),
                        )
                    else:
                        # Diagnostic visibility when an invasion occurred but no genuinely clean spot existed
                        if (now - getattr(self, "_last_skip_log_at", 0.0)) >= 30.0:
                            self._last_skip_log_at = now
                            self._log_autoblank(
                                "dodge_skipped_no_clean_spot",
                                reason=reason,
                                auto_fit=self.auto_fit_size,
                                cursor_pos=list(cursor_pos) if cursor_pos else None,
                                decision_trace=trace,
                                cramped=cramped_autofit,
                                size_only=size_only_upgrade,
                                perim_clear=perim_clear,
                                backoff_cd=cooldown,
                                n_recent=n_recent,
                                vis=list(vis),
                                wh=[vis_w, vis_h],
                                ring_med=round(ring.median_busy, 3),
                                ring_chg=round(ring.change_rate, 3),
                                sides=[round(v, 2) for v in ring.side_busy],
                                anchors=len(self._blank_tracker.ranked_anchors),
                                **self._blank_diag_meta(vis=vis),
                            )
                    self._blocked_strikes = 0

    def _toggle_click_through(self, _icon=None, _item=None) -> None:
        self.click_through = not self.click_through
        if self.click_through:
            self._menu_open = False
            self._input_focus = False
        self._bump_rev()
        self._apply_window_style()
        if self._tray:
            with self._tray_menu_lock:
                try:
                    self._tray.icon = _make_tray_icon(self.click_through)
                except Exception:
                    pass

    def _toggle_auto_blank(self, _icon=None, _item=None) -> None:
        if self.auto_blank and self._user_placed:
            # Clicking while Pinned immediately unpins & resumes Auto-Park!
            self._user_placed = False
            self._away_from_home = False
            self._bump_rev()
            self._save_config()
            self.sync_tray_menu()
            self._dispatch_snap_async(exclude_current=False)
            return
        if not self.auto_blank:
            if not self._ensure_consent_dialog():
                return
            self.auto_blank = True
            self._user_placed = False
            self._away_from_home = False
            self._bump_rev()
            self._save_config()
            self.sync_tray_menu()
            self._dispatch_snap_async(exclude_current=False)
        else:
            self.auto_blank = False
            self._bump_rev()
            self._save_config()
            self.sync_tray_menu()

    def _set_mode(self, mode: Literal["live", "demo"]) -> None:
        with self.server._lock:
            self.server.engine.set_mode(mode, persist=True)
            self.server._invalidate_snapshot_cache()
        self.server._poll_wake.set()
        self.sync_tray_menu()

    def _set_privacy(self, pmode: Literal["safe", "minimal", "full"]) -> None:
        with self.server._lock:
            self.server.engine.set_privacy_mode(pmode)
            self.server._invalidate_snapshot_cache()
        self.server._poll_wake.set()
        self.sync_tray_menu()

    def _set_avatar_style(
        self,
        avatar_theme: Optional[str] = None,
        outfit_mode: Optional[str] = None,
        shuffle: bool = False,
    ) -> None:
        with self.server._lock:
            try:
                self.server.engine.set_style(
                    avatar_theme=avatar_theme,
                    outfit_mode=outfit_mode,
                    shuffle=shuffle,
                )
            except ValueError:
                pass
            self.server._invalidate_snapshot_cache()
        self.server._poll_wake.set()
        self.sync_tray_menu()

    def _set_ui_theme(self, theme: str) -> None:
        with self.server._lock:
            try:
                self.server.engine.set_style(theme=theme)
            except ValueError:
                return
            self.server._invalidate_snapshot_cache()
        self.server._poll_wake.set()
        self._bump_rev()
        self.sync_tray_menu()

    def _bring_to_front(self, _icon=None, _item=None) -> None:
        """Left-click tray default action: restore visibility, unlock Click-Through, rescue Only-on-AI trap, reassert TOPMOST."""
        self._bound_at_mono = time.monotonic()
        if self.click_through:
            self.click_through = False
            if self._tray:
                with self._tray_menu_lock:
                    try:
                        self._tray.icon = _make_tray_icon(False)
                    except Exception:
                        pass
        # Rescue casual users who accidentally enabled 'Only on AI Apps' without any AI host open!
        if self.only_on_ai_apps and not has_any_visible_ai_host(self.host_titles):
            self.only_on_ai_apps = False
            self._save_config()
        self._bump_rev()
        self._set_visible(True, force=True)
        self._apply_window_style(reassert_show=True)
        self.sync_tray_menu()

    def _revoke_consent(self, _icon=None, _item=None) -> None:
        self.consented = False
        self.auto_blank = False
        self._parked_luma = None
        with self._blank_lock:
            self._blank_tracker.reset()
        self._reset_baselines()
        self._bump_rev()
        self._save_config()
        self.sync_tray_menu()

    def _open_full_preview(self, _icon=None, _item=None) -> None:
        webbrowser.open(self._local_url(path="/"))

    def _open_logs(self, _icon=None, _item=None) -> None:
        logs_dir = get_logs_dir(self.repo_root)
        logs_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(logs_dir))

    def request_graceful_shutdown(self) -> None:
        """Called by /api/overlay/shutdown so a replacing instance removes our tray icon cleanly (zero ghost tray!)."""
        time.sleep(0.05)
        self._quit(self._tray)

    def _kill_overlay_profile_edge_procs(self, exclude_pids: Optional[set[int]] = None) -> None:
        """Terminate ALL overlay browser processes using our exact profile so Lockfile is released cleanly."""
        try:
            import psutil  # type: ignore

            tokens = self._profile_match_tokens()
            excl = exclude_pids or set()
            targets = []
            for p in psutil.process_iter(["pid", "name", "cmdline"]):
                try:
                    pid = int(p.info["pid"] or 0)
                    if pid <= 0 or pid == os.getpid() or pid in excl:
                        continue
                    name = str(p.info.get("name") or "").lower()
                    if name not in _OVERLAY_BROWSER_EXES:
                        continue
                    cmd = " ".join(p.info.get("cmdline") or []).lower()
                    if any(tok in cmd for tok in tokens):
                        targets.append(p)
                except Exception:
                    continue
            for p in targets:
                try:
                    p.terminate()
                except Exception:
                    pass
            if targets:
                _, alive = psutil.wait_procs(targets, timeout=2.5)
                for p in alive:
                    try:
                        p.kill()
                    except Exception:
                        pass
                if alive:
                    psutil.wait_procs(alive, timeout=1.0)
        except Exception:
            pass

    def _quit(self, icon=None, _item=None) -> None:
        # Step 1: Signal shutdown FIRST under _quit_lock so _setup_tray() never races to re-show the icon!
        with self._quit_lock:
            already_stopping = self._stop_ev.is_set()
            self._stop_ev.set()
        # Step 2: Hide & stop pystray icon (NEVER hold _tray_menu_lock across icon.stop() -> prevents AB-BA deadlock!)
        target_icon = icon or self._tray
        if target_icon is not None:
            with self._tray_menu_lock:
                for attr in ("_menu_hwnd", "_hwnd"):
                    try:
                        mh = getattr(target_icon, attr, None)
                        if mh:
                            win32gui.PostMessage(mh, 0x001F, 0, 0)  # WM_CANCELMODE
                    except Exception:
                        pass
                try:
                    target_icon.visible = False  # Synchronous NIM_DELETE -> zero ghost tray icon!
                except Exception:
                    pass
            try:
                target_icon.stop()
            except Exception:
                pass
        # Step 3: Tear down Edge processes, HTTP server, and our own PID file cleanly
        # Even if `already_stopping == True` (e.g. /api/overlay/shutdown fired mid-boot before Popen finished),
        # ALWAYS terminate any spawned Edge child + profile procs + our PID file so zero zombie Edge survives!
        with self._quit_lock:
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.terminate()
                except Exception:
                    pass
            self._kill_overlay_profile_edge_procs()
            if not already_stopping:
                self.server.stop()
            try:
                if self.pid_path.exists():
                    cur = json.loads(self.pid_path.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00"))
                    if isinstance(cur, dict) and int(cur.get("py_pid") or 0) == os.getpid():
                        self.pid_path.unlink(missing_ok=True)
            except Exception:
                pass

    def _replace_previous_instance(self) -> None:
        """Cleanly hand off from ONLY a previous IdleCrews overlay instance (graceful HTTP shutdown -> wait -> verified PID+ctime fallback)."""
        # 1. Politely request graceful shutdown first (using saved port from overlay.pid if port fallback was active!)
        graceful_ok = False
        shutdown_ports = [int(self.port)]
        try:
            if self.pid_path.exists():
                prev_meta = json.loads(self.pid_path.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00"))
                if isinstance(prev_meta, dict):
                    pp = int(prev_meta.get("port") or 0)
                    if 1 <= pp <= 65535 and pp not in shutdown_ports:
                        shutdown_ports.insert(0, pp)
        except Exception:
            pass
        try:
            import urllib.request

            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for sp in shutdown_ports:
                try:
                    req = urllib.request.Request(
                        self._local_url(port=sp, path="/api/overlay/shutdown"),
                        data=b"{}",
                        headers={"Content-Type": "application/json", "Origin": self._local_url(port=sp, path="")},
                        method="POST",
                    )
                    with opener.open(req, timeout=0.8) as resp:
                        if getattr(resp, "status", 200) == 200:
                            graceful_ok = True
                            break
                except Exception:
                    continue
        except Exception:
            pass

        # 2. Verify old PIDs with strict cmdline + create_time match (wait up to 3.0s if graceful shutdown accepted!)
        try:
            import psutil  # type: ignore

            old_py_procs = []
            old_edge_procs = []
            if self.pid_path.exists():
                prev = json.loads(self.pid_path.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00"))
                if isinstance(prev, dict):
                    for key, ckey in (("py_pid", "py_ctime"), ("edge_pid", "edge_ctime")):
                        try:
                            pid = int(prev.get(key) or 0)
                            want_ct = float(prev.get(ckey) or 0.0)
                            if pid and pid != os.getpid() and psutil.pid_exists(pid):
                                p = psutil.Process(pid)
                                if want_ct > 0.0 and abs(p.create_time() - want_ct) > 2.0:
                                    continue  # PID was reused by an unrelated process!
                                cmd = " ".join(p.cmdline()).lower()
                                pname = (p.name() or "").lower()
                                is_ic_py = (
                                    ("idlecrews" in cmd and "--overlay" in cmd)
                                    or (pname == "idlecrews.exe" and "--preview" not in cmd and "--no-browser" not in cmd)
                                )
                                is_ic_edge = (pname in _OVERLAY_BROWSER_EXES and any(tok in cmd for tok in self._profile_match_tokens()))
                                if is_ic_py:
                                    old_py_procs.append(p)
                                elif is_ic_edge:
                                    old_edge_procs.append(p)
                        except Exception:
                            continue
            if graceful_ok and old_py_procs:
                _, old_py_procs = psutil.wait_procs(old_py_procs, timeout=3.0)
            elif graceful_ok:
                time.sleep(0.55)
            targets = list(old_py_procs) + list(old_edge_procs)
            for p in targets:
                try:
                    if p.is_running():
                        p.terminate()
                except Exception:
                    pass
            if targets:
                _, alive = psutil.wait_procs(targets, timeout=2.0)
                for p in alive:
                    try:
                        p.kill()
                    except Exception:
                        pass
        except Exception:
            pass

        # 3. Guarantee ALL orphaned .overlay_profile Edge processes exited so ProcessSingleton Lockfile is 100% free!
        self._kill_overlay_profile_edge_procs()

    def _write_pid_file(self) -> None:
        tmp_path: Optional[Path] = None
        try:
            py_ct = 0.0
            edge_ct = 0.0
            try:
                import psutil  # type: ignore

                py_ct = float(psutil.Process(os.getpid()).create_time())
                if self.proc and self.proc.pid:
                    edge_ct = float(psutil.Process(self.proc.pid).create_time())
            except Exception:
                pass
            self.pid_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".overlay_pid_", suffix=".tmp", dir=str(self.pid_path.parent))
            tmp_path = Path(tmp_name)
            payload = {
                "py_pid": os.getpid(),
                "py_ctime": round(py_ct, 3),
                "edge_pid": self.proc.pid if self.proc else 0,
                "edge_ctime": round(edge_ct, 3),
                "port": int(self.port),
            }
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(payload))
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            os.replace(tmp_path, self.pid_path)
            tmp_path = None
        except OSError:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _acquire_launch_mutex(self) -> bool:
        """Serialize concurrent double-clicks / hook launches using a Win32 named mutex."""
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            k32.CreateMutexW.restype = ctypes.c_void_p
            k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            k32.WaitForSingleObject.restype = ctypes.c_uint32
            h = k32.CreateMutexW(None, 0, "Local\\IdleCrewsOverlayLaunchLock")
            if h:
                rc = k32.WaitForSingleObject(h, 4000)
                if rc in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
                    self._launch_mutex = int(h)
                    return True
                k32.CloseHandle(ctypes.c_void_p(h))
                return False
        except Exception:
            pass
        return True

    def _release_launch_mutex(self) -> None:
        h = self._launch_mutex
        self._launch_mutex = None
        if h:
            try:
                k32 = ctypes.windll.kernel32
                k32.ReleaseMutex(ctypes.c_void_p(h))
                k32.CloseHandle(ctypes.c_void_p(h))
            except Exception:
                pass

    def _dispatch_tray_jump_async(self) -> None:
        def _worker() -> None:
            self.snap_to_blank_space(prompt_if_needed=True, exclude_current=True)

        threading.Thread(target=_worker, daemon=True).start()

    def _install_tray_session_handlers(self, icon: Any) -> None:
        """Allow Windows Restart Manager / Inno Setup / logoff to close IdleCrews cleanly instead of pystray vetoing WM_QUERYENDSESSION."""
        handlers = getattr(icon, "_message_handlers", None)
        if not isinstance(handlers, dict):
            return

        def _on_query_end_session(_w_param: Any, _l_param: Any) -> int:
            return 1  # TRUE: allow session end / Restart Manager shutdown

        def _on_end_session(w_param: Any, _l_param: Any) -> int:
            if w_param:
                t = threading.Thread(target=self._quit, args=(icon,), daemon=True)
                t.start()
                t.join(timeout=1.5)
            return 0

        def _on_close(_w_param: Any, _l_param: Any) -> int:
            threading.Thread(target=self._quit, args=(icon,), daemon=True).start()
            return 0

        handlers[0x0011] = _on_query_end_session  # WM_QUERYENDSESSION
        handlers[0x0016] = _on_end_session        # WM_ENDSESSION
        handlers[0x0010] = _on_close              # WM_CLOSE

    def _bind_server_with_fallback(self) -> bool:
        """Bind HTTP server on self.port (with drain retries), or fall back cleanly to port+1..port+8."""
        base_port = int(self.port)
        def _sync_actual_port() -> None:
            try:
                if self.server._httpd is not None:
                    actual_p = int(self.server._httpd.server_address[1])
                    if actual_p > 0:
                        self.port = actual_p
                        self.server.port = actual_p
            except Exception:
                pass
        for attempt in range(4):
            try:
                self.server.start_background()
                _sync_actual_port()
                return True
            except OSError:
                if attempt < 3:
                    time.sleep(0.35)
        if base_port > 0:
            for cand_port in range(base_port + 1, min(65536, base_port + 9)):
                try:
                    self.port = cand_port
                    self.server.port = cand_port
                    self.server.start_background()
                    _sync_actual_port()
                    return True
                except OSError:
                    continue
        self.port = base_port
        self.server.port = base_port
        return False

    def run(self) -> int:
        if not self._acquire_launch_mutex():
            return 0
        try:
            self._replace_previous_instance()
            edge = _find_edge_exe()
            if not edge:
                self.server.overlay_bridge = None
                self.server._shutdown_cb = self.request_graceful_shutdown
                if not self._bind_server_with_fallback():
                    try:
                        p0 = int(self.port)
                        p1 = min(65535, p0 + 8)
                        ctypes.windll.user32.MessageBoxW(
                            0,
                            self._t("port_in_use_msg").format(p0=p0, p1=p1),
                            self._t("port_in_use_title"),
                            0x30,
                        )
                    except Exception:
                        pass
                    return 1
                self._write_pid_file()
                webbrowser.open(self._local_url(path="/"))
                fallback_menu = pystray.Menu(
                    pystray.MenuItem(lambda _: self._tm("open_preview"), self._open_full_preview, default=True),
                    pystray.MenuItem(lambda _: self._tm("open_logs"), self._open_logs),
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem(lambda _: self._tm("exit"), self._quit),
                )
                self._tray = _FixedUidTrayIcon(
                    "IdleCrews",
                    _make_tray_icon(False),
                    self._t("tooltip"),
                    fallback_menu,
                    menu_lock=self._tray_menu_lock,
                )
                self._install_tray_session_handlers(self._tray)
                self._release_launch_mutex()

                def _setup_fallback_tray(icon) -> None:
                    should_quit = False
                    with self._tray_menu_lock:
                        if self._stop_ev.is_set():
                            should_quit = True
                        else:
                            icon.visible = True
                    if should_quit:
                        self._quit(icon)
                        return

                if not self._stop_ev.is_set():
                    self._tray.run(setup=_setup_fallback_tray)
                return 0

            # Bind local HTTP server with brief drain retry + automatic fallback ports if another server holds 47821
            if not self._bind_server_with_fallback():
                try:
                    p0 = int(self.port)
                    p1 = min(65535, p0 + 8)
                    ctypes.windll.user32.MessageBoxW(
                        0,
                        self._t("port_in_use_msg").format(p0=p0, p1=p1),
                        self._t("port_in_use_title"),
                        0x30,
                    )
                except Exception:
                    pass
                return 1
            time.sleep(0.20)

            scr_w = win32api.GetSystemMetrics(0)
            scr_h = win32api.GetSystemMetrics(1)
            vx = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
            vy = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
            vw = max(scr_w, win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN))
            vh = max(scr_h, win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN))
            has_saved = (self._cur_x != -1 or self._cur_y != -1)
            in_virtual = (
                has_saved
                and (vx - self.width // 2) <= self._cur_x <= (vx + vw - 80)
                and (vy - self.height // 2) <= self._cur_y <= (vy + vh - 80)
            )
            init_x = self._cur_x if in_virtual else max(20, scr_w - self.width - 28)
            init_y = self._cur_y if in_virtual else max(40, scr_h - self.height - 68)
            if self.auto_blank and self.consented and not (in_virtual and self._user_placed):
                spot = None
                init_sample = self._blank_tracker.sample_live_window(
                    cur_overlay_rect=None, title_keywords=self.host_titles
                )
                if init_sample is not None:
                    self._last_blank_sample_at = time.time()
                init_title = init_sample[1] if init_sample is not None else "Antigravity"
                if self.auto_fit_size:
                    boot_sig = getattr(self._blank_tracker, "_win_sig", None)
                    af_boot_dpr = self._target_dpr_for_rect(
                        boot_sig if boot_sig is not None else (init_x, init_y, init_x + 200, init_y + 200)
                    )
                    af_b_min_w = max(352, int(round(360 * af_boot_dpr)) - self._side_crop * 2)
                    af_b_min_h = max(268, int(round(280 * af_boot_dpr)) - self._top_crop - self._bot_crop)
                    if init_sample is not None:
                        spot = self._blank_tracker.pick_best_persistent_pocket(
                            cur_overlay_rect=None,
                            min_w=af_b_min_w,
                            min_h=af_b_min_h,
                            min_samples=1,
                            force_move=True,
                            allow_overlap_current=True,
                            target_window=init_title,
                        )
                    if spot is None:
                        spot = find_best_blank_spot_autofit(
                            title_keywords=self.host_titles,
                            min_w=af_b_min_w,
                            min_h=af_b_min_h,
                        )
                else:
                    spot = find_best_blank_spot(
                        overlay_w=max(240, self.width - self._side_crop * 2),
                        overlay_h=max(200, self.height - self._top_crop - self._bot_crop),
                        title_keywords=self.host_titles,
                    )
                if spot is not None:
                    spot_work: Optional[Tuple[int, int, int, int]] = None
                    if self.auto_fit_size:
                        # Clamp startup size against the ACTUAL monitor & DPI hosting `spot` (not primary monitor!)
                        mon_w, mon_h = scr_w, scr_h
                        spot_dpr = 1.0
                        try:
                            hmon = win32api.MonitorFromPoint((spot.x + spot.width // 2, spot.y + spot.height // 2), win32con.MONITOR_DEFAULTTONEAREST)
                            ml, mt, mr, mb = win32api.GetMonitorInfo(hmon)["Work"]
                            spot_work = (int(ml), int(mt), int(mr), int(mb))
                            mon_w, mon_h = max(480, mr - ml), max(360, mb - mt)
                            dx_u = ctypes.c_uint(96)
                            dy_u = ctypes.c_uint(96)
                            if ctypes.windll.shcore.GetDpiForMonitor(ctypes.c_void_p(int(hmon)), 0, ctypes.byref(dx_u), ctypes.byref(dy_u)) == 0 and dx_u.value >= 96:
                                spot_dpr = max(1.0, min(3.0, dx_u.value / 96.0))
                        except Exception:
                            pass
                        s_min_w = min(max(360, int(round(360 * spot_dpr))), max(240, int(mon_w * 0.92)))
                        s_min_h = min(max(280, int(round(280 * spot_dpr))), max(200, int(mon_h * 0.92)))
                        s_max_w = min(int(round(1360 * max(1.0, min(1.5, spot_dpr)))), max(s_min_w, int(mon_w * 0.92)))
                        s_max_h = min(int(round(1100 * max(1.0, min(1.5, spot_dpr)))), max(s_min_h, int(mon_h * 0.92)))
                        self.width = max(s_min_w, min(s_max_w, spot.width + self._side_crop * 2))
                        self.height = max(s_min_h, min(s_max_h, spot.height + self._top_crop + self._bot_crop))
                    init_x = spot.x - self._side_crop
                    init_y = spot.y - self._top_crop
                    if spot_work is not None:
                        ml, mt, mr, mb = spot_work
                        init_x = max(ml - self._side_crop, min(max(ml - self._side_crop, mr - self.width + self._side_crop), init_x))
                        init_y = max(mt - self._top_crop, min(max(mt - self._top_crop, mb - self.height + self._bot_crop), init_y))
                    self._parked_luma = spot.mean_luma
                    self._reset_baselines()
                    self._parked_proven = False
                    self._user_placed = False
                    self._away_from_home = False
                    self._last_relocate_at = time.time()
                    self._log_autoblank(
                        "startup_park",
                        auto_fit=self.auto_fit_size,
                        spot=[spot.x, spot.y, spot.width, spot.height],
                        wh=[spot.width, spot.height],
                        win_size=[self.width, self.height],
                        std=spot.std_dev,
                        luma=spot.mean_luma,
                        **self._blank_diag_meta(vis=None),
                    )

            profile_dir = self.profile_dir.resolve()
            profile_dir.mkdir(parents=True, exist_ok=True)
            # Compute target monitor DPI so fresh-install sizing & Chromium --window-size/position match 150%/200%/250% DPI cleanly!
            boot_dpr = 1.0
            boot_work: Optional[Tuple[int, int, int, int]] = None
            try:
                hmon_boot = win32api.MonitorFromPoint(
                    (init_x + self.width // 2, init_y + self.height // 2),
                    win32con.MONITOR_DEFAULTTONEAREST,
                )
                bw_info = win32api.GetMonitorInfo(hmon_boot)["Work"]
                boot_work = (int(bw_info[0]), int(bw_info[1]), int(bw_info[2]), int(bw_info[3]))
                shcore = ctypes.windll.shcore
                dpi_x = ctypes.c_uint(96)
                dpi_y = ctypes.c_uint(96)
                if shcore.GetDpiForMonitor(ctypes.c_void_p(int(hmon_boot)), 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
                    if dpi_x.value >= 96:
                        boot_dpr = max(1.0, min(3.0, dpi_x.value / 96.0))
            except Exception:
                pass
            if not self.cfg_path.exists() and boot_dpr > 1.05:
                # Gentler DPI scaling so fresh installs on 150%-250% DPI laptops stay cozy & strictly inside monitor Work!
                size_scale = min(1.20, boot_dpr)
                bw_w = (boot_work[2] - boot_work[0]) if boot_work else scr_w
                bw_h = (boot_work[3] - boot_work[1]) if boot_work else scr_h
                self.width = max(int(round(360 * boot_dpr)), min(int(bw_w * 0.68), int(round(self.width * size_scale))))
                self.height = max(int(round(280 * boot_dpr)), min(int(bw_h * 0.72), int(round(self.height * size_scale))))
                self.width = min(self.width, max(360, int(bw_w * 0.92)))
                self.height = min(self.height, max(280, int(bw_h * 0.92)))
                self._top_crop = min(140, int(round(33 * boot_dpr)))
                self._side_crop = min(36, int(round(10 * boot_dpr)))
                self._bot_crop = min(36, int(round(10 * boot_dpr)))
                if not in_virtual:
                    wl_b, wt_b, wr_b, wb_b = boot_work if boot_work else (0, 0, scr_w, scr_h - 48)
                    init_x = max(wl_b - self._side_crop, wr_b - self.width + self._side_crop - 16)
                    init_y = max(wt_b - self._top_crop, wb_b - self.height + self._bot_crop - 16)
            dip_w = max(320, int(round(self.width / boot_dpr)))
            dip_h = max(240, int(round(self.height / boot_dpr)))
            dip_x = int(round(init_x / boot_dpr))
            dip_y = int(round(init_y / boot_dpr))
            url = self._local_url(path=f"/?overlay=1&chroma=1&ot={self._overlay_token}")
            edge_cmd = [
                edge,
                f"--app={url}",
                f"--user-data-dir={profile_dir}",
                f"--window-size={dip_w},{dip_h}",
                f"--window-position={dip_x},{dip_y}",
                "--disable-gpu",
                "--disable-gpu-compositing",
                "--disable-direct-composition",  # Enables true Win32 LWA_COLORKEY transparency + 0 MB VRAM!
                "--hide-crash-restore-bubble",
                "--disable-session-crashed-bubble",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-mode",
                "--disable-background-networking",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows",
                "--disable-component-update",
                "--disable-sync",
                "--no-pings",
                "--disable-features=msEdgeShoppingUI,msWalletBuyNow,msEdgeSidebarV2,CalculateNativeWinOcclusion,msEdgeSleepingTabs,IntensiveWakeUpThrottling",
            ]

            self.hwnd = None
            for launch_try in (1, 2):
                if self._stop_ev.is_set():
                    break
                proc_cand = subprocess.Popen(
                    edge_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                with self._quit_lock:
                    self.proc = proc_cand
                    if self._stop_ev.is_set():
                        try:
                            proc_cand.terminate()
                        except Exception:
                            pass
                        self._kill_overlay_profile_edge_procs()
                        break
                    self._write_pid_file()
                self.hwnd = self._find_overlay_hwnd(timeout_sec=14.0 if launch_try == 1 else 16.0)
                if self.hwnd or self._stop_ev.is_set():
                    break
                rc_edge = self.proc.poll() if self.proc is not None else None
                alive_edge = self._any_overlay_profile_edge_alive()
                self._log_autoblank(
                    "startup_edge_miss",
                    attempt=launch_try,
                    edge_rc=rc_edge,
                    edge_alive=alive_edge,
                )
                if launch_try == 1 and not self._stop_ev.is_set():
                    # Edge can exit once on cold boot right after a background Edge auto-update -> clean up and retry ONCE!
                    try:
                        if self.proc is not None and self.proc.poll() is None:
                            self.proc.terminate()
                            self.proc.wait(timeout=1.5)
                    except Exception:
                        pass
                    self._kill_overlay_profile_edge_procs()
                    time.sleep(1.0)
            self._release_launch_mutex()
            if self._stop_ev.is_set():
                return 0

            if self.hwnd:
                self._bound_at_mono = time.monotonic()
                # Move to the target monitor FIRST so _get_dpi_for_window & _resize_window see the true target monitor DPI!
                self._move_window(init_x, init_y, save=False)
                try:
                    self._last_dpi = _get_dpi_for_window(self.hwnd) or 96
                except Exception:
                    self._last_dpi = 96
                self._resize_window(self.width, self.height, save=False)
                # Force one clean Win11 SW_HIDE -> style -> atomic TOPMOST show cycle immediately at bind time!
                self._apply_window_style(reassert_show=True)
                self._log_autoblank("overlay_hwnd_bound", **self._collect_win_diag())
                # Confirm healthy startup so sync_titles.py knows the overlay genuinely opened!
                for pend_p in (
                    get_logs_dir(self.repo_root) / ".autolaunch_ls.pending",
                    self.repo_root / "logs" / ".autolaunch_ls.pending",
                ):
                    try:
                        pend_p.unlink(missing_ok=True)
                    except OSError:
                        pass
                # Re-verify after Edge finishes initial layout so Chromium can't restore its frame or strip TOPMOST
                t1 = threading.Timer(0.8, self._startup_style_check)
                t1.daemon = True
                t1.start()
                t2 = threading.Timer(2.0, self._startup_style_check)
                t2.daemon = True
                t2.start()
                if self._parked_luma is None and self.consented:
                    self._refresh_surface_luma_async(delay=0.6)
            elif self.proc is not None and self.proc.poll() is not None and not self._any_overlay_profile_edge_alive():
                # Edge exited on both attempts before window ever appeared -> log diagnostic & abort cleanly (zero zombie tray!)
                self._log_autoblank("startup_abort", reason="edge_exited_no_hwnd", edge_rc=self.proc.poll())
                return 1

            menu = pystray.Menu(
                pystray.MenuItem(lambda _: self._tm("show_overlay"), self._bring_to_front, default=True),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    lambda _: self._tm("auto_launch"),
                    self._toggle_auto_launch,
                    checked=lambda _: self.auto_launch_with_antigravity,
                    visible=lambda _: bool(
                        self.auto_launch_with_antigravity
                        or any(
                            d.exists() or d.parent.exists()
                            for d in (getattr(self.server.engine.live_adapter, "brain_dirs", None) or [self.server.engine.live_adapter.brain_dir])
                        )
                    ),
                ),
                pystray.MenuItem(lambda _: self._tm("only_ai"), self._toggle_only_ai_apps, checked=lambda _: self.only_on_ai_apps),
                pystray.MenuItem(lambda _: self._tm("click_through"), self._toggle_click_through, checked=lambda _: self.click_through),
                pystray.MenuItem(lambda _: self._tm("dodge_mouse"), self._toggle_dodge_cursor, checked=lambda _: self.dodge_cursor),
                pystray.MenuItem(
                    lambda _: self._tm("auto_blank_pinned") if (self.auto_blank and self._user_placed) else self._tm("auto_blank"),
                    self._toggle_auto_blank,
                    checked=lambda _: self.auto_blank,
                ),
                pystray.MenuItem(lambda _: self._tm("jump_another"), lambda _i, _m: self._dispatch_tray_jump_async()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(lambda _: self._tm("size_autofit"), self._toggle_auto_fit, checked=lambda _: self.auto_fit_size),
                pystray.MenuItem(lambda _: self._tm("size_compact"), lambda _i, _m: self._set_size_preset(480, 360), checked=lambda _: not self.auto_fit_size and (self.width / self._live_dpr()) <= 500),
                pystray.MenuItem(lambda _: self._tm("size_medium"), lambda _i, _m: self._set_size_preset(660, 480), checked=lambda _: not self.auto_fit_size and 500 < (self.width / self._live_dpr()) <= 720),
                pystray.MenuItem(lambda _: self._tm("size_large"), lambda _i, _m: self._set_size_preset(840, 600), checked=lambda _: not self.auto_fit_size and (self.width / self._live_dpr()) > 720),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(lambda _: self._tm("mode_live"), lambda _i, _m: self._set_mode("live"), checked=lambda _: self.server.engine.mode == "live"),
                pystray.MenuItem(lambda _: self._tm("mode_demo"), lambda _i, _m: self._set_mode("demo"), checked=lambda _: self.server.engine.mode == "demo"),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    lambda _: self._tm("avatar_menu"),
                    pystray.Menu(
                        pystray.MenuItem(lambda _: self._tm("theme_smart_mix"), lambda _i, _m: self._set_avatar_style(avatar_theme="smart_mix"), checked=lambda _: self.server.engine.avatar_theme == "smart_mix"),
                        pystray.MenuItem(lambda _: self._tm("theme_random_mix"), lambda _i, _m: self._set_avatar_style(avatar_theme="random_mix"), checked=lambda _: self.server.engine.avatar_theme == "random_mix"),
                        pystray.MenuItem(lambda _: self._tm("theme_explorer"), lambda _i, _m: self._set_avatar_style(avatar_theme="explorer"), checked=lambda _: self.server.engine.avatar_theme == "explorer"),
                        pystray.MenuItem(lambda _: self._tm("theme_critter"), lambda _i, _m: self._set_avatar_style(avatar_theme="critter"), checked=lambda _: self.server.engine.avatar_theme == "critter"),
                        pystray.MenuItem(lambda _: self._tm("theme_astro"), lambda _i, _m: self._set_avatar_style(avatar_theme="astro"), checked=lambda _: self.server.engine.avatar_theme == "astro"),
                        pystray.MenuItem(lambda _: self._tm("theme_classic"), lambda _i, _m: self._set_avatar_style(avatar_theme="classic"), checked=lambda _: self.server.engine.avatar_theme == "classic"),
                        pystray.Menu.SEPARATOR,
                        pystray.MenuItem(lambda _: self._tm("outfit_topic"), lambda _i, _m: self._set_avatar_style(outfit_mode="topic"), checked=lambda _: self.server.engine.outfit_mode == "topic"),
                        pystray.MenuItem(lambda _: self._tm("outfit_random"), lambda _i, _m: self._set_avatar_style(outfit_mode="random"), checked=lambda _: self.server.engine.outfit_mode == "random"),
                        pystray.MenuItem(lambda _: self._tm("shuffle_wardrobe"), lambda _i, _m: self._set_avatar_style(shuffle=True)),
                    ),
                ),
                pystray.MenuItem(
                    lambda _: self._tm("ui_theme_menu"),
                    pystray.Menu(
                        pystray.MenuItem(lambda _: self._tm("ui_theme_auto"), lambda _i, _m: self._set_ui_theme("auto"), checked=lambda _: self.server.engine.theme == "auto"),
                        pystray.MenuItem(lambda _: self._tm("ui_theme_dark"), lambda _i, _m: self._set_ui_theme("dark"), checked=lambda _: self.server.engine.theme == "dark"),
                        pystray.MenuItem(lambda _: self._tm("ui_theme_light"), lambda _i, _m: self._set_ui_theme("light"), checked=lambda _: self.server.engine.theme == "light"),
                    ),
                ),
                pystray.MenuItem(
                    lambda _: self._tm("lang_menu"),
                    pystray.Menu(
                        pystray.MenuItem(lambda _: self._tm("lang_auto"), lambda _i, _m: self._set_language("auto"), checked=lambda _: self.server.engine.language == "auto"),
                        pystray.Menu.SEPARATOR,
                        pystray.MenuItem(lambda _: self._tm("lang_en"), lambda _i, _m: self._set_language("en"), checked=lambda _: self.server.engine.language == "en"),
                        pystray.MenuItem(lambda _: self._tm("lang_th"), lambda _i, _m: self._set_language("th"), checked=lambda _: self.server.engine.language == "th"),
                        pystray.MenuItem(lambda _: self._tm("lang_ja"), lambda _i, _m: self._set_language("ja"), checked=lambda _: self.server.engine.language == "ja"),
                        pystray.MenuItem(lambda _: self._tm("lang_zh"), lambda _i, _m: self._set_language("zh"), checked=lambda _: self.server.engine.language == "zh"),
                        pystray.MenuItem(lambda _: self._tm("lang_ko"), lambda _i, _m: self._set_language("ko"), checked=lambda _: self.server.engine.language == "ko"),
                    ),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(lambda _: self._tm("priv_safe"), lambda _i, _m: self._set_privacy("safe"), checked=lambda _: self.server.engine.privacy.mode == "safe"),
                pystray.MenuItem(lambda _: self._tm("priv_minimal"), lambda _i, _m: self._set_privacy("minimal"), checked=lambda _: self.server.engine.privacy.mode == "minimal"),
                pystray.MenuItem(lambda _: self._tm("priv_full"), lambda _i, _m: self._set_privacy("full"), checked=lambda _: self.server.engine.privacy.mode == "full"),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(lambda _: self._tm("open_preview"), self._open_full_preview),
                pystray.MenuItem(lambda _: self._tm("open_logs"), self._open_logs),
                pystray.MenuItem(lambda _: self._tm("revoke_consent"), self._revoke_consent, visible=lambda _: self.consented),
                pystray.MenuItem(lambda _: self._tm("exit"), self._quit),
            )
            self._tray = _FixedUidTrayIcon(
                "IdleCrews",
                _make_tray_icon(self.click_through),
                self._t("tooltip"),
                menu,
                menu_lock=self._tray_menu_lock,
            )
            self._install_tray_session_handlers(self._tray)

            def _setup_tray(icon) -> None:
                # Runs strictly AFTER pystray sets _running = True -> check shutdown/dead-Edge BEFORE showing icon!
                edge_dead = (
                    self.proc is not None
                    and self.proc.poll() is not None
                    and not (self.hwnd and win32gui.IsWindow(self.hwnd))
                    and not self._any_overlay_profile_edge_alive()
                )
                should_quit = False
                with self._tray_menu_lock:
                    if self._stop_ev.is_set() or edge_dead:
                        should_quit = True
                    else:
                        icon.visible = True
                if should_quit:
                    self._quit(icon)
                    return
                threading.Thread(target=self._visibility_watchdog_loop, daemon=True).start()
                threading.Thread(target=self._auto_blank_loop, daemon=True).start()
                threading.Thread(target=self._dodge_cursor_loop, daemon=True).start()

            if not self._stop_ev.is_set():
                self._tray.run(setup=_setup_tray)
            return 0
        except Exception as exc:
            import traceback

            tb_txt = traceback.format_exc()
            self._log_autoblank("startup_exception", err=repr(exc))
            try:
                crash_p = get_logs_dir(self.repo_root) / "overlay_crash.log"
                crash_p.parent.mkdir(parents=True, exist_ok=True)
                with crash_p.open("a", encoding="utf-8") as fh:
                    fh.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {exc!r}\n{tb_txt}\n")
            except OSError:
                pass
            return 1
        finally:
            self._release_launch_mutex()
            self._quit(self._tray)
