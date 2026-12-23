# SPDX-License-Identifier: GPL-3.0-or-later
"""CLI entrypoint: python -m idlecrews [--mode live|demo] [--overlay] [--port 47821] [--no-browser] [--debug]."""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import site
import subprocess
import sys
import sysconfig
import threading
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional

from idlecrews import __version__
from idlecrews.i18n import tr as _i18n_tr
from idlecrews.paths import get_bundle_root, get_data_root, get_repo_root, is_frozen, set_debug_logging
from idlecrews.server import IdleCrewsServer

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _safe_print(msg: str, stream=None) -> None:
    target = sys.stdout if stream is None else stream
    if target is None:
        return
    try:
        print(msg, file=target)
    except UnicodeEncodeError:
        enc = getattr(target, "encoding", None) or "ascii"
        try:
            print(msg.encode(enc, errors="replace").decode(enc, errors="replace"), file=target)
        except OSError:
            pass
    except OSError:
        pass


def _win_alert(title: str, text: str, info: bool = False) -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        icon = 0x00000040 if info else 0x00000030  # MB_ICONINFORMATION / MB_ICONWARNING
        ctypes.windll.user32.MessageBoxW(0, text, title, icon)
    except Exception:
        pass


def _format_browser_url(bind_host: str, port: int) -> str:
    url_host = bind_host.strip("[]")
    if url_host in ("0.0.0.0", "*"):
        url_host = "127.0.0.1"
    elif url_host == "::":
        url_host = "::1"
    url_host_fmt = f"[{url_host}]" if ":" in url_host else url_host
    return f"http://{url_host_fmt}:{port}/"


def _is_idlecrews_running_on(bind_host: str, port: int) -> bool:
    url = _format_browser_url(bind_host, port).rstrip("/") + "/api/style"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=0.6) as resp:
            if getattr(resp, "status", 0) == 200:
                body = resp.read(512).decode("utf-8", errors="ignore")
                return "avatar_theme" in body
    except Exception:
        pass
    return False


def _share_data_roots() -> list[Path]:
    """Return candidate share/idlecrews data directories (handles Debian/Ubuntu /usr/local/share/idlecrews wheels too!)."""
    roots: list[Path] = []
    seen: set[str] = set()
    raw_cands: list[Optional[str]] = [
        sysconfig.get_path("data"),
        sys.prefix,
        sys.base_prefix,
        getattr(site, "USER_BASE", None),
    ]
    for base in raw_cands:
        if not base:
            continue
        p = Path(base) / "share" / "idlecrews"
        key = str(p)
        if key not in seen:
            seen.add(key)
            roots.append(p)
    return roots


_DARWIN_HELPER_FALLBACKS: tuple[Path, ...] = (
    Path("/opt/homebrew/opt/idlecrews/libexec/idlecrews-mac-overlay"),
    Path("/usr/local/opt/idlecrews/libexec/idlecrews-mac-overlay"),
    Path("/opt/homebrew/bin/idlecrews-mac-overlay"),
    Path("/usr/local/bin/idlecrews-mac-overlay"),
)


def _find_mac_overlay_helper(repo_root: Path, bundle_root: Path) -> Optional[Path]:
    """Locate the native macOS Swift overlay helper (`idlecrews-mac-overlay`) if installed."""
    def _is_runnable(path: Path) -> bool:
        try:
            return path.is_file() and (sys.platform == "win32" or os.access(path, os.X_OK))
        except OSError:
            return False

    env_override = (os.environ.get("IDLECREWS_MAC_OVERLAY_BIN") or "").strip()
    if env_override:
        cand = Path(env_override).expanduser()
        if _is_runnable(cand):
            return cand

    which_bin = shutil.which("idlecrews-mac-overlay")
    if which_bin:
        cand = Path(which_bin)
        if _is_runnable(cand):
            return cand

    candidates = [
        bundle_root / "idlecrews-mac-overlay",
        repo_root / "idlecrews-mac-overlay",
        bundle_root / "libexec" / "idlecrews-mac-overlay",
        bundle_root / "bin" / "idlecrews-mac-overlay",
        repo_root / "libexec" / "idlecrews-mac-overlay",
        repo_root / "bin" / "idlecrews-mac-overlay",
        Path(sys.prefix) / "libexec" / "idlecrews-mac-overlay",
        Path(sys.prefix) / "bin" / "idlecrews-mac-overlay",
        Path(sys.base_prefix) / "libexec" / "idlecrews-mac-overlay",
    ]
    if sys.platform == "darwin":
        candidates.extend(_DARWIN_HELPER_FALLBACKS)
    for cand in candidates:
        if _is_runnable(cand):
            return cand
    return None


def _run_mac_overlay(
    helper_bin: Path,
    ui_dir: Path,
    repo_root: Path,
    bind_host: str,
    port: int,
    initial_mode: str,
    respect_saved: bool,
) -> int:
    """Start the local HTTP/SSE backend and launch the zero-TCC native macOS Manual Overlay shell."""
    chosen_port = port
    last_err: Optional[OSError] = None
    max_offsets = 1 if port == 0 else 9
    cand_srv: Optional[IdleCrewsServer] = None

    for offset in range(max_offsets):
        cand_port = port + offset
        if cand_port > 65535:
            break
        srv_try = IdleCrewsServer(
            ui_dir=ui_dir,
            host=bind_host,
            port=cand_port,
            initial_mode=initial_mode,
            respect_saved_mode=respect_saved,
        )
        chosen_port = cand_port
        try:
            srv_try.start_background()
            cand_srv = srv_try
            try:
                if cand_srv._httpd is not None:
                    chosen_port = int(cand_srv._httpd.server_address[1])
                else:
                    chosen_port = cand_port
            except Exception:
                chosen_port = cand_port
            break
        except OSError as exc:
            last_err = exc
            if cand_port > 0 and _is_idlecrews_running_on(bind_host, cand_port):
                existing_url = _format_browser_url(bind_host, cand_port)
                if not respect_saved and initial_mode in ("demo", "live"):
                    try:
                        import json as _json
                        req_m = urllib.request.Request(
                            existing_url.rstrip("/") + "/api/mode",
                            data=_json.dumps({"mode": initial_mode, "persist": False}).encode("utf-8"),
                            headers={
                                "Content-Type": "application/json",
                                "Origin": existing_url.rstrip("/"),
                            },
                            method="POST",
                        )
                        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                        with opener.open(req_m, timeout=1.5):
                            pass
                    except Exception:
                        pass
                _safe_print(f"IdleCrews is already running at {existing_url}")
                return 0
            continue

    if cand_srv is None:
        _safe_print(
            f"Could not bind {bind_host}:{port}-{chosen_port} ({last_err}). Close conflicting apps and try again.",
            sys.stderr,
        )
        return 1

    base_url = _format_browser_url(bind_host, chosen_port).rstrip("/")
    overlay_url = f"{base_url}/?overlay=1&mac=1"
    data_dir = get_data_root(repo_root)
    pid_file = data_dir / "logs" / "overlay.pid"
    my_pid = os.getpid()
    try:
        import json as _json

        pid_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_pid = pid_file.parent / f".overlay.{my_pid}.pid.tmp"
        tmp_pid.write_text(
            _json.dumps({"pid": my_pid, "port": chosen_port, "mode": "mac_overlay"}) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp_pid, pid_file)
    except Exception:
        pass
    stop_ev = threading.Event()
    proc_holder: list[Optional[subprocess.Popen]] = [None]

    def _request_shutdown() -> None:
        stop_ev.set()
        proc = proc_holder[0]
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            cand_srv.stop()
        except Exception:
            pass

    cand_srv._shutdown_cb = _request_shutdown  # type: ignore[attr-defined]

    prev_sigterm = None
    prev_sighup = None
    if hasattr(signal, "SIGTERM"):
        try:
            prev_sigterm = signal.getsignal(signal.SIGTERM)
            signal.signal(
                signal.SIGTERM,
                lambda _s, _f: threading.Thread(target=_request_shutdown, daemon=True).start(),
            )
        except Exception:
            prev_sigterm = None
    if hasattr(signal, "SIGHUP"):
        try:
            cur_hup = signal.getsignal(signal.SIGHUP)
            if cur_hup != signal.SIG_IGN:
                prev_sighup = cur_hup
                signal.signal(
                    signal.SIGHUP,
                    lambda _s, _f: threading.Thread(target=_request_shutdown, daemon=True).start(),
                )
        except Exception:
            prev_sighup = None

    cmd = [
        str(helper_bin),
        "--url",
        overlay_url,
        "--port",
        str(chosen_port),
        "--server-pid",
        str(os.getpid()),
        "--data-dir",
        str(data_dir),
    ]
    _safe_print(f"IdleCrews macOS overlay running at {base_url}/ (mode={cand_srv.engine.mode}, 0 AI tokens)")

    exit_code = 0
    try:
        if not stop_ev.is_set():
            proc = subprocess.Popen(cmd)
            proc_holder[0] = proc
            if stop_ev.is_set() and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            while not stop_ev.is_set():
                rc = proc.poll()
                if rc is not None:
                    exit_code = int(rc)
                    break
                stop_ev.wait(timeout=0.15)
        if stop_ev.is_set():
            exit_code = 0
    except KeyboardInterrupt:
        _safe_print("\nIdleCrews stopped.")
        exit_code = 0
    except OSError as exc:
        _safe_print(f"Could not launch macOS overlay helper '{helper_bin}': {exc}", sys.stderr)
        exit_code = 1
    finally:
        stop_ev.set()
        proc = proc_holder[0]
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.5)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=1.5)
                except Exception:
                    pass
            except Exception:
                pass
        try:
            cand_srv.stop()
        except Exception:
            pass
        try:
            import json as _json

            if pid_file.is_file():
                rec = _json.loads(pid_file.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00"))
                if isinstance(rec, dict) and int(rec.get("pid") or 0) == my_pid:
                    pid_file.unlink(missing_ok=True)
        except Exception:
            pass
        if prev_sigterm is not None and hasattr(signal, "SIGTERM"):
            try:
                signal.signal(signal.SIGTERM, prev_sigterm)
            except Exception:
                pass
        if prev_sighup is not None and hasattr(signal, "SIGHUP"):
            try:
                signal.signal(signal.SIGHUP, prev_sighup)
            except Exception:
                pass

    return exit_code


def _run_hook_installer(repo_root: Path, script_name: str, action_flag: str, show_dialog: bool = False) -> int:
    import importlib.util

    bundle_root = get_bundle_root()
    candidates = [
        repo_root / "examples" / script_name,
        bundle_root / "examples" / script_name,
    ] + [r / "examples" / script_name for r in _share_data_roots()]
    script_path: Optional[Path] = next((p for p in candidates if p.is_file()), None)
    if script_path is None:
        msg = f"Could not locate examples/{script_name} from {repo_root}"
        _safe_print(msg, sys.stderr)
        if show_dialog and is_frozen() and sys.platform == "win32":
            _win_alert("IdleCrews Hook Setup", msg, info=False)
        return 1
    spec = importlib.util.spec_from_file_location("_idlecrews_hook_cli", str(script_path))
    if spec is None or spec.loader is None:
        return 1
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ok: Optional[bool] = None
    msg = ""
    if script_name == "cursor_hook.py":
        if action_flag == "--install" and hasattr(mod, "install_cursor_hook"):
            ok, msg = mod.install_cursor_hook(script_path=script_path)
        elif action_flag == "--uninstall" and hasattr(mod, "uninstall_cursor_hook"):
            ok, msg = mod.uninstall_cursor_hook()
    elif script_name == "claude_code_hook.py":
        if action_flag == "--install" and hasattr(mod, "install_claude_hook"):
            ok, msg = mod.install_claude_hook(script_path=script_path)
        elif action_flag == "--uninstall" and hasattr(mod, "uninstall_claude_hook"):
            ok, msg = mod.uninstall_claude_hook()
    if ok is not None:
        _safe_print(msg, sys.stdout if ok else sys.stderr)
        if show_dialog and is_frozen() and sys.platform == "win32":
            _win_alert("IdleCrews Hook Setup", msg, info=bool(ok))
        return 0 if ok else 1
    return int(mod.main([action_flag]))


def main(argv=None) -> int:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    parser = argparse.ArgumentParser(
        prog="idlecrews",
        description="IdleCrews 3D mini-crews desktop companion & overlay (0 AI tokens)",
    )
    parser.add_argument("-V", "--version", action="version", version=f"IdleCrews {__version__}")
    parser.add_argument("--mode", choices=["live", "demo"], default=None, help="Initial feed mode (defaults to last saved or live)")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (loopback only by default)")
    parser.add_argument("--allow-lan", action="store_true", help="Allow binding to non-loopback interfaces (trusted LAN only)")
    parser.add_argument("--port", type=int, default=47821, help="HTTP port")
    parser.add_argument("--overlay", action="store_true", help="Launch frameless transparent desktop overlay (Windows tray or macOS native helper)")
    parser.add_argument("--preview", action="store_true", help="Launch in web browser preview instead of desktop overlay")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    parser.add_argument("--debug", action="store_true", help="Enable verbose local JSONL debug logs")
    parser.add_argument("--install-claude-hook", action="store_true", help="Install optional fast fail-open Claude Code hook")
    parser.add_argument("--uninstall-claude-hook", action="store_true", help="Remove IdleCrews hook from ~/.claude/settings.json")
    parser.add_argument("--install-cursor-hook", action="store_true", help="Install safe fail-open Cursor IDE hook (~/.cursor/hooks.json)")
    parser.add_argument("--uninstall-cursor-hook", action="store_true", help="Remove IdleCrews hook from ~/.cursor/hooks.json")
    parser.add_argument("--uninstall-cleanup", action="store_true", help="Stop running overlay and remove optional IDE hooks cleanly")
    parser.add_argument("--sync-titles-hook", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--sync-titles-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--check-overlay-imports", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.check_overlay_imports:
        try:
            import idlecrews.blank_finder  # noqa: F401
            if sys.platform == "win32":
                import idlecrews.overlay_win  # noqa: F401
                import PIL.Image  # noqa: F401
                import PIL.ImageGrab  # noqa: F401
                import psutil  # noqa: F401
                import pystray  # noqa: F401
                import pystray._util.win32  # noqa: F401
        except Exception as exc:
            _safe_print(f"overlay import check failed: {exc}", sys.stderr)
            return 1
        _safe_print("overlay imports OK")
        return 0
    if args.sync_titles_worker:
        from idlecrews.sync_titles import main as _st_main
        return int(_st_main(["--worker"]))
    if args.sync_titles_hook:
        from idlecrews.sync_titles import main as _st_main
        return int(_st_main(["--hook", str(args.sync_titles_hook)]))

    repo_root = get_repo_root()
    bundle_root = get_bundle_root()
    if args.uninstall_cleanup:
        import json
        import socket
        from idlecrews.paths import get_config_dir, get_logs_dir

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        shutdown_ports = []
        try:
            pid_file = get_logs_dir(repo_root) / "overlay.pid"
            if pid_file.is_file():
                pf = json.loads(pid_file.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00"))
                if isinstance(pf, dict):
                    cp = int(pf.get("port") or 0)
                    if 1 <= cp <= 65535:
                        shutdown_ports.append(cp)
        except Exception:
            pass
        for p in range(47821, 47830):
            if p not in shutdown_ports:
                shutdown_ports.append(p)
        for p in shutdown_ports:
            for host_try in ("127.0.0.1", "::1"):
                try:
                    with socket.create_connection((host_try, p), timeout=0.12):
                        pass
                    h_fmt = f"[{host_try}]" if ":" in host_try else host_try
                    req = urllib.request.Request(
                        f"http://{h_fmt}:{p}/api/overlay/shutdown",
                        data=b"{}",
                        headers={"Content-Type": "application/json", "Origin": f"http://{h_fmt}:{p}"},
                        method="POST",
                    )
                    with opener.open(req, timeout=1.0):
                        pass
                    break
                except Exception:
                    pass
        try:
            from idlecrews.sync_titles import set_antigravity_hook
            set_antigravity_hook(False)
        except Exception:
            pass
        # Keep persisted overlay.json auto_launch_with_antigravity in sync with hook removal (prevents stale checkmark on reinstall!)
        try:
            ov_cfg = get_config_dir(repo_root) / "overlay.json"
            if ov_cfg.is_file():
                raw_ov = json.loads(ov_cfg.read_text(encoding="utf-8-sig"))
                if isinstance(raw_ov, dict) and raw_ov.get("auto_launch_with_antigravity"):
                    raw_ov["auto_launch_with_antigravity"] = False
                    ov_cfg.write_text(json.dumps(raw_ov, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except Exception:
            pass
        for script_name in ("claude_code_hook.py", "cursor_hook.py"):
            try:
                _run_hook_installer(repo_root, script_name, "--uninstall")
            except Exception:
                pass
        return 0
    if args.install_claude_hook:
        return _run_hook_installer(repo_root, "claude_code_hook.py", "--install", show_dialog=True)
    if args.uninstall_claude_hook:
        return _run_hook_installer(repo_root, "claude_code_hook.py", "--uninstall", show_dialog=True)
    if args.install_cursor_hook:
        return _run_hook_installer(repo_root, "cursor_hook.py", "--install", show_dialog=True)
    if args.uninstall_cursor_hook:
        return _run_hook_installer(repo_root, "cursor_hook.py", "--uninstall", show_dialog=True)

    if args.debug:
        set_debug_logging(True)

    if not (0 <= args.port <= 65535):
        _safe_print(f"Invalid port '{args.port}' (expected 0..65535).", sys.stderr)
        return 2

    bind_host = (args.host or "").strip().strip("[]") or "127.0.0.1"
    if bind_host.lower() not in _LOOPBACK_HOSTS and not args.allow_lan:
        _safe_print(
            f"Refusing to bind non-loopback host '{bind_host}' without --allow-lan (IdleCrews is local-only by default).",
            sys.stderr,
        )
        return 2

    ui_candidates = [
        bundle_root / "ui",
        repo_root / "ui",
    ] + [r / "ui" for r in _share_data_roots()] + [
        Path(__file__).resolve().parent / "ui",
    ]
    ui_dir = next((p for p in ui_candidates if (p / "index.html").is_file()), ui_candidates[0])
    if not (ui_dir / "index.html").is_file():
        _safe_print(f"UI directory missing index.html: {ui_dir}", sys.stderr)
        return 1

    initial_mode = args.mode or "live"
    respect_saved = args.mode is None

    is_ssh = bool(os.environ.get("SSH_TTY") or os.environ.get("SSH_CONNECTION"))
    is_headless_linux = sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    mac_helper = _find_mac_overlay_helper(repo_root, bundle_root) if sys.platform == "darwin" else None

    # Double-clicking the standalone Windows IdleCrews.exe (or running a Homebrew-installed macOS build
    # with idlecrews-mac-overlay present) launches Desktop Overlay automatically unless --preview/--no-browser!
    launch_overlay = bool(
        args.overlay
        or (is_frozen() and sys.platform == "win32" and not args.preview and not args.no_browser)
        or (sys.platform == "darwin" and mac_helper is not None and not args.preview and not args.no_browser and not is_ssh)
    )
    if launch_overlay:
        if sys.platform == "win32":
            try:
                from idlecrews.overlay_win import WindowsOverlayApp
            except ImportError as exc:
                mod_name = str(exc.name or exc)
                msg = _i18n_tr("auto", "missing_deps_msg").format(mod=mod_name)
                title = _i18n_tr("auto", "missing_deps_title")
                _safe_print(msg, sys.stderr)
                _win_alert(title, msg)
                return 1
            return WindowsOverlayApp(
                ui_dir=ui_dir,
                host=bind_host,
                port=args.port,
                initial_mode=initial_mode,
                respect_saved_mode=respect_saved,
            ).run()
        elif sys.platform == "darwin":
            if mac_helper is not None:
                if bind_host.lower() in (_LOOPBACK_HOSTS | {"0.0.0.0", "::", "*"}):
                    return _run_mac_overlay(
                        helper_bin=mac_helper,
                        ui_dir=ui_dir,
                        repo_root=repo_root,
                        bind_host=bind_host,
                        port=args.port,
                        initial_mode=initial_mode,
                        respect_saved=respect_saved,
                    )
                _safe_print(
                    f"Note: macOS native overlay only loads loopback URLs (got --host {bind_host}); "
                    "starting browser preview instead (use --host 0.0.0.0 --allow-lan for overlay + LAN).",
                    sys.stderr,
                )
            else:
                _safe_print(
                    "Note: macOS overlay helper 'idlecrews-mac-overlay' not found; starting browser preview instead.",
                    sys.stderr,
                )
        else:
            _safe_print(
                "Note: --overlay is supported on Windows and macOS (with native helper); starting cross-platform browser preview instead.",
                sys.stderr,
            )

    def _open_browser_safe(target_url: str) -> None:
        try:
            webbrowser.open(target_url)
        except Exception:
            pass

    # Try requested port first (avoids 600ms Windows SYN timeout on cold boot!).
    # If bind fails and IdleCrews is already listening there, open the existing browser URL cleanly;
    # otherwise fall back smoothly to port+1..port+8!
    chosen_port = args.port
    server: Optional[IdleCrewsServer] = None
    last_err: Optional[OSError] = None
    max_offsets = 1 if args.port == 0 else 9
    for offset in range(max_offsets):
        cand_port = args.port + offset
        if cand_port > 65535:
            break
        cand_srv = IdleCrewsServer(
            ui_dir=ui_dir,
            host=bind_host,
            port=cand_port,
            initial_mode=initial_mode,
            respect_saved_mode=respect_saved,
        )
        chosen_port = cand_port
        url = _format_browser_url(bind_host, chosen_port)

        preview_tray = None
        preview_tray_thread: Optional[threading.Thread] = None
        preview_tray_lock = threading.Lock()
        preview_tray_stop_ev = threading.Event()

        def _teardown_preview_tray() -> None:
            nonlocal preview_tray, preview_tray_thread
            preview_tray_stop_ev.set()
            with preview_tray_lock:
                icon_ref = preview_tray
                thr_ref = preview_tray_thread
                preview_tray = None
                preview_tray_thread = None
            if icon_ref is not None:
                if sys.platform == "win32":
                    try:
                        import ctypes

                        u32 = ctypes.WinDLL("user32")
                        u32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
                        u32.PostMessageW.restype = ctypes.c_int
                        for attr in ("_menu_hwnd", "_hwnd"):
                            mh = getattr(icon_ref, attr, None)
                            if mh:
                                u32.PostMessageW(ctypes.c_void_p(int(mh)), 0x001F, 0, 0)  # WM_CANCELMODE
                    except Exception:
                        pass
                try:
                    icon_ref.visible = False  # Synchronous NIM_DELETE -> zero ghost tray icon!
                except Exception:
                    pass
                try:
                    icon_ref.stop()
                except Exception:
                    pass
            if thr_ref is not None and thr_ref.is_alive() and threading.current_thread() is not thr_ref:
                try:
                    thr_ref.join(timeout=1.5)
                except Exception:
                    pass

        def _start_preview_tray_if_frozen(bound_port: int, bound_url: str) -> None:
            nonlocal preview_tray, preview_tray_thread
            # On frozen Windows GUI (console=False), ALWAYS provide a tray icon for --preview AND --no-browser
            # so the process is never an invisible unkillable orphan! (Set IDLECREWS_NO_TRAY=1 in headless CI tests.)
            if not (is_frozen() and sys.platform == "win32" and (args.preview or args.no_browser)):
                return
            if (os.environ.get("IDLECREWS_NO_TRAY") or "").strip().lower() in ("1", "true", "yes"):
                return
            if preview_tray_stop_ev.is_set():
                return
            try:
                import ctypes
                from PIL import Image, ImageDraw
                import pystray

                class _PreviewTrayIcon(pystray.Icon):
                    def _message(self, code, flags, **kwargs):
                        try:
                            from pystray._util import win32 as _ps_win32

                            _ps_win32.Shell_NotifyIcon(
                                code,
                                _ps_win32.NOTIFYICONDATAW(
                                    cbSize=ctypes.sizeof(_ps_win32.NOTIFYICONDATAW),
                                    hWnd=self._hwnd,
                                    uID=0x49444C50,  # "IDLP"
                                    uFlags=flags,
                                    **kwargs,
                                ),
                            )
                            return
                        except Exception:
                            pass
                        return super()._message(code, flags, **kwargs)

                img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
                d = ImageDraw.Draw(img)
                d.ellipse((4, 4, 60, 60), fill=(15, 23, 42, 255), outline=(56, 189, 248, 255), width=4)
                d.ellipse((20, 20, 44, 44), fill=(56, 189, 248, 255))

                def _open_ui(_icon=None, _item=None):
                    _open_browser_safe(bound_url)

                def _quit_preview(icon=None, _item=None, wait_stop: bool = False):
                    preview_tray_stop_ev.set()
                    try:
                        if icon is not None:
                            icon.visible = False
                            icon.stop()
                    except Exception:
                        pass
                    t_stop = threading.Thread(target=cand_srv.stop, daemon=True)
                    t_stop.start()
                    if wait_stop:
                        t_stop.join(timeout=1.5)

                def _setup_preview_tray(icon):
                    should_stop = False
                    with preview_tray_lock:
                        if preview_tray_stop_ev.is_set():
                            should_stop = True
                        else:
                            icon.visible = True
                    if should_stop:
                        try:
                            icon.visible = False
                            icon.stop()
                        except Exception:
                            pass

                menu = pystray.Menu(
                    pystray.MenuItem("Open IdleCrews in Browser", _open_ui, default=True),
                    pystray.MenuItem("Exit IdleCrews", _quit_preview),
                )
                with preview_tray_lock:
                    if preview_tray_stop_ev.is_set():
                        return
                    preview_tray = _PreviewTrayIcon("IdleCrewsPreview", img, f"IdleCrews Preview ({bound_port})", menu)
                    handlers = getattr(preview_tray, "_message_handlers", None)
                    if isinstance(handlers, dict):
                        handlers[0x0011] = lambda _w, _l: 1  # WM_QUERYENDSESSION
                        handlers[0x0016] = lambda w, _l, _ic=preview_tray: (_quit_preview(_ic, wait_stop=True) if w else None) or 0  # WM_ENDSESSION
                        handlers[0x0010] = lambda _w, _l, _ic=preview_tray: _quit_preview(_ic) or 0  # WM_CLOSE
                    preview_tray_thread = threading.Thread(
                        target=preview_tray.run,
                        kwargs={"setup": _setup_preview_tray},
                        name="idlecrews-preview-tray",
                        daemon=True,
                    )
                    preview_tray_thread.start()
            except Exception:
                with preview_tray_lock:
                    preview_tray = None
                    preview_tray_thread = None

        def _shutdown_preview() -> None:
            _teardown_preview_tray()
            try:
                cand_srv.stop()
            except Exception:
                pass

        cand_srv._shutdown_cb = _shutdown_preview  # type: ignore[attr-defined]

        def _on_bound() -> None:
            nonlocal chosen_port, url
            try:
                if cand_srv._httpd is not None:
                    chosen_port = int(cand_srv._httpd.server_address[1])
            except Exception:
                pass
            url = _format_browser_url(bind_host, chosen_port)
            _safe_print(f"IdleCrews running at {url} (mode={cand_srv.engine.mode}, 0 AI tokens)")
            _safe_print("Press Ctrl+C to stop.")
            _start_preview_tray_if_frozen(chosen_port, url)
            if not args.no_browser and not is_headless_linux and not is_ssh:
                t = threading.Timer(0.3, lambda u=url: _open_browser_safe(u))
                t.daemon = True
                t.start()

        def _handle_sigterm(_signum, _frame) -> None:
            threading.Thread(target=_shutdown_preview, daemon=True).start()

        if hasattr(signal, "SIGTERM"):
            try:
                signal.signal(signal.SIGTERM, _handle_sigterm)
            except Exception:
                pass
        if hasattr(signal, "SIGHUP"):
            try:
                # Honor `nohup idlecrews &` (SIG_IGN), while cleanly shutting down on macOS Terminal.app close!
                if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
                    signal.signal(signal.SIGHUP, _handle_sigterm)
            except Exception:
                pass

        try:
            server = cand_srv
            cand_srv.serve_forever(on_bound=_on_bound)
            return 0
        except OSError as exc:
            last_err = exc
            if cand_port > 0 and _is_idlecrews_running_on(bind_host, cand_port):
                existing_url = _format_browser_url(bind_host, cand_port)
                if args.mode in ("demo", "live"):
                    try:
                        import json as _json
                        req_m = urllib.request.Request(
                            existing_url.rstrip("/") + "/api/mode",
                            data=_json.dumps({"mode": args.mode, "persist": False}).encode("utf-8"),
                            headers={
                                "Content-Type": "application/json",
                                "Origin": existing_url.rstrip("/"),
                            },
                            method="POST",
                        )
                        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                        with opener.open(req_m, timeout=1.5):
                            pass
                    except Exception:
                        pass
                _safe_print(f"IdleCrews is already running at {existing_url}")
                if not args.no_browser and not is_headless_linux and not is_ssh:
                    _open_browser_safe(existing_url)
                return 0
            continue
        except KeyboardInterrupt:
            _safe_print("\nIdleCrews stopped.")
            return 0
        finally:
            _teardown_preview_tray()

    _safe_print(
        f"Could not bind {bind_host}:{args.port}-{chosen_port} ({last_err}). Close conflicting apps and try again.",
        sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
