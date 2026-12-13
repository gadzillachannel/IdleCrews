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


def _win_alert(title: str, text: str) -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, text, title, 0x00000030)  # MB_ICONWARNING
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
        bundle_root / "libexec" / "idlecrews-mac-overlay",
        bundle_root / "bin" / "idlecrews-mac-overlay",
        repo_root / "libexec" / "idlecrews-mac-overlay",
        repo_root / "bin" / "idlecrews-mac-overlay",
        Path(sys.prefix) / "libexec" / "idlecrews-mac-overlay",
        Path(sys.prefix) / "bin" / "idlecrews-mac-overlay",
        Path(sys.base_prefix) / "libexec" / "idlecrews-mac-overlay",
    ]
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
        cand_srv.stop()

    cand_srv._shutdown_cb = _request_shutdown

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
        proc = subprocess.Popen(cmd)
        proc_holder[0] = proc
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
        cand_srv.stop()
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


def _run_hook_installer(repo_root: Path, script_name: str, action_flag: str) -> int:
    import importlib.util

    bundle_root = get_bundle_root()
    candidates = [
        repo_root / "examples" / script_name,
        bundle_root / "examples" / script_name,
        Path(sys.prefix) / "share" / "idlecrews" / "examples" / script_name,
        Path(sys.base_prefix) / "share" / "idlecrews" / "examples" / script_name,
    ]
    user_base = getattr(site, "USER_BASE", None)
    if user_base:
        candidates.append(Path(user_base) / "share" / "idlecrews" / "examples" / script_name)
    script_path: Optional[Path] = next((p for p in candidates if p.is_file()), None)
    if script_path is None:
        _safe_print(f"Could not locate examples/{script_name} from {repo_root}", sys.stderr)
        return 1
    spec = importlib.util.spec_from_file_location("_idlecrews_hook_cli", str(script_path))
    if spec is None or spec.loader is None:
        return 1
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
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
    args = parser.parse_args(argv)

    repo_root = get_repo_root()
    bundle_root = get_bundle_root()
    if args.uninstall_cleanup:
        import socket

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for p in range(47821, 47830):
            try:
                with socket.create_connection(("127.0.0.1", p), timeout=0.12):
                    pass
                req = urllib.request.Request(
                    f"http://127.0.0.1:{p}/api/overlay/shutdown",
                    data=b"{}",
                    headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{p}"},
                    method="POST",
                )
                with opener.open(req, timeout=1.0):
                    pass
            except Exception:
                pass
        try:
            from idlecrews.sync_titles import set_antigravity_hook
            set_antigravity_hook(False)
        except Exception:
            pass
        for script_name in ("claude_code_hook.py", "cursor_hook.py"):
            try:
                _run_hook_installer(repo_root, script_name, "--uninstall")
            except Exception:
                pass
        return 0
    if args.install_claude_hook:
        return _run_hook_installer(repo_root, "claude_code_hook.py", "--install")
    if args.uninstall_claude_hook:
        return _run_hook_installer(repo_root, "claude_code_hook.py", "--uninstall")
    if args.install_cursor_hook:
        return _run_hook_installer(repo_root, "cursor_hook.py", "--install")
    if args.uninstall_cursor_hook:
        return _run_hook_installer(repo_root, "cursor_hook.py", "--uninstall")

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
        Path(sys.prefix) / "share" / "idlecrews" / "ui",
        Path(sys.base_prefix) / "share" / "idlecrews" / "ui",
        Path(__file__).resolve().parent / "ui",
    ]
    user_base = getattr(site, "USER_BASE", None)
    if user_base:
        ui_candidates.insert(4, Path(user_base) / "share" / "idlecrews" / "ui")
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

        def _start_preview_tray_if_frozen(bound_port: int, bound_url: str) -> None:
            nonlocal preview_tray
            if not (is_frozen() and sys.platform == "win32" and args.preview):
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

                def _quit_preview(icon=None, _item=None):
                    try:
                        if icon is not None:
                            icon.stop()
                    except Exception:
                        pass
                    threading.Thread(target=cand_srv.stop, daemon=True).start()

                menu = pystray.Menu(
                    pystray.MenuItem("Open IdleCrews in Browser", _open_ui, default=True),
                    pystray.MenuItem("Exit IdleCrews", _quit_preview),
                )
                preview_tray = _PreviewTrayIcon("IdleCrewsPreview", img, f"IdleCrews Preview ({bound_port})", menu)
                handlers = getattr(preview_tray, "_message_handlers", None)
                if isinstance(handlers, dict):
                    handlers[0x0011] = lambda _w, _l: 1  # WM_QUERYENDSESSION
                    handlers[0x0016] = lambda w, _l: (_quit_preview(preview_tray) if w else None) or 0  # WM_ENDSESSION
                    handlers[0x0010] = lambda _w, _l: _quit_preview(preview_tray) or 0  # WM_CLOSE
                threading.Thread(target=preview_tray.run, name="idlecrews-preview-tray", daemon=True).start()
            except Exception:
                preview_tray = None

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

        def _shutdown_async() -> None:
            if preview_tray is not None:
                try:
                    preview_tray.stop()
                except Exception:
                    pass
            cand_srv.stop()

        cand_srv._shutdown_cb = _shutdown_async

        def _handle_sigterm(_signum, _frame) -> None:
            threading.Thread(target=_shutdown_async, daemon=True).start()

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
                _safe_print(f"IdleCrews is already running at {existing_url}")
                if not args.no_browser and not is_headless_linux and not is_ssh:
                    _open_browser_safe(existing_url)
                return 0
            continue
        except KeyboardInterrupt:
            _safe_print("\nIdleCrews stopped.")
            return 0
        finally:
            if preview_tray is not None:
                try:
                    preview_tray.stop()
                except Exception:
                    pass

    _safe_print(
        f"Could not bind {bind_host}:{args.port}-{chosen_port} ({last_err}). Close conflicting apps and try again.",
        sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
