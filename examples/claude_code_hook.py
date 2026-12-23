#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zero-dependency, ultra-fast Claude Code hook bridge & safe 1-command installer for IdleCrews.

Note: IdleCrews ALREADY auto-detects Claude Code sessions natively (read-only) from
`~/.claude/projects/*/*.jsonl` with ZERO hook setup!
This optional hook gives sub-100ms instant live updates and can be installed/removed safely:
  python examples/claude_code_hook.py --install
  python examples/claude_code_hook.py --uninstall

Safety guarantees:
- Pure Python 3.9+ standard library (raw socket, no heavy imports)
- Win32 GetExtendedTcpTable fast port check (<15 ms when IdleCrews is closed — NEVER blocks!)
- Auto-discovers fallback ports 47821..47829 (including overlay.pid)
- Fail-open installer wrapper: even if you move or delete IdleCrews, Claude Code NEVER receives exit code 2!
"""

from __future__ import annotations

import ctypes
import json
import os
import socket
import struct
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

DEFAULT_URL = "http://127.0.0.1:47821/api/event"
FALLBACK_PORTS = tuple(range(47821, 47830))
HOOK_MARKER = "claude_code_hook.py"

TOOL_TO_ACTIVITY: Tuple[Tuple[str, str], ...] = (
    ("todowrite", "planning"),
    ("taskcreate", "planning"),
    ("taskupdate", "planning"),
    ("tasklist", "planning"),
    ("taskget", "planning"),
    ("enterplanmode", "planning"),
    ("exitplanmode", "planning"),
    ("askuserquestion", "waiting"),
    ("multiedit", "coding"),
    ("notebookedit", "coding"),
    ("edit", "coding"),
    ("write", "coding"),
    ("killshell", "terminal"),
    ("bash", "terminal"),
    ("websearch", "web"),
    ("webfetch", "web"),
    ("read", "reading"),
    ("glob", "reading"),
    ("grep", "reading"),
    ("ls", "reading"),
    ("agent", "commanding"),
    ("task", "commanding"),
)


def _validated_loopback_url(raw_url: str) -> str:
    """Strictly allow http:// loopback endpoints (127.0.0.1 / localhost / ::1) only."""
    cand = (raw_url or DEFAULT_URL).strip()
    try:
        u = urllib.parse.urlsplit(cand)
        if u.scheme != "http" or u.username or u.password:
            return DEFAULT_URL
        host = (u.hostname or "").strip("[]").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            return DEFAULT_URL
        port = u.port or 80
        if not (1 <= port <= 65535):
            return DEFAULT_URL
        h_fmt = f"[{host}]" if ":" in host else ("127.0.0.1" if host == "localhost" else host)
        path = u.path or "/api/event"
        return f"http://{h_fmt}:{port}{path}"
    except Exception:
        return DEFAULT_URL


_LAST_PORT_HOSTS: Dict[int, List[str]] = {}


def _win32_listening_ports(candidates: Set[int]) -> Optional[Set[int]]:
    """Return subset of candidates currently listening on Windows IPv4/IPv6 loopback/wildcard in ~0.2ms."""
    if sys.platform != "win32" or not candidates:
        return None
    try:
        iphlpapi = ctypes.windll.iphlpapi
        found: Set[int] = set()
        port_hosts: Dict[int, List[str]] = {}
        size = ctypes.c_ulong(0)
        iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, 2, 0, 0)
        if size.value > 4:
            buf = None
            for _ in range(3):
                size.value = max(size.value + 512, 4096)
                buf = ctypes.create_string_buffer(size.value)
                rc = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, 2, 0, 0)
                if rc == 0:
                    break
                if rc != 122:
                    buf = None
                    break
            if buf is not None:
                raw = buf.raw
                n = struct.unpack_from("<I", raw, 0)[0]
                for i in range(n):
                    off = 4 + i * 20
                    if off + 20 > len(raw):
                        break
                    _, laddr, lport, _, _ = struct.unpack_from("<IIIII", raw, off)
                    if laddr not in (0, 0x0100007F):
                        continue
                    p = socket.ntohs(lport & 0xFFFF)
                    if p in candidates:
                        found.add(p)
                        port_hosts.setdefault(p, [])
                        if "127.0.0.1" not in port_hosts[p]:
                            port_hosts[p].append("127.0.0.1")
        try:
            size6 = ctypes.c_ulong(0)
            iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size6), False, 23, 3, 0)
            if size6.value > 4:
                buf6 = None
                for _ in range(3):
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
                    v6_ok = (b"\x00" * 16, b"\x00" * 15 + b"\x01")
                    for i in range(n6):
                        off = 4 + i * 56
                        if off + 56 > len(raw6):
                            break
                        if raw6[off : off + 16] not in v6_ok:
                            continue
                        lport = struct.unpack_from("<I", raw6, off + 20)[0]
                        p = socket.ntohs(lport & 0xFFFF)
                        if p in candidates:
                            found.add(p)
                            port_hosts.setdefault(p, [])
                            if "::1" not in port_hosts[p]:
                                port_hosts[p].append("::1")
        except Exception:
            pass
        _LAST_PORT_HOSTS.clear()
        _LAST_PORT_HOSTS.update(port_hosts)
        return found
    except Exception:
        return None


def _read_overlay_pid_port() -> Optional[int]:
    """Read actual active overlay port from overlay.pid if IdleCrews fell back to 47822..47829."""
    candidates = []
    data_override = (os.environ.get("IDLECREWS_DATA_DIR") or "").strip()
    if data_override:
        candidates.append(Path(data_override).expanduser() / "logs" / "overlay.pid")
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            candidates.append(Path(local_app) / "IdleCrews" / "logs" / "overlay.pid")
    elif sys.platform == "darwin":
        candidates.append(Path.home() / "Library" / "Application Support" / "IdleCrews" / "logs" / "overlay.pid")
    else:
        xdg = (os.environ.get("XDG_DATA_HOME") or "").strip()
        base = Path(xdg).expanduser() if (xdg and Path(xdg).expanduser().is_absolute()) else (Path.home() / ".local" / "share")
        candidates.append(base / "idlecrews" / "logs" / "overlay.pid")
    candidates.append(Path(__file__).resolve().parent.parent / "logs" / "overlay.pid")
    for p in candidates:
        try:
            if p.is_file():
                obj = json.loads(p.read_text(encoding="utf-8"))
                port = int(obj.get("port") or 0)
                if 1 <= port <= 65535:
                    return port
        except Exception:
            pass
    return None


def _fast_post_json(host: str, port: int, path: str, body: bytes, timeout: float = 0.25) -> bool:
    """Zero-urllib raw socket HTTP POST verifying HTTP 200 IdleCrews response."""
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    h_hdr = f"[{host}]" if ":" in host else host
    req = (
        f"POST {path} HTTP/1.1\r\n"
        f"Host: {h_hdr}:{port}\r\n"
        f"Content-Type: application/json; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Connection: close\r\n\r\n"
    ).encode("ascii") + body
    sock = None
    try:
        sock = socket.socket(fam, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((host, port))
        sock.sendall(req)
        chunks = []
        total = 0
        while total < 2048:
            chunk = sock.recv(1024)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if b'"ok"' in chunk:
                break
        resp = b"".join(chunks)
        first = resp.split(b"\r\n", 1)[0]
        return first.startswith(b"HTTP/1.") and b" 200 " in first and b'"ok"' in resp
    except OSError:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _map_activity(event_name: str, tool_name: str, hook_data: Optional[Dict[str, Any]] = None) -> Optional[Tuple[str, str, str]]:
    hook_data = hook_data or {}
    ev = event_name.lower()
    tl = tool_name.lower()
    if ev == "stop":
        return "idle", "ready", "Ready at HUB"
    if ev == "posttoolusefailure":
        return "waiting", "working", "Hit error · check chat"
    if ev == "notification":
        ntype = str(hook_data.get("notification_type") or "").lower()
        # NEVER wake a finished crew back to working on idle_prompt!
        if ntype in ("idle_prompt", "auth_success"):
            return None
        return "waiting", "working", "Waiting for your choice"
    if ev == "userpromptsubmit":
        return "thinking", "briefing", "Thinking"
    if ev == "posttooluse":
        return "thinking", "working", "Synthesizing result"
    if tl.startswith("mcp__"):
        act = "web" if any(k in tl for k in ("browser", "fetch", "search", "web")) else "terminal"
        return act, "working", f"Running {tool_name}"
    for key, act in TOOL_TO_ACTIVITY:
        if key in tl:
            detail = f"Running {tool_name}" if tool_name else "Working"
            return act, "working", detail
    return "thinking", "working", (f"Using {tool_name}" if tool_name else "Working")


def _claude_settings_path() -> Path:
    cfg_dir = (os.environ.get("CLAUDE_CONFIG_DIR") or "").strip()
    if cfg_dir:
        return Path(cfg_dir).expanduser() / "settings.json"
    return Path.home() / ".claude" / "settings.json"


def _is_real_python_exe(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    low = path.replace("/", "\\").lower()
    if "\\microsoft\\windowsapps\\" in low or os.path.basename(low) == "pythonw.exe":
        return False
    try:
        return os.path.getsize(path) > 1024
    except OSError:
        return False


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


def _resolve_hook_python() -> str:
    """Return a real console Python interpreter for hook commands (never pythonw.exe, frozen .exe, or WindowsApps stub)."""
    import glob
    import shutil
    import subprocess

    if sys.platform != "win32":
        env_py = (os.environ.get("IDLECREWS_PYTHON_BIN") or "").strip()
        if env_py and _is_real_python_exe(env_py):
            return _normalize_homebrew_opt_path(env_py, is_python=True)

    venv_fallback = ""
    if not getattr(sys, "frozen", False) and sys.executable:
        cand_self = sys.executable
        if os.path.basename(cand_self).lower() == "pythonw.exe":
            cand_self = os.path.join(os.path.dirname(cand_self), "python.exe")
        if _is_real_python_exe(cand_self):
            low_self = cand_self.replace("/", "\\").lower()
            if "\\idlecrews\\.venv\\" in low_self:
                venv_fallback = cand_self
            else:
                return _normalize_homebrew_opt_path(cand_self, is_python=True)
    names = ("python.exe", "python3.exe") if sys.platform == "win32" else ("python3", "python")
    for d in os.environ.get("PATH", "").split(os.pathsep):
        d = d.strip().strip('"')
        if not d:
            continue
        for nm in names:
            cand = os.path.join(d, nm)
            if _is_real_python_exe(cand):
                return _normalize_homebrew_opt_path(cand, is_python=True)
    if sys.platform == "win32":
        py_launcher = shutil.which("py") or os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "py.exe")
        if os.path.isfile(py_launcher):
            try:
                kw: Dict[str, Any] = {"capture_output": True, "text": True, "timeout": 2.0}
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
            for cand in sorted(glob.glob(pat), reverse=True):
                if _is_real_python_exe(cand):
                    return cand
    else:
        for name in ("python3", "python"):
            found = shutil.which(name) or ""
            if _is_real_python_exe(found):
                return _normalize_homebrew_opt_path(found, is_python=True)
    return _normalize_homebrew_opt_path(venv_fallback, is_python=True)


def _drain_stdin_bounded(limit: int = 131072) -> None:
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return
        if hasattr(sys.stdin, "buffer"):
            sys.stdin.buffer.read(limit)
        else:
            sys.stdin.read(limit)
    except Exception:
        pass


def _ps_safe_literal(raw_path: str) -> str:
    """Encode a path as a PowerShell single-quoted expression with ZERO $, backtick, %, or double-quotes."""
    s = raw_path.replace("\\", "/").replace("'", "''")
    s = s.replace("$", "'+[char]36+'").replace("`", "'+[char]96+'").replace("%", "'+[char]37+'").replace('"', "'+[char]34+'")
    return f"'{s}'"


def _build_failopen_command(script_path: Path, python_exe: str = "") -> str:
    """Wrap hook in a 1-line fail-open wrapper so moving/deleting IdleCrews (or upgrading Python) ALWAYS exits 0!"""
    py = _normalize_homebrew_opt_path(
        python_exe or _resolve_hook_python() or ("python" if sys.platform == "win32" else "python3"),
        is_python=True,
    )
    resolved_sp = _normalize_homebrew_opt_path(
        os.path.abspath(str(script_path)) if sys.platform != "win32" else str(script_path.resolve())
    )
    if sys.platform != "win32":
        import shlex

        py_q = shlex.quote(py)
        sp_q = shlex.quote(resolved_sp)
        return f"[ -f {sp_q} ] && {py_q} -S {sp_q} || true"
    # On Windows, Claude Code may invoke hooks under Git Bash, PowerShell, or cmd.exe.
    # PowerShell wrapper with _ps_safe_literal (ZERO $, `, %, or \" inside outer double quotes) prevents
    # command/variable injection AND exits 0 even if python.exe / .venv / script is deleted!
    py_ps = _ps_safe_literal(py)
    sp_ps = _ps_safe_literal(resolved_sp)
    return (
        f"powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "
        f'"try {{ if ((Test-Path -LiteralPath ({py_ps})) -and (Test-Path -LiteralPath ({sp_ps}))) '
        f'{{ & ({py_ps}) -S ({sp_ps}) }} }} catch {{}}; exit 0"'
    )


def _strip_idlecrews_entries(arr: list) -> Tuple[list, int]:
    """Remove ONLY IdleCrews hook entries inside matcher groups, preserving unrelated user hooks in the same group."""
    kept: list = []
    removed = 0
    for item in arr:
        if isinstance(item, dict) and isinstance(item.get("hooks"), list):
            sub_hooks = item["hooks"]
            new_sub = [h for h in sub_hooks if HOOK_MARKER not in json.dumps(h)]
            diff = len(sub_hooks) - len(new_sub)
            removed += diff
            if new_sub:
                if diff > 0:
                    copy_item = dict(item)
                    copy_item["hooks"] = new_sub
                    kept.append(copy_item)
                else:
                    kept.append(item)
        elif HOOK_MARKER in json.dumps(item):
            removed += 1
        else:
            kept.append(item)
    return kept, removed


def install_claude_hook(script_path: Optional[Path] = None, settings_path: Optional[Path] = None) -> Tuple[bool, str]:
    raw_target = script_path or Path(__file__)
    target_script = (
        Path(_normalize_homebrew_opt_path(os.path.abspath(str(raw_target))))
        if sys.platform != "win32"
        else raw_target.resolve()
    )
    cfg_path = settings_path or _claude_settings_path()
    py_bin = _resolve_hook_python()
    if not py_bin:
        return False, "System Python not found on PATH (zero-config Claude Code transcript watching still works automatically)."
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        data: Dict[str, Any] = {}
        if cfg_path.exists():
            raw = cfg_path.read_text(encoding="utf-8-sig").strip()
            if raw:
                loaded = json.loads(raw)
                if not isinstance(loaded, dict):
                    return False, f"Unexpected JSON root in {cfg_path}"
                data = loaded
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            hooks = {}
            data["hooks"] = hooks
        cmd = _build_failopen_command(target_script, py_bin)
        events = [
            ("UserPromptSubmit", None),
            ("PreToolUse", "*"),
            ("PostToolUse", "*"),
            ("PostToolUseFailure", "*"),
            ("SubagentStart", None),
            ("SubagentStop", None),
            ("Notification", None),
            ("Stop", None),
            ("SessionEnd", None),
        ]
        for ev_name, matcher in events:
            arr = hooks.get(ev_name)
            if not isinstance(arr, list):
                arr = []
            # Remove any existing IdleCrews entry before inserting clean latest
            cleaned, _ = _strip_idlecrews_entries(arr)
            entry: Dict[str, Any] = {"hooks": [{"type": "command", "command": cmd}]}
            if matcher is not None:
                entry["matcher"] = matcher
            cleaned.append(entry)
            hooks[ev_name] = cleaned

        fd, tmp_name = tempfile.mkstemp(dir=str(cfg_path.parent), prefix=".settings.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            for attempt in range(3):
                try:
                    os.replace(tmp_path, cfg_path)
                    break
                except PermissionError:
                    if attempt == 2:
                        raise
                    time.sleep(0.04)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        return True, f"Installed safe fail-open Claude Code hooks in {cfg_path}"
    except Exception as exc:
        return False, f"Failed to install Claude Code hooks: {exc}"


def uninstall_claude_hook(settings_path: Optional[Path] = None) -> Tuple[bool, str]:
    cfg_path = settings_path or _claude_settings_path()
    if not cfg_path.exists():
        return True, "No Claude Code settings.json found (already clean)"
    try:
        raw = cfg_path.read_text(encoding="utf-8-sig").strip()
        if not raw:
            return True, "Claude Code settings.json is empty"
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("hooks"), dict):
            return True, "No hooks found in Claude Code settings.json"
        hooks = data["hooks"]
        removed = 0
        for ev_name in list(hooks.keys()):
            arr = hooks.get(ev_name)
            if isinstance(arr, list):
                kept, rem_n = _strip_idlecrews_entries(arr)
                removed += rem_n
                if kept:
                    hooks[ev_name] = kept
                else:
                    del hooks[ev_name]
        if removed > 0:
            fd, tmp_name = tempfile.mkstemp(dir=str(cfg_path.parent), prefix=".settings.", suffix=".tmp")
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
                for attempt in range(3):
                    try:
                        os.replace(tmp_path, cfg_path)
                        break
                    except PermissionError:
                        if attempt == 2:
                            raise
                        time.sleep(0.04)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
        return True, f"Removed {removed} IdleCrews hook entries from {cfg_path}"
    except Exception as exc:
        return False, f"Failed to uninstall Claude Code hooks: {exc}"


def main(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    custom_cfg: Optional[Path] = None
    if "--settings" in args:
        idx = args.index("--settings")
        if idx + 1 < len(args):
            custom_cfg = Path(args[idx + 1])
    if "--install" in args:
        ok, msg = install_claude_hook(settings_path=custom_cfg)
        print(msg)
        return 0 if ok else 1
    if "--uninstall" in args:
        ok, msg = uninstall_claude_hook(settings_path=custom_cfg)
        print(msg)
        return 0 if ok else 1

    # Fast-path exit BEFORE reading stdin/JSON if IdleCrews isn't listening on Windows!
    env_url = os.environ.get("IDLECREWS_URL", "")
    target_url = _validated_loopback_url(env_url or DEFAULT_URL)
    u = urllib.parse.urlsplit(target_url)
    host = (u.hostname or "127.0.0.1").strip("[]")
    req_port = u.port or 47821
    path = u.path or "/api/event"

    target_ports: List[int] = [req_port]
    if sys.platform == "win32":
        cand_ports = {req_port} if env_url else set(FALLBACK_PORTS)
        pid_port = None if env_url else _read_overlay_pid_port()
        if pid_port:
            cand_ports.add(pid_port)
        listening = _win32_listening_ports(cand_ports)
        if listening is not None:
            if not listening:
                _drain_stdin_bounded()
                return 0
            ordered: List[int] = []
            for p_try in ([pid_port] if pid_port else []) + [req_port] + sorted(listening):
                if p_try and p_try in listening and p_try not in ordered:
                    ordered.append(p_try)
            target_ports = ordered
    elif not env_url:
        pid_port = _read_overlay_pid_port()
        ordered = []
        for p_try in ([pid_port] if pid_port else []) + list(FALLBACK_PORTS):
            if p_try and p_try not in ordered:
                ordered.append(p_try)
        target_ports = ordered

    try:
        raw_bytes = sys.stdin.buffer.read(4 * 1024 * 1024) if hasattr(sys.stdin, "buffer") else sys.stdin.read(4 * 1024 * 1024).encode("utf-8")
        raw = raw_bytes.decode("utf-8-sig", errors="replace")
        hook_data = json.loads(raw) if raw.strip() else {}
        if not isinstance(hook_data, dict):
            hook_data = {}
    except Exception:
        return 0

    session_id = str(hook_data.get("session_id") or "").strip()[:36]
    if not session_id:
        # Never fabricate a stuck phantom "claude-main" crew on truncated/empty stdin!
        return 0
    event_name = str(hook_data.get("hook_event_name") or (args[0] if args else "PreToolUse"))
    ev_low = event_name.lower()
    tool_name = str(hook_data.get("tool_name") or "")
    try:
        fallback_cwd = os.getcwd()
    except OSError:
        fallback_cwd = ""
    cwd = str(hook_data.get("cwd") or fallback_cwd)
    project = os.path.basename(cwd.rstrip("/\\")) or "Workspace"
    raw_agent_id = str(hook_data.get("agent_id") or "").strip()
    if raw_agent_id.startswith("agent-"):
        raw_agent_id = raw_agent_id[6:]
    agent_id = raw_agent_id[:24]
    agent_type = str(hook_data.get("agent_type") or "").strip()[:24]

    if ev_low == "sessionend":
        payload: Dict[str, Any] = {"id": f"claude-{session_id}", "remove": True}
    elif ev_low in ("subagentstop", "subagentstart"):
        if not agent_id:
            return 0
        if ev_low == "subagentstop":
            payload = {"id": f"claude-sub-{agent_id}", "remove": True}
        else:
            payload = {
                "id": f"claude-sub-{agent_id}",
                "parent_id": f"claude-{session_id}",
                "is_subagent": True,
                "name": agent_type or "Subagent",
                "project": project,
                "role": "subagent",
                "source": "claude_code",
                "tool": agent_type or "agent",
                "activity": "thinking",
                "zone": "working",
                "detail": "Subagent working",
            }
    else:
        mapped = _map_activity(event_name, tool_name, hook_data)
        if mapped is None:
            return 0
        activity, zone, detail = mapped
        cid = f"claude-sub-{agent_id}" if agent_id else f"claude-{session_id}"
        payload = {
            "id": cid,
            "name": (agent_type or "Subagent") if agent_id else f"Claude · {project}",
            "project": project,
            "role": "subagent" if agent_id else "captain",
            "is_subagent": bool(agent_id),
            "source": "claude_code",
            "tool": tool_name or "claude",
            "activity": activity,
            "zone": zone,
            "detail": detail,
        }
        if agent_id:
            payload["parent_id"] = f"claude-{session_id}"
        if ev_low == "userpromptsubmit":
            payload["new_turn"] = True
        tinput = hook_data.get("tool_input")
        if tool_name.lower() == "todowrite" and isinstance(tinput, dict):
            todos = tinput.get("todos")
            if isinstance(todos, list) and todos:
                done_c = sum(1 for td in todos if isinstance(td, dict) and str(td.get("status") or "").lower() == "completed")
                payload["progress_done"] = done_c
                payload["progress_total"] = len(todos)
                payload["progress_pct"] = done_c / max(1, len(todos))
                payload["detail"] = f"Updating plan ({done_c}/{len(todos)})"

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sent = False
    for p_try in target_ports:
        if sent:
            break
        hosts_try = [host] if env_url else (_LAST_PORT_HOSTS.get(p_try) or (["127.0.0.1", "::1"] if sys.platform != "win32" else [host]))
        for h_try in hosts_try:
            if _fast_post_json(h_try, p_try, path, body, timeout=0.25):
                sent = True
                break
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(0)
