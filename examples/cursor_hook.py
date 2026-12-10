#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Zero-dependency Cursor IDE hook bridge & safe 1-command installer for IdleCrews.

Install / uninstall safely into `~/.cursor/hooks.json`:
  python examples/cursor_hook.py --install
  python examples/cursor_hook.py --uninstall

Safety guarantees:
- Pure Python 3.9+ standard library (raw socket, zero third-party deps)
- Win32 GetExtendedTcpTable fast port check (<15 ms when IdleCrews is closed — NEVER blocks!)
- Fail-open command wrapper: moving or deleting IdleCrews ALWAYS exits 0!
"""

from __future__ import annotations

import ctypes
import json
import os
import socket
import struct
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

DEFAULT_URL = "http://127.0.0.1:47821/api/event"
FALLBACK_PORTS = tuple(range(47821, 47830))
HOOK_MARKER = "cursor_hook.py"


def _validated_loopback_url(raw_url: str) -> str:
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


def _win32_listening_ports(candidates: Set[int]) -> Optional[Set[int]]:
    if sys.platform != "win32" or not candidates:
        return None
    try:
        iphlpapi = ctypes.windll.iphlpapi
        found: Set[int] = set()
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
        except Exception:
            pass
        return found
    except Exception:
        return None


def _read_overlay_pid_port() -> Optional[int]:
    """Read active overlay port from overlay.pid if IdleCrews fell back to 47822..47829."""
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


def _emit_cursor_allow_json(ev_low: str) -> None:
    """Always emit Cursor's fail-open allow JSON for before* hooks so Cursor never blocks."""
    if not ev_low.startswith("before"):
        return
    if ev_low in ("beforeshellexecution", "beforemcpexecution"):
        out = '{"permission": "allow"}\n'
    else:
        out = '{"continue": true}\n'
    try:
        sys.stdout.write(out)
        sys.stdout.flush()
    except Exception:
        pass


def _fast_post_json(host: str, port: int, path: str, body: bytes, timeout: float = 0.25) -> bool:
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


def _cursor_hooks_path() -> Path:
    return Path.home() / ".cursor" / "hooks.json"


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


def _resolve_hook_python() -> str:
    """Return a real console Python interpreter for hook commands (never pythonw.exe, frozen .exe, or WindowsApps stub)."""
    import shutil

    if not getattr(sys, "frozen", False) and sys.executable:
        if os.path.basename(sys.executable).lower() == "pythonw.exe":
            sibling = os.path.join(os.path.dirname(sys.executable), "python.exe")
            if _is_real_python_exe(sibling):
                return sibling
        elif _is_real_python_exe(sys.executable):
            return sys.executable
    candidates = ("python",) if sys.platform == "win32" else ("python3", "python")
    for name in candidates:
        found = shutil.which(name) or ""
        if _is_real_python_exe(found):
            return found
    return ""


def _build_failopen_command(script_path: Path, event_arg: str, python_exe: str = "") -> str:
    py = python_exe or _resolve_hook_python() or ("python" if sys.platform == "win32" else "python3")
    resolved_sp = str(script_path.resolve())
    ev_low = event_arg.lower()
    if ev_low in ("beforeshellexecution", "beforemcpexecution"):
        fb_json = '{"permission": "allow"}'
        fb_py = "{'permission':'allow'}"
    elif ev_low.startswith("before"):
        fb_json = '{"continue": true}'
        fb_py = "{'continue':True}"
    else:
        fb_json = ""
        fb_py = "None"
    if sys.platform != "win32":
        import shlex

        py_q = shlex.quote(py)
        sp_q = shlex.quote(resolved_sp)
        ev_q = shlex.quote(event_arg)
        if fb_json:
            return f"[ -f {sp_q} ] && {py_q} -S {sp_q} {ev_q} || printf '%s\\n' '{fb_json}'"
        return f"[ -f {sp_q} ] && {py_q} -S {sp_q} {ev_q} || true"
    # On Windows, Cursor executes hooks via PowerShell (`aLe` wrapper) while other runners may use
    # cmd.exe or Git Bash. Avoid any `\"` inside `-c "..."` because PowerShell strips backslashes
    # before quotes — build fallback JSON via single-quoted Python dict + json.dumps() instead!
    sp = resolved_sp.replace("\\", "/")
    py_q = py.replace("\\", "/")
    return (
        f'"{py_q}" -S -c '
        f'"import json,os,runpy,sys; p=sys.argv[1]; m=\'__main__\'; d={fb_py}; sys.argv=[p]+sys.argv[2:]; '
        f'exec(\'try:\\n runpy.run_path(p,run_name=m) if os.path.isfile(p) else (d and print(json.dumps(d)))\\nexcept Exception:\\n d and print(json.dumps(d))\')" '
        f'"{sp}" {event_arg}'
    )


def install_cursor_hook(script_path: Optional[Path] = None, hooks_path: Optional[Path] = None) -> Tuple[bool, str]:
    target_script = (script_path or Path(__file__)).resolve()
    cfg_path = hooks_path or _cursor_hooks_path()
    py_bin = _resolve_hook_python()
    if not py_bin:
        return False, "System Python not found on PATH; install Python 3.9+ to enable optional Cursor IDE hook."
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        data: Dict[str, Any] = {"version": 1, "hooks": {}}
        if cfg_path.exists():
            raw = cfg_path.read_text(encoding="utf-8-sig").strip()
            if raw:
                loaded = json.loads(raw)
                if not isinstance(loaded, dict):
                    return False, f"Unexpected JSON root in {cfg_path}"
                data = loaded
        if "version" not in data:
            data["version"] = 1
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            hooks = {}
            data["hooks"] = hooks
        for ev_name in (
            "beforeSubmitPrompt",
            "afterFileEdit",
            "beforeShellExecution",
            "beforeMCPExecution",
            "subagentStart",
            "subagentStop",
            "stop",
        ):
            arr = hooks.get(ev_name)
            if not isinstance(arr, list):
                arr = []
            kept = [item for item in arr if HOOK_MARKER not in json.dumps(item)]
            kept.append({"command": _build_failopen_command(target_script, ev_name, py_bin)})
            hooks[ev_name] = kept

        fd, tmp_name = tempfile.mkstemp(dir=str(cfg_path.parent), prefix=".hooks.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            os.replace(tmp_path, cfg_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        return True, f"Installed safe fail-open Cursor hooks in {cfg_path}"
    except Exception as exc:
        return False, f"Failed to install Cursor hooks: {exc}"


def uninstall_cursor_hook(hooks_path: Optional[Path] = None) -> Tuple[bool, str]:
    cfg_path = hooks_path or _cursor_hooks_path()
    if not cfg_path.exists():
        return True, "No Cursor hooks.json found (already clean)"
    try:
        raw = cfg_path.read_text(encoding="utf-8-sig").strip()
        if not raw:
            return True, "Cursor hooks.json is empty"
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("hooks"), dict):
            return True, "No hooks in Cursor hooks.json"
        hooks = data["hooks"]
        removed = 0
        for ev_name in list(hooks.keys()):
            arr = hooks.get(ev_name)
            if isinstance(arr, list):
                kept = [item for item in arr if HOOK_MARKER not in json.dumps(item)]
                removed += len(arr) - len(kept)
                if kept:
                    hooks[ev_name] = kept
                else:
                    del hooks[ev_name]
        if removed > 0:
            fd, tmp_name = tempfile.mkstemp(dir=str(cfg_path.parent), prefix=".hooks.", suffix=".tmp")
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
                os.replace(tmp_path, cfg_path)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
        return True, f"Removed {removed} IdleCrews hook entries from {cfg_path}"
    except Exception as exc:
        return False, f"Failed to uninstall Cursor hooks: {exc}"


def main(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    custom_cfg: Optional[Path] = None
    if "--hooks-file" in args:
        idx = args.index("--hooks-file")
        if idx + 1 < len(args):
            custom_cfg = Path(args[idx + 1])
    if "--install" in args:
        ok, msg = install_cursor_hook(hooks_path=custom_cfg)
        print(msg)
        return 0 if ok else 1
    if "--uninstall" in args:
        ok, msg = uninstall_cursor_hook(hooks_path=custom_cfg)
        print(msg)
        return 0 if ok else 1

    cli_ev = (args[0] if args else "").strip().lower()
    env_url = os.environ.get("IDLECREWS_URL", "")
    target_url = _validated_loopback_url(env_url or DEFAULT_URL)
    u = urllib.parse.urlsplit(target_url)
    host = (u.hostname or "127.0.0.1").strip("[]")
    req_port = u.port or 47821
    path = u.path or "/api/event"
    target_ports: List[int] = [req_port]
    idlecrews_offline = False

    if sys.platform == "win32":
        cand_ports = {req_port} if env_url else set(FALLBACK_PORTS)
        pid_port = None if env_url else _read_overlay_pid_port()
        if pid_port:
            cand_ports.add(pid_port)
        listening = _win32_listening_ports(cand_ports)
        if listening is not None:
            if not listening:
                if cli_ev:
                    _emit_cursor_allow_json(cli_ev)
                    return 0
                idlecrews_offline = True
            else:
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
        raw = raw_bytes.decode("utf-8", errors="replace")
        hook_data = json.loads(raw) if raw.strip() else {}
        if not isinstance(hook_data, dict):
            hook_data = {}
    except Exception:
        _emit_cursor_allow_json(cli_ev)
        return 0

    ev = str(hook_data.get("hook_event_name") or (args[0] if args else "afterFileEdit")).strip()
    ev_low = ev.lower()
    if idlecrews_offline:
        _emit_cursor_allow_json(ev_low)
        return 0
    conv_id = str(hook_data.get("conversation_id") or hook_data.get("generation_id") or "").strip()[:36]
    if not conv_id:
        _emit_cursor_allow_json(ev_low)
        return 0
    roots = hook_data.get("workspace_roots")
    try:
        fallback_cwd = os.getcwd()
    except OSError:
        fallback_cwd = ""
    first_root = str(roots[0]) if isinstance(roots, list) and roots else fallback_cwd
    project = os.path.basename(first_root.rstrip("/\\")) or "Cursor"
    sub_id = str(hook_data.get("subagent_id") or hook_data.get("agent_id") or "").strip()[:24]

    if ev_low in ("subagentstop", "subagentstart"):
        if not sub_id:
            _emit_cursor_allow_json(ev_low)
            return 0
        if ev_low == "subagentstop":
            payload: Dict[str, Any] = {"id": f"cursor-sub-{sub_id}", "remove": True}
        else:
            payload = {
                "id": f"cursor-sub-{sub_id}",
                "parent_id": f"cursor-{conv_id}",
                "is_subagent": True,
                "name": str(hook_data.get("subagent_type") or "Subagent")[:24],
                "project": project,
                "role": "subagent",
                "source": "cursor",
                "tool": "cursor",
                "activity": "thinking",
                "zone": "working",
                "detail": "Subagent working",
            }
    else:
        if ev_low == "stop":
            act, zone, det = "idle", "ready", "Ready at HUB"
        elif ev_low == "beforesubmitprompt":
            act, zone, det = "thinking", "briefing", "Thinking"
        elif ev_low == "afterfileedit":
            act, zone, det = "coding", "working", "Editing code"
        elif ev_low == "beforeshellexecution":
            act, zone, det = "terminal", "working", "Running command"
        elif ev_low == "beforemcpexecution":
            tname = str(hook_data.get("tool_name") or "").lower()
            act = "web" if any(k in tname for k in ("browser", "fetch", "search", "web")) else "terminal"
            zone, det = "working", f"Running {tname}" if tname else "Running MCP tool"
        else:
            act, zone, det = "thinking", "working", "Working"
        cid = f"cursor-sub-{sub_id}" if sub_id else f"cursor-{conv_id}"
        payload = {
            "id": cid,
            "name": (str(hook_data.get("subagent_type") or "Subagent")[:24] if sub_id else f"Cursor · {project}"),
            "project": project,
            "role": "subagent" if sub_id else "captain",
            "is_subagent": bool(sub_id),
            "source": "cursor",
            "tool": "cursor",
            "activity": act,
            "zone": zone,
            "detail": det,
        }
        if sub_id:
            payload["parent_id"] = f"cursor-{conv_id}"
        if ev_low == "beforesubmitprompt":
            payload["new_turn"] = True

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    for p_try in target_ports:
        if _fast_post_json(host, p_try, path, body, timeout=0.25):
            break
    _emit_cursor_allow_json(ev_low)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        _emit_cursor_allow_json((sys.argv[1] if len(sys.argv) > 1 else "").strip().lower())
        raise SystemExit(0)
