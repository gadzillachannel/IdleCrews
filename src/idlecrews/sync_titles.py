"""Ultra-lightweight, non-blocking, zero-AI-token Antigravity sidebar title syncer.

Engineered for older / low-spec machines (e.g., 2019 Intel Mac or constrained PC):
- Runs with `python -S` / `python3 -S` (skips site-packages -> ~2x faster startup, lower RAM)
- Zero heavy imports on fast-path (no urllib, no ssl, no pathlib, no third-party deps)
- Adaptive cooldown via 0-byte stamp:
    * When IdleCrews is running: syncs at most once every 30s
    * When IdleCrews is closed:  syncs at most once every 300s (5 min)
- In `--hook` mode, spawns a detached background `--worker` ONLY when cooldown expires,
  so the Antigravity hook NEVER waits on HTTP (~20-25ms total hook duration, 0 console window!)
- Forces IPv4 127.0.0.1 for localhost (avoids Windows 1000ms ::1 IPv6 timeout)
- Uses ONLY documented ConversationService/ListConversations when official env vars exist
"""

import os
import sys
import time

_SCRIPT_PATH = os.path.abspath(__file__)


def _detect_repo_root() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    # Support BOTH source tree (<repo>/src/idlecrews/sync_titles.py -> 3 levels)
    # AND frozen _internal/hooks/sync_titles.py invoked via system Python (also 3 levels up to <app_dir>!)
    d1 = os.path.dirname(_SCRIPT_PATH)
    d2 = os.path.dirname(d1)
    d3 = os.path.dirname(d2)
    if os.path.basename(d1).lower() == "hooks":
        if os.path.isfile(os.path.join(d2, "IdleCrews.exe")):
            return d2
        if os.path.isfile(os.path.join(d3, "IdleCrews.exe")):
            return d3
    return d3


_REPO_ROOT = _detect_repo_root()


def _normalize_homebrew_opt_path(raw_path: str, is_python: bool = False) -> str:
    """Convert versioned Homebrew Cellar paths into upgrade-safe /opt/<formula>/... paths on POSIX."""
    if sys.platform == "win32" or not raw_path:
        return raw_path
    opt_libexec = (os.environ.get("IDLECREWS_HOMEBREW_OPT") or "").strip()
    if not is_python and opt_libexec:
        try:
            real_p = os.path.realpath(raw_path)
            real_opt = os.path.realpath(opt_libexec)
            if real_p == real_opt or real_p.startswith(real_opt + os.sep):
                rel = os.path.relpath(real_p, real_opt)
                cand = os.path.normpath(os.path.join(opt_libexec, rel))
                if os.path.isfile(cand):
                    return cand
        except OSError:
            pass
    for probe in (raw_path, os.path.realpath(raw_path)):
        probe_s = probe.replace("\\", "/")
        marker = "/Cellar/"
        idx = probe_s.find(marker)
        if idx < 0:
            continue
        prefix = probe_s[:idx]
        after = probe_s[idx + len(marker) :]
        parts = after.split("/", 2)
        if len(parts) < 3 or not parts[0] or not parts[1] or not parts[2]:
            continue
        formula, _ver, rest = parts
        opt_dir = f"{prefix}/opt/{formula}"
        if not os.path.isdir(opt_dir):
            continue
        if is_python:
            py_env = (os.environ.get("IDLECREWS_PYTHON_BIN") or "").strip()
            if py_env and py_env.replace("\\", "/").startswith(opt_dir + "/") and _is_real_python_exe(py_env):
                return py_env
            py_names = []
            if "@" in formula:
                ver_suffix = formula.split("@", 1)[1].strip()
                if ver_suffix:
                    py_names.append(f"python{ver_suffix}")
            py_names.extend(["python3", "python"])
            for nm in py_names:
                cand_bin = f"{opt_dir}/bin/{nm}"
                if _is_real_python_exe(cand_bin):
                    return cand_bin
        cand = f"{opt_dir}/{rest}"
        if os.path.isfile(cand):
            return cand
    return raw_path


def _resolve_hook_script_path() -> str:
    """Return on-disk path to sync_titles.py (supports frozen PyInstaller _MEIPASS/hooks/sync_titles.py & Homebrew opt_libexec)."""
    if not getattr(sys, "frozen", False):
        return _normalize_homebrew_opt_path(_SCRIPT_PATH, is_python=False)
    cands = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(os.path.join(meipass, "hooks", "sync_titles.py"))
        cands.append(os.path.join(meipass, "sync_titles.py"))
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    cands.append(os.path.join(exe_dir, "_internal", "hooks", "sync_titles.py"))
    cands.append(os.path.join(exe_dir, "hooks", "sync_titles.py"))
    for p in cands:
        if os.path.isfile(p):
            return os.path.abspath(p)
    return _normalize_homebrew_opt_path(_SCRIPT_PATH, is_python=False)


def _dir_is_writable_fast(path: str) -> bool:
    """Real write-probe check (Windows os.access(W_OK) ignores NTFS ACLs on Program Files!)."""
    probe = None
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, f".ic_probe_{os.getpid()}_{int(time.time() * 1000) % 100000}")
        with open(probe, "wb") as fh:
            fh.write(b"1")
        try:
            os.unlink(probe)
        except OSError:
            pass
        return True
    except OSError:
        if probe:
            try:
                os.unlink(probe)
            except OSError:
                pass
        return False


def _resolve_data_root() -> str:
    """Resolve IdleCrews writable data root using pure `os` (works under `python -S`!)."""
    override = (os.environ.get("IDLECREWS_DATA_DIR") or "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    legacy_cfg = os.path.join(_REPO_ROOT, "config")
    if os.path.isdir(legacy_cfg):
        for fname in ("overlay.json", "privacy.json", "style.json", "session_titles_cache.json"):
            if os.path.exists(os.path.join(legacy_cfg, fname)):
                if _dir_is_writable_fast(legacy_cfg):
                    return _REPO_ROOT
                break
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "IdleCrews")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "IdleCrews")
    xdg = (os.environ.get("XDG_DATA_HOME") or "").strip()
    xdg_exp = os.path.expanduser(xdg) if xdg else ""
    base = xdg_exp if (xdg_exp and os.path.isabs(xdg_exp)) else os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "idlecrews")


_DATA_ROOT = _resolve_data_root()
_CACHE_PATH = os.path.join(_DATA_ROOT, "config", "session_titles_cache.json")
_OVERLAY_CFG_PATH = os.path.join(_DATA_ROOT, "config", "overlay.json")
_STAMP_PATH = os.path.join(_DATA_ROOT, "logs", ".titles_sync.stamp")
_ACTIVE_PATH = os.path.join(_DATA_ROOT, "logs", ".idlecrews_active")
_AUTOLAUNCH_STAMP = os.path.join(_DATA_ROOT, "logs", ".autolaunch_ls")
_AUTOLAUNCH_LOCK = os.path.join(_DATA_ROOT, "logs", ".autolaunch.lock")
_HOOK_TRACE_PATH = os.path.join(_DATA_ROOT, "logs", "hook_trace.jsonl")


def _trace_hook(event: str, **info) -> None:
    if (os.environ.get("IDLECREWS_DEBUG") or "").strip().lower() not in ("1", "true", "yes", "on"):
        return
    try:
        os.makedirs(os.path.dirname(_HOOK_TRACE_PATH), exist_ok=True)
        if os.path.exists(_HOOK_TRACE_PATH) and os.path.getsize(_HOOK_TRACE_PATH) > 50_000:
            with open(_HOOK_TRACE_PATH, "w", encoding="utf-8"):
                pass
        import json

        rec = {"ts": time.strftime("%H:%M:%S"), "event": event}
        rec.update(info)
        with open(_HOOK_TRACE_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _emit_hook_ok(event: str) -> None:
    if event == "stop":
        sys.stdout.write('{"decision":"allow"}\n')
    elif event:
        sys.stdout.write("{}\n")
    sys.stdout.flush()


def _is_idlecrews_running(now: float) -> bool:
    try:
        delta = now - os.stat(_ACTIVE_PATH).st_mtime
        return 0.0 <= delta <= 120.0
    except OSError:
        return False


def _atomic_write_text(path: str, content: str) -> bool:
    """Crash-safe atomic write using a unique temp file + fsync + Windows PermissionError retry."""
    import tempfile

    parent = os.path.dirname(path) or "."
    tmp_path = None
    try:
        os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=f".{os.path.basename(path)}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        for attempt in range(3):
            try:
                os.replace(tmp_path, path)
                tmp_path = None
                return True
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.03)
        return False
    except OSError:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        return False


def _is_port_listening_fast(port: int = 47821) -> bool:
    """Instant (~0.15 ms) check if IdleCrews HTTP port is listening (avoids Windows 2s loopback SYN stall!)."""
    if sys.platform == "win32":
        try:
            import ctypes
            import socket
            import struct

            iphlpapi = ctypes.windll.iphlpapi
            size = ctypes.c_ulong(0)
            iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, 2, 0, 0)
            if size.value > 4:
                buf = None
                for _ in range(2):
                    size.value = max(size.value + 512, 4096)
                    buf = ctypes.create_string_buffer(size.value)
                    rc = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, 2, 0, 0)
                    if rc == 0:
                        break
                    if rc != 122:  # ERROR_INSUFFICIENT_BUFFER
                        buf = None
                        break
                else:
                    buf = None
                if buf is not None:
                    raw = buf.raw
                    n = struct.unpack_from("<I", raw, 0)[0]
                    for i in range(n):
                        off = 4 + i * 20
                        if off + 20 > len(raw):
                            break
                        _, _, lport, _, _ = struct.unpack_from("<IIIII", raw, off)
                        if socket.ntohs(lport & 0xFFFF) == port:
                            return True
            try:
                size6 = ctypes.c_ulong(0)
                iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size6), False, 23, 3, 0)
                if size6.value > 4:
                    buf6 = None
                    for _ in range(2):
                        size6.value = max(size6.value + 512, 4096)
                        buf6 = ctypes.create_string_buffer(size6.value)
                        rc6 = iphlpapi.GetExtendedTcpTable(buf6, ctypes.byref(size6), False, 23, 3, 0)
                        if rc6 == 0:
                            break
                        if rc6 != 122:
                            buf6 = None
                            break
                    if buf6 is not None:
                        raw6 = buf6.raw
                        n6 = struct.unpack_from("<I", raw6, 0)[0]
                        for i in range(n6):
                            off = 4 + i * 56
                            if off + 56 > len(raw6):
                                break
                            lport = struct.unpack_from("<I", raw6, off + 20)[0]
                            if socket.ntohs(lport & 0xFFFF) == port:
                                return True
            except Exception:
                pass
            return False
        except Exception:
            return False

    import socket

    for fam, addr in ((socket.AF_INET, ("127.0.0.1", port)), (socket.AF_INET6, ("::1", port))):
        s = None
        try:
            s = socket.socket(fam, socket.SOCK_STREAM)
            s.settimeout(0.03)
            if s.connect_ex(addr) == 0:
                return True
        except OSError:
            pass
        finally:
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
    return False


def _read_text_quiet(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _autolaunch_enabled() -> bool:
    """Read opt-in auto_launch_with_antigravity toggle from config/overlay.json (default False for clean portability)."""
    if not os.path.exists(_OVERLAY_CFG_PATH):
        return False
    try:
        import json

        with open(_OVERLAY_CFG_PATH, "r", encoding="utf-8-sig") as fh:
            cfg = json.loads(fh.read().lstrip("\ufeff\x00"))
        if isinstance(cfg, dict):
            return bool(cfg.get("auto_launch_with_antigravity", False))
    except Exception:
        pass
    return False


def _spawn_idlecrews_overlay() -> bool:
    """Launch IdleCrews completely detached with ZERO console window (~10 ms)."""
    import subprocess

    env = os.environ.copy()
    # Strip ephemeral Antigravity LS env vars so the long-lived overlay never polls a stale closed port!
    env.pop("ANTIGRAVITY_LS_ADDRESS", None)
    env.pop("ANTIGRAVITY_CSRF_TOKEN", None)
    src_dir = os.path.join(_REPO_ROOT, "src")
    prev_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{prev_pp}" if prev_pp else src_dir

    kwargs = {
        "cwd": _REPO_ROOT,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        # Support standalone frozen IdleCrews.exe when sync_titles.py is bundled inside _internal/hooks/!
        script_dir = os.path.dirname(_SCRIPT_PATH)
        exe_candidates = [
            os.path.join(_REPO_ROOT, "IdleCrews.exe"),
            os.path.join(os.path.dirname(script_dir), "IdleCrews.exe"),
            os.path.join(os.path.dirname(os.path.dirname(script_dir)), "IdleCrews.exe"),
        ]
        frozen_exe = next((p for p in exe_candidates if os.path.isfile(p)), "")
        if frozen_exe:
            cmd = [frozen_exe, "--overlay", "--mode", "live"]
            kwargs["cwd"] = os.path.dirname(frozen_exe)
        else:
            py_dir = os.path.dirname(sys.executable)
            pyw = os.path.join(py_dir, "pythonw.exe")
            exe = pyw if os.path.exists(pyw) else sys.executable
            cmd = [exe, "-m", "idlecrews", "--overlay", "--mode", "live"]
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW | CREATE_BREAKAWAY_FROM_JOB
        # Breakaway ensures IdleCrews survives if Antigravity's hook runner closes a per-hook Win32 Job Object!
        base_flags = 0x00000008 | 0x00000200 | 0x08000000
        try:
            kwargs["creationflags"] = base_flags | 0x01000000
            subprocess.Popen(cmd, **kwargs)
            return True
        except OSError:
            # If current job forbids breakaway, fall back cleanly to DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            kwargs["creationflags"] = base_flags
            try:
                subprocess.Popen(cmd, **kwargs)
                return True
            except Exception:
                return False
    elif sys.platform == "darwin":
        env["PYTHONUTF8"] = "1"
        cmd = [sys.executable, "-m", "idlecrews", "--overlay", "--mode", "live"]
        kwargs["start_new_session"] = True
    else:
        cmd = [sys.executable, "-m", "idlecrews", "--mode", "live"]
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
        return True
    except Exception:
        return False


def _should_skip_headless_agy_host(chosen_name: str, chain_names: list[str]) -> bool:
    """Return True when `agy.exe` was spawned by a headless background bot/service rather than GUI Antigravity or an interactive terminal.

    Note: On Windows 11, interactive `WindowsTerminal.exe` is launched by DCOM (`svchost.exe`), so an interactive
    terminal/IDE ancestor overrides `svchost.exe`, whereas `pythonw.exe`/`wscript.exe`/`cscript.exe` are always headless!
    """
    low_chosen = (chosen_name or "").lower()
    if low_chosen != "agy.exe":
        return False
    lows = [str(n or "").lower() for n in chain_names]
    if any("antigravity" in n for n in lows):
        return False
    headless_script_hosts = {"pythonw.exe", "wscript.exe", "cscript.exe"}
    if any(n in headless_script_hosts for n in lows):
        return True
    interactive_terminals = {
        "windowsterminal.exe",
        "wezterm-gui.exe",
        "alacritty.exe",
        "mintty.exe",
        "warp.exe",
        "conemu64.exe",
        "code.exe",
        "code - insiders.exe",
        "cursor.exe",
    }
    if any(n in interactive_terminals for n in lows):
        return False
    service_hosts = {"svchost.exe", "taskeng.exe", "services.exe"}
    return any(n in service_hosts for n in lows)


def _get_hook_host_instance_id() -> str:
    """Return a stable unique ID for the current running Antigravity instance (< 1ms, works under `python -S`!).

    Priority:
    1. Explicit `ANTIGRAVITY_LS_ADDRESS` env var when set (fast 0.05ms path + unique per LS instance).
    2. Ancestor Antigravity / language_server process `(pid, create_time)` via Win32 Toolhelp32 / POSIX
       (the real production path on Antigravity 2.0 where LS env vars are not exported to hooks).
    """
    ls_addr = (os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    if ls_addr:
        return f"ls:{ls_addr}"

    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32FirstW.restype = wintypes.BOOL
            k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32NextW.restype = wintypes.BOOL
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.GetProcessTimes.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
                ctypes.POINTER(wintypes.FILETIME),
            ]
            k32.GetProcessTimes.restype = wintypes.BOOL
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL

            invalid_handle = ctypes.c_void_p(-1).value
            snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
            if snap and snap != invalid_handle:
                try:
                    procs = {}
                    pe = PROCESSENTRY32W()
                    pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                    if k32.Process32FirstW(snap, ctypes.byref(pe)):
                        while True:
                            procs[int(pe.th32ProcessID)] = (int(pe.th32ParentProcessID), str(pe.szExeFile))
                            if not k32.Process32NextW(snap, ctypes.byref(pe)):
                                break
                finally:
                    k32.CloseHandle(snap)

                # Walk all the way up past cmd.exe & Electron helpers to the TOPMOST persistent Antigravity root process!
                cur = os.getpid()
                chosen_pid = 0
                chosen_name = ""
                chain_names = []
                seen = set()
                for _ in range(14):
                    if cur in seen or cur not in procs:
                        break
                    seen.add(cur)
                    ppid, name = procs[cur]
                    low = name.lower()
                    chain_names.append(low)
                    if "language_server" in low or "antigravity" in low or "agy" in low:
                        chosen_pid = cur
                        chosen_name = low
                    cur = ppid

                # Do NOT auto-launch the desktop GUI overlay from headless background bots/services invoking `agy.exe`
                # (preserves interactive Win11 WindowsTerminal.exe -> agy.exe sessions launched via DCOM svchost.exe!)
                if _should_skip_headless_agy_host(chosen_name, chain_names):
                    return ""

                # Fallback: grandparent (skips transient cmd.exe wrapper!)
                if not chosen_pid:
                    ppid = procs.get(os.getpid(), (0, ""))[0]
                    gppid = procs.get(ppid, (0, ""))[0] if ppid else 0
                    chosen_pid = gppid or ppid
                    chosen_name = procs.get(chosen_pid, (0, "host"))[1].lower()

                if chosen_pid > 0:
                    # Include process creation timestamp so PID reuse across reboots never collides!
                    ctime = 0
                    h = k32.OpenProcess(0x1000, False, chosen_pid)  # PROCESS_QUERY_LIMITED_INFORMATION
                    if h and h != invalid_handle:
                        try:
                            ct = wintypes.FILETIME()
                            et = wintypes.FILETIME()
                            kt = wintypes.FILETIME()
                            ut = wintypes.FILETIME()
                            if k32.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                                ctime = (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
                        finally:
                            k32.CloseHandle(h)
                    return f"win:{chosen_name}:{chosen_pid}:{ctime}"
        except Exception:
            pass
    else:
        # Linux: zero-fork /proc/<pid>/stat walk (includes starttime field #22 to prevent PID-reuse collisions!)
        if sys.platform.startswith("linux") and os.path.isdir("/proc"):
            try:
                cur = os.getppid()
                chosen_pid = 0
                chosen_name = ""
                chosen_start = "0"
                shells = {"sh", "bash", "zsh", "dash", "fish", "ksh"}
                seen = set()
                for _ in range(12):
                    if cur <= 1 or cur in seen:
                        break
                    seen.add(cur)
                    with open(f"/proc/{cur}/stat", "r", encoding="utf-8", errors="ignore") as fh:
                        raw = fh.read().strip()
                    lp = raw.find("(")
                    rp = raw.rfind(")")
                    if lp < 0 or rp <= lp:
                        break
                    comm = raw[lp + 1 : rp].strip().lower()
                    rest = raw[rp + 2 :].split()
                    if len(rest) < 20:
                        break
                    ppid = int(rest[1])
                    start_ticks = rest[19]
                    if "antigravity" in comm or "language_server" in comm or "agy" in comm or "electron" in comm:
                        chosen_pid = cur
                        chosen_name = comm
                        chosen_start = start_ticks
                    elif chosen_pid == 0 and comm not in shells:
                        chosen_pid = cur
                        chosen_name = comm or "host"
                        chosen_start = start_ticks
                    if ppid == cur:
                        break
                    cur = ppid
                if chosen_pid > 1:
                    return f"linux:{chosen_name}:{chosen_pid}:{chosen_start}"
            except Exception:
                pass
        # macOS / BSD fallback: single `ps -Ao` snapshot instead of up to 10 sequential forks!
        try:
            import subprocess

            c_env = dict(os.environ)
            c_env["LC_ALL"] = "C"
            out = subprocess.check_output(
                ["ps", "-Ao", "pid=,ppid=,lstart=,comm="],
                text=True,
                env=c_env,
                stderr=subprocess.DEVNULL,
                timeout=0.5,
            )
            ptab = {}
            for ln in out.splitlines():
                parts = ln.strip().split(None, 7)
                if len(parts) < 8:
                    continue
                try:
                    pid_i = int(parts[0])
                    ppid_i = int(parts[1])
                except ValueError:
                    continue
                lstart_s = "_".join(parts[2:7])
                raw_comm = parts[7].strip()
                low_full = raw_comm.lower()
                comm_s = os.path.basename(raw_comm).lower()
                if "antigravity" in low_full and "antigravity" not in comm_s and "language_server" not in comm_s:
                    comm_s = "antigravity"
                ptab[pid_i] = (ppid_i, lstart_s, comm_s)
            cur = os.getppid()
            chosen_pid = 0
            chosen_name = ""
            chosen_start = ""
            shells = {"sh", "bash", "zsh", "dash", "fish", "ksh"}
            seen = set()
            for _ in range(12):
                if cur <= 1 or cur in seen or cur not in ptab:
                    break
                seen.add(cur)
                ppid, lstart, comm = ptab[cur]
                if "antigravity" in comm or "language_server" in comm or "agy" in comm or "electron" in comm:
                    chosen_pid = cur
                    chosen_name = comm
                    chosen_start = lstart
                elif chosen_pid == 0 and comm not in shells:
                    chosen_pid = cur
                    chosen_name = comm or "host"
                    chosen_start = lstart
                if ppid == cur:
                    break
                cur = ppid
            if chosen_pid > 1:
                return f"posix:{chosen_name}:{chosen_pid}:{chosen_start}"
        except Exception:
            pass
    return ""


def _maybe_autolaunch_idlecrews(now: float, stamp_path: str = _AUTOLAUNCH_STAMP, lock_path: str = _AUTOLAUNCH_LOCK) -> bool:
    """Auto-launch IdleCrews strictly ONCE per Antigravity app launch (keyed by Antigravity host instance ID).

    - Short-circuits immediately (~0.05 ms, ZERO `ps` forks!) when auto-launch is OFF.
    - Works even when Antigravity hooks do NOT receive ANTIGRAVITY_LS_ADDRESS env var (uses ancestor host PID + start time!).
    - Self-healing: if launch #1 crashes before the overlay window ever appears (e.g., cold-boot Edge auto-update),
      retries ONCE automatically on the next hook after 20s; once the window opens, `.autolaunch_ls.pending` is
      cleared so a manual Exit is ALWAYS respected for the rest of that Antigravity run!
    """
    if not _autolaunch_enabled():
        return False
    instance_id = _get_hook_host_instance_id()
    if not instance_id:
        return False
    pending_path = stamp_path + ".pending"
    seen_ids = [ln.strip() for ln in _read_text_quiet(stamp_path).splitlines() if ln.strip()]
    is_recovery_retry = False
    if instance_id in seen_ids:
        # Ultra-fast path (<0.1 ms): once overlay bound cleanly (or no pending launch exists), NEVER respawn!
        if not os.path.exists(pending_path):
            return False
        raw_p = _read_text_quiet(pending_path).strip()
        parts = raw_p.split("|")
        if len(parts) != 3 or parts[0] != instance_id:
            return False
        try:
            p_ts = float(parts[1])
            p_retries = int(parts[2])
        except ValueError:
            return False
        if (now - p_ts) < 20.0:
            return False  # Still booting; avoid double-launch!
        if any(_is_port_listening_fast(p) for p in range(47821, 47830)):
            try:
                os.unlink(pending_path)
            except OSError:
                pass
            return False
        if p_retries >= 1:
            try:
                os.unlink(pending_path)
            except OSError:
                pass
            return False
        is_recovery_retry = True

    os.makedirs(os.path.dirname(stamp_path), exist_ok=True)
    # Atomic lock prevents double-launch if SessionStart + PreInvocation fire simultaneously
    lock_fd = None
    try:
        try:
            lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            # Recover stale or future-clock-skewed lock older than 5s
            try:
                lock_age = now - os.stat(lock_path).st_mtime
                if lock_age > 5.0 or lock_age < -5.0:
                    os.unlink(lock_path)
                    lock_fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                else:
                    return False
            except OSError:
                return False

        seen_ids = [ln.strip() for ln in _read_text_quiet(stamp_path).splitlines() if ln.strip()]
        if instance_id in seen_ids:
            if not is_recovery_retry:
                return False
            # Re-verify pending recovery state under lock so parallel hooks never double-retry!
            raw_p2 = _read_text_quiet(pending_path).strip().split("|")
            if len(raw_p2) != 3 or raw_p2[0] != instance_id or int(raw_p2[2] or "1") >= 1:
                return False

        def _write_stamp() -> None:
            merged = [x for x in seen_ids if x != instance_id]
            merged.append(instance_id)
            _atomic_write_text(stamp_path, "\n".join(merged[-8:]) + "\n")

        # Check live TCP listener across default + fallback ports (NOT stale .idlecrews_active!) so a prior crash never blocks auto-launch!
        if any(_is_port_listening_fast(p) for p in range(47821, 47830)):
            _write_stamp()
            try:
                os.unlink(pending_path)
            except OSError:
                pass
            return False
        if _spawn_idlecrews_overlay():
            _write_stamp()
            retry_n = 1 if is_recovery_retry else 0
            _atomic_write_text(pending_path, f"{instance_id}|{now:.3f}|{retry_n}\n")
            return True
        return False
    except Exception:
        return False
    finally:
        if lock_fd is not None:
            try:
                os.close(lock_fd)
            except OSError:
                pass
            try:
                os.unlink(lock_path)
            except OSError:
                pass


def _touch_stamp(stamp_path: str, now: float) -> None:
    try:
        os.makedirs(os.path.dirname(stamp_path), exist_ok=True)
        if os.path.exists(stamp_path):
            os.utime(stamp_path, (now, now))
        else:
            with open(stamp_path, "wb"):
                pass
    except OSError:
        pass


def _is_throttled(throttle_sec: float, stamp_path: str, now: float) -> bool:
    if throttle_sec <= 0.0:
        return False
    try:
        delta = now - os.stat(stamp_path).st_mtime
        return 0.0 <= delta < throttle_sec
    except OSError:
        return False


def _is_chunked_complete(buf: bytearray, body_start: int) -> bool:
    """Walk HTTP/1.1 chunked frames starting at body_start; True only after 0-chunk + trailers terminate."""
    i = body_start
    n = len(buf)
    while True:
        eol = buf.find(b"\r\n", i)
        if eol < 0:
            return False
        size_tok = buf[i:eol].split(b";", 1)[0].strip()
        try:
            sz = int(size_tok, 16)
        except ValueError:
            return False
        if sz < 0:
            return False
        i = eol + 2
        if sz == 0:
            # Immediate CRLF (no trailers) OR trailers terminated by CRLFCRLF
            if i + 2 <= n and buf[i : i + 2] == b"\r\n":
                return True
            end_tr = buf.find(b"\r\n\r\n", i)
            return end_tr >= 0
        if i + sz + 2 > n:
            return False
        i += sz + 2


def _http_post_json(addr: str, path: str, token: str, body_bytes: bytes, timeout: float = 15.0) -> bytes:
    import socket

    if (
        not addr
        or any(ch in addr for ch in ("\r", "\n", "\t", " ", "@", "/", "?", "#"))
        or any(ch in path for ch in ("\r", "\n", "\t", " "))
        or any(ch in token for ch in ("\r", "\n"))
    ):
        return b""
    a = addr.strip()
    if a.startswith("["):
        end_b = a.find("]")
        if end_b < 0:
            return b""
        host = a[1:end_b]
        rest = a[end_b + 1 :]
        if rest.startswith(":"):
            try:
                port = int(rest[1:])
            except ValueError:
                return b""
        elif not rest:
            port = 80
        else:
            return b""
    elif ":" in a:
        host, port_s = a.rsplit(":", 1)
        try:
            port = int(port_s)
        except ValueError:
            return b""
    else:
        host, port = a, 80
    if not (1 <= port <= 65535):
        return b""
    host_low = host.lower()
    if host_low not in ("127.0.0.1", "localhost", "::1"):
        return b""
    connect_hosts = ["127.0.0.1", "::1"] if (host_low == "localhost" and sys.platform != "win32") else (["127.0.0.1"] if host_low == "localhost" else [host_low])
    host_hdr = f"[{host_low}]:{port}" if ":" in host_low else f"{host_low}:{port}"

    try:
        req = (
            f"POST {path} HTTP/1.1\r\n"
            f"Host: {host_hdr}\r\n"
            f"Content-Type: application/json\r\n"
            f"Connect-Protocol-Version: 1\r\n"
            f"x-antigravity-csrf-token: {token}\r\n"
            f"Content-Length: {len(body_bytes)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii") + body_bytes
    except UnicodeEncodeError:
        return b""

    chunks = []
    max_resp = 2 * 1024 * 1024
    last_exc = None
    for chost in connect_hosts:
        try:
            chunks = []
            total = 0
            with socket.create_connection((chost, port), timeout=timeout) as sock:
                sock.settimeout(timeout)
                sock.sendall(req)
                header_end = -1
                content_len = -1
                is_chunked = False
                acc = bytearray()
                while total < max_resp:
                    buf = sock.recv(8192)
                    if not buf:
                        break
                    acc.extend(buf)
                    total += len(buf)
                    if header_end < 0:
                        sep_pos = acc.find(b"\r\n\r\n")
                        if sep_pos >= 0:
                            header_end = sep_pos + 4
                            hdr_low = acc[:sep_pos].decode("latin-1", errors="ignore").lower()
                            is_chunked = "transfer-encoding: chunked" in hdr_low
                            for hline in hdr_low.split("\r\n"):
                                if hline.startswith("content-length:"):
                                    try:
                                        content_len = int(hline.split(":", 1)[1].strip())
                                    except ValueError:
                                        content_len = -1
                    if header_end >= 0:
                        if content_len >= 0 and (len(acc) - header_end) >= content_len:
                            break
                        if is_chunked and _is_chunked_complete(acc, header_end):
                            break
                chunks = [bytes(acc)]
            last_exc = None
            break
        except OSError as exc:
            last_exc = exc
            continue
    if last_exc is not None:
        raise last_exc

    raw = b"".join(chunks)
    sep = raw.find(b"\r\n\r\n")
    if sep < 0:
        return b""
    head = raw[:sep].decode("latin-1", errors="ignore").lower()
    first_line = head.split("\r\n", 1)[0]
    status_parts = first_line.split()
    if len(status_parts) < 2 or not status_parts[1].startswith("2"):
        return b""
    body = raw[sep + 4 :]
    if "transfer-encoding: chunked" in head:
        out = bytearray()
        i = 0
        n = len(body)
        while i < n:
            eol = body.find(b"\r\n", i)
            if eol < 0:
                break
            try:
                sz = int(body[i:eol].split(b";", 1)[0].strip(), 16)
            except ValueError:
                break
            if sz <= 0:
                break
            i = eol + 2
            out.extend(body[i : i + sz])
            i += sz + 2
        return bytes(out)
    return body


def sync_titles(
    throttle_sec: float = 0.0,
    cache_path: str = _CACHE_PATH,
    stamp_path: str = _STAMP_PATH,
    page_size: int = 30,
    projects_cache_path: str = "",
) -> int:
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS")
    tok = os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
    if not addr or not tok:
        return 0

    now = time.time()
    if _is_throttled(throttle_sec, stamp_path, now):
        return -1

    _touch_stamp(stamp_path, now)

    import json

    try:
        body = f'{{"pageSize":{int(page_size)},"includeArchived":false}}'.encode("ascii")
        raw = _http_post_json(
            addr=addr,
            path="/product.v1.ConversationService/ListConversations",
            token=tok,
            body_bytes=body,
            timeout=15.0,
        )
        if not raw:
            return 0
        payload = json.loads(raw.decode("utf-8", errors="ignore"))
        if not isinstance(payload, dict):
            return 0
    except Exception:
        return 0

    def _load_str_map(path_str: str):
        out_map = {}
        if not os.path.exists(path_str):
            return True, out_map
        for _attempt in range(3):
            try:
                with open(path_str, "r", encoding="utf-8-sig") as fh:
                    raw_cache = fh.read().lstrip("\ufeff\x00")
                if raw_cache.strip():
                    data = json.loads(raw_cache)
                    if isinstance(data, dict):
                        out_map = {str(k): str(v) for k, v in data.items() if v}
                return True, out_map
            except FileNotFoundError:
                return True, out_map
            except PermissionError:
                time.sleep(0.03)
            except Exception:
                return True, out_map
        return False, out_map

    loaded_ok, existing = _load_str_map(cache_path)
    if not loaded_ok:
        # Transient read lock -> abort write so we NEVER wipe previously cached titles!
        return 0

    proj_path = projects_cache_path or os.path.join(os.path.dirname(cache_path), "session_projects_cache.json")
    proj_ok, existing_projects = _load_str_map(proj_path)
    if not proj_ok:
        existing_projects = {}

    changed = False
    proj_changed = False
    count = 0
    raw_convs = payload.get("conversations")
    for conv in (raw_convs if isinstance(raw_convs, list) else ()):
        if not isinstance(conv, dict):
            continue
        cid = str(conv.get("id") or "")
        ann = conv.get("annotations")
        st = conv.get("state")
        meta = conv.get("metadata")
        ann_title = str(ann.get("title") or "").strip() if isinstance(ann, dict) else ""
        sum_title = str(st.get("summary") or "").strip() if isinstance(st, dict) else ""
        clean_sum = (
            sum_title
            if (sum_title and len(sum_title) <= 72 and not sum_title.lower().startswith("you are "))
            else ""
        )
        title = ann_title or clean_sum
        if cid and title:
            count += 1
            if existing.get(cid) != title:
                existing[cid] = title
                changed = True
        if cid and isinstance(meta, dict):
            pid = str(meta.get("projectId") or "").strip()
            if pid and existing_projects.get(cid) != pid:
                existing_projects[cid] = pid
                proj_changed = True

    if changed or not os.path.exists(cache_path):
        _atomic_write_text(cache_path, json.dumps(existing, indent=2, ensure_ascii=False) + "\n")
    if proj_ok and (proj_changed or (existing_projects and not os.path.exists(proj_path))):
        _atomic_write_text(proj_path, json.dumps(existing_projects, indent=2, ensure_ascii=False) + "\n")

    return count


def _spawn_detached_worker() -> None:
    """Launch a zero-window, detached worker so the hook returns in ~20ms without blocking Antigravity."""
    import subprocess

    cmd = (
        [sys.executable, "--sync-titles-worker"]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-S", _SCRIPT_PATH, "--worker"]
    )
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        # DETACHED_PROCESS (0x08) | CREATE_NO_WINDOW (0x08000000)
        kwargs["creationflags"] = 0x00000008 | 0x08000000
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(cmd, **kwargs)
    except Exception:
        pass


def _is_real_python_exe(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    low = path.replace("/", "\\").lower()
    if "\\microsoft\\windowsapps\\" in low:
        return False
    try:
        return os.path.getsize(path) > 1024
    except OSError:
        return False


def _resolve_console_python(python_exe: str = "") -> str:
    """Return a console-capable python executable path (NEVER pythonw.exe, frozen .exe, or WindowsApps stub!)."""
    import glob
    import shutil
    import subprocess

    cand = (python_exe or ("" if getattr(sys, "frozen", False) else sys.executable) or "").strip()
    if sys.platform == "win32":
        if cand:
            base = os.path.basename(cand).lower()
            if base == "pythonw.exe":
                py_console = os.path.join(os.path.dirname(cand), "python.exe")
                if _is_real_python_exe(py_console):
                    return py_console
            elif _is_real_python_exe(cand):
                return cand
        for d in os.environ.get("PATH", "").split(os.pathsep):
            d = d.strip().strip('"')
            if not d:
                continue
            for nm in ("python.exe", "python3.exe"):
                p = os.path.join(d, nm)
                if _is_real_python_exe(p):
                    return p
        py_launcher = shutil.which("py") or os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "py.exe")
        if os.path.isfile(py_launcher):
            try:
                kw = {"capture_output": True, "text": True, "timeout": 2.0}
                if hasattr(subprocess, "CREATE_NO_WINDOW"):
                    kw["creationflags"] = subprocess.CREATE_NO_WINDOW
                r = subprocess.run([py_launcher, "-3", "-c", "import sys; print(sys.executable)"], **kw)
                if r.returncode == 0:
                    exe = r.stdout.strip().splitlines()[0].strip() if r.stdout.strip() else ""
                    if _is_real_python_exe(exe):
                        return exe
            except Exception:
                pass
        for pat in (
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Python", "Python3*", "python.exe"),
            r"C:\Python3*\python.exe",
        ):
            if not pat or pat.startswith("\\"):
                continue
            for p in sorted(glob.glob(pat), reverse=True):
                if _is_real_python_exe(p):
                    return p
        return ""
    if sys.platform != "win32" and not python_exe:
        env_py = (os.environ.get("IDLECREWS_PYTHON_BIN") or "").strip()
        if env_py and _is_real_python_exe(env_py):
            return _normalize_homebrew_opt_path(env_py, is_python=True)
    if _is_real_python_exe(cand):
        return _normalize_homebrew_opt_path(cand, is_python=True)
    for name in ("python3", "python"):
        found = shutil.which(name) or ""
        if _is_real_python_exe(found):
            return _normalize_homebrew_opt_path(found, is_python=True)
    return ""


def set_antigravity_hook(install: bool, hooks_path: str = "", python_exe: str = "") -> bool:
    """Safely install or cleanly remove ONLY IdleCrews's hook entry in ~/.gemini/config/hooks.json (atomic write)."""
    import json

    target_path = hooks_path or os.path.join(os.path.expanduser("~"), ".gemini", "config", "hooks.json")
    data = {}
    if os.path.exists(target_path):
        try:
            with open(target_path, "r", encoding="utf-8-sig") as fh:
                raw_txt = fh.read().lstrip("\ufeff\x00")
            if raw_txt.strip():
                loaded = json.loads(raw_txt)
                if not isinstance(loaded, dict):
                    return False
                data = loaded
        except Exception:
            # Never clobber an unreadable/non-JSON hooks.json that may hold other user hooks!
            return False

    key = "idlecrews-title-sync"
    if not install:
        if key not in data:
            return True
        data.pop(key, None)
    else:
        hook_script = _resolve_hook_script_path()
        py_bin = _resolve_console_python(python_exe)
        use_frozen_exe = (
            not py_bin
            and getattr(sys, "frozen", False)
            and sys.platform == "win32"
            and os.path.isfile(sys.executable)
        )
        if not use_frozen_exe:
            if not os.path.isfile(hook_script) or not py_bin:
                return False

        def _ps_safe_lit(s: str) -> str:
            parts = []
            buf = []
            for ch in str(s).replace("\\", "/"):
                if ch == "'":
                    buf.append("''")
                elif ch in ("$", "`", "%", '"'):
                    if buf:
                        parts.append("'" + "".join(buf) + "'")
                        buf = []
                    parts.append(f"[char]{ord(ch)}")
                else:
                    buf.append(ch)
            if buf or not parts:
                parts.append("'" + "".join(buf) + "'")
            return "+".join(parts)

        def _wrap_failopen(ev_name: str, fallback_json: str) -> str:
            if use_frozen_exe:
                # Zero-Python Windows .exe fail-open hook (ZERO $ inside outer quotes!):
                # runs IdleCrews.exe --sync-titles-hook and ALWAYS emits valid JSON from PowerShell!
                exe_lit = _ps_safe_lit(os.path.abspath(sys.executable))
                fb_lit = _ps_safe_lit(fallback_json)
                return (
                    f'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -Command '
                    f'"try {{ if (Test-Path -LiteralPath ({exe_lit})) {{ & ({exe_lit}) --sync-titles-hook {ev_name} | Out-Null }} }} catch {{}}; Write-Output ({fb_lit}); exit 0"'
                )
            if sys.platform == "win32":
                # ZERO $ inside outer double quotes: survives outer PowerShell, cmd.exe, AND Git Bash!
                py_lit = _ps_safe_lit(py_bin)
                sc_lit = _ps_safe_lit(hook_script)
                fb_lit = _ps_safe_lit(fallback_json)
                return (
                    f'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -Command '
                    f'"try {{ if ((Test-Path -LiteralPath ({py_lit})) -and (Test-Path -LiteralPath ({sc_lit}))) {{ Set-Variable LASTEXITCODE 0; & ({py_lit}) -S ({sc_lit}) --hook {ev_name}; if ([int](Get-Variable LASTEXITCODE -ValueOnly -EA SilentlyContinue) -ne 0) {{ Write-Output ({fb_lit}) }} }} else {{ Write-Output ({fb_lit}) }} }} catch {{ Write-Output ({fb_lit}) }}; exit 0"'
                )
            import shlex

            py_cmd = shlex.quote(py_bin)
            sc_q = shlex.quote(hook_script)
            return f"[ -f {sc_q} ] && {py_cmd} -S {sc_q} --hook {ev_name} || printf '%s\\n' '{fallback_json}'"

        data[key] = {
            "enabled": True,
            "SessionStart": [
                {
                    "type": "command",
                    "command": _wrap_failopen("session_start", "{}"),
                    "timeout": 3,
                }
            ],
            "PreInvocation": [
                {
                    "type": "command",
                    "command": _wrap_failopen("pre_invocation", "{}"),
                    "timeout": 3,
                }
            ],
            "Stop": [
                {
                    "type": "command",
                    "command": _wrap_failopen("stop", '{"decision":"allow"}'),
                    "timeout": 3,
                }
            ],
        }

    return _atomic_write_text(target_path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _install_or_uninstall_hook(install: bool) -> int:
    ok = set_antigravity_hook(install)
    hooks_path = os.path.join(os.path.expanduser("~"), ".gemini", "config", "hooks.json")
    if ok:
        print(f"{'Installed' if install else 'Removed'} 'idlecrews-title-sync' in {hooks_path}")
        return 0
    print(f"Failed to update {hooks_path}", file=sys.stderr)
    return 1


def main(argv=None) -> int:
    event = ""
    throttle = None
    is_worker = False
    args = list(sys.argv[1:]) if argv is None else list(argv)
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--install-hook":
            return _install_or_uninstall_hook(True)
        if a == "--uninstall-hook":
            return _install_or_uninstall_hook(False)
        if a == "--worker":
            is_worker = True
            i += 1
        elif a == "--hook" and i + 1 < len(args):
            event = args[i + 1].lower()
            i += 2
        elif a == "--throttle" and i + 1 < len(args):
            try:
                throttle = float(args[i + 1])
            except ValueError:
                throttle = 0.0
            i += 2
        else:
            i += 1

    if is_worker:
        try:
            sync_titles(throttle_sec=0.0, page_size=30)
        except Exception:
            pass
        return 0

    if event:
        try:
            now = time.time()
            # 1. Auto-launch IdleCrews ONCE per fresh Antigravity instance (fast-path < 1ms!)
            if event in ("session_start", "pre_invocation"):
                if _maybe_autolaunch_idlecrews(now):
                    if (os.environ.get("IDLECREWS_DEBUG") or "").strip().lower() in ("1", "true", "yes", "on"):
                        _trace_hook(event, inst_id=_get_hook_host_instance_id(), launched=True)

            # 2. Legacy API title sync ONLY when local conversation_summaries.db is absent (adapter reads DB/pbtxt live!)
            if event in ("session_start", "stop"):
                home_g = os.path.join(os.path.expanduser("~"), ".gemini")
                has_local_db = any(
                    os.path.isfile(os.path.join(home_g, sub, "conversation_summaries.db"))
                    for sub in ("antigravity", "antigravity-ide", "antigravity-cli")
                )
                if not has_local_db and os.environ.get("ANTIGRAVITY_LS_ADDRESS") and os.environ.get("ANTIGRAVITY_CSRF_TOKEN"):
                    eff_throttle = (
                        throttle
                        if throttle is not None
                        else (30.0 if _is_idlecrews_running(now) else 300.0)
                    )
                    if not _is_throttled(eff_throttle, _STAMP_PATH, now):
                        _touch_stamp(_STAMP_PATH, now)
                        _spawn_detached_worker()
        except Exception:
            pass
        _emit_hook_ok(event)
        return 0

    n = sync_titles(throttle_sec=throttle or 0.0, page_size=50)
    if n < 0:
        print("Throttled (recently synced).")
    else:
        print(f"Synced {n} conversation titles.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
