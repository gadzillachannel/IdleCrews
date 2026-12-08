"""Cross-platform writable app-data paths & opt-in debug logging for IdleCrews.

Design:
- Pure Python stdlib (zero third-party dependencies).
- Safe for read-only install directories (e.g. C:\\Program Files\\IdleCrews\\) and
  OneDrive-synced folders (Desktop/Documents): Chromium overlay profile ALWAYS lives
  in the OS local app-data cache directory, never inside the repo folder!
- Portable/dev backward compatibility: if `repo_root/config/{overlay,privacy,style}.json`
  already exists AND `repo_root` is writable, config/logs stay in `repo_root` so
  existing dev checkouts keep their settings without disruption.
- Set `IDLECREWS_DATA_DIR` to override the writable data root cleanly in tests or custom setups.
- Set `IDLECREWS_DEBUG=1` (or pass `--debug`) to enable verbose JSONL trace logs.
"""

from __future__ import annotations

import os
import sys
import threading
import uuid
from pathlib import Path
from typing import Optional

_DEBUG_ENABLED: bool = str(os.environ.get("IDLECREWS_DEBUG") or "").strip().lower() in ("1", "true", "yes", "on")


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller / frozen executable bundle."""
    return bool(getattr(sys, "frozen", False))


def get_repo_root() -> Path:
    """Return the application install directory (exe parent when frozen, repo root otherwise)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    here = Path(__file__).resolve()
    # Only walk up two levels to repo root when running from a source checkout (<repo>/src/idlecrews/paths.py).
    if here.parent.parent.name == "src":
        return here.parents[2]
    return here.parent


def get_bundle_root() -> Path:
    """Return read-only bundled resource root (`sys._MEIPASS` when frozen, repo root otherwise)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return get_repo_root()


def set_debug_logging(enabled: bool) -> None:
    global _DEBUG_ENABLED
    _DEBUG_ENABLED = bool(enabled)


def is_debug_logging_enabled() -> bool:
    if _DEBUG_ENABLED:
        return True
    val = str(os.environ.get("IDLECREWS_DEBUG") or "").strip().lower()
    return val in ("1", "true", "yes", "on")


def _os_app_data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "IdleCrews"
        return Path.home() / "AppData" / "Local" / "IdleCrews"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "IdleCrews"
    xdg = (os.environ.get("XDG_DATA_HOME") or "").strip()
    if xdg:
        xp = Path(xdg).expanduser()
        if xp.is_absolute():
            return xp / "idlecrews"
    return Path.home() / ".local" / "share" / "idlecrews"


def _dir_is_writable(path: Path) -> bool:
    probe: Optional[Path] = None
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".ic_write_probe_{os.getpid()}_{threading.get_ident()}_{uuid.uuid4().hex[:6]}"
        with probe.open("wb") as fh:
            fh.write(b"1")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        if probe is not None:
            try:
                probe.unlink(missing_ok=True)
            except OSError:
                pass
        return False


def get_data_root(repo_root: Optional[Path] = None) -> Path:
    """Return the writable data root for config/ and logs/."""
    override = (os.environ.get("IDLECREWS_DATA_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    repo = repo_root or get_repo_root()
    # Portable/dev backward compatibility: keep using repo_root when user already has local configs AND repo is writable
    cfg_dir = repo / "config"
    has_portable_cfg = any(
        (cfg_dir / name).exists()
        for name in ("overlay.json", "privacy.json", "style.json", "session_titles_cache.json")
    )
    if has_portable_cfg and _dir_is_writable(cfg_dir):
        return repo
    # Public install default: OS app-data directory (safe in Program Files, OneDrive, /opt, etc.)
    app_dir = _os_app_data_dir()
    if _dir_is_writable(app_dir):
        return app_dir
    return repo


def get_config_dir(repo_root: Optional[Path] = None) -> Path:
    return get_data_root(repo_root) / "config"


def get_logs_dir(repo_root: Optional[Path] = None) -> Path:
    return get_data_root(repo_root) / "logs"


def get_profile_dir(repo_root: Optional[Path] = None) -> Path:
    """Return Chromium/Edge overlay profile directory — ALWAYS in OS local app-data (never OneDrive / repo root!)."""
    override = (os.environ.get("IDLECREWS_DATA_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve() / "edge_profile"
    app_dir = _os_app_data_dir()
    if _dir_is_writable(app_dir):
        return app_dir / "edge_profile"
    return (repo_root or get_repo_root()) / ".overlay_profile"
