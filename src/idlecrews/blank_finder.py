"""Zero-token local Blank-Zone Scanner for docking IdleCrews onto solid dark/white UI areas.

Uses tiny downscaled grayscale pixel variance (NO AI / NO GPU shaders):
- Finds the Antigravity window rect (or active foreground window fallback)
- Computes integral-image mean & variance across a coarse grid (~5 ms total)
- Supports "Park Long-Term Until Blocked": once parked at a blank spot, checks ONLY
  the thin 20px perimeter halo outside the overlay rect so it NEVER ping-pongs!
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

try:
    from PIL import Image, ImageChops, ImageGrab  # type: ignore
except ImportError:  # pragma: no cover
    Image = None  # type: ignore
    ImageChops = None  # type: ignore
    ImageGrab = None  # type: ignore

# High-res (384x216) edge LUT: zeroes smooth gradients (<10 luma step), amplifies crisp 12-22px IDE text & UI strokes
_HI_EDGE_LUT = [0 if p < 10 else min(255, (p - 9) * 5) for p in range(256)]

if sys.platform == "win32":
    try:
        import win32api  # type: ignore
        import win32con  # type: ignore
        import win32gui  # type: ignore
        import win32process  # type: ignore
    except ImportError:  # pragma: no cover
        win32api = None  # type: ignore
        win32con = None  # type: ignore
        win32gui = None  # type: ignore
        win32process = None  # type: ignore
else:
    win32api = None  # type: ignore
    win32con = None  # type: ignore
    win32gui = None  # type: ignore
    win32process = None  # type: ignore

try:
    import psutil  # type: ignore
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore

DEFAULT_HOST_EXES = (
    "antigravity.exe",
    "antigravity ide.exe",
    "claude.exe",
    "cursor.exe",
    "chatgpt.exe",
    "windsurf.exe",
    "lm studio.exe",
    "code.exe",
    "code - insiders.exe",
    "zed.exe",
    "trae.exe",
    "kiro.exe",
    "windowsterminal.exe",
    "mintty.exe",
    "wezterm-gui.exe",
    "alacritty.exe",
    "warp.exe",
    "pwsh.exe",
    "powershell.exe",
    "cmd.exe",
    "conhost.exe",
    "idea64.exe",
    "pycharm64.exe",
    "webstorm64.exe",
    "rider64.exe",
    "goland64.exe",
    "phpstorm64.exe",
    "clion64.exe",
    "rubymine64.exe",
    "datagrip64.exe",
    "rustrover64.exe",
    "studio64.exe",
    "devenv.exe",
    "neovide.exe",
    "ghostty.exe",
    "comfyui.exe",
    "ollama.exe",
    "ollama app.exe",
    "pinokio.exe",
    "stabilitymatrix.exe",
    "jan.exe",
    "anythingllm.exe",
    "anythingllmdesktop.exe",
    "cherry studio.exe",
    "grok build.exe",
    "grokbuild.exe",
)

DEFAULT_HOST_TITLES = (
    "Antigravity",
    "Claude",
    "Cursor",
    "Grok Build",
    "ChatGPT",
    "Windsurf",
    "LM Studio",
    "Open WebUI",
    "Visual Studio Code",
    "Windows Terminal",
    "ComfyUI",
    "Ollama",
    "Stable Diffusion",
    "Forge",
    "Fooocus",
    "InvokeAI",
    "SwarmUI",
    "SillyTavern",
    "Kobold",
    "llama.cpp",
    "AnythingLLM",
)

DESKTOP_WINDOW_CLASSES = frozenset({"WorkerW", "Progman", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"})

# Taskbar, Windows 10/11 mini-tray (^ overflow), taskbar hover preview, and Win32 tray popup menus.
# Interacting with these should NOT hide an already-visible overlay on top of AI apps!
TRAY_AND_MENU_CLASSES = frozenset({
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "NotifyIconOverflowWindow",
    "TopLevelWindowForOverflowXamlIsland",
    "Xaml_WindowedPopupClass",
    "TaskListThumbnailWnd",
    "#32768",
})


def get_hwnd_pid(hwnd: int) -> int:
    """Return owning process PID for a Win32 HWND, or 0."""
    if not hwnd or win32process is None:
        return 0
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return int(pid or 0)
    except Exception:
        return 0


def get_hwnd_process_name(hwnd: int) -> str:
    """Return lowercase executable filename (e.g. 'antigravity.exe') for a Win32 HWND, or ''."""
    if not hwnd or win32process is None or psutil is None:
        return ""
    try:
        pid = get_hwnd_pid(hwnd)
        if pid <= 0:
            return ""
        return (psutil.Process(pid).name() or "").lower()
    except Exception:
        return ""


def is_tray_or_menu_window(hwnd: int) -> bool:
    """Return True if HWND is the Windows taskbar, mini-tray overflow popup, or a tray context menu."""
    if not hwnd or win32gui is None:
        return False
    try:
        cls = win32gui.GetClassName(hwnd) or ""
        if cls in TRAY_AND_MENU_CLASSES or cls.endswith("SystemTrayIcon"):
            return True
        # Future-proof fallback for Windows 11 explorer tray/overflow flyouts (never matches File Explorer or Desktop)
        if cls not in ("CabinetWClass", "ExploreWClass", "WorkerW", "Progman"):
            low_cls = cls.lower()
            if ("tray" in low_cls or "overflow" in low_cls) and get_hwnd_process_name(hwnd) == "explorer.exe":
                return True
        return False
    except Exception:
        return False


def _is_window_cloaked(hwnd: int) -> bool:
    """Return True if a Windows 10/11 window is DWM-cloaked (e.g., on another Virtual Desktop or suspended UWP)."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes

        cloaked = ctypes.c_int(0)
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            ctypes.c_void_p(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def _clamp_crop_to_monitor_work(crop_l: int, crop_t: int, crop_r: int, crop_b: int) -> Tuple[int, int, int, int]:
    """Clamp ImageGrab bbox to actual monitor/virtual-screen bounds so off-screen IDE overhang never zero-pads #000000."""
    if sys.platform != "win32":
        return crop_l, crop_t, crop_r, crop_b
    try:
        import win32api  # type: ignore
        import win32con  # type: ignore

        cx = (crop_l + crop_r) // 2
        cy = (crop_t + crop_b) // 2
        hmon = win32api.MonitorFromPoint((cx, cy), win32con.MONITOR_DEFAULTTONEAREST)
        ml, mt, mr, mb = win32api.GetMonitorInfo(hmon)["Work"]
        cl = max(ml, crop_l)
        ct = max(mt, crop_t)
        cr = min(mr, crop_r)
        cb = min(mb, crop_b)
        if (cr - cl) >= 120 and (cb - ct) >= 120:
            return cl, ct, cr, cb
    except Exception:
        pass
    return crop_l, crop_t, crop_r, crop_b


def is_ai_host_window(
    hwnd: int,
    host_titles: Tuple[str, ...] = DEFAULT_HOST_TITLES,
    host_exes: Tuple[str, ...] = DEFAULT_HOST_EXES,
) -> bool:
    """Return True if HWND belongs to an allowed AI app (by exe name OR window title), False for Desktop/other apps."""
    if not hwnd or win32gui is None:
        return False
    try:
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd) or _is_window_cloaked(hwnd):
            return False
        cls = win32gui.GetClassName(hwnd) or ""
        if cls in DESKTOP_WINDOW_CLASSES:
            return False
        title = win32gui.GetWindowText(hwnd) or ""
        if "IdleCrews ·" in title or "IdleCrews Overlay ·" in title:
            return False
        exe = get_hwnd_process_name(hwnd)
        if exe and any(h.lower() == exe for h in host_exes):
            return True
        low = title.lower()
        return any(kw.lower() in low for kw in host_titles if kw)
    except Exception:
        return False


def has_any_visible_ai_host(
    host_titles: Tuple[str, ...] = DEFAULT_HOST_TITLES,
    host_exes: Tuple[str, ...] = DEFAULT_HOST_EXES,
) -> bool:
    """Return True if at least one allowed AI host window is visible and NOT minimized (False on Win+D Show Desktop)."""
    if win32gui is None:
        return True
    found = [False]

    def _cb(hwnd: int, _extra: object) -> bool:
        try:
            if found[0]:
                return True
            if is_ai_host_window(hwnd, host_titles=host_titles, host_exes=host_exes):
                found[0] = True
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        return False
    return found[0]


def focus_ai_window(
    project_hint: str = "",
    host_titles: Tuple[str, ...] = DEFAULT_HOST_TITLES,
    host_exes: Tuple[str, ...] = DEFAULT_HOST_EXES,
) -> Optional[str]:
    """Bring the matching Antigravity/AI window (preferring one matching project_hint) to the foreground."""
    if win32gui is None:
        return None
    matches: List[Tuple[int, int, str]] = []

    def _cb(hwnd: int, _extra: object) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd) or _is_window_cloaked(hwnd):
                return True
            if win32gui.GetWindow(hwnd, 4):  # GW_OWNER != 0 -> owned dialog/popup, not main IDE window
                return True
            if not win32gui.IsIconic(hwnd):
                rl, rt, rr, rb = win32gui.GetWindowRect(hwnd)
                if (rr - rl) < 500 or (rb - rt) < 350:
                    return True
            title = win32gui.GetWindowText(hwnd) or ""
            if "IdleCrews ·" in title or "IdleCrews Overlay ·" in title:
                return True
            exe = get_hwnd_process_name(hwnd)
            is_host = (exe and any(h.lower() == exe for h in host_exes)) or any(kw.lower() in title.lower() for kw in host_titles)
            if not is_host:
                return True
            tlow = title.lower()
            hint_low = (project_hint or "").strip().lower()
            hint_hit = bool(hint_low and hint_low in tlow)
            if not hint_hit and hint_low == "sd forge":
                hint_hit = ("forge" in tlow or "stable diffusion" in tlow)
            rank = 0 if hint_hit else (1 if exe in host_exes else 2)
            matches.append((rank, len(matches), hwnd, title or exe))
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_cb, None)
        if not matches:
            return None
        matches.sort()
        _, _, hwnd, title = matches[0]
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
        attached = False
        cur_tid = 0
        fg_tid = 0
        try:
            import ctypes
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
        finally:
            if attached and cur_tid and fg_tid:
                try:
                    import ctypes
                    ctypes.windll.user32.AttachThreadInput(cur_tid, fg_tid, False)
                except Exception:
                    pass
        return title
    except Exception:
        return None


@dataclass
class BlankSpot:
    x: int
    y: int
    width: int
    height: int
    std_dev: float
    mean_luma: float
    target_window: str


def find_target_window_rect(
    title_keywords: Tuple[str, ...] = DEFAULT_HOST_TITLES,
) -> Optional[Tuple[int, int, int, int, str]]:
    """Return (left, top, right, bottom, title) of the largest visible AI host window on Windows."""
    if win32gui is None:
        return None

    candidates: List[Tuple[int, int, int, int, int, int, str]] = []
    fg_hwnd = 0
    try:
        fg_hwnd = int(win32gui.GetForegroundWindow() or 0)
    except Exception:
        fg_hwnd = 0

    def _cb(hwnd: int, _extra: object) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd) or _is_window_cloaked(hwnd):
                return True
            title = win32gui.GetWindowText(hwnd) or ""
            if "IdleCrews ·" in title or "IdleCrews Overlay ·" in title:
                return True
            exe = get_hwnd_process_name(hwnd)
            matched_rank: Optional[int] = None
            if exe in DEFAULT_HOST_EXES:
                matched_rank = 0
            else:
                low = title.lower()
                for rank, kw in enumerate(title_keywords):
                    if kw and kw.lower() in low:
                        matched_rank = rank + 1
                        break
            if matched_rank is not None:
                # Always prefer the user's CURRENT foreground AI window, else honor EnumWindows Z-order among peers!
                if fg_hwnd and hwnd == fg_hwnd:
                    matched_rank = -1
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                w, h = r - l, b - t
                if w >= 500 and h >= 350:
                    candidates.append((matched_rank, len(candidates), -(w * h), l, t, r, b, title or exe))
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        return None

    if not candidates:
        return None

    candidates.sort()
    _, _, _, l, t, r, b, title = candidates[0]
    return l, t, r, b, title


def sample_perimeter_luma(rect: Tuple[int, int, int, int], halo_px: int = 18) -> Optional[float]:
    """Read tiny grayscale border strips immediately outside `rect` in RAM (~3ms) to detect Dark vs Light background."""
    if ImageGrab is None or win32api is None or win32con is None:
        return None
    try:
        l, t, r, b = rect
        cx, cy = (l + r) // 2, (t + b) // 2
        hmon = win32api.MonitorFromPoint((cx, cy), win32con.MONITOR_DEFAULTTONEAREST)
        ml, mt, mr, mb = win32api.GetMonitorInfo(hmon)["Work"]
        x0 = max(ml, l - halo_px)
        y0 = max(mt, t - halo_px)
        x1 = min(mr, r + halo_px)
        y1 = min(mb, b + halo_px)
        if (x1 - x0) < 40 or (y1 - y0) < 40:
            return None
        gray = ImageGrab.grab(bbox=(x0, y0, x1, y1), all_screens=True).convert("L")
        gw, gh = gray.size
        strips = []
        top_h = max(0, t - y0)
        bot_h = max(0, y1 - b)
        left_w = max(0, l - x0)
        right_w = max(0, x1 - r)
        if top_h >= 6:
            strips.append((0, 0, gw, top_h))
        if bot_h >= 6:
            strips.append((0, gh - bot_h, gw, gh))
        if left_w >= 6:
            strips.append((0, top_h, left_w, max(top_h + 6, gh - bot_h)))
        if right_w >= 6:
            strips.append((gw - right_w, top_h, gw, max(top_h + 6, gh - bot_h)))
        vals: List[float] = []
        for bx in strips:
            st = _strip_stats(gray, bx)
            if st is not None:
                vals.append(st[0])
        if not vals:
            return None
        vals.sort()
        return float(vals[len(vals) // 2])
    except Exception:
        return None


def _strip_stats(gray_img, box: Tuple[int, int, int, int]) -> Optional[Tuple[float, float]]:
    """Return (mean, std_dev) of a grayscale PIL crop box."""
    x0, y0, x1, y1 = box
    if x1 - x0 < 6 or y1 - y0 < 6:
        return None
    sub = gray_img.crop((x0, y0, x1, y1))
    # Downsample strip to keep computation < 0.5 ms
    sw = max(8, min(64, (x1 - x0) // 4))
    sh = max(4, min(64, (y1 - y0) // 4))
    pix = list(sub.resize((sw, sh)).getdata())
    n = len(pix)
    if n == 0:
        return None
    mean = sum(pix) / n
    var = max(0.0, sum((p - mean) * (p - mean) for p in pix) / n)
    return mean, math.sqrt(var)


def _strip_edge_busy(gray_img, box: Tuple[int, int, int, int]) -> Optional[float]:
    """Return fraction of pixels with crisp UI/text edges (emag >= 14) inside a grayscale strip (< 0.4 ms)."""
    x0, y0, x1, y1 = box
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    sub = gray_img.crop((x0, y0, x1, y1))
    sw = max(8, min(64, (x1 - x0) // 4))
    sh = max(6, min(64, (y1 - y0) // 4))
    pix = list(sub.resize((sw, sh)).getdata())
    n = sw * sh
    if n <= 0:
        return None
    busy = 0
    for y in range(sh):
        roff = y * sw
        poff = (y - 1) * sw if y > 0 else roff
        for x in range(sw):
            p = pix[roff + x]
            pl = pix[roff + (x - 1)] if x > 0 else p
            pu = pix[poff + x]
            if (abs(p - pl) + abs(p - pu)) >= 14:
                busy += 1
    return busy / float(n)


def stage_disk_size(overlay_w: int, overlay_h: int) -> Tuple[int, int]:
    """Exact drawn 3D circular stage footprint matching `engine3d.js` `project()` (`persp ~ min(W, H)`).

    Using `min(overlay_w, overlay_h)` prevents square/tall windows (e.g. 852x816) from severely
    underestimating stage width (e.g. `0.72*852=613` vs real `779px`) and jamming into narrow gaps!
    """
    m = max(120, min(overlay_w, overlay_h))
    disk_w = min(overlay_w, max(140, int(round(m * 0.955))))
    disk_h = min(overlay_h, max(120, int(round(m * 0.775))))
    return disk_w, disk_h


def is_spot_perimeter_clear_in_image(
    gray_img,
    origin_x: int,
    origin_y: int,
    parked_rect: Tuple[int, int, int, int],
    expected_luma: Optional[float] = None,
    halo_px: int = 24,
    max_std: float = 16.0,
    max_luma_drift: float = 28.0,
) -> bool:
    """Check ONLY the thin outer halo strictly OUTSIDE `parked_rect` (NEVER touches IdleCrews's own pixels!).

    Returns True (stay parked!) as long as surrounding strips outside the overlay window remain clear.
    Returns False only when real IDE text/UI visibly encroaches on >= 2 outer sides (or opaque stage left IDE).
    """
    cw, ch = gray_img.size
    rx0 = parked_rect[0] - origin_x
    ry0 = parked_rect[1] - origin_y
    rx1 = parked_rect[2] - origin_x
    ry1 = parked_rect[3] - origin_y
    bw = max(1, rx1 - rx0)
    bh = max(1, ry1 - ry0)

    # Check overlap of the true OPAQUE circular stage footprint (matches engine3d.js `project()`)
    # so transparent margins overhanging an IDE wall/corner NEVER trigger false "off-window" relocations!
    disk_w, disk_h = stage_disk_size(bw, bh)
    pad_x = (bw - disk_w) // 2
    pad_y = (bh - disk_h) // 2
    dx0, dy0, dx1, dy1 = rx0 + pad_x, ry0 + pad_y, rx1 - pad_x, ry1 - pad_y
    dw = max(1, dx1 - dx0)
    dh = max(1, dy1 - dy0)
    ov_w = max(0, min(dx1, cw) - max(dx0, 0))
    ov_h = max(0, min(dy1, ch) - max(dy0, 0))
    if (ov_w * ov_h) < (dw * dh * 0.55):
        return False

    # Inspect strictly OUTSIDE `parked_rect` (4px safety gap so IdleCrews's own pills/thought clouds NEVER trigger!)
    gap = 4
    strips = [
        (max(0, rx0), max(0, ry0 - gap - halo_px), min(cw, rx1), max(0, ry0 - gap)),        # top outer halo
        (max(0, rx0), min(ch, ry1 + gap), min(cw, rx1), min(ch, ry1 + gap + halo_px)),      # bottom outer halo
        (max(0, rx0 - gap - halo_px), max(0, ry0), max(0, rx0 - gap), min(ch, ry1)),        # left outer halo
        (min(cw, rx1 + gap), max(0, ry0), min(cw, rx1 + gap + halo_px), min(ch, ry1)),      # right outer halo
    ]

    checked = 0
    blocked = 0
    severe_blocked = 0
    for sbox in strips:
        st = _strip_stats(gray_img, sbox)
        if st is None:
            continue
        checked += 1
        mean, std = st
        eb = _strip_edge_busy(gray_img, sbox) or 0.0
        is_clean_bg = (mean <= 76.0) or (mean >= 196.0) or (mean >= 2.0 and std < 2.2)
        luma_ok = True if expected_luma is None else (abs(mean - expected_luma) <= max_luma_drift)
        if std > max_std or eb >= 0.14 or not is_clean_bg or not luma_ok:
            blocked += 1
            if std > (max_std * 1.45) and eb >= 0.22:
                severe_blocked += 1

    if checked == 0:
        return True
    if checked == 1:
        # Corner/full-height pocket with only 1 visible interior border -> require severe active text encroachment!
        return severe_blocked == 0
    # Require >= 2 blocked outer sides (even in corners where checked == 2!) so a single static IDE divider
    # sitting beside a corner-parked overlay NEVER triggers false ping-pong!
    return blocked < 2


def is_parked_spot_still_clear(
    parked_rect: Tuple[int, int, int, int],
    expected_luma: Optional[float] = None,
    title_keywords: Tuple[str, ...] = DEFAULT_HOST_TITLES,
) -> bool:
    """Live Windows check: returns True if the currently parked spot is still clear (stay put!)."""
    if ImageGrab is None:
        return True
    win = find_target_window_rect(title_keywords)
    if win is None:
        return True  # Target IDE minimized/hidden -> stay calmly put!
    wl, wt, wr, wb, _ = win
    crop_l, crop_t, crop_r, crop_b = _clamp_crop_to_monitor_work(wl + 12, wt + 48, wr - 12, wb - 96)
    if crop_r - crop_l < 100 or crop_b - crop_t < 100:
        return True

    # Only capture the tight bounding box around the parked spot + halo (super fast!)
    halo = 24
    gl = max(crop_l, parked_rect[0] - halo)
    gt = max(crop_t, parked_rect[1] - halo)
    gr = min(crop_r, parked_rect[2] + halo)
    gb = min(crop_b, parked_rect[3] + halo)
    if gr - gl < 40 or gb - gt < 40:
        return False  # Parked spot fell outside the IDE window -> relocate!

    try:
        img = ImageGrab.grab(bbox=(gl, gt, gr, gb), all_screens=True).convert("L")
    except Exception:
        return True

    return is_spot_perimeter_clear_in_image(
        gray_img=img,
        origin_x=gl,
        origin_y=gt,
        parked_rect=parked_rect,
        expected_luma=expected_luma,
        halo_px=20,
    )


def find_blank_in_image(
    gray_img,
    origin_x: int,
    origin_y: int,
    overlay_w: int = 380,
    overlay_h: int = 270,
    exclude_rect: Optional[Tuple[int, int, int, int]] = None,
    target_window: str = "screen",
    max_std_dev: float = 9.5,
) -> Optional[BlankSpot]:
    """Pure pixel-variance blank-zone finder on any PIL grayscale image (~5 ms, 0 AI tokens)."""
    crop_w, crop_h = gray_img.size
    if crop_w < overlay_w or crop_h < overlay_h:
        return None

    scale = 160.0 / max(1, crop_w)
    gw = max(20, int(round(crop_w * scale)))
    gh = max(16, int(round(crop_h * scale)))
    small = gray_img.resize((gw, gh))
    pix = list(small.getdata())

    box_w = max(4, int(round(overlay_w * scale)))
    box_h = max(4, int(round(overlay_h * scale)))
    if box_w >= gw or box_h >= gh:
        return None

    sat = [0.0] * ((gw + 1) * (gh + 1))
    sat2 = [0.0] * ((gw + 1) * (gh + 1))
    stride = gw + 1
    for y in range(gh):
        row_sum = 0.0
        row_sum2 = 0.0
        row_off = y * gw
        cur_off = (y + 1) * stride
        prev_off = y * stride
        for x in range(gw):
            v = float(pix[row_off + x])
            row_sum += v
            row_sum2 += v * v
            sat[cur_off + x + 1] = sat[prev_off + x + 1] + row_sum
            sat2[cur_off + x + 1] = sat2[prev_off + x + 1] + row_sum2

    area = float(box_w * box_h)
    # Build fast crisp high-res text/UI edge SAT so startup autofit NEVER averages 81% empty + 19% text!
    sat_edge = [0.0] * ((gw + 1) * (gh + 1))
    if Image is not None and ImageChops is not None and crop_w >= gw * 2 and crop_h >= gh * 2:
        mw = min(crop_w, gw * 4)
        mh = min(crop_h, gh * 4)
        resample_bi = getattr(getattr(Image, "Resampling", Image), "BILINEAR", 2)
        resample_box = getattr(getattr(Image, "Resampling", Image), "BOX", 4)
        mid = gray_img.resize((mw, mh), resample_bi)
        dx_i = ImageChops.difference(mid.crop((0, 0, mw - 1, mh)), mid.crop((1, 0, mw, mh)))
        dy_i = ImageChops.difference(mid.crop((0, 0, mw, mh - 1)), mid.crop((0, 1, mw, mh)))
        edge_hi = ImageChops.lighter(
            dx_i.crop((0, 0, mw - 1, mh - 1)),
            dy_i.crop((0, 0, mw - 1, mh - 1)),
        ).point(_HI_EDGE_LUT)
        epix = list(edge_hi.resize((gw, gh), resample_box).getdata())
    else:
        epix = [0] * (gw * gh)
        for y in range(gh):
            roff = y * gw
            poff = (y - 1) * gw if y > 0 else roff
            for x in range(gw):
                p = pix[roff + x]
                pl = pix[roff + (x - 1)] if x > 0 else p
                pu = pix[poff + x]
                em = abs(p - pl) + abs(p - pu)
                epix[roff + x] = 255 if em >= 14 else 0
    for y in range(gh):
        erow = 0.0
        row_off = y * gw
        cur_off = (y + 1) * stride
        prev_off = y * stride
        for x in range(gw):
            erow += epix[row_off + x] / 255.0
            sat_edge[cur_off + x + 1] = sat_edge[prev_off + x + 1] + erow

    wing_x = max(2, int(round(box_w * 0.05)))
    wing_y = max(2, int(round(box_h * 0.05)))
    best_score = float("inf")
    best: Optional[BlankSpot] = None

    step = 2
    for gy in range(0, gh - box_h + 1, step):
        y0, y1 = gy * stride, (gy + box_h) * stride
        yt1 = (gy + wing_y) * stride
        yb0 = (gy + box_h - wing_y) * stride
        for gx in range(0, gw - box_w + 1, step):
            x0, x1 = gx, gx + box_w
            s1 = sat[y1 + x1] - sat[y0 + x1] - sat[y1 + x0] + sat[y0 + x0]
            s2 = sat2[y1 + x1] - sat2[y0 + x1] - sat2[y1 + x0] + sat2[y0 + x0]
            mean = s1 / area
            var = max(0.0, (s2 / area) - (mean * mean))
            std = math.sqrt(var)
            if std > max_std_dev:
                continue

            # Reject boxes containing crisp text/sidebar/minimap strokes OR any outer wing slicing into code/chat!
            edge_avg = (sat_edge[y1 + x1] - sat_edge[y0 + x1] - sat_edge[y1 + x0] + sat_edge[y0 + x0]) / area
            if edge_avg > 0.010:
                continue
            xl1 = x0 + wing_x
            xr0 = x1 - wing_x
            w_top = (sat_edge[yt1 + x1] - sat_edge[y0 + x1] - sat_edge[yt1 + x0] + sat_edge[y0 + x0]) / float(box_w * wing_y)
            w_bot = (sat_edge[y1 + x1] - sat_edge[yb0 + x1] - sat_edge[y1 + x0] + sat_edge[yb0 + x0]) / float(box_w * wing_y)
            w_lft = (sat_edge[y1 + xl1] - sat_edge[y0 + xl1] - sat_edge[y1 + x0] + sat_edge[y0 + x0]) / float(wing_x * box_h)
            w_rgt = (sat_edge[y1 + x1] - sat_edge[y0 + x1] - sat_edge[y1 + xr0] + sat_edge[y0 + xr0]) / float(wing_x * box_h)
            max_wing = max(w_top, w_bot, w_lft, w_rgt)
            if max_wing > 0.012:
                continue

            # Hard-reject pure #000000 off-screen zero-padding / black capture frames (luma < 1.5)!
            if mean < 1.5:
                continue
            is_clean_bg = (2.0 <= mean <= 65.0) or (mean >= 210.0) or (mean >= 2.0 and std < 2.2)
            bg_penalty = 0.0 if is_clean_bg else (5.5 if mean < 2.0 else 4.0)

            scr_x = int(round(origin_x + gx / scale))
            scr_y = int(round(origin_y + gy / scale))

            if exclude_rect is not None:
                ex0, ey0, ex1, ey1 = exclude_rect
                ov_x = max(0, min(scr_x + overlay_w, ex1) - max(scr_x, ex0))
                ov_y = max(0, min(scr_y + overlay_h, ey1) - max(scr_y, ey0))
                if ov_x * ov_y > (overlay_w * overlay_h * 0.25):
                    continue

            rx_frac = gx / max(1, gw - box_w)
            ry_frac = gy / max(1, gh - box_h)
            # Clean-First ALWAYS; gentle upper + outer-edge tie-breaker only when cleanliness matches!
            center_x_pen = (1.0 - abs(rx_frac - 0.5) * 2.0) * 0.30
            edge_bonus = ry_frac * 0.35 + center_x_pen + (1.0 - rx_frac) * 0.12

            score = std + edge_avg * 45.0 + max_wing * 20.0 + bg_penalty + edge_bonus
            if score < best_score:
                best_score = score
                best = BlankSpot(
                    x=scr_x,
                    y=scr_y,
                    width=overlay_w,
                    height=overlay_h,
                    std_dev=round(std, 2),
                    mean_luma=round(mean, 1),
                    target_window=target_window,
                )

    return best


def find_least_cluttered_in_image(
    gray_img,
    origin_x: int,
    origin_y: int,
    overlay_w: int = 380,
    overlay_h: int = 270,
    exclude_rect: Optional[Tuple[int, int, int, int]] = None,
    target_window: str = "screen",
) -> Optional[BlankSpot]:
    """Smart Edge-Density fallback when no 100% solid blank zone fits `overlay_w x overlay_h`.

    Uses the opaque circular stage footprint (~76% x 78%), excludes IdleCrews's own current circle,
    and picks the least-cluttered spot inside the IDE window (so large overlays like 1100x860 still
    escape busy chat columns instead of giving up!).
    """
    crop_w, crop_h = gray_img.size
    disk_w, disk_h = stage_disk_size(overlay_w, overlay_h)
    if crop_w < disk_w + 16 or crop_h < disk_h + 16:
        return None

    exclude_disk = None
    cur_ring_busy = None
    cur_off_window = False
    if exclude_rect is not None:
        ex0, ey0, ex1, ey1 = exclude_rect
        ew = max(1, ex1 - ex0)
        eh = max(1, ey1 - ey0)
        exclude_disk = ((ex0 + ex1) * 0.5, ey0 + eh * 0.52, ew * 0.42, eh * 0.42)
        rx0, ry0, rx1, ry1 = ex0 - origin_x, ey0 - origin_y, ex1 - origin_x, ey1 - origin_y
        ov_w = max(0, min(rx1, crop_w) - max(rx0, 0))
        ov_h = max(0, min(ry1, crop_h) - max(ry0, 0))
        cur_off_window = (ov_w * ov_h) < (ew * eh * 0.45)
        mx = max(12, int(ew * 0.115))
        my = max(12, int(eh * 0.105))
        ring_vals = []
        for ibox in (
            (max(0, rx0), max(0, ry0), min(crop_w, rx0 + mx), min(crop_h, ry1)),
            (max(0, rx1 - mx), max(0, ry0), min(crop_w, rx1), min(crop_h, ry1)),
            (max(0, rx0 + mx), max(0, ry0), min(crop_w, rx1 - mx), min(crop_h, ry0 + my)),
            (max(0, rx0 + mx), max(0, ry1 - my), min(crop_w, rx1 - mx), min(crop_h, ry1)),
        ):
            eb = _strip_edge_busy(gray_img, ibox)
            if eb is not None:
                ring_vals.append(eb)
        if ring_vals:
            cur_ring_busy = max(ring_vals)

    gw, gh, sat_valid, sat_busy, sat_edge = _build_edge_sats(
        gray_img=gray_img,
        origin_x=origin_x,
        origin_y=origin_y,
        mon_w=crop_w,
        mon_h=crop_h,
        exclude_disk=exclude_disk,
        grid_w=160,
        grid_h=90,
    )
    stride = gw + 1
    box_w = max(6, min(gw - 2, int(round(disk_w * gw / float(crop_w)))))
    box_h = max(6, min(gh - 2, int(round(disk_h * gh / float(crop_h)))))
    if box_w >= gw or box_h >= gh:
        return None

    pad_x = (overlay_w - disk_w) // 2
    pad_y = (overlay_h - disk_h) // 2

    best_score = float("inf")
    best: Optional[BlankSpot] = None
    step = 2
    for gy in range(0, gh - box_h + 1, step):
        for gx in range(0, gw - box_w + 1, step):
            valid = _query_sat(sat_valid, stride, gx, gy, gx + box_w, gy + box_h)
            if valid < max(16, int(box_w * box_h * 0.35)):
                continue
            busy = _query_sat(sat_busy, stride, gx, gy, gx + box_w, gy + box_h)
            esum = _query_sat(sat_edge, stride, gx, gy, gx + box_w, gy + box_h)
            busy_ratio = busy / float(valid)
            edge_norm = min(1.0, (esum / float(valid)) / 28.0)
            disk_clutter = 0.65 * busy_ratio + 0.35 * edge_norm

            disk_x = int(round(origin_x + gx * (crop_w / float(gw))))
            disk_y = int(round(origin_y + gy * (crop_h / float(gh))))
            # Strictly clamp inside host window so fixed-size overlays NEVER spill onto Monitor 2!
            scr_x = max(origin_x, min(origin_x + crop_w - overlay_w, disk_x - pad_x))
            scr_y = max(origin_y, min(origin_y + crop_h - overlay_h, disk_y - pad_y))

            # Also score full visible rect so top/side wings don't slice into dense text just to climb higher!
            fx0 = max(0, min(gw - 1, int((scr_x - origin_x) * gw / float(crop_w))))
            fy0 = max(0, min(gh - 1, int((scr_y - origin_y) * gh / float(crop_h))))
            fx1 = max(fx0 + 1, min(gw, int(math.ceil((scr_x + overlay_w - origin_x) * gw / float(crop_w)))))
            fy1 = max(fy0 + 1, min(gh, int(math.ceil((scr_y + overlay_h - origin_y) * gh / float(crop_h)))))
            fvalid = _query_sat(sat_valid, stride, fx0, fy0, fx1, fy1)
            if fvalid > 0:
                fbusy = _query_sat(sat_busy, stride, fx0, fy0, fx1, fy1) / float(fvalid)
                fedge = min(1.0, (_query_sat(sat_edge, stride, fx0, fy0, fx1, fy1) / float(fvalid)) / 28.0)
                full_clutter = 0.65 * fbusy + 0.35 * fedge
            else:
                full_clutter = disk_clutter
            clutter = 0.55 * disk_clutter + 0.45 * full_clutter

            if exclude_rect is not None:
                ex0, ey0, ex1, ey1 = exclude_rect
                # Must shift meaningfully away from the currently blocked spot!
                cur_cx, cur_cy = (ex0 + ex1) * 0.5, (ey0 + ey1) * 0.5
                new_cx, new_cy = scr_x + overlay_w * 0.5, scr_y + overlay_h * 0.5
                if math.hypot(new_cx - cur_cx, new_cy - cur_cy) < max(180.0, min(disk_w, disk_h) * 0.40):
                    continue

            # Clean-First ALWAYS; gentle upper + outer margin tie-breaker only when cleanliness matches!
            rx_frac = gx / max(1, gw - box_w)
            ry_frac = gy / max(1, gh - box_h)
            ex = abs(rx_frac - 0.5) * 2.0
            center_pen = (1.0 - ex) * 0.018 + ry_frac * 0.014
            score = clutter + center_pen
            if score < best_score:
                best_score = score
                best = BlankSpot(
                    x=scr_x,
                    y=scr_y,
                    width=overlay_w,
                    height=overlay_h,
                    std_dev=round(clutter * 100.0, 2),
                    mean_luma=32.0,
                    target_window=target_window,
                )

    # Anti-ping-pong guard: only relocate in cluttered fallback if destination is genuinely cleaner than current spot!
    if best is not None:
        # Measure real mean_luma of the winning region (fixes light-theme false perimeter failure!)
        bx0 = max(0, best.x - origin_x)
        by0 = max(0, best.y - origin_y)
        bx1 = min(crop_w, best.x + best.width - origin_x)
        by1 = min(crop_h, best.y + best.height - origin_y)
        st_luma = _strip_stats(gray_img, (bx0, by0, bx1, by1))
        if st_luma is not None:
            best = BlankSpot(
                x=best.x,
                y=best.y,
                width=best.width,
                height=best.height,
                std_dev=best.std_dev,
                mean_luma=round(st_luma[0], 1),
                target_window=best.target_window,
            )
    if best is not None and not cur_off_window and cur_ring_busy is not None:
        best_clutter = best.std_dev / 100.0
        if best_clutter >= max(0.06, cur_ring_busy - 0.05):
            return None

    return best


def find_best_blank_spot(
    overlay_w: int = 380,
    overlay_h: int = 270,
    exclude_rect: Optional[Tuple[int, int, int, int]] = None,
    title_keywords: Tuple[str, ...] = DEFAULT_HOST_TITLES,
    max_std_dev: float = 11.0,
) -> Optional[BlankSpot]:
    """Scan the target AI window for the cleanest blank zone (or least-cluttered fallback for large overlays!)."""
    if ImageGrab is None:
        return None

    win = find_target_window_rect(title_keywords)
    if win is None:
        return None
    wl, wt, wr, wb, title = win
    bot_inset = max(96, min(148, int((wb - wt) * 0.11)))
    crop_l, crop_t, crop_r, crop_b = _clamp_crop_to_monitor_work(wl + 16, wt + 52, wr - 16, wb - bot_inset)
    crop_w = crop_r - crop_l
    crop_h = crop_b - crop_t
    if crop_w < 260 or crop_h < 220:
        return None

    try:
        img = ImageGrab.grab(bbox=(crop_l, crop_t, crop_r, crop_b), all_screens=True).convert("L")
    except Exception:
        return None

    # Pass 1: Look for a truly solid blank pocket matching the exact opaque circular stage footprint!
    disk_w, disk_h = stage_disk_size(overlay_w, overlay_h)
    pad_x = (overlay_w - disk_w) // 2
    pad_y = (overlay_h - disk_h) // 2
    excl_disk = None
    if exclude_rect is not None:
        excl_disk = (exclude_rect[0] + pad_x, exclude_rect[1] + pad_y, exclude_rect[2] - pad_x, exclude_rect[3] - pad_y)
    if crop_w >= disk_w and crop_h >= disk_h:
        strict = find_blank_in_image(
            gray_img=img,
            origin_x=crop_l,
            origin_y=crop_t,
            overlay_w=disk_w,
            overlay_h=disk_h,
            exclude_rect=excl_disk,
            target_window=title,
            max_std_dev=max_std_dev,
        )
        if strict is not None:
            # Clamp strictly inside safe workspace crop_rect (ZERO Monitor-2 spill, ZERO titlebar/chat-bar overlap!)
            clamped_x = max(crop_l, min(max(crop_l, crop_r - overlay_w), strict.x - pad_x))
            clamped_y = max(crop_t, min(max(crop_t, crop_b - overlay_h), strict.y - pad_y))
            return BlankSpot(
                x=clamped_x,
                y=clamped_y,
                width=overlay_w,
                height=overlay_h,
                std_dev=strict.std_dev,
                mean_luma=strict.mean_luma,
                target_window=strict.target_window,
            )

    # Pass 2: No 100% solid pocket fits (e.g. huge 1100x860 overlay or busy split IDE) -> pick least-cluttered zone!
    return find_least_cluttered_in_image(
        gray_img=img,
        origin_x=crop_l,
        origin_y=crop_t,
        overlay_w=overlay_w,
        overlay_h=overlay_h,
        exclude_rect=exclude_rect,
        target_window=title,
    )


AUTOFIT_TIERS: Tuple[Tuple[int, int], ...] = (
    (1120, 960),
    (1000, 860),
    (880, 760),
    (780, 680),
    (700, 612),
    (620, 540),
    (540, 472),
    (460, 400),
    (380, 328),
)


def find_blank_autofit_in_image(
    gray_img,
    origin_x: int,
    origin_y: int,
    exclude_rect: Optional[Tuple[int, int, int, int]] = None,
    target_window: str = "screen",
    max_std_dev: float = 9.5,
    margin: int = 12,
    min_w: int = 352,
    min_h: int = 268,
) -> Optional[BlankSpot]:
    """Find the LARGEST clean blank zone (from 1120x960 down to DPI-scaled min_w x min_h) — maximize size first, shrink ONLY if forced!"""
    for w, h in AUTOFIT_TIERS:
        if w < min_w or h < min_h:
            continue
        spot = find_blank_in_image(
            gray_img=gray_img,
            origin_x=origin_x,
            origin_y=origin_y,
            overlay_w=w + margin * 2,
            overlay_h=h + margin * 2,
            exclude_rect=exclude_rect,
            target_window=target_window,
            max_std_dev=max_std_dev,
        )
        if spot is not None:
            return BlankSpot(
                x=spot.x + margin,
                y=spot.y + margin,
                width=w,
                height=h,
                std_dev=spot.std_dev,
                mean_luma=spot.mean_luma,
                target_window=spot.target_window,
            )
    return None


def find_best_blank_spot_autofit(
    exclude_rect: Optional[Tuple[int, int, int, int]] = None,
    title_keywords: Tuple[str, ...] = DEFAULT_HOST_TITLES,
    max_std_dev: float = 11.0,
    min_w: int = 352,
    min_h: int = 268,
) -> Optional[BlankSpot]:
    """Live Windows Auto-Fit scanner: grabs target IDE once and picks the largest clean blank pocket."""
    if ImageGrab is None:
        return None
    win = find_target_window_rect(title_keywords)
    if win is None:
        return None
    wl, wt, wr, wb, title = win
    bot_inset = max(110, min(160, int((wb - wt) * 0.12)))
    crop_l, crop_t, crop_r, crop_b = _clamp_crop_to_monitor_work(wl + 16, wt + 52, wr - 16, wb - bot_inset)
    if (crop_r - crop_l) < max(460, min_w) or (crop_b - crop_t) < max(340, min_h):
        return None
    try:
        img = ImageGrab.grab(bbox=(crop_l, crop_t, crop_r, crop_b), all_screens=True).convert("L")
    except Exception:
        return None
    return find_blank_autofit_in_image(
        gray_img=img,
        origin_x=crop_l,
        origin_y=crop_t,
        exclude_rect=exclude_rect,
        target_window=title,
        max_std_dev=max_std_dev,
        min_w=min_w,
        min_h=min_h,
    )


@dataclass
class DodgeSpot:
    """Smart Dodge destination returned in full Win32 window coordinates (wx, wy)."""

    wx: int
    wy: int
    clutter: float
    dist_px: float
    tier: int  # 0 = clean mouse clearance, 1 = outside disk, 2 = max-escape fallback
    used_vision: bool


def _generate_dodge_candidates(
    work_rect: Tuple[int, int, int, int],
    win_w: int,
    win_h: int,
    side_crop: int,
    top_crop: int,
    bot_crop: int,
) -> List[Tuple[int, int]]:
    """Build an adaptive candidate grid across the monitor work area sized to the overlay's actual dimensions."""
    wl, wt, wr, wb = work_rect
    # Keep the entire visible canvas strictly inside the current monitor's work area (zero past-edge tuck):
    # 1:1 square overlays scale 3D projection by min(w, h) leaving ~0.4% horizontal margin, and labels clamp
    # within 6px of canvas edges — any past-edge inset bleeds real stage pixels onto adjacent monitors or the Taskbar!
    inset_x = 0
    inset_y = 0

    x_min = wl - side_crop - inset_x
    x_max = wr - win_w + side_crop + inset_x
    y_min = wt - top_crop - inset_y
    y_max = wb - win_h + bot_crop + inset_y

    if x_max <= x_min + 24:
        xs = [int(round((x_min + x_max) * 0.5))]
    else:
        span_x = x_max - x_min
        cols = 9 if span_x >= 960 else (7 if span_x >= 560 else (5 if span_x >= 260 else 3))
        xs = [int(round(x_min + span_x * (i / float(cols - 1)))) for i in range(cols)]

    if y_max <= y_min + 24:
        ys = [int(round((y_min + y_max) * 0.5))]
    else:
        span_y = y_max - y_min
        rows = 5 if span_y >= 480 else (4 if span_y >= 280 else (3 if span_y >= 140 else 2))
        ys = [int(round(y_min + span_y * (j / float(rows - 1)))) for j in range(rows)]

    out: List[Tuple[int, int]] = []
    seen = set()
    for y in ys:
        for x in xs:
            if (x, y) not in seen:
                seen.add((x, y))
                out.append((x, y))
    return out


def _build_edge_sats(
    gray_img,
    origin_x: int,
    origin_y: int,
    mon_w: int,
    mon_h: int,
    exclude_disk: Optional[Tuple[float, float, float, float]] = None,
    grid_w: int = 160,
    grid_h: int = 90,
) -> Tuple[int, int, List[int], List[int], List[int]]:
    """Build high-res anti-aliased 2D edge integral images (valid, busy, edge magnitude) in ~15 ms on 1440p."""
    gw = max(32, min(grid_w, gray_img.size[0]))
    gh = max(24, min(grid_h, gray_img.size[1]))

    # Compute crisp high-res text/UI edges BEFORE downsampling to gw x gh (prevents 12-16px IDE text on
    # 1440p/4K monitors from blurring into flat gray when resized directly to 160x90!).
    use_hi_edge = False
    hi_epix: Optional[List[int]] = None
    if Image is not None and ImageChops is not None and gray_img.size[0] >= gw * 2 and gray_img.size[1] >= gh * 2:
        try:
            mw = min(gray_img.size[0], gw * 4)
            mh = min(gray_img.size[1], gh * 4)
            resample_bi = getattr(getattr(Image, "Resampling", Image), "BILINEAR", 2)
            resample_box = getattr(getattr(Image, "Resampling", Image), "BOX", 4)
            mid = gray_img.resize((mw, mh), resample_bi)
            dx_i = ImageChops.difference(mid.crop((0, 0, mw - 1, mh)), mid.crop((1, 0, mw, mh)))
            dy_i = ImageChops.difference(mid.crop((0, 0, mw, mh - 1)), mid.crop((0, 1, mw, mh)))
            edge_hi = ImageChops.lighter(
                dx_i.crop((0, 0, mw - 1, mh - 1)),
                dy_i.crop((0, 0, mw - 1, mh - 1)),
            ).point(_HI_EDGE_LUT)
            hi_epix = list(edge_hi.resize((gw, gh), resample_box).getdata())
            use_hi_edge = True
        except Exception:
            use_hi_edge = False

    pix = None if use_hi_edge else list(gray_img.resize((gw, gh)).getdata())

    stride = gw + 1
    sat_valid = [0] * ((gh + 1) * stride)
    sat_busy = [0] * ((gh + 1) * stride)
    sat_edge = [0] * ((gh + 1) * stride)

    # Precompute excluded overlay circle in grid coordinates so IdleCrews's OWN beans never skew clutter!
    ex_cx = ex_cy = ex_rx = ex_ry = 0.0
    has_ex = False
    if exclude_disk is not None:
        dcx, dcy, drx, dry = exclude_disk
        if drx > 1.0 and dry > 1.0:
            ex_cx = (dcx - origin_x) * (gw / max(1.0, float(mon_w)))
            ex_cy = (dcy - origin_y) * (gh / max(1.0, float(mon_h)))
            ex_rx = max(2.0, drx * (gw / max(1.0, float(mon_w))) + 1.0)
            ex_ry = max(2.0, dry * (gh / max(1.0, float(mon_h))) + 1.0)
            has_ex = True

    for y in range(gh):
        row_off = y * gw
        prev_row_off = (y - 1) * gw if y > 0 else row_off
        sat_row = (y + 1) * stride
        sat_prev = y * stride
        rv = 0
        rb = 0
        re = 0
        for x in range(gw):
            inside_self = False
            if has_ex:
                dx = (x + 0.5 - ex_cx) / ex_rx
                dy = (y + 0.5 - ex_cy) / ex_ry
                if (dx * dx + dy * dy) <= 1.0:
                    inside_self = True
            if not inside_self:
                rv += 1
                if use_hi_edge and hi_epix is not None:
                    ev = hi_epix[row_off + x]
                    if ev >= 16:
                        rb += 1
                    em = ev >> 2
                    re += em if em < 64 else 64
                else:
                    assert pix is not None
                    p = pix[row_off + x]
                    pl = pix[row_off + (x - 1)] if x > 0 else p
                    pu = pix[prev_row_off + x]
                    emag = abs(p - pl) + abs(p - pu)
                    if emag >= 14:
                        rb += 1
                    re += emag if emag < 64 else 64
            idx = sat_row + x + 1
            up = sat_prev + x + 1
            sat_valid[idx] = sat_valid[up] + rv
            sat_busy[idx] = sat_busy[up] + rb
            sat_edge[idx] = sat_edge[up] + re

    return gw, gh, sat_valid, sat_busy, sat_edge


def _query_sat(sat: List[int], stride: int, x0: int, y0: int, x1: int, y1: int) -> int:
    return sat[y1 * stride + x1] - sat[y0 * stride + x1] - sat[y1 * stride + x0] + sat[y0 * stride + x0]


def find_best_dodge_spot_in_image(
    gray_img,
    work_rect: Tuple[int, int, int, int],
    cur_rect: Tuple[int, int, int, int],
    mouse_pos: Tuple[int, int],
    side_crop: int = 8,
    top_crop: int = 42,
    bot_crop: int = 8,
    recent_spots: Optional[List[Tuple[int, int]]] = None,
) -> Optional[DodgeSpot]:
    """Choose the best Dodge Mouse spot: ALWAYS escapes cursor first, then minimizes UI/button clutter for current size.

    When `recent_spots` is provided, penalizes just-visited spots so repeated mouse pokes bounce playfully around
    the whole screen (e.g. TR -> BL -> TL -> BR -> TC) instead of rigid A <-> B ping-pong!
    Works with pure grayscale image in RAM (`gray_img=None` falls back to geometric escape cleanly).
    """
    wl, wt, wr, wb = work_rect
    mon_w = max(320, wr - wl)
    mon_h = max(240, wb - wt)
    mon_diag = math.hypot(mon_w, mon_h)

    cl, ct, cr, cb = cur_rect
    win_w = max(200, cr - cl)
    win_h = max(200, cb - ct)
    vis_w = max(160, win_w - side_crop * 2)
    vis_h = max(160, win_h - top_crop - bot_crop)
    disk_w, disk_h = stage_disk_size(vis_w, vis_h)
    rx = max(55.0, disk_w * 0.48)
    ry = max(55.0, disk_h * 0.48)
    mx, my = mouse_pos

    cur_dcx = cl + win_w * 0.50
    cur_dcy = ct + top_crop + vis_h * 0.52
    # Unit push vector away from cursor poke so ball bounces naturally away from the side you nudged!
    pdx, pdy = cur_dcx - mx, cur_dcy - my
    plen = math.hypot(pdx, pdy)
    push_ux, push_uy = (pdx / plen, pdy / plen) if plen >= 8.0 else (0.0, 0.0)

    candidates = _generate_dodge_candidates(work_rect, win_w, win_h, side_crop, top_crop, bot_crop)
    if not candidates:
        return None

    use_vision = gray_img is not None
    gw = gh = 0
    sat_valid: List[int] = []
    sat_busy: List[int] = []
    sat_edge: List[int] = []
    if use_vision:
        try:
            gw, gh, sat_valid, sat_busy, sat_edge = _build_edge_sats(
                gray_img=gray_img,
                origin_x=wl,
                origin_y=wt,
                mon_w=mon_w,
                mon_h=mon_h,
                exclude_disk=(cur_dcx, cur_dcy, rx * 1.16, ry * 1.16),
            )
        except Exception:
            use_vision = False

    min_shift = max(150.0, min(vis_w, vis_h) * 0.30)
    # Tight screens where window is nearly full width/height still allow sliding as far as possible
    max_possible_shift = max(math.hypot(wx - cl, wy - ct) for wx, wy in candidates)
    if max_possible_shift < min_shift:
        min_shift = max(40.0, max_possible_shift * 0.55)

    stride = gw + 1
    best_by_tier: dict[int, Tuple[float, DodgeSpot]] = {}

    for wx, wy in candidates:
        shift = math.hypot(wx - cl, wy - ct)
        if shift < min_shift:
            continue

        dcx = wx + win_w * 0.50
        dcy = wy + top_crop + vis_h * 0.52
        dist_px = math.hypot(dcx - mx, dcy - my)
        dist_norm = min(1.0, dist_px / max(1.0, mon_diag))

        # Mouse escape classification (Priority #1: NEVER park on top of the cursor!)
        ell_clear = (((mx - dcx) / (rx + 85.0)) ** 2 + ((my - dcy) / (ry + 85.0)) ** 2) > 1.0
        ell_outside = (((mx - dcx) / (rx + 16.0)) ** 2 + ((my - dcy) / (ry + 16.0)) ** 2) > 1.0
        tier = 0 if ell_clear else (1 if ell_outside else 2)

        # Clutter score over the opaque circular stage core footprint (excluding our own current disk!)
        clutter = 0.0
        if use_vision and gw > 0 and gh > 0:
            fx0 = max(wl, int(round(dcx - rx * 0.94)))
            fy0 = max(wt, int(round(dcy - ry * 0.94)))
            fx1 = min(wr, int(round(dcx + rx * 0.94)))
            fy1 = min(wb, int(round(dcy + ry * 0.94)))
            gx0 = max(0, min(gw - 1, int((fx0 - wl) * gw / mon_w)))
            gy0 = max(0, min(gh - 1, int((fy0 - wt) * gh / mon_h)))
            gx1 = max(gx0 + 1, min(gw, int(math.ceil((fx1 - wl) * gw / mon_w))))
            gy1 = max(gy0 + 1, min(gh, int(math.ceil((fy1 - wt) * gh / mon_h))))
            valid = _query_sat(sat_valid, stride, gx0, gy0, gx1, gy1)
            if valid >= 12:
                busy = _query_sat(sat_busy, stride, gx0, gy0, gx1, gy1)
                esum = _query_sat(sat_edge, stride, gx0, gy0, gx1, gy1)
                busy_ratio = busy / float(valid)
                edge_norm = min(1.0, (esum / float(valid)) / 28.0)
                clutter = 0.65 * busy_ratio + 0.35 * edge_norm
            else:
                # Candidate mostly sits on our own current area -> slightly discourage vs fresh spots
                clutter = 0.35

        # Gentle corner/edge preference without letting busy edges beat a spotless open interior pane
        ex = abs((dcx - wl) / float(mon_w) - 0.5) * 2.0
        ey = abs((dcy - wt) / float(mon_h) - 0.5) * 2.0
        center_pen = max(0.0, 1.0 - (ex + ey) * 0.5) * 0.065

        # Tie-breaker variety + cursor push-direction alignment among similarly clean spots
        # (never strong enough to push the overlay onto dense code/chat when a genuinely clean spot exists!)
        revisit_pen = 0.0
        if recent_spots:
            n_rec = len(recent_spots)
            for idx_r, (rx_p, ry_p) in enumerate(recent_spots):
                d_prev = math.hypot(wx - rx_p, wy - ry_p)
                if d_prev < max(260.0, min(vis_w, vis_h) * 0.55):
                    recency = (idx_r + 1) / float(n_rec)
                    revisit_pen = max(revisit_pen, 0.18 * recency * (1.0 - d_prev / max(260.0, min(vis_w, vis_h) * 0.55)))

        push_bonus = 0.0
        if recent_spots is not None and plen >= 8.0 and shift >= 1.0:
            move_ux, move_uy = (dcx - cur_dcx) / shift, (dcy - cur_dcy) / shift
            push_bonus = 0.060 * (move_ux * push_ux + move_uy * push_uy)

        if tier <= 1:
            # Cleanest blank space dominates; distance, corner preference, variety & push direction break ties!
            cost = clutter * 1.85 - dist_norm * 0.16 + center_pen + revisit_pen - push_bonus
        else:
            # Tiny screen / huge overlay where cursor overlap is unavoidable: escape distance dominates!
            cost = -dist_norm * 2.00 + clutter * 0.55 + center_pen + revisit_pen * 0.35

        spot = DodgeSpot(wx=int(wx), wy=int(wy), clutter=round(clutter, 4), dist_px=round(dist_px, 1), tier=tier, used_vision=use_vision)
        prev = best_by_tier.get(tier)
        if prev is None or cost < prev[0]:
            best_by_tier[tier] = (cost, spot)

    for t in (0, 1, 2):
        if t in best_by_tier:
            return best_by_tier[t][1]
    return None


def find_best_dodge_spot(
    work_rect: Tuple[int, int, int, int],
    cur_rect: Tuple[int, int, int, int],
    mouse_pos: Tuple[int, int],
    side_crop: int = 8,
    top_crop: int = 42,
    bot_crop: int = 8,
    allow_screen_scan: bool = True,
    recent_spots: Optional[List[Tuple[int, int]]] = None,
) -> Optional[DodgeSpot]:
    """Live Windows Smart Dodge picker (~15 ms RAM-only grayscale edge scan when consented; geometric fallback otherwise)."""
    gray_img = None
    if allow_screen_scan and ImageGrab is not None:
        wl, wt, wr, wb = work_rect
        if (wr - wl) >= 320 and (wb - wt) >= 240:
            try:
                gray_img = ImageGrab.grab(bbox=(wl, wt, wr, wb), all_screens=True).convert("L")
            except Exception:
                gray_img = None
    return find_best_dodge_spot_in_image(
        gray_img=gray_img,
        work_rect=work_rect,
        cur_rect=cur_rect,
        mouse_pos=mouse_pos,
        side_crop=side_crop,
        top_crop=top_crop,
        bot_crop=bot_crop,
        recent_spots=recent_spots,
    )


@dataclass(frozen=True)
class RingHealth:
    """Apples-to-apples LIVE instantaneous outer perimeter health of the currently parked overlay spot.

    Uses raw current-frame edge & 1-step change signals (ZERO slow sticky EMA!) so transient 1-frame
    tooltips/scrolls NEVER poison strike counters into false relocations.
    """

    median_busy: float = 0.0
    mean_busy: float = 0.0
    change_rate: float = 0.0
    off_window: bool = False
    ring_luma: float = 32.0
    # Per-side (top, bottom, left, right) top-35% LIVE busyness & change rate; -1.0 means off-window/unseen
    side_busy: Tuple[float, float, float, float] = (-1.0, -1.0, -1.0, -1.0)
    side_chg: Tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    max_side_busy: float = 0.0
    max_side_chg: float = 0.0

    @property
    def effective_pressure(self) -> float:
        """Apples-to-apples global outer-ring clutter pressure (never inflated by a single static divider wall!)."""
        return max(self.median_busy, self.mean_busy)


@dataclass
class RankedAnchor:
    """Long-term ranked blank-space anchor remembered across the session (#1 Primary Home -> #2 -> #3)."""

    rank: int
    x: int
    y: int
    width: int
    height: int
    cost: float
    border_cost: float
    max_side_cost: float
    longevity: float
    mean_luma: float
    target_window: str = "Antigravity"


def _top_fraction_mean(vals: List[float], frac: float = 0.35, min_k: int = 2) -> float:
    if not vals:
        return 0.0
    ordered = sorted(vals, reverse=True)
    k = min(len(ordered), max(min_k, int(math.ceil(len(ordered) * frac))))
    return sum(ordered[:k]) / float(k)


def _rect_overlap_frac(a: Tuple[int, int, int, int], b: Tuple[int, int, int, int]) -> float:
    """Overlap area divided by smaller rect area (0.0 = disjoint, 1.0 = contained)."""
    ox = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    oy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    if ox <= 0 or oy <= 0:
        return 0.0
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return (ox * oy) / float(min(area_a, area_b))


def _cursor_hits_rect(
    cursor_pos: Optional[Tuple[int, int]],
    x: int,
    y: int,
    w: int,
    h: int,
    pad: int = 36,
) -> bool:
    if cursor_pos is None:
        return False
    mx, my = cursor_pos
    return (x - pad) <= mx <= (x + w + pad) and (y - pad) <= my <= (y + h + pad)


class BlankPersistenceTracker:
    """Auto-Blank 2.0: Decoupled Live Intrusion Sensor + Long-Term Ranked Anchor Memory (~150 KB RAM, ~2 ms/sample, 0 AI tokens).

    Key architectural invariants:
    1. Live Intrusion Sensor (`_live_inst`, `_live_chg`) feeds `RingHealth` & strike counters with ZERO sticky EMA decay
       -> 1-frame tooltips/scroll blips NEVER cause 21-second ghost triggers!
    2. Long-Term Persistence & Longevity Heatmap (`_ema`, `_change_ema`, `_long_clean_hits`, `_long_obs`) learns which
       regions stay empty LONGEST across the whole session (~15 min horizon) and remembers Ranked Anchors (#1 Home -> #2 -> #3).
    3. Clean-First, then UPPER-First spatial scoring (users read & type near the bottom!) + strict host-window clamping
       (ZERO accidental spill onto Monitor 2!).
    4. Two-Tier calm escape: directional Local Nudge (`pick_local_nudge`, 120–300px) BEFORE ever considering a long jump,
       continuous IoU revisit decay (zero 274px cliff-surfing), strict destination cleanliness cap (zero frying-pan->fire jumps),
       and calm Return-to-Home #1 once the primary home stays spotless again!
    """

    def __init__(self, grid_w: int = 80, grid_h: int = 45) -> None:
        self.gw = grid_w
        self.gh = grid_h
        self._win_sig: Optional[Tuple[int, int, int, int]] = None
        self._grid_origin_sig: Optional[Tuple[int, int, int, int]] = None
        self._ema: List[float] = []
        self._change_ema: List[float] = []
        self._live_inst: List[float] = []
        self._live_chg: List[float] = []
        self._long_clean_hits: List[float] = []
        self._long_obs: List[float] = []
        self._prev_luma: List[float] = []
        self._clean_streak: List[int] = []
        self._seen: List[int] = []
        self._last_obs: List[int] = []
        self._luma: List[float] = []
        self.samples: int = 0
        self.last_ring_health: RingHealth = RingHealth()
        self.ranked_anchors: List[RankedAnchor] = []
        self._recent_spots: List[Tuple[float, int, int]] = []  # legacy compatibility
        self._recent_rects: List[Tuple[float, int, int, int, int]] = []  # (ts, x0, y0, x1, y1)

    def reset(self) -> None:
        self._win_sig = None
        self._grid_origin_sig = None
        self._ema = []
        self._change_ema = []
        self._live_inst = []
        self._live_chg = []
        self._long_clean_hits = []
        self._long_obs = []
        self._prev_luma = []
        self._clean_streak = []
        self._seen = []
        self._last_obs = []
        self._luma = []
        self.samples = 0
        self.last_ring_health = RingHealth()
        self.ranked_anchors = []
        self._last_gray_capture = None
        self._recent_spots.clear()
        self._recent_rects.clear()

    def record_move(self, rect: Tuple[int, int, int, int], now: float) -> None:
        cx = int((rect[0] + rect[2]) * 0.5)
        cy = int((rect[1] + rect[3]) * 0.5)
        self._recent_spots = [(ts, x, y) for ts, x, y in self._recent_spots if (now - ts) <= 300.0]
        self._recent_spots.append((now, cx, cy))
        self._recent_rects = [r for r in self._recent_rects if (now - r[0]) <= 300.0]
        self._recent_rects.append((now, int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])))

    def _revisit_penalty(self, scr_x: int, scr_y: int, w: int, h: int, now: float) -> float:
        """Continuous time-decayed overlap penalty over 300s (eliminates 274px radius cliff-surfing!)."""
        if now <= 0.0 or not self._recent_rects:
            return 0.0
        cand = (scr_x, scr_y, scr_x + w, scr_y + h)
        pen = 0.0
        for ts, rx0, ry0, rx1, ry1 in self._recent_rects:
            dt = now - ts
            if dt < 0.0 or dt > 300.0:
                continue
            ov = _rect_overlap_frac(cand, (rx0, ry0, rx1, ry1))
            if ov > 0.12:
                pen = max(pen, 0.55 * ov * math.exp(-dt / 180.0))
        return pen

    def _clamp_rect_to_host(self, scr_x: int, scr_y: int, w: int, h: int) -> Tuple[int, int]:
        """Strictly keep overlay inside host IDE safe workspace crop_rect (supports positive AND negative multi-monitor X/Y!)."""
        if self._win_sig is None:
            return scr_x, scr_y
        cl, ct, cr, cb = self._win_sig
        min_x = cl
        max_x = max(min_x, cr - w)
        min_y = ct
        max_y = max(min_y, cb - h)
        return max(min_x, min(max_x, scr_x)), max(min_y, min(max_y, scr_y))

    def _ensure_grid(self, crop_rect: Tuple[int, int, int, int]) -> None:
        if self._win_sig is not None and self._grid_origin_sig is not None:
            ol, ot, or_, ob = self._grid_origin_sig
            cl, ct, cr, cb = crop_rect
            # Compare against immutable _grid_origin_sig (<= 16px) so repeated small window drags NEVER silently drift the heatmap!
            if abs((cr - cl) - (or_ - ol)) <= 16 and abs((cb - ct) - (ob - ot)) <= 16 and abs(cl - ol) <= 16 and abs(ct - ot) <= 16:
                self._win_sig = crop_rect
                return
        self._win_sig = crop_rect
        self._grid_origin_sig = crop_rect
        n = self.gw * self.gh
        # Neutral initial prior (0.28) -> zones must PROVE themselves clean & static across multiple samples!
        self._ema = [0.28] * n
        self._change_ema = [0.0] * n
        self._live_inst = [0.0] * n
        self._live_chg = [0.0] * n
        self._long_clean_hits = [0.0] * n
        self._long_obs = [0.0] * n
        self._prev_luma = [32.0] * n
        self._clean_streak = [0] * n
        self._seen = [0] * n
        self._last_obs = [0] * n
        self._luma = [32.0] * n
        self.samples = 0
        self.last_ring_health = RingHealth()
        self.ranked_anchors = []
        self._last_gray_capture = None
        self._recent_spots.clear()
        self._recent_rects.clear()

    @staticmethod
    def _is_disk_off_window(
        rect: Optional[Tuple[int, int, int, int]],
        crop_rect: Tuple[int, int, int, int],
    ) -> bool:
        """Check whether IdleCrews's opaque circular stage left the IDE window."""
        if rect is None:
            return False
        ol, ot, or_, ob = rect
        cl, ct, cr, cb = crop_rect
        bw = max(1, or_ - ol)
        bh = max(1, ob - ot)
        disk_w, disk_h = stage_disk_size(bw, bh)
        px = (bw - disk_w) // 2
        py = (bh - disk_h) // 2
        dl, dt, dr, db = ol + px, ot + py, or_ - px, ob - py
        dw = max(1, dr - dl)
        dh = max(1, db - dt)
        ov_w = max(0, min(dr, cr) - max(dl, cl))
        ov_h = max(0, min(db, cb) - max(dt, ct))
        return (ov_w * ov_h) < (dw * dh * 0.55)

    def update_from_image(
        self,
        gray_img,
        crop_rect: Tuple[int, int, int, int],
        cur_overlay_rect: Optional[Tuple[int, int, int, int]] = None,
    ) -> float:
        """Ingest one grayscale IDE frame into BOTH the Live Sensor and Long-Term Heatmap; returns live median ring busyness."""
        self._ensure_grid(crop_rect)
        cl, ct, cr, cb = crop_rect
        cw = max(1, cr - cl)
        ch = max(1, cb - ct)
        gw, gh = self.gw, self.gh

        # Compute crisp high-res text/UI stroke density at 6x grid (384x216, ~4.8 ms in pure C) so 12-22px code/chat
        # lines NEVER blur into uniform gray, PLUS 2x coarse step-edge energy for solid panel borders!
        sw, sh = gw * 2, gh * 2
        hi_pix: Optional[List[int]] = None
        if Image is not None and ImageChops is not None:
            mw, mh = gw * 6, gh * 6
            resample_bi = getattr(getattr(Image, "Resampling", Image), "BILINEAR", 2)
            resample_box = getattr(getattr(Image, "Resampling", Image), "BOX", 4)
            mid = gray_img.resize((mw, mh), resample_bi)
            dx_img = ImageChops.difference(mid.crop((0, 0, mw - 1, mh)), mid.crop((1, 0, mw, mh)))
            dy_img = ImageChops.difference(mid.crop((0, 0, mw, mh - 1)), mid.crop((0, 1, mw, mh)))
            edge_hi = ImageChops.lighter(
                dx_img.crop((0, 0, mw - 1, mh - 1)),
                dy_img.crop((0, 0, mw - 1, mh - 1)),
            ).point(_HI_EDGE_LUT)
            hi_pix = list(edge_hi.resize((gw, gh), resample_box).getdata())
            small = mid.resize((sw, sh), resample_box)
        else:
            small = gray_img.resize((sw, sh))
        pix = list(small.getdata())

        # Reject all-black frames (Win+L Lock Screen, UAC secure desktop, display sleep, RDP disconnect, DRM)!
        # Prevents wiping learned long-term anchors and avoids false unlock luma-delta storms!
        if pix:
            black_cnt = sum(1 for v in pix if v < 2)
            if (black_cnt / float(len(pix))) >= 0.96:
                return self.last_ring_health.median_busy

        # Exclusion box for IdleCrews's OWN current window (+8px margin -> 0% self-contamination!)
        ex0 = ey0 = ex1 = ey1 = -1
        if cur_overlay_rect is not None:
            ol, ot, or_, ob = cur_overlay_rect
            ex0 = int((ol - 8 - cl) * gw / float(cw))
            ey0 = int((ot - 8 - ct) * gh / float(ch))
            ex1 = int(math.ceil((or_ + 8 - cl) * gw / float(cw)))
            ey1 = int(math.ceil((ob + 8 - ct) * gh / float(ch)))

        next_sample = self.samples + 1
        ema = self._ema
        chg = self._change_ema
        live_inst = self._live_inst
        live_chg = self._live_chg
        long_hits = self._long_clean_hits
        long_obs = self._long_obs
        prev_luma = self._prev_luma
        streak = self._clean_streak
        seen = self._seen
        last_obs = self._last_obs
        luma = self._luma

        for gy in range(gh):
            for gx in range(gw):
                if ex0 <= gx < ex1 and ey0 <= gy < ey1:
                    continue  # Never sample IdleCrews's own overlay pixels!
                busy_sub = 0
                esum = 0
                lsum = 0
                for dy in (0, 1):
                    sy = gy * 2 + dy
                    roff = sy * sw
                    poff = (sy - 1) * sw if sy > 0 else roff
                    for dx in (0, 1):
                        sx = gx * 2 + dx
                        p = pix[roff + sx]
                        pl = pix[roff + sx - 1] if sx > 0 else p
                        pu = pix[poff + sx]
                        em = abs(p - pl) + abs(p - pu)
                        lsum += p
                        if em >= 13:
                            busy_sub += 1
                        esum += em if em < 56 else 56
                coarse_inst = 0.65 * (busy_sub * 0.25) + 0.35 * min(1.0, (esum * 0.25) / 26.0)
                idx = gy * gw + gx
                hi_inst = (hi_pix[idx] / 255.0) if hi_pix is not None else 0.0
                inst = hi_inst if hi_inst > coarse_inst else coarse_inst
                cell_luma = lsum * 0.25
                just_uncovered = (seen[idx] > 0) and (last_obs[idx] != next_sample - 1)
                if seen[idx] == 0 or just_uncovered:
                    # Fresh baseline on first sight or right after overlay moves off this cell (zero stale prev_luma spike!)
                    luma_delta = 0.0
                    inst_chg = 0.0
                    prev_luma[idx] = cell_luma
                    if seen[idx] == 0:
                        ema[idx] = inst
                        chg[idx] = 0.0
                        luma[idx] = cell_luma
                        streak[idx] = 1 if inst <= 0.06 else 0
                    else:
                        ema[idx] = ema[idx] * 0.5 + inst * 0.5
                        chg[idx] = chg[idx] * 0.5
                        luma[idx] = cell_luma
                        streak[idx] = 1 if inst <= 0.06 else 0
                else:
                    luma_delta = abs(cell_luma - prev_luma[idx])
                    prev_luma[idx] = cell_luma
                    inst_chg = min(1.0, max(0.0, (luma_delta - 3.5) / 22.0))
                    # Slow destination heatmap EMA (ONLY used for ranking candidate destinations, NEVER for live strike gate!)
                    # Brief 1-3 tick gaps keep slow 0.78 decay; once genuinely spotless for >=4 straight ticks (12s+), forgive smoothly!
                    # When a panel CLOSES back to clean solid background (`inst <= 0.05` & clean luma), damp the disappearing
                    # luma delta so closing a popup isn't treated like an actively flashing/streaming panel (Test 3 still spikes!).
                    closing_to_clean = (
                        inst <= 0.05
                        and ema[idx] > 0.25
                        and (2.0 <= cell_luma <= 76.0 or cell_luma >= 196.0)
                    )
                    eff_chg = inst_chg * 0.25 if closing_to_clean else inst_chg
                    calm_decay = 0.60 if streak[idx] >= 3 else 0.78
                    if inst > 0.08:
                        ema[idx] = max(inst, ema[idx] * 0.45 + inst * 0.55)
                    else:
                        ema[idx] = ema[idx] * calm_decay + inst * (1.0 - calm_decay)
                    if eff_chg > 0.06:
                        chg[idx] = max(eff_chg, chg[idx] * 0.45 + eff_chg * 0.55)
                    else:
                        chg[idx] = chg[idx] * calm_decay + eff_chg * (1.0 - calm_decay)
                    if inst <= 0.06 and (luma_delta <= 4.5 or closing_to_clean):
                        streak[idx] = min(999, streak[idx] + 1)
                    else:
                        streak[idx] = 0
                    luma[idx] = luma[idx] * 0.80 + cell_luma * 0.20

                # Pure LIVE instantaneous sensor (zero sticky decay!)
                live_inst[idx] = inst
                live_chg[idx] = inst_chg

                # Long-term emptiness longevity (~15-minute half-life @ 3s ticks) -> remembers true Primary Home!
                is_clean_now = 1.0 if (inst <= 0.06 and luma_delta <= 4.5 and cell_luma >= 2.0) else 0.0
                long_hits[idx] = long_hits[idx] * 0.996 + is_clean_now
                long_obs[idx] = long_obs[idx] * 0.996 + 1.0

                seen[idx] += 1
                last_obs[idx] = next_sample

        self.samples = next_sample

        # Measure current spot's strict outer perimeter health from PURE LIVE signals (zero 21s sticky ghost strikes!)
        # Note: if a tooltip/popup just CLOSED back to a spotless blank IDE cell (live_inst <= 0.05 & clean bg luma),
        # do NOT count the disappearing-luma delta as "busy" encroachment!
        def _live_cell_busy(i_cell: int) -> float:
            li = live_inst[i_cell]
            lc = live_chg[i_cell]
            if li <= 0.05 and (2.0 <= prev_luma[i_cell] <= 76.0 or prev_luma[i_cell] >= 196.0):
                return li
            return min(1.0, li + 0.50 * lc)

        if cur_overlay_rect is None:
            self.last_ring_health = RingHealth()
            return 0.0
        off_win = self._is_disk_off_window(cur_overlay_rect, crop_rect)
        ring_vals: List[float] = []
        ring_chgs: List[float] = []
        ring_lumas: List[float] = []
        pad_g = 2
        for gy in range(max(0, ey0 - pad_g), min(gh, ey1 + pad_g)):
            for gx in range(max(0, ex0 - pad_g), min(gw, ex1 + pad_g)):
                if ex0 <= gx < ex1 and ey0 <= gy < ey1:
                    continue
                idx = gy * gw + gx
                if last_obs[idx] == next_sample:
                    ring_vals.append(_live_cell_busy(idx))
                    ring_chgs.append(live_chg[idx] if live_inst[idx] > 0.05 else 0.0)
                    ring_lumas.append(luma[idx])

        # Per-side immediate 1-cell collar (~32 px) on Top, Bottom, Left, Right using LIVE current frame!
        gx_lo, gx_hi = max(0, ex0), min(gw, ex1)
        gy_lo, gy_hi = max(0, ey0), min(gh, ey1)
        side_ranges = (
            (max(0, ey0 - 1), max(0, ey0), gx_lo, gx_hi),      # top
            (min(gh, ey1), min(gh, ey1 + 1), gx_lo, gx_hi),    # bottom
            (gy_lo, gy_hi, max(0, ex0 - 1), max(0, ex0)),      # left
            (gy_lo, gy_hi, min(gw, ex1), min(gw, ex1 + 1)),    # right
        )
        side_busy_list: List[float] = []
        side_chg_list: List[float] = []
        for sy0, sy1, sx0, sx1 in side_ranges:
            sv: List[float] = []
            sc: List[float] = []
            for gy in range(sy0, sy1):
                roff = gy * gw
                for gx in range(sx0, sx1):
                    idx = roff + gx
                    if last_obs[idx] == next_sample:
                        sv.append(_live_cell_busy(idx))
                        sc.append(live_chg[idx] if live_inst[idx] > 0.05 else 0.0)
            if len(sv) >= 2:
                side_busy_list.append(_top_fraction_mean(sv, frac=0.35, min_k=2))
                side_chg_list.append(_top_fraction_mean(sc, frac=0.35, min_k=2))
            else:
                side_busy_list.append(-1.0)
                side_chg_list.append(0.0)

        side_busy_t = (side_busy_list[0], side_busy_list[1], side_busy_list[2], side_busy_list[3])
        side_chg_t = (side_chg_list[0], side_chg_list[1], side_chg_list[2], side_chg_list[3])
        vis_busy = [v for v in side_busy_t if v >= 0.0]
        vis_chg = [side_chg_t[i] for i in range(4) if side_busy_t[i] >= 0.0]
        max_side_busy = max(vis_busy) if vis_busy else 0.0
        max_side_chg = max(vis_chg) if vis_chg else 0.0

        if not ring_vals:
            self.last_ring_health = RingHealth(
                off_window=off_win,
                side_busy=side_busy_t,
                side_chg=side_chg_t,
                max_side_busy=max_side_busy,
                max_side_chg=max_side_chg,
            )
            return 0.0
        ring_vals.sort()
        n = len(ring_vals)
        median_busy = ring_vals[n // 2]
        mean_busy = sum(ring_vals) / float(n)
        change_rate = sum(ring_chgs) / float(n)
        ring_luma = sum(ring_lumas) / float(n)
        self.last_ring_health = RingHealth(
            median_busy=median_busy,
            mean_busy=mean_busy,
            change_rate=change_rate,
            off_window=off_win,
            ring_luma=ring_luma,
            side_busy=side_busy_t,
            side_chg=side_chg_t,
            max_side_busy=max_side_busy,
            max_side_chg=max_side_chg,
        )
        return median_busy

    def _build_sats(
        self, fresh_only: bool = False
    ) -> Tuple[int, List[float], List[float], List[int], List[float], List[float], List[float]]:
        """Build 2D integral images over persistent cost, change_ema, seen, streak, luma, AND long-term longevity (< 0.5 ms)."""
        gw, gh = self.gw, self.gh
        stride = gw + 1
        sz = (gh + 1) * stride
        sat_cost = [0.0] * sz
        sat_chg = [0.0] * sz
        sat_seen = [0] * sz
        sat_streak = [0.0] * sz
        sat_luma = [0.0] * sz
        sat_long = [0.0] * sz
        ema = self._ema
        chg = self._change_ema
        seen = self._seen
        last_obs = self._last_obs
        cur_sample = self.samples
        streak = self._clean_streak
        luma = self._luma
        long_hits = self._long_clean_hits
        long_obs = self._long_obs
        for y in range(gh):
            roff = y * gw
            sr = (y + 1) * stride
            sp = y * stride
            rc = 0.0
            rchg = 0.0
            rs = 0
            rst = 0.0
            rl = 0.0
            rlong = 0.0
            for x in range(gw):
                idx = roff + x
                ok = (last_obs[idx] == cur_sample) if fresh_only else (seen[idx] > 0)
                if ok:
                    rc += min(1.0, ema[idx] + 0.85 * chg[idx])
                    rchg += chg[idx]
                    rs += 1
                    rst += float(streak[idx])
                    rl += luma[idx]
                    # Bayesian smoothed long-term emptiness ratio (high ONLY when empty across many samples!)
                    rlong += (long_hits[idx] + 0.5) / (long_obs[idx] + 2.5)
                sat_cost[sr + x + 1] = sat_cost[sp + x + 1] + rc
                sat_chg[sr + x + 1] = sat_chg[sp + x + 1] + rchg
                sat_seen[sr + x + 1] = sat_seen[sp + x + 1] + rs
                sat_streak[sr + x + 1] = sat_streak[sp + x + 1] + rst
                sat_luma[sr + x + 1] = sat_luma[sp + x + 1] + rl
                sat_long[sr + x + 1] = sat_long[sp + x + 1] + rlong
        return stride, sat_cost, sat_chg, sat_seen, sat_streak, sat_luma, sat_long

    def _sat_border_cost(
        self,
        fx0: int,
        fy0: int,
        fx1: int,
        fy1: int,
        stride: int,
        sat_cost: List[float],
        sat_seen: List[int],
    ) -> float:
        """O(1) average cost of the 1-cell outer border framing `[fx0..fx1, fy0..fy1]`."""
        bx0 = max(0, fx0 - 1)
        by0 = max(0, fy0 - 1)
        bx1 = min(self.gw, fx1 + 1)
        by1 = min(self.gh, fy1 + 1)
        y0s, y1s = fy0 * stride, fy1 * stride
        by0s, by1s = by0 * stride, by1 * stride
        in_cnt = sat_seen[y1s + fx1] - sat_seen[y0s + fx1] - sat_seen[y1s + fx0] + sat_seen[y0s + fx0]
        out_cnt = sat_seen[by1s + bx1] - sat_seen[by0s + bx1] - sat_seen[by1s + bx0] + sat_seen[by0s + bx0]
        ring_cnt = out_cnt - in_cnt
        if ring_cnt <= 0:
            return 0.0
        in_cost = sat_cost[y1s + fx1] - sat_cost[y0s + fx1] - sat_cost[y1s + fx0] + sat_cost[y0s + fx0]
        out_cost = sat_cost[by1s + bx1] - sat_cost[by0s + bx1] - sat_cost[by1s + bx0] + sat_cost[by0s + bx0]
        return max(0.0, (out_cost - in_cost) / float(ring_cnt))

    def _sat_side_stats(
        self,
        fx0: int,
        fy0: int,
        fx1: int,
        fy1: int,
        stride: int,
        sat_cost: List[float],
        sat_seen: List[int],
    ) -> Tuple[float, int]:
        """O(1) apples-to-apples per-side 1-cell border evaluation: returns (max_side_cost, dirty_side_count)."""
        gw, gh = self.gw, self.gh
        strips = (
            (max(0, fy0 - 1), fy0, fx0, fx1),          # top
            (fy1, min(gh, fy1 + 1), fx0, fx1),         # bottom
            (fy0, fy1, max(0, fx0 - 1), fx0),          # left
            (fy0, fy1, fx1, min(gw, fx1 + 1)),         # right
        )
        max_side = 0.0
        dirty_sides = 0
        for sy0, sy1, sx0, sx1 in strips:
            if sy1 <= sy0 or sx1 <= sx0:
                continue
            r0, r1 = sy0 * stride, sy1 * stride
            cnt = sat_seen[r1 + sx1] - sat_seen[r0 + sx1] - sat_seen[r1 + sx0] + sat_seen[r0 + sx0]
            if cnt < 2:
                continue
            csum = max(0.0, sat_cost[r1 + sx1] - sat_cost[r0 + sx1] - sat_cost[r1 + sx0] + sat_cost[r0 + sx0])
            sc = csum / float(cnt)
            if sc > max_side:
                max_side = sc
            if sc >= 0.24:
                dirty_sides += 1
        return max_side, dirty_sides

    def pick_local_nudge(
        self,
        cur_overlay_rect: Tuple[int, int, int, int],
        ring: RingHealth,
        cursor_pos: Optional[Tuple[int, int]] = None,
        target_window: str = "Antigravity",
    ) -> Optional[BlankSpot]:
        """Tier-1 Calm Escape: gently scoot 120–300px away from 1 invaded side instead of catapulting 1,500px across screen!

        Evaluates ONLY the newly exposed leading edge strip(s) (which ARE freshly observed outside `cur_overlay_rect`)
        and verifies the destination stays strictly inside the host monitor and clear of the cursor.
        """
        if self._win_sig is None or self.samples < 2:
            return None
        cl, ct, cr, cb = self._win_sig
        cw = max(1, cr - cl)
        ch = max(1, cb - ct)
        gw, gh = self.gw, self.gh
        cell_w = cw / float(gw)
        cell_h = ch / float(gh)

        ol, ot, or_, ob = cur_overlay_rect
        w = max(120, or_ - ol)
        h = max(120, ob - ot)

        # Identify which side(s) are currently encroached: (top=0, bottom=1, left=2, right=3)
        sb = ring.side_busy
        invaded = [i for i in range(4) if sb[i] >= 0.24]
        if not invaded or len(invaded) >= 3:
            return None  # All sides surrounded -> needs full anchor move or retreat shrink

        # Build candidate shift vectors moving strictly AWAY from invaded sides (preferring UP!)
        shifts: List[Tuple[int, int]] = []
        steps = (130, 195, 260, 320)
        if 1 in invaded and 0 not in invaded:  # Bottom invaded -> nudge UP!
            for d in steps:
                shifts.append((0, -d))
        if 0 in invaded and 1 not in invaded:  # Top invaded -> nudge DOWN
            for d in steps:
                shifts.append((0, d))
        if 2 in invaded and 3 not in invaded:  # Left invaded -> nudge RIGHT
            for d in steps:
                shifts.append((d, 0))
        if 3 in invaded and 2 not in invaded:  # Right invaded -> nudge LEFT
            for d in steps:
                shifts.append((-d, 0))
        # Diagonal relief if 2 adjacent sides invaded
        if len(invaded) == 2:
            dx_sign = (1 if 2 in invaded else (-1 if 3 in invaded else 0))
            dy_sign = (-1 if 1 in invaded else (1 if 0 in invaded else 0))
            if dx_sign != 0 and dy_sign != 0:
                for d in (150, 220, 290):
                    shifts.append((dx_sign * d, dy_sign * d))
        if not shifts:
            return None

        stride, sat_cost, sat_chg, sat_seen, _, sat_luma, _ = self._build_sats(fresh_only=True)
        cur_gx0 = max(0, int((ol - 8 - cl) / cell_w))
        cur_gy0 = max(0, int((ot - 8 - ct) / cell_h))
        cur_gx1 = min(gw, int(math.ceil((or_ + 8 - cl) / cell_w)))
        cur_gy1 = min(gh, int(math.ceil((ob + 8 - ct) / cell_h)))

        best_score = float("inf")
        best_spot: Optional[BlankSpot] = None
        for dx, dy in shifts:
            nx, ny = self._clamp_rect_to_host(ol + dx, ot + dy, w, h)
            actual_dist = math.hypot(nx - ol, ny - ot)
            if actual_dist < 96.0:
                continue
            if _cursor_hits_rect(cursor_pos, nx, ny, w, h, pad=40):
                continue

            fx0 = max(0, min(gw - 1, int((nx - cl) / cell_w)))
            fy0 = max(0, min(gh - 1, int((ny - ct) / cell_h)))
            fx1 = max(fx0 + 1, min(gw, int(math.ceil((nx + w - cl) / cell_w))))
            fy1 = max(fy0 + 1, min(gh, int(math.ceil((ny + h - ct) / cell_h))))

            # Compute freshly-observed cells inside the shifted rect (these are ONLY the newly exposed leading strip(s)!)
            y0s, y1s = fy0 * stride, fy1 * stride
            cnt = sat_seen[y1s + fx1] - sat_seen[y0s + fx1] - sat_seen[y1s + fx0] + sat_seen[y0s + fx0]
            ov_gx = max(0, min(fx1, cur_gx1) - max(fx0, cur_gx0))
            ov_gy = max(0, min(fy1, cur_gy1) - max(fy0, cur_gy0))
            expected_new = max(6, ((fx1 - fx0) * (fy1 - fy0)) - (ov_gx * ov_gy))
            if cnt < max(6, int(expected_new * 0.65)):
                continue

            c_sum = max(0.0, sat_cost[y1s + fx1] - sat_cost[y0s + fx1] - sat_cost[y1s + fx0] + sat_cost[y0s + fx0])
            g_sum = max(0.0, sat_chg[y1s + fx1] - sat_chg[y0s + fx1] - sat_chg[y1s + fx0] + sat_chg[y0s + fx0])
            new_strip_cost = c_sum / float(cnt)
            new_strip_chg = g_sum / float(cnt)
            if new_strip_cost > 0.032 or new_strip_chg > 0.022:
                continue

            border_cost = self._sat_border_cost(fx0, fy0, fx1, fy1, stride, sat_cost, sat_seen)
            max_side, dirty_sides = self._sat_side_stats(fx0, fy0, fx1, fy1, stride, sat_cost, sat_seen)
            # Allow 1 static neighboring wall (e.g. center chat beside a wide overlay) as long as the newly exposed
            # leading strip is spotless (<= 3.2%) and we never wedge into >= 2 busy sides!
            if border_cost > 0.22 or max_side > 0.55 or dirty_sides >= 2:
                continue

            # Prefer spotless leading strip, UPPER position, and calm minimal shift!
            ry_f = (ny - ct) / float(max(1, ch - h))
            score = new_strip_cost * 2.0 + border_cost * 0.35 + max(0.0, ry_f) * 0.04 + (actual_dist / 1000.0) * 0.03
            if score < best_score:
                best_score = score
                l_sum = max(0.0, sat_luma[y1s + fx1] - sat_luma[y0s + fx1] - sat_luma[y1s + fx0] + sat_luma[y0s + fx0])
                avg_luma = l_sum / float(cnt) if cnt > 0 else ring.ring_luma
                best_spot = BlankSpot(
                    x=nx,
                    y=ny,
                    width=w,
                    height=h,
                    std_dev=round(new_strip_cost * 100.0, 2),
                    mean_luma=round(avg_luma, 1),
                    target_window=target_window,
                )
        return best_spot

    def pick_best_persistent_pocket(
        self,
        cur_overlay_rect: Optional[Tuple[int, int, int, int]] = None,
        cur_ring_busy: float = 0.0,
        min_w: int = 352,
        min_h: int = 268,
        max_w: int = 1280,
        max_h: int = 1000,
        margin_px: int = 10,
        now: float = 0.0,
        min_samples: int = 4,
        force_move: bool = False,
        allow_overlap_current: bool = False,
        allow_inplace_grow: bool = False,
        parked_proven: bool = False,
        require_spotless: bool = False,
        min_area_gain: float = 1.0,
        cursor_pos: Optional[Tuple[int, int]] = None,
        target_window: str = "Antigravity",
    ) -> Optional[BlankSpot]:
        """Maximize-First Auto-Fit (Auto-Blank 2.0): picks the LARGEST clean persistent pocket with tight compact aspect
        (1.00..1.24:1 -> zero wasted side wings!), Clean-First -> Longevity -> UPPER-First scoring, and strict single-monitor clamping!"""
        if self._win_sig is None or self.samples < (1 if force_move else min_samples):
            return None
        cl, ct, cr, cb = self._win_sig
        cw = max(1, cr - cl)
        ch = max(1, cb - ct)
        gw, gh = self.gw, self.gh
        cell_w = cw / float(gw)
        cell_h = ch / float(gh)

        fresh_only = (not allow_overlap_current) and (cur_overlay_rect is not None)
        stride, sat_cost, sat_chg, sat_seen, sat_streak, sat_luma, sat_long = self._build_sats(fresh_only=fresh_only)

        cur_cx = cur_cy = -9999.0
        cur_area = 0
        cur_gx0 = cur_gy0 = cur_gx1 = cur_gy1 = -1
        cur_off_win = self._is_disk_off_window(cur_overlay_rect, self._win_sig)
        if cur_overlay_rect is not None:
            ol, ot, or_, ob = cur_overlay_rect
            cur_w = max(1, or_ - ol)
            cur_h = max(1, ob - ot)
            cur_area = cur_w * cur_h
            cur_cx = (ol + or_) * 0.5
            cur_cy = (ot + ob) * 0.5
            cur_gx0 = max(0, int((ol - 8 - cl) * gw / float(cw)))
            cur_gy0 = max(0, int((ot - 8 - ct) * gh / float(ch)))
            cur_gx1 = min(gw, int(math.ceil((or_ + 8 - cl) * gw / float(cw))))
            cur_gy1 = min(gh, int(math.ceil((ob + 8 - ct) * gh / float(ch))))

        inplace_ok = (
            allow_inplace_grow
            and cur_overlay_rect is not None
            and (not cur_off_win)
            and cur_ring_busy < 0.14
            and min_area_gain >= 1.20
        )

        max_diag = math.sqrt(float(max_w * max_h))
        max_short = float(min(max_w, max_h))
        min_cell_seen = 1 if (force_move or self.samples <= 2) else max(2, min(min_samples - 1, 3))
        cur_sample = self.samples

        def _search(max_ema: float, max_chg: float, min_streak: int) -> Tuple[Optional[BlankSpot], float, float, float, float, float]:
            heights = [0] * (gw + 1)
            best_score = float("inf")
            best_cost = 1.0
            best_chg = 1.0
            best_max_side = 1.0
            best_revisit = 0.0
            best_spot: Optional[BlankSpot] = None
            ema = self._ema
            chg = self._change_ema
            seen = self._seen
            last_obs = self._last_obs
            streak = self._clean_streak

            for gy in range(gh):
                roff = gy * gw
                in_cur_y = inplace_ok and (cur_gy0 <= gy < cur_gy1)
                for gx in range(gw):
                    idx = roff + gx
                    if in_cur_y and (cur_gx0 <= gx < cur_gx1):
                        heights[gx] += 1
                    elif (
                        seen[idx] >= min_cell_seen
                        and (not fresh_only or last_obs[idx] == cur_sample)
                        and ema[idx] <= max_ema
                        and chg[idx] <= max_chg
                        and streak[idx] >= min_streak
                    ):
                        heights[gx] += 1
                    else:
                        heights[gx] = 0

                stack: List[Tuple[int, int]] = []
                for gx in range(gw + 1):
                    h_cur = heights[gx]
                    start_x = gx
                    while stack and stack[-1][1] > h_cur:
                        sx_g, h_pop = stack.pop()
                        start_x = sx_g
                        gx0, gx1 = sx_g, gx
                        gy0, gy1 = gy - h_pop + 1, gy + 1

                        ml = 4 if gx0 == 0 else margin_px
                        mr = 4 if gx1 == gw else margin_px
                        mt = 4 if gy0 == 0 else margin_px
                        mb = 4 if gy1 == gh else margin_px
                        ix0 = int(math.ceil(cl + gx0 * cell_w + ml))
                        ix1 = int(math.floor(cl + gx1 * cell_w - mr))
                        iy0 = int(math.ceil(ct + gy0 * cell_h + mt))
                        iy1 = int(math.floor(ct + gy1 * cell_h - mb))
                        avail_w = ix1 - ix0
                        avail_h = iy1 - iy0
                        if avail_w < min_w or avail_h < min_h:
                            continue

                        # Tight compact aspect (1.00 .. 1.24:1): maximizes 3D circular stage diameter with ZERO wasted side wings!
                        fit_w = min(avail_w, max_w)
                        fit_h = min(avail_h, max_h)
                        if fit_w > int(round(fit_h * 1.24)):
                            fit_w = int(round(fit_h * 1.24))
                        if fit_h > fit_w:
                            fit_h = fit_w
                        fit_w = (fit_w // 4) * 4
                        fit_h = (fit_h // 4) * 4
                        if fit_w < min_w or fit_h < min_h:
                            continue
                        if min_area_gain > 1.0 and cur_area > 0 and (fit_w * fit_h) < int(cur_area * min_area_gain):
                            continue

                        # Candidate (w, h, x, y): full pocket fit PLUS 1-cell breathing inset off busy walls so tall
                        # margins (e.g. 780x1250 next to chat) get a glorious 744x744 with spotless 36px margin!
                        size_opts = [(fit_w, fit_h)]
                        inset_px = int(math.ceil(cell_w)) + 4
                        if avail_w >= (min_w + inset_px) and fit_w > (min_w + inset_px) and fit_h >= (fit_w - inset_px):
                            iw = ((fit_w - inset_px) // 4) * 4
                            ih = ((min(avail_h, max_h, iw)) // 4) * 4
                            if iw >= min_w and ih >= min_h and (min_area_gain <= 1.0 or cur_area <= 0 or (iw * ih) >= int(cur_area * min_area_gain)):
                                size_opts.append((iw, ih))

                        pocket_cx = (ix0 + ix1) * 0.5
                        dedup_places: List[Tuple[int, int, int, int]] = []
                        for fw_opt, fh_opt in size_opts:
                            cx_pos = ix0 + (avail_w - fw_opt) // 2
                            cy_pos = iy0 + (avail_h - fh_opt) // 2
                            ax = (ix1 - fw_opt) if pocket_cx >= (cl + cw * 0.5) else ix0
                            raw_list = [(ax, iy0), (cx_pos, cy_pos)]
                            if (avail_h - fh_opt) >= 80:
                                raw_list.append((ax, iy1 - fh_opt))
                            for rx_o, ry_o in raw_list:
                                tup = (fw_opt, fh_opt, rx_o, ry_o)
                                if tup not in dedup_places:
                                    dedup_places.append(tup)

                        for fit_w, fit_h, raw_x, raw_y in dedup_places:
                            scr_x, scr_y = self._clamp_rect_to_host(raw_x, raw_y, fit_w, fit_h)
                            if (not force_move) and _cursor_hits_rect(cursor_pos, scr_x, scr_y, fit_w, fit_h, pad=36):
                                continue
                            cand_cx = scr_x + fit_w * 0.5
                            cand_cy = scr_y + fit_h * 0.5
                            is_inplace_cand = False
                            if (not allow_overlap_current) and cur_overlay_rect is not None:
                                ox0, oy0, ox1, oy1 = cur_overlay_rect
                                ov_x = max(0, min(scr_x + fit_w, ox1) - max(scr_x, ox0))
                                ov_y = max(0, min(scr_y + fit_h, oy1) - max(scr_y, oy0))
                                high_ov = (ov_x * ov_y) > (fit_w * fit_h * 0.20)
                                close_c = math.hypot(cand_cx - cur_cx, cand_cy - cur_cy) < 120.0
                                if high_ov or close_c:
                                    if inplace_ok and (fit_w * fit_h) >= int(cur_area * min_area_gain):
                                        is_inplace_cand = True
                                    else:
                                        continue

                            fx0 = max(0, min(gw - 1, int((scr_x - cl) / cell_w)))
                            fy0 = max(0, min(gh - 1, int((scr_y - ct) / cell_h)))
                            fx1 = max(fx0 + 1, min(gw, int(math.ceil((scr_x + fit_w - cl) / cell_w))))
                            fy1 = max(fy0 + 1, min(gh, int(math.ceil((scr_y + fit_h - ct) / cell_h))))
                            y0s, y1s = fy0 * stride, fy1 * stride
                            cnt = sat_seen[y1s + fx1] - sat_seen[y0s + fx1] - sat_seen[y1s + fx0] + sat_seen[y0s + fx0]
                            total_cells = (fx1 - fx0) * (fy1 - fy0)
                            if is_inplace_cand:
                                ov_gx = max(0, min(fx1, cur_gx1) - max(fx0, cur_gx0))
                                ov_gy = max(0, min(fy1, cur_gy1) - max(fy0, cur_gy0))
                                expected_fresh = max(4, total_cells - (ov_gx * ov_gy))
                                if cnt < max(4, int(expected_fresh * 0.72)):
                                    continue
                            elif cnt < max(4, int(total_cells * 0.72)):
                                continue

                            c_sum = max(0.0, sat_cost[y1s + fx1] - sat_cost[y0s + fx1] - sat_cost[y1s + fx0] + sat_cost[y0s + fx0])
                            g_sum = max(0.0, sat_chg[y1s + fx1] - sat_chg[y0s + fx1] - sat_chg[y1s + fx0] + sat_chg[y0s + fx0])
                            st_sum = max(0.0, sat_streak[y1s + fx1] - sat_streak[y0s + fx1] - sat_streak[y1s + fx0] + sat_streak[y0s + fx0])
                            l_sum = max(0.0, sat_luma[y1s + fx1] - sat_luma[y0s + fx1] - sat_luma[y1s + fx0] + sat_luma[y0s + fx0])
                            lg_sum = max(0.0, sat_long[y1s + fx1] - sat_long[y0s + fx1] - sat_long[y1s + fx0] + sat_long[y0s + fx0])
                            avg_cost = c_sum / float(cnt)
                            avg_chg = g_sum / float(cnt)
                            avg_streak = st_sum / float(cnt)
                            avg_luma = l_sum / float(cnt)
                            avg_long = lg_sum / float(cnt)
                            border_cost = self._sat_border_cost(fx0, fy0, fx1, fy1, stride, sat_cost, sat_seen)
                            max_side, dirty_sides = self._sat_side_stats(fx0, fy0, fx1, fy1, stride, sat_cost, sat_seen)

                            if require_spotless:
                                if (
                                    avg_cost > 0.025
                                    or avg_chg > 0.015
                                    or avg_streak < 7.0
                                    or border_cost > 0.075
                                    or max_side > 0.24
                                    or dirty_sides >= 2
                                ):
                                    continue

                            # Continuous IoU revisit penalty (kills 274px cliff-surfing!)
                            revisit_pen = 0.0
                            if (not force_move) and (not is_inplace_cand) and now > 0:
                                revisit_pen = self._revisit_penalty(scr_x, scr_y, fit_w, fit_h, now)
                                if require_spotless and revisit_pen >= 0.14:
                                    continue

                            # Hard-reject exact #000000 off-screen/lock-screen voids (luma < 1.5)!
                            if avg_luma < 1.5:
                                continue
                            # Maximize-First + Long-Term Longevity + UPPER-First (keep bottom clear for reading & typing!)
                            area_norm = math.sqrt(float(fit_w * fit_h)) / max_diag
                            stage_norm = min(fit_w, fit_h) / max_short
                            size_bonus = 0.24 * (0.55 * area_norm + 0.45 * stage_norm)
                            longevity_bonus = 0.10 * avg_long + 0.035 * min(1.0, avg_streak / 10.0)
                            bg_pen = 0.0 if (2.0 <= avg_luma <= 76.0 or avg_luma >= 196.0) else (0.12 if avg_luma < 2.0 else 0.05)
                            ex = abs(((cand_cx - cl) / float(cw)) - 0.5) * 2.0
                            ry_f = clamp_01((scr_y - ct) / float(max(1, ch - fit_h)))
                            upper_pen = 0.020 * ry_f
                            center_x_pen = max(0.0, 1.0 - ex) * 0.020

                            score = (
                                avg_cost
                                + 0.55 * avg_chg
                                + 0.24 * border_cost
                                + 0.14 * max_side
                                + bg_pen
                                + revisit_pen
                                + upper_pen
                                + center_x_pen
                                - size_bonus
                                - longevity_bonus
                            )
                            if score < best_score:
                                best_score = score
                                best_cost = avg_cost
                                best_chg = avg_chg
                                best_max_side = max_side
                                best_revisit = revisit_pen
                                best_spot = BlankSpot(
                                    x=scr_x,
                                    y=scr_y,
                                    width=fit_w,
                                    height=fit_h,
                                    std_dev=round(max(0.0, avg_cost * 100.0), 2),
                                    mean_luma=round(avg_luma, 1),
                                    target_window=target_window,
                                )
                    if h_cur > 0 and (not stack or stack[-1][1] < h_cur):
                        stack.append((start_x, h_cur))

            return best_spot, best_cost, best_chg, best_max_side, best_revisit, best_score

        req_streak = 7 if require_spotless else (0 if (force_move or self.samples < 3) else min(self.samples - 1, 2))
        best_spot, best_cost, best_chg, best_max_side, best_revisit, _ = _search(
            max_ema=0.035 if require_spotless else 0.050,
            max_chg=0.025 if require_spotless else 0.040,
            min_streak=req_streak,
        )

        # Pass 2 ONLY if forced / off-window / heavily encroached (still capped strictly below messy text!)
        if best_spot is None and (not require_spotless) and (force_move or cur_off_win or cur_ring_busy >= 0.24):
            best_spot, best_cost, best_chg, best_max_side, best_revisit, _ = _search(max_ema=0.075, max_chg=0.050, min_streak=0)

        if best_spot is None:
            return None

        # Apples-to-apples hysteresis: NEVER jump into dirty text (max 4.5% cost) or revisit a just-vacated spot!
        if not force_move and not cur_off_win and not require_spotless:
            eff_dest = best_cost + best_revisit * 0.25
            if best_cost > 0.048 or best_chg > 0.032 or best_revisit >= 0.22:
                return None
            spotless_dest = (best_cost <= 0.030 and best_chg <= 0.020 and best_max_side <= 0.28 and best_revisit < 0.14)
            if parked_proven:
                if not (spotless_dest or (cur_ring_busy > 0 and eff_dest < (cur_ring_busy - 0.10))):
                    return None
            else:
                super_clean = (best_cost <= 0.035 and best_chg <= 0.025)
                clearly_cleaner = (cur_ring_busy > 0 and eff_dest < (cur_ring_busy - 0.10))
                if not (super_clean or clearly_cleaner):
                    return None
        return best_spot

    def pick_retreat_shrink_spot(
        self,
        cur_overlay_rect: Tuple[int, int, int, int],
        ring: RingHealth,
        min_w: int = 380,
        min_h: int = 300,
        cursor_pos: Optional[Tuple[int, int]] = None,
        target_window: str = "Antigravity",
    ) -> Optional[BlankSpot]:
        """When a huge Auto-Fit overlay is invaded and NO separate clean pocket exists elsewhere,
        evaluate the 4 corner sub-pockets (preferring UPPER clean corners first!) and shrink only as much as forced."""
        if self._win_sig is None:
            return None
        cl, ct, cr, cb = self._win_sig
        cw = max(1, cr - cl)
        ch = max(1, cb - ct)
        gw, gh = self.gw, self.gh
        cell_w = cw / float(gw)
        cell_h = ch / float(gh)

        ol, ot, or_, ob = cur_overlay_rect
        cur_w = max(1, or_ - ol)
        cur_h = max(1, ob - ot)
        if cur_w <= min_w + 48 and cur_h <= min_h + 48:
            return None

        stride, sat_cost_f, _, sat_seen_f, _, sat_luma_f, _ = self._build_sats(fresh_only=True)
        _, sat_cost_h, _, sat_seen_h, _, sat_luma_h, _ = self._build_sats(fresh_only=False)

        sb = ring.side_busy
        inv_top = sb[0] >= 0.24
        inv_bot = sb[1] >= 0.24
        inv_lft = sb[2] >= 0.24
        inv_rgt = sb[3] >= 0.24
        inv_count = int(inv_top) + int(inv_bot) + int(inv_lft) + int(inv_rgt)
        if inv_count == 0 or (inv_top and inv_bot and inv_lft and inv_rgt):
            return None

        best_score = float("inf")
        best_spot: Optional[BlankSpot] = None
        fracs = (0.52, 0.44) if inv_count >= 2 else (0.64, 0.52, 0.44)
        for frac in fracs:
            new_w = max(min_w, min(cur_w - 48, int(round(cur_w * frac))))
            new_h = max(min_h, min(cur_h - 48, int(round(cur_h * frac))))
            if new_w > int(round(new_h * 1.24)):
                new_w = int(round(new_h * 1.24))
            if new_h > new_w:
                new_h = new_w
            new_w = (max(min_w, new_w) // 4) * 4
            new_h = (max(min_h, new_h) // 4) * 4
            if (new_w * new_h) >= int(cur_w * cur_h * 0.82):
                continue

            xs = (
                max(cl, ol),
                min(cr - new_w, or_ - new_w),
            )
            ys = (
                max(ct, ot),
                min(cb - new_h, ob - new_h),
            )
            for ix_side, raw_x in enumerate(xs):
                for iy_side, raw_y in enumerate(ys):
                    # Pull strictly away from EVERY invaded side!
                    if inv_lft and ix_side == 0:
                        continue
                    if inv_rgt and ix_side == 1:
                        continue
                    if inv_top and iy_side == 0:
                        continue
                    if inv_bot and iy_side == 1:
                        continue

                    nx, ny = self._clamp_rect_to_host(int(raw_x), int(raw_y), new_w, new_h)
                    if _cursor_hits_rect(cursor_pos, nx, ny, new_w, new_h, pad=30):
                        continue
                    fx0 = max(0, min(gw - 1, int((nx - cl) / cell_w)))
                    fy0 = max(0, min(gh - 1, int((ny - ct) / cell_h)))
                    fx1 = max(fx0 + 1, min(gw, int(math.ceil((nx + new_w - cl) / cell_w))))
                    fy1 = max(fy0 + 1, min(gh, int(math.ceil((ny + new_h - ct) / cell_h))))
                    y0s, y1s = fy0 * stride, fy1 * stride

                    # Check historical interior cost when available (overlay masks out current cells in sat_seen_f!)
                    hist_cnt = sat_seen_h[y1s + fx1] - sat_seen_h[y0s + fx1] - sat_seen_h[y1s + fx0] + sat_seen_h[y0s + fx0]
                    if hist_cnt >= 4:
                        in_c = max(0.0, sat_cost_h[y1s + fx1] - sat_cost_h[y0s + fx1] - sat_cost_h[y1s + fx0] + sat_cost_h[y0s + fx0])
                        in_cost = in_c / float(hist_cnt)
                        if in_cost > 0.08:
                            continue
                    else:
                        in_cost = 0.0

                    # Evaluate freshly observed 2-cell outer collar framing THIS sub-corner (automatically excludes cur_overlay_rect!)
                    bx0, by0 = max(0, fx0 - 2), max(0, fy0 - 2)
                    bx1, by1 = min(gw, fx1 + 2), min(gh, fy1 + 2)
                    by0s, by1s = by0 * stride, by1 * stride
                    fresh_in_cnt = sat_seen_f[y1s + fx1] - sat_seen_f[y0s + fx1] - sat_seen_f[y1s + fx0] + sat_seen_f[y0s + fx0]
                    fresh_out_cnt = sat_seen_f[by1s + bx1] - sat_seen_f[by0s + bx1] - sat_seen_f[by1s + bx0] + sat_seen_f[by0s + bx0]
                    ring_cnt = fresh_out_cnt - fresh_in_cnt
                    if ring_cnt >= 2:
                        fresh_in_c = max(0.0, sat_cost_f[y1s + fx1] - sat_cost_f[y0s + fx1] - sat_cost_f[y1s + fx0] + sat_cost_f[y0s + fx0])
                        fresh_out_c = max(0.0, sat_cost_f[by1s + bx1] - sat_cost_f[by0s + bx1] - sat_cost_f[by1s + bx0] + sat_cost_f[by0s + bx0])
                        border_cost = max(0.0, (fresh_out_c - fresh_in_c) / float(ring_cnt))
                        if border_cost > 0.24:
                            continue
                    else:
                        # Corner is tucked flush against two uninvaded IDE walls (side_busy == -1.0) while pulling
                        # strictly away from all invaded inner sides!
                        border_cost = 0.05
                    ry_f = clamp_01((ny - ct) / float(max(1, ch - new_h)))
                    score = 1.6 * in_cost + 0.65 * border_cost + 0.02 * ry_f - 0.08 * frac
                    if score < best_score:
                        best_score = score
                        avg_luma = (
                            max(0.0, sat_luma_h[y1s + fx1] - sat_luma_h[y0s + fx1] - sat_luma_h[y1s + fx0] + sat_luma_h[y0s + fx0]) / float(hist_cnt)
                            if hist_cnt >= 4
                            else ring.ring_luma
                        )
                        best_spot = BlankSpot(
                            x=nx,
                            y=ny,
                            width=new_w,
                            height=new_h,
                            std_dev=round(max(0.0, max(in_cost, border_cost) * 100.0), 2),
                            mean_luma=round(avg_luma, 1),
                            target_window=target_window,
                        )
            if best_spot is not None:
                break
        return best_spot

    def pick_persistent_spot(
        self,
        overlay_w: int,
        overlay_h: int,
        cur_overlay_rect: Optional[Tuple[int, int, int, int]] = None,
        cur_ring_busy: float = 0.0,
        now: float = 0.0,
        min_samples: int = 3,
        force_move: bool = False,
        require_spotless: bool = False,
        cursor_pos: Optional[Tuple[int, int]] = None,
        target_window: str = "Antigravity",
    ) -> Optional[BlankSpot]:
        """Fixed-size Auto-Blank 2.0 selector: Clean-First -> Longevity -> UPPER-First, strictly clamped inside host monitor,
        hard cleanliness cap (NEVER jumps onto active text!), and continuous IoU revisit penalty."""
        if self._win_sig is None or self.samples < (1 if force_move else min_samples):
            return None
        cl, ct, cr, cb = self._win_sig
        cw = max(1, cr - cl)
        ch = max(1, cb - ct)
        gw, gh = self.gw, self.gh

        disk_w, disk_h = stage_disk_size(overlay_w, overlay_h)
        if cw < disk_w + 16 or ch < disk_h + 16:
            return None
        box_w = max(4, min(gw - 2, int(round(disk_w * gw / float(cw)))))
        box_h = max(4, min(gh - 2, int(round(disk_h * gh / float(ch)))))
        if box_w >= gw or box_h >= gh:
            return None

        fresh_only = cur_overlay_rect is not None
        stride, sat_cost, sat_chg, sat_seen, sat_streak, sat_luma, sat_long = self._build_sats(fresh_only=fresh_only)

        pad_x = (overlay_w - disk_w) // 2
        pad_y = (overlay_h - disk_h) // 2
        min_seen = max(6, int(box_w * box_h * 0.72))

        cur_cx = cur_cy = -9999.0
        cur_off_win = self._is_disk_off_window(cur_overlay_rect, self._win_sig)
        cur_dl = cur_dt = cur_dr = cur_db = 0
        if cur_overlay_rect is not None:
            ol, ot, or_, ob = cur_overlay_rect
            cur_cx = (ol + or_) * 0.5
            cur_cy = (ot + ob) * 0.5
            cur_dl, cur_dt = ol + pad_x, ot + pad_y
            cur_dr, cur_db = or_ - pad_x, ob - pad_y

        best_score = float("inf")
        best_cost = 1.0
        best_chg = 1.0
        best_max_side = 1.0
        best_revisit = 0.0
        best_spot: Optional[BlankSpot] = None

        for gy in range(0, gh - box_h + 1):
            y0, y1 = gy * stride, (gy + box_h) * stride
            for gx in range(0, gw - box_w + 1):
                x0, x1 = gx, gx + box_w
                cnt = sat_seen[y1 + x1] - sat_seen[y0 + x1] - sat_seen[y1 + x0] + sat_seen[y0 + x0]
                if cnt < min_seen:
                    continue
                c_sum = max(0.0, sat_cost[y1 + x1] - sat_cost[y0 + x1] - sat_cost[y1 + x0] + sat_cost[y0 + x0])
                g_sum = max(0.0, sat_chg[y1 + x1] - sat_chg[y0 + x1] - sat_chg[y1 + x0] + sat_chg[y0 + x0])
                st_sum = max(0.0, sat_streak[y1 + x1] - sat_streak[y0 + x1] - sat_streak[y1 + x0] + sat_streak[y0 + x0])
                l_sum = max(0.0, sat_luma[y1 + x1] - sat_luma[y0 + x1] - sat_luma[y1 + x0] + sat_luma[y0 + x0])
                lg_sum = max(0.0, sat_long[y1 + x1] - sat_long[y0 + x1] - sat_long[y1 + x0] + sat_long[y0 + x0])
                avg_cost = c_sum / float(cnt)
                avg_chg = g_sum / float(cnt)
                avg_streak = st_sum / float(cnt)
                avg_luma = l_sum / float(cnt)
                avg_long = lg_sum / float(cnt)
                if avg_luma < 1.5:
                    continue

                disk_x = int(round(cl + gx * (cw / float(gw))))
                disk_y = int(round(ct + gy * (ch / float(gh))))
                raw_scr_x = disk_x - pad_x
                raw_scr_y = disk_y - pad_y
                # Strictly clamp inside host monitor (ZERO Monitor-2 spill!)
                scr_x, scr_y = self._clamp_rect_to_host(raw_scr_x, raw_scr_y, overlay_w, overlay_h)
                if (not force_move) and _cursor_hits_rect(cursor_pos, scr_x, scr_y, overlay_w, overlay_h, pad=36):
                    continue
                # If clamping shifted the box (e.g. wide 1080x817 right-edge clamp), re-measure the ACTUAL clamped
                # opaque 3D stage disk so we NEVER falsely score an unclamped off-edge disk!
                if scr_x != raw_scr_x or scr_y != raw_scr_y:
                    cdx_m, cdy_m = scr_x + pad_x, scr_y + pad_y
                    dgx0 = max(0, min(gw - 1, int((cdx_m - cl) * gw / float(cw))))
                    dgy0 = max(0, min(gh - 1, int((cdy_m - ct) * gh / float(ch))))
                    dgx1 = max(dgx0 + 1, min(gw, int(math.ceil((cdx_m + disk_w - cl) * gw / float(cw)))))
                    dgy1 = max(dgy0 + 1, min(gh, int(math.ceil((cdy_m + disk_h - ct) * gh / float(ch)))))
                    dy0s, dy1s = dgy0 * stride, dgy1 * stride
                    cnt = sat_seen[dy1s + dgx1] - sat_seen[dy0s + dgx1] - sat_seen[dy1s + dgx0] + sat_seen[dy0s + dgx0]
                    if cnt < min_seen:
                        continue
                    c_sum = max(0.0, sat_cost[dy1s + dgx1] - sat_cost[dy0s + dgx1] - sat_cost[dy1s + dgx0] + sat_cost[dy0s + dgx0])
                    g_sum = max(0.0, sat_chg[dy1s + dgx1] - sat_chg[dy0s + dgx1] - sat_chg[dy1s + dgx0] + sat_chg[dy0s + dgx0])
                    st_sum = max(0.0, sat_streak[dy1s + dgx1] - sat_streak[dy0s + dgx1] - sat_streak[dy1s + dgx0] + sat_streak[dy0s + dgx0])
                    l_sum = max(0.0, sat_luma[dy1s + dgx1] - sat_luma[dy0s + dgx1] - sat_luma[dy1s + dgx0] + sat_luma[dy0s + dgx0])
                    lg_sum = max(0.0, sat_long[dy1s + dgx1] - sat_long[dy0s + dgx1] - sat_long[dy1s + dgx0] + sat_long[dy0s + dgx0])
                    avg_cost = c_sum / float(cnt)
                    avg_chg = g_sum / float(cnt)
                    avg_streak = st_sum / float(cnt)
                    avg_luma = l_sum / float(cnt)
                    avg_long = lg_sum / float(cnt)
                    if avg_luma < 1.5:
                        continue
                cand_cx = scr_x + overlay_w * 0.5
                cand_cy = scr_y + overlay_h * 0.5

                fx0 = max(0, min(gw - 1, int((scr_x - 8 - cl) * gw / float(cw))))
                fy0 = max(0, min(gh - 1, int((scr_y - 8 - ct) * gh / float(ch))))
                fx1 = max(fx0 + 1, min(gw, int(math.ceil((scr_x + overlay_w + 8 - cl) * gw / float(cw)))))
                fy1 = max(fy0 + 1, min(gh, int(math.ceil((scr_y + overlay_h + 8 - ct) * gh / float(ch)))))
                fy0s, fy1s = fy0 * stride, fy1 * stride
                fcnt = sat_seen[fy1s + fx1] - sat_seen[fy0s + fx1] - sat_seen[fy1s + fx0] + sat_seen[fy0s + fx0]
                full_avg_cost = (
                    max(0.0, sat_cost[fy1s + fx1] - sat_cost[fy0s + fx1] - sat_cost[fy1s + fx0] + sat_cost[fy0s + fx0]) / float(fcnt)
                    if fcnt > 0
                    else avg_cost
                )
                outer_border_cost = self._sat_border_cost(fx0, fy0, fx1, fy1, stride, sat_cost, sat_seen)
                max_side, dirty_sides = self._sat_side_stats(fx0, fy0, fx1, fy1, stride, sat_cost, sat_seen)

                if require_spotless:
                    if (
                        avg_cost > 0.025
                        or full_avg_cost > 0.045
                        or avg_chg > 0.015
                        or avg_streak < 7.0
                        or outer_border_cost > 0.08
                        or max_side > 0.24
                        or dirty_sides >= 2
                    ):
                        continue

                if cur_overlay_rect is not None:
                    cdx0, cdy0 = scr_x + pad_x, scr_y + pad_y
                    ov_x = max(0, min(cdx0 + disk_w, cur_dr) - max(cdx0, cur_dl))
                    ov_y = max(0, min(cdy0 + disk_h, cur_db) - max(cdy0, cur_dt))
                    if (ov_x * ov_y) > (disk_w * disk_h * 0.30):
                        continue
                    if math.hypot(cand_cx - cur_cx, cand_cy - cur_cy) < max(140.0, min(disk_w, disk_h) * 0.30):
                        continue

                revisit_pen = 0.0
                if not force_move and now > 0:
                    revisit_pen = self._revisit_penalty(scr_x, scr_y, overlay_w, overlay_h, now)
                    if require_spotless and revisit_pen >= 0.14:
                        continue

                rx_f = clamp_01((scr_x - cl) / float(max(1, cw - overlay_w)))
                ry_f = clamp_01((scr_y - ct) / float(max(1, ch - overlay_h)))
                ex = abs(rx_f - 0.5) * 2.0
                center_x_pen = max(0.0, 1.0 - ex) * 0.020
                upper_pen = 0.018 * ry_f  # Gentle upper-half tie-breaker ONLY (cleanliness ALWAYS dominates!)
                longevity_bonus = 0.10 * avg_long + 0.035 * min(1.0, avg_streak / 10.0)
                bg_pen = 0.0 if (2.0 <= avg_luma <= 76.0 or avg_luma >= 196.0) else (0.12 if avg_luma < 2.0 else 0.055)
                # Penalize any candidate whose full visible rect overlaps dirty sidebar/UI (>4.5%) so clean lower/right
                # pockets ALWAYS beat a dirty top-left sidebar even on forced manual_snap!
                dirty_wing_pen = 0.16 if full_avg_cost > 0.045 else 0.0

                score = (
                    avg_cost
                    + 0.65 * full_avg_cost
                    + dirty_wing_pen
                    + 0.55 * avg_chg
                    + 0.24 * outer_border_cost
                    + 0.12 * max_side
                    + revisit_pen
                    + center_x_pen
                    + upper_pen
                    + bg_pen
                    - longevity_bonus
                )
                if score < best_score:
                    best_score = score
                    # Judge hard refusal gate by the ACTUAL opaque 3D stage disk (`avg_cost`) so wide fixed 1080x817
                    # overlays with transparent wings can still escape heavy invasion, while `full_avg_cost` + `dirty_wing_pen`
                    # inside `score` ensures genuinely clean full-box pockets ALWAYS beat dirty sidebars!
                    best_cost = avg_cost
                    best_chg = avg_chg
                    best_max_side = max_side
                    best_revisit = revisit_pen
                    best_spot = BlankSpot(
                        x=scr_x,
                        y=scr_y,
                        width=overlay_w,
                        height=overlay_h,
                        std_dev=round(max(0.0, best_cost * 100.0), 2),
                        mean_luma=round(avg_luma, 1),
                        target_window=target_window,
                    )

        if best_spot is None:
            return None
        # Strict disk cleanliness & anti-ping-pong gate: NEVER jump into dense active text, while allowing
        # clean 3D-disk spots (<= 6.5%, or <= 8.5% if escaping heavy >=25% invasion!) to dodge reliably!
        if not force_move and not cur_off_win and not require_spotless:
            eff_dest = best_cost + best_revisit * 0.25
            max_allowed = 0.085 if cur_ring_busy >= 0.25 else 0.065
            if best_cost > max_allowed or best_chg > 0.040 or best_revisit >= 0.22:
                return None
            spotless_dest = (best_cost <= 0.035 and best_chg <= 0.025 and best_max_side <= 0.30 and best_revisit < 0.14)
            if not (spotless_dest or (cur_ring_busy > 0 and eff_dest < (cur_ring_busy - 0.10))):
                return None
        return best_spot

    def update_ranked_anchors(
        self,
        overlay_w: int,
        overlay_h: int,
        auto_fit: bool = True,
        target_window: str = "Antigravity",
        max_anchors: int = 3,
        min_w: int = 352,
        min_h: int = 268,
    ) -> List[RankedAnchor]:
        """Maintain the top 1..3 spatially distinct long-term blank anchors (#1 Primary Home -> #2 Backup -> #3 Backup).

        Scores by Cleanliness -> Long-Term Longevity -> Upper-Half Preference -> Size, keeping the established #1 Home
        sticky unless another region proves substantially better over time.
        """
        if self._win_sig is None or self.samples < 4:
            return self.ranked_anchors
        cl, ct, cr, cb = self._win_sig
        cw = max(1, cr - cl)
        ch = max(1, cb - ct)
        gw, gh = self.gw, self.gh
        cell_w = cw / float(gw)
        cell_h = ch / float(gh)

        stride, sat_cost, sat_chg, sat_seen, sat_streak, sat_luma, sat_long = self._build_sats(fresh_only=False)
        candidates: List[Tuple[float, RankedAnchor]] = []

        # Sample candidate boxes on a clean coarse grid (respecting DPI-scaled min_w/min_h floor!)
        if auto_fit:
            sizes = [(w, h) for w, h in AUTOFIT_TIERS if min_w <= w <= cw and min_h <= h <= ch]
            if not sizes:
                sizes = [(min(cw, max(min_w, overlay_w)), min(ch, max(min_h, overlay_h)))]
        else:
            sizes = [(overlay_w, overlay_h)]

        for w, h in sizes:
            if w >= cw or h >= ch:
                continue
            bw = max(4, min(gw - 1, int(round(w / cell_w))))
            bh = max(4, min(gh - 1, int(round(h / cell_h))))
            if bw >= gw or bh >= gh:
                continue
            area_norm = math.sqrt(float(w * h)) / math.sqrt(1280.0 * 1000.0)
            step_x = max(2, bw // 6)
            step_y = max(2, bh // 5)
            for gy in range(0, gh - bh + 1, step_y):
                y0, y1 = gy * stride, (gy + bh) * stride
                for gx in range(0, gw - bw + 1, step_x):
                    x0, x1 = gx, gx + bw
                    cnt = sat_seen[y1 + x1] - sat_seen[y0 + x1] - sat_seen[y1 + x0] + sat_seen[y0 + x0]
                    if cnt < max(6, int(bw * bh * 0.70)):
                        continue
                    c_sum = max(0.0, sat_cost[y1 + x1] - sat_cost[y0 + x1] - sat_cost[y1 + x0] + sat_cost[y0 + x0])
                    g_sum = max(0.0, sat_chg[y1 + x1] - sat_chg[y0 + x1] - sat_chg[y1 + x0] + sat_chg[y0 + x0])
                    l_sum = max(0.0, sat_luma[y1 + x1] - sat_luma[y0 + x1] - sat_luma[y1 + x0] + sat_luma[y0 + x0])
                    lg_sum = max(0.0, sat_long[y1 + x1] - sat_long[y0 + x1] - sat_long[y1 + x0] + sat_long[y0 + x0])
                    avg_cost = c_sum / float(cnt)
                    avg_chg = g_sum / float(cnt)
                    avg_luma = l_sum / float(cnt)
                    avg_long = lg_sum / float(cnt)
                    if avg_cost > 0.045 or avg_chg > 0.030 or avg_luma < 2.0:
                        continue
                    border_cost = self._sat_border_cost(x0, gy, x1, gy + bh, stride, sat_cost, sat_seen)
                    max_side, _ = self._sat_side_stats(x0, gy, x1, gy + bh, stride, sat_cost, sat_seen)
                    scr_x, scr_y = self._clamp_rect_to_host(int(round(cl + gx * cell_w)), int(round(ct + gy * cell_h)), w, h)
                    ry_f = clamp_01((scr_y - ct) / float(max(1, ch - h)))
                    rx_f = clamp_01((scr_x - cl) / float(max(1, cw - w)))
                    ex = abs(rx_f - 0.5) * 2.0
                    # Ranking: Cleanliness -> Long-Term Emptiness Longevity -> UPPER-First -> Generous Size
                    score = (
                        avg_cost * 1.0
                        + avg_chg * 0.5
                        + border_cost * 0.22
                        + max_side * 0.10
                        + 0.022 * ry_f
                        + max(0.0, 1.0 - ex) * 0.020
                        - 0.16 * avg_long
                        - (0.18 * area_norm if auto_fit else 0.0)
                    )
                    candidates.append(
                        (
                            score,
                            RankedAnchor(
                                rank=0,
                                x=scr_x,
                                y=scr_y,
                                width=w,
                                height=h,
                                cost=round(avg_cost, 4),
                                border_cost=round(border_cost, 4),
                                max_side_cost=round(max_side, 4),
                                longevity=round(avg_long, 3),
                                mean_luma=round(avg_luma, 1),
                                target_window=target_window,
                            ),
                        )
                    )

        candidates.sort(key=lambda item: item[0])
        chosen: List[RankedAnchor] = []
        for _, cand in candidates:
            crect = (cand.x, cand.y, cand.x + cand.width, cand.y + cand.height)
            if any(_rect_overlap_frac(crect, (a.x, a.y, a.x + a.width, a.y + a.height)) > 0.25 for a in chosen):
                continue
            chosen.append(
                RankedAnchor(
                    rank=len(chosen) + 1,
                    x=cand.x,
                    y=cand.y,
                    width=cand.width,
                    height=cand.height,
                    cost=cand.cost,
                    border_cost=cand.border_cost,
                    max_side_cost=cand.max_side_cost,
                    longevity=cand.longevity,
                    mean_luma=cand.mean_luma,
                    target_window=cand.target_window,
                )
            )
            if len(chosen) >= max_anchors:
                break

        if chosen:
            # Keep previous #1 Primary Home sticky if it is still among the clean top anchors with strong longevity!
            if self.ranked_anchors:
                old_home = self.ranked_anchors[0]
                old_rect = (old_home.x, old_home.y, old_home.x + old_home.width, old_home.y + old_home.height)
                for idx_c, anc in enumerate(chosen):
                    if idx_c > 0 and _rect_overlap_frac(old_rect, (anc.x, anc.y, anc.x + anc.width, anc.y + anc.height)) >= 0.55:
                        if anc.cost <= 0.025 and anc.longevity >= chosen[0].longevity - 0.06:
                            chosen.insert(0, chosen.pop(idx_c))
                            chosen = [
                                RankedAnchor(
                                    rank=i + 1,
                                    x=a.x,
                                    y=a.y,
                                    width=a.width,
                                    height=a.height,
                                    cost=a.cost,
                                    border_cost=a.border_cost,
                                    max_side_cost=a.max_side_cost,
                                    longevity=a.longevity,
                                    mean_luma=a.mean_luma,
                                    target_window=a.target_window,
                                )
                                for i, a in enumerate(chosen)
                            ]
                        break
            self.ranked_anchors = chosen
        else:
            # Never retain stale anchors from an old size preset when no clean anchor fits the new size!
            self.ranked_anchors = []
        return self.ranked_anchors

    def pick_home_return_spot(
        self,
        cur_overlay_rect: Tuple[int, int, int, int],
        now: float = 0.0,
        cursor_pos: Optional[Tuple[int, int]] = None,
    ) -> Optional[BlankSpot]:
        """If currently sitting away from Primary Home #1 after a temporary dodge, return calmly ONCE when Home #1 is spotless again!"""
        if self._win_sig is None or not self.ranked_anchors or self.samples < 8:
            return None
        home = self.ranked_anchors[0]
        home_rect = (home.x, home.y, home.x + home.width, home.y + home.height)
        if _rect_overlap_frac(cur_overlay_rect, home_rect) >= 0.45:
            return None  # Already home!
        if _cursor_hits_rect(cursor_pos, home.x, home.y, home.width, home.height, pad=40):
            return None

        cl, ct, cr, cb = self._win_sig
        cw = max(1, cr - cl)
        ch = max(1, cb - ct)
        gw, gh = self.gw, self.gh
        stride, sat_cost, sat_chg, sat_seen, sat_streak, sat_luma, _ = self._build_sats(fresh_only=True)
        fx0 = max(0, min(gw - 1, int((home.x - cl) * gw / float(cw))))
        fy0 = max(0, min(gh - 1, int((home.y - ct) * gh / float(ch))))
        fx1 = max(fx0 + 1, min(gw, int(math.ceil((home.x + home.width - cl) * gw / float(cw)))))
        fy1 = max(fy0 + 1, min(gh, int(math.ceil((home.y + home.height - ct) * gh / float(ch)))))
        y0s, y1s = fy0 * stride, fy1 * stride
        cnt = sat_seen[y1s + fx1] - sat_seen[y0s + fx1] - sat_seen[y1s + fx0] + sat_seen[y0s + fx0]
        if cnt < max(6, int((fx1 - fx0) * (fy1 - fy0) * 0.80)):
            return None
        avg_cost = max(0.0, sat_cost[y1s + fx1] - sat_cost[y0s + fx1] - sat_cost[y1s + fx0] + sat_cost[y0s + fx0]) / float(cnt)
        avg_chg = max(0.0, sat_chg[y1s + fx1] - sat_chg[y0s + fx1] - sat_chg[y1s + fx0] + sat_chg[y0s + fx0]) / float(cnt)
        avg_streak = max(0.0, sat_streak[y1s + fx1] - sat_streak[y0s + fx1] - sat_streak[y1s + fx0] + sat_streak[y0s + fx0]) / float(cnt)
        max_side, dirty_sides = self._sat_side_stats(fx0, fy0, fx1, fy1, stride, sat_cost, sat_seen)
        if avg_cost > 0.022 or avg_chg > 0.015 or avg_streak < 8.0 or max_side > 0.24 or dirty_sides >= 2:
            return None
        avg_luma = max(0.0, sat_luma[y1s + fx1] - sat_luma[y0s + fx1] - sat_luma[y1s + fx0] + sat_luma[y0s + fx0]) / float(cnt)
        return BlankSpot(
            x=home.x,
            y=home.y,
            width=home.width,
            height=home.height,
            std_dev=round(avg_cost * 100.0, 2),
            mean_luma=round(avg_luma, 1),
            target_window=home.target_window,
        )

    def summarize_live_pockets(
        self,
        cur_overlay_rect: Optional[Tuple[int, int, int, int]] = None,
        max_pockets: int = 4,
    ) -> Dict[str, Any]:
        """Fast (<0.5 ms) privacy-safe summary of current blank pockets across the host window for diagnostic logging.

        Returns numeric-only metrics:
          - `blank_pct`: percentage of freshly observed window cells currently clean (`ema <= 0.055`)
          - `pockets`: up to `max_pockets` spatially distinct live clean rectangles:
              `[x, y, w, h, cost_pct, avg_streak, zone_tag]`
        """
        if self._win_sig is None or self.samples < 1:
            return {"blank_pct": 0.0, "pockets": []}
        cl, ct, cr, cb = self._win_sig
        cw = max(1, cr - cl)
        ch = max(1, cb - ct)
        gw, gh = self.gw, self.gh
        cell_w = cw / float(gw)
        cell_h = ch / float(gh)
        cur_sample = self.samples
        ema = self._ema
        chg = self._change_ema
        seen = self._seen
        last_obs = self._last_obs
        streak = self._clean_streak

        obs_total = 0
        obs_clean = 0
        heights = [0] * (gw + 1)
        raw_cands: List[Tuple[int, int, int, int, int, float, float]] = []

        stride, sat_cost, _, sat_seen, sat_streak, _, _ = self._build_sats(fresh_only=True)

        for gy in range(gh):
            roff = gy * gw
            for gx in range(gw):
                idx = roff + gx
                if last_obs[idx] == cur_sample and seen[idx] > 0:
                    obs_total += 1
                    if ema[idx] <= 0.055 and chg[idx] <= 0.045:
                        obs_clean += 1
                        heights[gx] += 1
                    else:
                        heights[gx] = 0
                else:
                    heights[gx] = 0
            stack: List[Tuple[int, int]] = []
            for gx in range(gw + 1):
                h_cur = heights[gx]
                start_x = gx
                while stack and stack[-1][1] > h_cur:
                    sx_g, h_pop = stack.pop()
                    start_x = sx_g
                    gx0, gx1 = sx_g, gx
                    gy0, gy1 = gy - h_pop + 1, gy + 1
                    pw = int(round((gx1 - gx0) * cell_w))
                    ph = int(round((gy1 - gy0) * cell_h))
                    if pw >= 320 and ph >= 240:
                        area = pw * ph
                        y0s, y1s = gy0 * stride, gy1 * stride
                        cnt = sat_seen[y1s + gx1] - sat_seen[y0s + gx1] - sat_seen[y1s + gx0] + sat_seen[y0s + gx0]
                        if cnt >= 4:
                            c_avg = max(0.0, sat_cost[y1s + gx1] - sat_cost[y0s + gx1] - sat_cost[y1s + gx0] + sat_cost[y0s + gx0]) / float(cnt)
                            st_avg = max(0.0, sat_streak[y1s + gx1] - sat_streak[y0s + gx1] - sat_streak[y1s + gx0] + sat_streak[y0s + gx0]) / float(cnt)
                            px = int(round(cl + gx0 * cell_w))
                            py = int(round(ct + gy0 * cell_h))
                            raw_cands.append((area, px, py, pw, ph, c_avg, st_avg))
                if h_cur > 0 and (not stack or stack[-1][1] < h_cur):
                    stack.append((start_x, h_cur))

        raw_cands.sort(key=lambda item: item[0], reverse=True)
        chosen: List[List[Any]] = []
        chosen_rects: List[Tuple[int, int, int, int]] = []
        for _, px, py, pw, ph, c_avg, st_avg in raw_cands:
            rect = (px, py, px + pw, py + ph)
            if any(_rect_overlap_frac(rect, r) > 0.30 for r in chosen_rects):
                continue
            cx_f = ((px + pw * 0.5) - cl) / float(cw)
            cy_f = ((py + ph * 0.5) - ct) / float(ch)
            h_tag = "left" if cx_f < 0.36 else ("right" if cx_f > 0.64 else "center")
            v_tag = "top" if cy_f < 0.38 else ("bot" if cy_f > 0.62 else "mid")
            chosen.append([px, py, pw, ph, round(c_avg * 100.0, 2), round(st_avg, 1), f"{v_tag}-{h_tag}"])
            chosen_rects.append(rect)
            if len(chosen) >= max_pockets:
                break

        blank_pct = round((obs_clean * 100.0) / float(obs_total), 1) if obs_total > 0 else 0.0
        return {"blank_pct": blank_pct, "pockets": chosen}

    def sample_live_window(
        self,
        cur_overlay_rect: Optional[Tuple[int, int, int, int]] = None,
        title_keywords: Tuple[str, ...] = DEFAULT_HOST_TITLES,
    ) -> Optional[Tuple[float, str]]:
        """Grab the live AI host window once (~12 ms RAM-only) and update BOTH live sensor & persistent blank heatmap."""
        if ImageGrab is None:
            return None
        win = find_target_window_rect(title_keywords)
        if win is None:
            return None
        wl, wt, wr, wb, title = win
        top_inset = max(52, min(140, int((wb - wt) * 0.065)))
        bot_inset = max(96, min(180, int((wb - wt) * 0.11)))
        crop_l, crop_t, crop_r, crop_b = _clamp_crop_to_monitor_work(wl + 16, wt + top_inset, wr - 16, wb - bot_inset)
        if (crop_r - crop_l) < 260 or (crop_b - crop_t) < 220:
            return None
        try:
            img = ImageGrab.grab(bbox=(crop_l, crop_t, crop_r, crop_b), all_screens=True).convert("L")
        except Exception:
            return None
        prev_samples = self.samples
        ring_busy = self.update_from_image(
            gray_img=img,
            crop_rect=(crop_l, crop_t, crop_r, crop_b),
            cur_overlay_rect=cur_overlay_rect,
        )
        # If update_from_image rejected an all-black Lock-Screen/display-sleep/DRM frame, DO NOT overwrite _last_gray_capture!
        if self.samples == prev_samples:
            return None
        self._last_gray_capture = (img, crop_l, crop_t)
        return ring_busy, title


def clamp_01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


def should_relocate_parked_spot(
    ring: RingHealth,
    baseline_busy: Optional[float],
    parked_proven: bool,
    samples: int,
    perim_clear: bool,
    auto_fit_oversized: bool = False,
    baseline_sides: Optional[Tuple[float, float, float, float]] = None,
    user_placed: bool = False,
    cramped_autofit: bool = False,
) -> Tuple[bool, str, bool]:
    """Auto-Blank 2.0 Calm & Predictable Decision Gate (pure function, 100% testable without Win32!).

    Key guarantees:
    1. Manual user placement (`user_placed=True`, e.g., Monitor 2 or hand-placed corner) is 100% SACRED -> NEVER yanked!
    2. `ring` comes from the LIVE instantaneous frame (zero 21s sticky EMA) + settled baseline (zero one-way downward ratchet!).
    3. `side_invaded` requires genuine new growth above the side's settled baseline (`delta >= 0.18, sb >= 0.26`).
    4. `upgrade_spotless` ONLY requests an upgrade when genuinely cramped (Auto-Fit expansion) OR visibly crowded on
       >=2 sides / blocked perimeter (and destination gate strictly requires a genuinely spotless open anchor!).
    """
    # Manual user drag/resize (including locking onto Monitor 2!) is 100% sacred — NEVER override automatically!
    if user_placed:
        return False, "user_locked", False

    if ring.off_window:
        return True, "off_window", False

    if not parked_proven:
        if samples < 5:
            return False, "learning", False
        if auto_fit_oversized:
            return True, "initial_autofit_shrink", False
        if ring.median_busy <= 0.09 and ring.max_side_busy <= 0.24 and ring.change_rate <= 0.045 and perim_clear:
            return False, "lock_in_calm", True
        if ring.median_busy >= 0.14 or ring.max_side_busy >= 0.34 or ring.change_rate >= 0.06 or not perim_clear:
            return True, "initial_settle", False
        return False, "lock_in_quiet", True

    base = baseline_busy if baseline_busy is not None else 0.0
    ring_grew = ring.median_busy >= max(0.18, base + 0.12)
    active_change = ring.change_rate >= 0.08

    # Per-side LIVE intrusion detector against the settled static baseline (never ratcheted down by brief scroll gaps!)
    side_invaded = False
    dirty_sides = 0
    for i in range(4):
        sb = ring.side_busy[i]
        if sb < 0.0:
            continue
        if sb >= 0.24:
            dirty_sides += 1
        sc = ring.side_chg[i]
        if baseline_sides is not None and baseline_sides[i] >= 0.0:
            delta = sb - baseline_sides[i]
            # Active motion on an encroaching side triggers early; purely static single-side change requires
            # unmistakable heavy cover (sb >= 0.50 & delta >= 0.36, or blocked perimeter) so mild neighbor text never loops!
            if (
                (sb >= 0.26 and delta >= 0.18 and sc >= 0.06)
                or (sb >= 0.50 and delta >= 0.36)
                or (sb >= 0.32 and delta >= 0.24 and not perim_clear)
            ):
                side_invaded = True
        else:
            if (sb >= 0.26 and sc >= 0.07) or (sb >= 0.52 and not perim_clear):
                side_invaded = True

    if side_invaded:
        return True, "side_invaded", False

    # Global encroachment: requires genuine median growth OR active new motion on a blocked perimeter
    if (ring_grew and (active_change or not perim_clear)) or (not perim_clear and active_change and ring.mean_busy >= 0.16):
        return True, "encroached_locked", False

    # Calm expansion / upgrade ONLY when genuinely cramped Auto-Fit OR visibly crowded on >= 2 sides / blocked perimeter!
    # A corner-parked overlay with only 1 static neighboring wall (`dirty_sides <= 1` & `perim_clear=True`) is ALREADY calm!
    if samples >= 8:
        suboptimal_spot = (
            cramped_autofit
            or (dirty_sides >= 2 and ring.mean_busy >= 0.16 and (not perim_clear or ring.median_busy >= 0.04))
            or ((not perim_clear) and ring.mean_busy >= 0.16)
        )
        if suboptimal_spot:
            return True, "upgrade_spotless", False

    return False, "stay_locked", False
