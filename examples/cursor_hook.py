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
import hashlib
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
HOOK_MARKER = "cursor_hook.py"
HOOK_PS1_MARKER = "cursor_hook.ps1"
HOOK_MARKERS = (HOOK_MARKER, HOOK_PS1_MARKER)


def _is_idlecrews_hook_entry(item: Any) -> bool:
    s = json.dumps(item)
    return any(m in s for m in HOOK_MARKERS)


def _norm_sub_id(raw: str) -> str:
    """Normalize Cursor subagent/tool_call IDs (which can contain newlines like 'call-...\\nfc_...') into a stable <=24-char ID."""
    s = raw.strip()
    if not s:
        return ""
    if len(s) <= 24 and "\n" not in s and "\r" not in s and " " not in s:
        return s
    return hashlib.md5(s.encode("utf-8")).hexdigest()[:16]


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


_LAST_PORT_HOSTS: Dict[int, List[str]] = {}


def _win32_listening_ports(candidates: Set[int]) -> Optional[Set[int]]:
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
    """Always emit Cursor's fail-open allow JSON for gating hooks so Cursor never blocks."""
    if ev_low in ("beforeshellexecution", "beforemcpexecution", "subagentstart"):
        out = '{"permission": "allow"}\n'
    elif ev_low.startswith("before"):
        out = '{"continue": true}\n'
    else:
        return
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

    # Scan ALL PATH entries (not just shutil.which first hit, which gets shadowed by WindowsApps 0-byte stub!)
    names = ("python.exe", "python3.exe") if sys.platform == "win32" else ("python3", "python")
    path_env = os.environ.get("PATH", "")
    for d in path_env.split(os.pathsep):
        d = d.strip().strip('"')
        if not d:
            continue
        for nm in names:
            cand = os.path.join(d, nm)
            if _is_real_python_exe(cand):
                return _normalize_homebrew_opt_path(cand, is_python=True)

    if sys.platform == "win32":
        # Check Python Launcher for Windows (py.exe — installed by default even when "Add to PATH" is unchecked!)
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
        # Check standard per-user & system python.org install directories
        roots = [
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Python", "Python3*", "python.exe"),
            r"C:\Python3*\python.exe",
        ]
        for pat in roots:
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


def _ps1_hook_script_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "IdleCrews" / "hooks" / HOOK_PS1_MARKER


_WIN_PS1_HOOK_BODY = r'''param([string]$CliEv = "")
$ErrorActionPreference = 'SilentlyContinue'
function Emit-Allow([string]$evLow) {
  if ($evLow -eq 'beforeshellexecution' -or $evLow -eq 'beforemcpexecution' -or $evLow -eq 'subagentstart') {
    [Console]::Out.WriteLine('{"permission":"allow"}')
  } elseif ($evLow.StartsWith('before')) {
    [Console]::Out.WriteLine('{"continue":true}')
  }
}
$evFallback = $CliEv.Trim().ToLowerInvariant()
try {
  $raw = ''
  if ([Console]::IsInputRedirected) {
    $sr = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), [System.Text.Encoding]::UTF8, $true)
    $raw = $sr.ReadToEnd()
  }
  if ($raw) { $raw = $raw.TrimStart([char]0xFEFF) }
  $d = $null
  if ($raw.Trim().Length -gt 0) {
    try { $d = $raw | ConvertFrom-Json } catch { $d = $null }
  }
  $ev = if ($d -and $d.hook_event_name) { [string]$d.hook_event_name } elseif ($CliEv) { $CliEv } else { 'afterFileEdit' }
  $evLow = $ev.Trim().ToLowerInvariant()
  $conv = ''
  foreach ($k in @('conversation_id','parent_conversation_id','generation_id','session_id')) {
    if ($d -and $d.PSObject.Properties[$k] -and $d.$k) { $conv = ([string]$d.$k).Trim(); if ($conv) { break } }
  }
  if ($conv.Length -gt 36) { $conv = $conv.Substring(0, 36) }
  if (-not $conv) { Emit-Allow $evLow; exit 0 }

  $rootDir = ''
  if ($d -and $d.workspace_roots -and $d.workspace_roots.Count -gt 0 -and $d.workspace_roots[0]) {
    $rootDir = [string]$d.workspace_roots[0]
  } else {
    $rootDir = (Get-Location).Path
  }
  if ($rootDir -match '^file://+') {
    $rootDir = $rootDir -replace '^file://+',''
    try { $rootDir = [System.Uri]::UnescapeDataString($rootDir) } catch {}
  }
  $rootDir = $rootDir.TrimEnd('/','\')
  $proj = if ($rootDir) { [System.IO.Path]::GetFileName($rootDir) } else { '' }
  if (-not $proj -or $proj.EndsWith(':') -or $proj.ToLowerInvariant() -in @('.cursor','cursor')) { $proj = 'Cursor' }

  $parentConv = ''
  foreach ($k in @('parent_conversation_id','parent_agent_id')) {
    if ($d -and $d.PSObject.Properties[$k] -and $d.$k) { $parentConv = ([string]$d.$k).Trim(); if ($parentConv) { break } }
  }
  if ($parentConv.Length -gt 36) { $parentConv = $parentConv.Substring(0, 36) }
  $rawConv = if ($d -and $d.conversation_id) { ([string]$d.conversation_id).Trim() } else { '' }
  if ($rawConv.Length -gt 36) { $rawConv = $rawConv.Substring(0, 36) }
  function Norm-SubId([string]$raw) {
    $s = $raw.Trim()
    if (-not $s) { return '' }
    if ($s.Length -le 24 -and $s -notmatch '[\r\n\s]') { return $s }
    $md5 = [System.Security.Cryptography.MD5]::Create()
    $hb = $md5.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($s))
    return ([System.BitConverter]::ToString($hb) -replace '-','').ToLowerInvariant().Substring(0, 16)
  }
  $subRaw = ''
  $hasExplicitSub = $false
  $subKeys = if ($evLow -in @('subagentstart','subagentstop')) { @('parent_tool_call_id','subagent_id','agent_id','task_id','tool_call_id') } else { @('parent_tool_call_id','subagent_id','agent_id') }
  foreach ($k in $subKeys) {
    if ($d -and $d.PSObject.Properties[$k] -and $d.$k) {
      $cand = ([string]$d.$k).Trim()
      if ($cand -and $cand -ne $conv -and $cand -ne $parentConv) {
        $subRaw = $cand
        if ($k -in @('parent_tool_call_id','subagent_id')) { $hasExplicitSub = $true }
        break
      }
    }
  }
  $isChildConv = [bool]($parentConv -and $rawConv -and $rawConv -ne $parentConv)
  if ($subRaw -and $parentConv) { $conv = $parentConv }
  elseif (-not $subRaw -and $isChildConv) {
    $subRaw = $rawConv
    $conv = $parentConv
  }
  $subId = Norm-SubId $subRaw
  $subName = if ($d -and $d.subagent_type) { ([string]$d.subagent_type).Trim() } else { 'Subagent' }
  if ($subName.Length -gt 24) { $subName = $subName.Substring(0, 24) }

  $payload = $null
  if ($evLow -eq 'sessionend') {
    if ($isChildConv -or $hasExplicitSub) {
      $childSub = if ($subId) { $subId } else { Norm-SubId $rawConv }
      $also = @()
      if ($isChildConv) { $also += "cursor-$rawConv" }
      $payload = @{ id = "cursor-sub-$childSub"; remove = $true }
      if ($also.Count -gt 0) { $payload['also_remove'] = $also }
    } else {
      $payload = @{ id = "cursor-$conv"; remove = $true }
    }
  } elseif ($evLow -eq 'subagentstop') {
    $also = @()
    $cc = ''
    if ($d -and $d.child_conversation_id) {
      $cc = ([string]$d.child_conversation_id).Trim()
      if ($cc) {
        if ($cc.Length -gt 36) { $cc = $cc.Substring(0, 36) }
        $also += "cursor-$cc"
        $also += ("cursor-sub-" + (Norm-SubId $cc))
      }
    }
    if ($subId) {
      $payload = @{ id = "cursor-sub-$subId"; remove = $true }
      if ($also.Count -gt 0) { $payload['also_remove'] = $also }
    } elseif ($cc) {
      $payload = @{ id = ("cursor-sub-" + (Norm-SubId $cc)); remove = $true; also_remove = @("cursor-$cc") }
    } else {
      $payload = @{ retire_children_of = "cursor-$conv" }
    }
  } elseif ($evLow -eq 'subagentstart') {
    if (-not $subId) { Emit-Allow $evLow; exit 0 }
    $payload = @{
      id = "cursor-sub-$subId"; parent_id = "cursor-$conv"; is_subagent = $true;
      name = $subName; project = $proj; role = 'subagent'; source = 'cursor';
      tool = 'cursor'; activity = 'thinking'; zone = 'working'; detail = 'Subagent working'
    }
    if ($d -and $d.subagent_model) { $payload['model'] = ([string]$d.subagent_model).Trim() }
    elseif ($d -and $d.model) { $payload['model'] = ([string]$d.model).Trim() }
  } else {
    $act = 'thinking'; $zone = 'working'; $det = 'Working'
    if ($evLow -in @('stop','afteragentresponse')) { $act = 'idle'; $zone = 'ready'; $det = 'Ready at HUB' }
    elseif ($evLow -eq 'beforesubmitprompt') { $act = 'thinking'; $zone = 'briefing'; $det = 'Thinking' }
    elseif ($evLow -eq 'afterfileedit') { $act = 'coding'; $zone = 'working'; $det = 'Editing code' }
    elseif ($evLow -eq 'beforeshellexecution') { $act = 'terminal'; $zone = 'working'; $det = 'Running command' }
    elseif ($evLow -eq 'beforemcpexecution') {
      $tn = if ($d -and $d.tool_name) { ([string]$d.tool_name).ToLowerInvariant() } else { '' }
      $act = if ($tn -match 'browser|fetch|search|web') { 'web' } else { 'terminal' }
      $det = if ($tn) { "Running $tn" } else { 'Running MCP tool' }
    }
    $isSub = [bool](($isChildConv -and $subId) -or ($hasExplicitSub -and $subId) -or ($subId -and $evLow -notin @('stop','afteragentresponse','beforesubmitprompt')))
    if ($isSub -and $evLow -eq 'beforesubmitprompt') { $zone = 'working'; $det = 'Subagent working' }
    $cid = if ($isSub) { "cursor-sub-$subId" } else { "cursor-$conv" }
    $capLabel = if ($proj -eq 'Cursor') { 'Cursor' } else { "Cursor $([char]0x00B7) $proj" }
    $payload = @{
      id = $cid; name = $(if ($isSub) { $subName } else { $capLabel });
      project = $proj; role = $(if ($isSub) { 'subagent' } else { 'captain' });
      is_subagent = $isSub; source = 'cursor'; tool = 'cursor';
      activity = $act; zone = $zone; detail = $det
    }
    if ($isSub) { $payload['parent_id'] = "cursor-$conv" }
    if ($evLow -eq 'beforesubmitprompt' -and -not $isSub) { $payload['new_turn'] = $true }
    if ($d -and $d.model) { $payload['model'] = ([string]$d.model).Trim() }
  }

  $jsonBytes = [System.Text.Encoding]::UTF8.GetBytes(($payload | ConvertTo-Json -Depth 5 -Compress))
  $ports = @()
  $envHost = ''
  $envUrl = $env:IDLECREWS_URL
  if ($envUrl) {
    try {
      $u = [System.Uri]$envUrl
      if ($u.Scheme -eq 'http' -and $u.IsLoopback -and $u.Port -gt 0) {
        $ports += $u.Port
        $eh = $u.Host.Trim('[',']')
        if ($eh -match ':') { $envHost = '::1' } else { $envHost = '127.0.0.1' }
      }
    } catch {}
  }
  if ($ports.Count -eq 0) {
    $dataBase = if ($env:IDLECREWS_DATA_DIR) { $env:IDLECREWS_DATA_DIR } else { Join-Path $env:LOCALAPPDATA 'IdleCrews' }
    $pidFile = Join-Path $dataBase 'logs\overlay.pid'
    if (Test-Path -LiteralPath $pidFile) {
      try {
        $pf = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
        if ($pf.port) { $ports += [int]$pf.port }
      } catch {}
    }
    foreach ($p in 47821..47829) { if ($ports -notcontains $p) { $ports += $p } }
  }
  $listening = @{}
  try {
    foreach ($ep in [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()) {
      $isV6 = ($ep.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetworkV6)
      if ($isV6 -and -not ($ep.Address.Equals([System.Net.IPAddress]::IPv6Any) -or $ep.Address.Equals([System.Net.IPAddress]::IPv6Loopback))) { continue }
      if ((-not $isV6) -and -not ($ep.Address.Equals([System.Net.IPAddress]::Any) -or $ep.Address.Equals([System.Net.IPAddress]::Loopback))) { continue }
      $hAdd = if ($isV6) { '::1' } else { '127.0.0.1' }
      if (-not $listening.ContainsKey($ep.Port)) { $listening[$ep.Port] = @() }
      if ($listening[$ep.Port] -notcontains $hAdd) { $listening[$ep.Port] += $hAdd }
    }
    $ports = @($ports | Where-Object { $listening.ContainsKey($_) })
  } catch {}
  $sentOk = $false
  foreach ($port in $ports) {
    if ($sentOk) { break }
    $hosts = if ($envHost) { @($envHost) } elseif ($listening.ContainsKey($port)) { @($listening[$port]) } else { @('127.0.0.1') }
    foreach ($hTry in $hosts) {
      if ($sentOk) { break }
      $c = $null
      try {
        $fam = if ($hTry -match ':') { [System.Net.Sockets.AddressFamily]::InterNetworkV6 } else { [System.Net.Sockets.AddressFamily]::InterNetwork }
        $c = New-Object System.Net.Sockets.TcpClient($fam)
        $ipObj = [System.Net.IPAddress]::Parse($hTry)
        $ar = $c.BeginConnect($ipObj, $port, $null, $null)
        if ($ar.AsyncWaitHandle.WaitOne(75, $false) -and $c.Connected) {
          $c.EndConnect($ar)
          $c.SendTimeout = 250; $c.ReceiveTimeout = 250
          $ns = $c.GetStream()
          $hHdr = if ($hTry -match ':') { "[$hTry]" } else { $hTry }
          $hdr = "POST /api/event HTTP/1.1`r`nHost: ${hHdr}:$port`r`nContent-Type: application/json; charset=utf-8`r`nContent-Length: $($jsonBytes.Length)`r`nConnection: close`r`n`r`n"
          $hb = [System.Text.Encoding]::ASCII.GetBytes($hdr)
          $ns.Write($hb, 0, $hb.Length)
          $ns.Write($jsonBytes, 0, $jsonBytes.Length)
          $ns.Flush()
          $ms = New-Object System.IO.MemoryStream
          $buf = New-Object byte[] 1024
          while ($ms.Length -lt 8192) {
            $n = $ns.Read($buf, 0, $buf.Length)
            if ($n -le 0) { break }
            $ms.Write($buf, 0, $n)
            $resp = [System.Text.Encoding]::ASCII.GetString($ms.ToArray())
            if ($resp -match '^HTTP/1\.\d 200 ' -and $resp -match '"ok"') { $sentOk = $true; break }
          }
        }
      } catch {} finally { if ($c) { try { $c.Close() } catch {} } }
    }
  }
  Emit-Allow $evLow
} catch {
  Emit-Allow $evFallback
}
exit 0
'''


def _ps_safe_literal(raw_path: str) -> str:
    """Encode an arbitrary path as a PowerShell single-quoted expression with ZERO $, backtick, %, or double-quotes."""
    s = raw_path.replace("\\", "/").replace("'", "''")
    s = s.replace("$", "'+[char]36+'").replace("`", "'+[char]96+'").replace("%", "'+[char]37+'").replace('"', "'+[char]34+'")
    return f"'{s}'"


def _build_ps1_failopen_command(ps1_path: Path, event_arg: str) -> str:
    ev_low = event_arg.lower()
    if ev_low in ("beforeshellexecution", "beforemcpexecution", "subagentstart"):
        fb_ps = "Write-Output (ConvertTo-Json @{permission='allow'} -Compress)"
    elif ev_low.startswith("before"):
        fb_ps = "Write-Output (ConvertTo-Json @{continue=[bool]1} -Compress)"
    else:
        fb_ps = ""
    sp_ps = _ps_safe_literal(str(ps1_path.resolve()))
    rc_chk = f"; if ([int](Get-Variable LASTEXITCODE -ValueOnly -EA SilentlyContinue) -ne 0) {{ {fb_ps} }}" if fb_ps else ""
    else_blk = f" else {{ {fb_ps} }}" if fb_ps else ""
    catch_blk = f" catch {{ {fb_ps} }}" if fb_ps else " catch {}"
    return (
        f"powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "
        f'"try {{ if (Test-Path -LiteralPath ({sp_ps})) {{ Set-Variable LASTEXITCODE 0; & ({sp_ps}) {event_arg}{rc_chk} }}{else_blk} }}{catch_blk}; exit 0"'
    )


def _build_failopen_command(script_path: Path, event_arg: str, python_exe: str = "") -> str:
    py = _normalize_homebrew_opt_path(
        python_exe or _resolve_hook_python() or ("python" if sys.platform == "win32" else "python3"),
        is_python=True,
    )
    resolved_sp = _normalize_homebrew_opt_path(
        os.path.abspath(str(script_path)) if sys.platform != "win32" else str(script_path.resolve())
    )
    ev_low = event_arg.lower()
    if ev_low in ("beforeshellexecution", "beforemcpexecution", "subagentstart"):
        fb_json = '{"permission": "allow"}'
        fb_ps = "Write-Output (ConvertTo-Json @{permission='allow'} -Compress)"
    elif ev_low.startswith("before"):
        fb_json = '{"continue": true}'
        fb_ps = "Write-Output (ConvertTo-Json @{continue=[bool]1} -Compress)"
    else:
        fb_json = ""
        fb_ps = ""
    if sys.platform != "win32":
        import shlex

        py_q = shlex.quote(py)
        sp_q = shlex.quote(resolved_sp)
        ev_q = shlex.quote(event_arg)
        if fb_json:
            return f"[ -f {sp_q} ] && {py_q} -S {sp_q} {ev_q} || printf '%s\\n' '{fb_json}'"
        return f"[ -f {sp_q} ] && {py_q} -S {sp_q} {ev_q} || true"
    # On Windows, wrap in PowerShell using _ps_safe_literal (ZERO $, `, %, or \" inside outer double quotes!):
    # prevents $(whoami)/$var expansion under PowerShell/Git Bash AND guarantees exit 0 + allow JSON even if python.exe/venv is deleted!
    py_ps = _ps_safe_literal(py)
    sp_ps = _ps_safe_literal(resolved_sp)
    rc_chk = f"; if ([int](Get-Variable LASTEXITCODE -ValueOnly -EA SilentlyContinue) -ne 0) {{ {fb_ps} }}" if fb_ps else ""
    else_blk = f" else {{ {fb_ps} }}" if fb_ps else ""
    catch_blk = f" catch {{ {fb_ps} }}" if fb_ps else " catch {}"
    return (
        f"powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "
        f'"try {{ if ((Test-Path -LiteralPath ({py_ps})) -and (Test-Path -LiteralPath ({sp_ps}))) '
        f'{{ Set-Variable LASTEXITCODE 0; & ({py_ps}) -S ({sp_ps}) {event_arg}{rc_chk} }}{else_blk} }}{catch_blk}; exit 0"'
    )


def install_cursor_hook(script_path: Optional[Path] = None, hooks_path: Optional[Path] = None) -> Tuple[bool, str]:
    raw_target = script_path or Path(__file__)
    target_script = (
        Path(_normalize_homebrew_opt_path(os.path.abspath(str(raw_target))))
        if sys.platform != "win32"
        else raw_target.resolve()
    )
    cfg_path = hooks_path or _cursor_hooks_path()
    py_bin = _resolve_hook_python()
    use_ps1 = False
    ps1_path: Optional[Path] = None
    if not py_bin:
        if sys.platform == "win32":
            use_ps1 = True
            ps1_path = _ps1_hook_script_path()
            try:
                ps1_path.parent.mkdir(parents=True, exist_ok=True)
                ps1_path.write_text(_WIN_PS1_HOOK_BODY, encoding="utf-8-sig")
            except Exception as exc:
                return False, f"Failed to write zero-Python Cursor PowerShell hook: {exc}"
        else:
            return False, "System Python3 not found on PATH; install Python 3.9+ to enable optional Cursor IDE hook."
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
            "afterAgentResponse",
            "stop",
            "sessionEnd",
        ):
            arr = hooks.get(ev_name)
            if not isinstance(arr, list):
                arr = []
            kept = [item for item in arr if not _is_idlecrews_hook_entry(item)]
            cmd = (
                _build_ps1_failopen_command(ps1_path, ev_name)
                if (use_ps1 and ps1_path is not None)
                else _build_failopen_command(target_script, ev_name, py_bin)
            )
            kept.append({"command": cmd})
            hooks[ev_name] = kept

        fd, tmp_name = tempfile.mkstemp(dir=str(cfg_path.parent), prefix=".hooks.", suffix=".tmp")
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
        mode_lbl = "zero-Python PowerShell" if use_ps1 else "fail-open Python"
        return True, f"Installed safe {mode_lbl} Cursor hooks in {cfg_path}"
    except Exception as exc:
        return False, f"Failed to install Cursor hooks: {exc}"


def uninstall_cursor_hook(hooks_path: Optional[Path] = None) -> Tuple[bool, str]:
    cfg_path = hooks_path or _cursor_hooks_path()
    # Clean up zero-Python helper script if present
    if sys.platform == "win32" and hooks_path is None:
        try:
            ps1 = _ps1_hook_script_path()
            if ps1.is_file():
                ps1.unlink()
        except OSError:
            pass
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
                kept = [item for item in arr if not _is_idlecrews_hook_entry(item)]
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
                    _drain_stdin_bounded()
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
        raw = raw_bytes.decode("utf-8-sig", errors="replace")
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
    raw_conv_id = str(hook_data.get("conversation_id") or "").strip()[:36]
    parent_conv_id = str(
        hook_data.get("parent_conversation_id") or hook_data.get("parent_agent_id") or ""
    ).strip()[:36]
    conv_id = str(
        raw_conv_id
        or parent_conv_id
        or hook_data.get("generation_id")
        or hook_data.get("session_id")
        or ""
    ).strip()[:36]
    if not conv_id:
        _emit_cursor_allow_json(ev_low)
        return 0
    roots = hook_data.get("workspace_roots")
    try:
        fallback_cwd = os.getcwd()
    except OSError:
        fallback_cwd = ""
    first_root = ""
    if isinstance(roots, list):
        for r_item in roots:
            if isinstance(r_item, str) and r_item.strip():
                first_root = r_item.strip()
                break
    if not first_root:
        first_root = fallback_cwd
    if first_root.lower().startswith("file://"):
        first_root = urllib.parse.unquote(urllib.parse.urlsplit(first_root).path or first_root[7:])
    first_root = first_root.rstrip("/\\")
    base_proj = os.path.basename(first_root)
    project = (
        base_proj
        if (base_proj and not base_proj.endswith(":") and base_proj.lower() not in (".cursor", "cursor"))
        else "Cursor"
    )

    # Cursor 3.33+ sends parent_tool_call_id + parent_agent_id on subagent tool calls (afterFileEdit / beforeShellExecution)
    # where conversation_id is the child conversation ID. Match subagent_id / parent_tool_call_id identically!
    sub_raw = ""
    has_explicit_sub = False
    sub_keys = (
        ("parent_tool_call_id", "subagent_id", "agent_id", "task_id", "tool_call_id")
        if ev_low in ("subagentstart", "subagentstop")
        else ("parent_tool_call_id", "subagent_id", "agent_id")
    )
    for skey in sub_keys:
        cand = str(hook_data.get(skey) or "").strip()
        if cand and cand != conv_id and cand != parent_conv_id:
            sub_raw = cand
            if skey in ("parent_tool_call_id", "subagent_id"):
                has_explicit_sub = True
            break
    is_child_conv = bool(parent_conv_id and raw_conv_id and raw_conv_id != parent_conv_id)
    if sub_raw and parent_conv_id:
        conv_id = parent_conv_id
    elif not sub_raw and is_child_conv:
        sub_raw = raw_conv_id
        conv_id = parent_conv_id
    sub_id = _norm_sub_id(sub_raw)
    model_name = str(hook_data.get("subagent_model") or hook_data.get("model") or "").strip()[:64]

    if ev_low == "sessionend":
        if is_child_conv or has_explicit_sub:
            child_sub = sub_id or _norm_sub_id(raw_conv_id)
            also_rem_se: List[str] = []
            if is_child_conv:
                also_rem_se.append(f"cursor-{raw_conv_id}")
            payload = {"id": f"cursor-sub-{child_sub}", "remove": True}
            if also_rem_se:
                payload["also_remove"] = also_rem_se
        else:
            payload = {"id": f"cursor-{conv_id}", "remove": True}
    elif ev_low in ("subagentstop", "subagentstart"):
        if ev_low == "subagentstop":
            also_rem: List[str] = []
            child_cid = str(hook_data.get("child_conversation_id") or "").strip()[:36]
            cn = _norm_sub_id(child_cid) if child_cid else ""
            if child_cid:
                also_rem.append(f"cursor-{child_cid}")
                if cn:
                    also_rem.append(f"cursor-sub-{cn}")
            if sub_id:
                payload: Dict[str, Any] = {"id": f"cursor-sub-{sub_id}", "remove": True}
                if also_rem:
                    payload["also_remove"] = also_rem
            elif child_cid and cn:
                payload = {"id": f"cursor-sub-{cn}", "remove": True, "also_remove": [f"cursor-{child_cid}"]}
            else:
                payload = {"retire_children_of": f"cursor-{conv_id}"}
        else:
            if not sub_id:
                _emit_cursor_allow_json(ev_low)
                return 0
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
            if model_name:
                payload["model"] = model_name
    else:
        if ev_low in ("stop", "afteragentresponse"):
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
        is_sub_ev = bool(
            (is_child_conv and sub_id)
            or (has_explicit_sub and sub_id)
            or (sub_id and ev_low not in ("stop", "afteragentresponse", "beforesubmitprompt"))
        )
        if is_sub_ev and ev_low == "beforesubmitprompt":
            zone, det = "working", "Subagent working"
        cid = f"cursor-sub-{sub_id}" if is_sub_ev else f"cursor-{conv_id}"
        cap_label = "Cursor" if project == "Cursor" else f"Cursor · {project}"
        payload = {
            "id": cid,
            "name": (str(hook_data.get("subagent_type") or "Subagent")[:24] if is_sub_ev else cap_label),
            "project": project,
            "role": "subagent" if is_sub_ev else "captain",
            "is_subagent": is_sub_ev,
            "source": "cursor",
            "tool": "cursor",
            "activity": act,
            "zone": zone,
            "detail": det,
        }
        if is_sub_ev:
            payload["parent_id"] = f"cursor-{conv_id}"
        if ev_low == "beforesubmitprompt" and not is_sub_ev:
            payload["new_turn"] = True
        if model_name:
            payload["model"] = model_name
        for src_k, dst_k in (
            ("input_tokens", "total_input_tokens"),
            ("output_tokens", "total_output_tokens"),
            ("cache_read_tokens", "total_cache_read_tokens"),
        ):
            val = hook_data.get(src_k)
            if isinstance(val, (int, float)) and val > 0:
                payload[dst_k] = int(val)
        inp_t = hook_data.get("input_tokens")
        if isinstance(inp_t, (int, float)) and inp_t > 0:
            cr_t = hook_data.get("cache_read_tokens")
            payload["context_tokens"] = int(inp_t) + (int(cr_t) if isinstance(cr_t, (int, float)) and cr_t > 0 else 0)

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
