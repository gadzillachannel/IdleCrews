"""Read-only incremental Antigravity transcript.jsonl adapter (v1.1).

Watches ~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl
using mtime + byte-offset tailing (zero LLM calls, ~1-2 ms incremental polls):
- Extracts project cluster names from touched workspace paths
- Differentiates 7 Antigravity domains (coding, terminal, web, reading, visual_qa, planning, thinking)
- Detects real update_steps progress % (never fakes % on open-ended turns)
- Detects cross-session reads -> ask_live (online peer) vs ask_archive (offline Archive Totem)
- Aggregates real input_tokens / cache_read_tokens / output_tokens read-only
- Sanitizes all titles & details locally via PrivacyFilter (0 AI tokens)
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from idlecrews.adapters.base import AgentAdapter
from idlecrews.paths import get_config_dir, get_logs_dir, is_debug_logging_enabled
from idlecrews.privacy import PrivacyFilter
from idlecrews.schema import CommPulse, CrewActivity, CrewMember, CrewZone

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
SUBAGENT_ID_RE = re.compile(r'"conversation_?[Ii]d"\s*:\s*"([0-9a-f-]{8,})"', re.IGNORECASE)
SENDER_RE = re.compile(r"sender=([0-9a-f-]{8,})", re.IGNORECASE)
SENT_TO_UUID_RE = re.compile(r'Message sent to "([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"\.', re.IGNORECASE)
_PEER_SEND_ERR_HINT_RE = re.compile(
    r"(cross-project messaging|messaging is not allowed|cannot send message|failed to send message|conversation.*not found)",
    re.IGNORECASE,
)
BG_TASK_START_RE = re.compile(r"^Tool is running as a background task with task id:\s*([0-9a-f-]+/task-\d+)", re.IGNORECASE | re.MULTILINE)
BG_TASK_DONE_RE = re.compile(r'(?:sender=|Task id ")([0-9a-f-]+/task-\d+)', re.IGNORECASE)
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
BRAIN_UUID_RE = re.compile(r"brain[\\/]([0-9a-f-]{36})[\\/]", re.IGNORECASE)
# Cross-platform workspace root extractor (Windows, macOS, Linux + non-ASCII & spaced folder names!)
PROJ_PATH_RE = re.compile(
    r"(?:[A-Za-z]:(?:\\\\|\\|/)(?:Users(?:\\\\|\\|/)[^/\\\"\'\r\n]+(?:\\\\|\\|/))?|/(?:Users|home|Volumes|mnt|srv|opt)/[^/\\\"\'\r\n]+/)"
    r"(?:(?:Desktop|Documents|OneDrive[^/\\\"\'\r\n]*|work|coding)(?:\\\\|\\|/))?"
    r"(?:Projects|Developer|Code|dev|repos|workspace|workspaces|GitHub|src)(?:\\\\|\\|/)"
    r"([^/\\\"\'\r\n<>|?*`()\[\]]+)",
    re.IGNORECASE,
)
_SHARED_TOOL_SUBPATH_RE = re.compile(
    r"chrome_[a-z0-9_]*profile|chrome_mcp|\.lnk\b",
    re.IGNORECASE,
)
_NON_PROJECT_IDS = frozenset({"outside-of-project", "none", "general", "default"})
_SAFE_PID_RE = re.compile(r"^[0-9a-zA-Z_-]{1,80}$")
_PBTXT_TITLE_RE = re.compile(r'(?:^|\s)title\s*:\s*"((?:[^"\\]|\\.)*)"')
_IGNORED_PROJ_NAMES = {
    "tmp", "temp", "scratch", "node_modules", ".git", "__pycache__",
    "dist", "build", "venv", ".venv", "bin", "obj", "out", "logs", "config",
}
_CODE_EXT_RE = re.compile(r"\.(py|js|ts|tsx|jsx|json|md|txt|sh|bat|ps1|yml|yaml|toml|rs|go|java|cpp|c|h|html|css)$", re.IGNORECASE)
IMAGE_EXT_RE = re.compile(r"\.(png|jpe?g|webp|gif|bmp|svg)$", re.IGNORECASE)
LOCAL_AI_CMD_RE = re.compile(
    r"(comfyui|8188/prompt|\bwan\s?2\.?[12]\b|"
    r"ollama\s+(?:run|serve|pull|generate)|11434/api|lm\s?studio|1234/v1|"
    r"faster[-_]?whisper|\bwhisper\b.*(?:transcrib|model|wav|mp3)|"
    r"diffusers|stable[-_]?diffusion|\bflux\b|llama\.cpp|\bvllm\b|"
    r"kokoro|f5[-_]?tts|chatterbox|torch\.cuda)",
    re.IGNORECASE,
)
LOCAL_AI_INSPECT_RE = re.compile(
    r"^\s*(?:verify|check|inspect|audit|find|list|search|read|ls|cat|head|tail|ps|pgrep|pkill|kill|grep|rg|lsof)\b|"
    r"\b(?:Stop-Process|Get-Process|Get-CimInstance|Get-ChildItem|Select-String)\b",
    re.IGNORECASE,
)

TOOL_ACTIVITY_MAP: Dict[str, CrewActivity] = {
    "edit_file": "coding",
    "write_file": "coding",
    "write_to_file": "coding",
    "replace_file_content": "coding",
    "multi_replace_file_content": "coding",
    "run_command": "terminal",
    "manage_task": "terminal",
    "command_status": "terminal",
    "run_workflow": "commanding",
    "generate_image": "generating",
    "edit_image": "generating",
    "search_web": "web",
    "search_marketplace": "web",
    "read_url_content": "web",
    "fetch_url": "web",
    "web_fetch": "web",
    "browse_url": "web",
    "webview_browser": "web",
    "call_mcp_tool": "web",
    "list_resources": "reading",
    "read_resource": "reading",
    "read_file": "reading",
    "view_file": "reading",
    "list_dir": "reading",
    "find_by_name": "reading",
    "grep_search": "reading",
    "list_plugin_accounts": "reading",
    "list_permissions": "reading",
    "update_steps": "planning",
    "enter_plan_mode": "planning",
    "exit_plan_mode": "planning",
    "update_focus": "thinking",
    "finish": "thinking",
    "invoke_subagent": "commanding",
    "define_subagent": "commanding",
    "manage_subagents": "commanding",
    "swarm": "commanding",
    "send_message": "communicating",
    "ask_question": "waiting",
    "schedule": "waiting",
}


def _clean_unquote(val: object) -> str:
    s = str(val or "").strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            return str(json.loads(s))
        except Exception:
            return s[1:-1]
    return s


def _safe_nonneg_int(val: object, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        f = float(val)  # type: ignore[arg-type]
        return max(0, int(f)) if math.isfinite(f) else default
    except (TypeError, ValueError, OverflowError):
        return default


_ISO_FRAC_RE = re.compile(r"\.(\d+)(?=[+-]\d{2}:\d{2}$|$)")


def _parse_iso_ts(val: object, fallback: float) -> float:
    if not val:
        return fallback
    try:
        s = str(val).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        # Python 3.8-3.10 fromisoformat() requires 3 or 6 fractional digits; normalize variable/ns precision cleanly!
        s = _ISO_FRAC_RE.sub(lambda m: "." + (m.group(1) + "000000")[:6], s)
        ts = datetime.fromisoformat(s).timestamp()
        return ts if math.isfinite(ts) else fallback
    except Exception:
        return fallback


def _stable_color(session_id: str) -> int:
    digest = hashlib.md5(session_id.encode("utf-8")).digest()
    return digest[0] % 6


def _normalize_subagent_role(type_name: str) -> str:
    t = (type_name or "").strip().lower()
    if "browser" in t:
        return "browser"
    if "research" in t:
        return "research"
    if "image" in t or "art" in t:
        return "artist"
    if t in ("self", "clone", "coder", "swarm"):
        return "clone"
    return "subagent"


@dataclass
class _SessionTrack:
    session_id: str
    transcript_path: Path
    offset: int = 0
    last_mtime: float = 0.0
    last_size: int = 0
    raw_title: str = ""
    focus_title: str = ""
    ep_tag: str = ""
    project_votes: Counter = field(default_factory=Counter)
    role: str = "captain"
    parent_id: Optional[str] = None
    is_subagent: bool = False
    activity: CrewActivity = "idle"
    zone: CrewZone = "ready"
    raw_detail: str = ""
    tool: str = ""
    progress_pct: Optional[float] = None
    progress_done: int = 0
    progress_total: int = 0
    turn_steps: int = 0
    turn_started_at: float = 0.0
    last_user_input_at: float = 0.0
    last_tool_at: float = 0.0
    last_workflow_at: float = 0.0
    last_tool_activity: CrewActivity = "thinking"
    context_tokens: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_read_tokens: int = 0
    model: str = ""
    tasks_done: int = 0
    pending_subagent_queue: List[Tuple[str, str]] = field(default_factory=list)
    pending_cross_reads: List[str] = field(default_factory=list)
    pending_peer_messages: List[Tuple[str, float, bool]] = field(default_factory=list)
    pending_peer_replies: List[Tuple[str, float, bool]] = field(default_factory=list)
    pending_turn_tools: List[Tuple[Optional[int], str, Optional[str], bool, float, Optional[float]]] = field(default_factory=list)  # (step_index, tool_name, peer_id, is_reply, ev_ts, prev_inc_ts)
    rejected_peer_sends: List[Tuple[str, float, bool]] = field(default_factory=list)  # (peer_id, sent_ts, was_reply) to undo cross-tick speculative target wake-ups
    speculative_wake_from: Optional[str] = None
    speculative_wake_prev_detail: str = ""
    speculative_wake_prev_updated_at: float = 0.0
    consulting_peer_id: Optional[str] = None
    consulting_since: float = 0.0
    awaiting_peers: Dict[str, float] = field(default_factory=dict)  # peer_id -> sent_ts (supports 1-to-N broadcasts!)
    active_subagents: Dict[str, float] = field(default_factory=dict)  # child_id -> spawned_ts (prevents premature Done!)
    active_bg_tasks: Dict[str, float] = field(default_factory=dict)  # task_id -> started_ts (prevents premature Done!)
    ignore_next_daemon_bg: int = 0  # Per-turn counter so standing IsDaemon crons don't pin captain in working forever
    turn_text_finished: bool = False  # True once text-only reply finished while waiting on async child/bg/peer
    workflow_finished: bool = False  # True once workflow subagent called `finish` or received "Task is complete."
    pending_finish_report: bool = False  # Deferred live report pulse emitted after SQLite parent hydration
    last_replied_peer_ts: Dict[str, float] = field(default_factory=dict)  # peer_id -> ev_ts of our reply
    partial_eof_size: int = -1
    partial_eof_mtime: float = 0.0
    partial_eof_seen_mono: float = 0.0
    recent_incoming_senders: Dict[str, float] = field(default_factory=dict)  # sender_id -> recv_ts (cleared on USER_INPUT)
    recent_sent_peers: Dict[str, float] = field(default_factory=dict)  # peer_id -> sent_ts (1-to-1 & 1-to-N; checked ONLY in SYSTEM_MESSAGE!)
    answering_peer_id: Optional[str] = None
    answering_since: float = 0.0
    color_index: int = 0
    updated_at: float = 0.0
    emitted_initial: bool = False

    def inferred_project(self) -> str:
        if not self.project_votes:
            return ""
        return str(self.project_votes.most_common(1)[0][0])


class AntigravityAdapter(AgentAdapter):
    """Tail Antigravity brain transcripts without modifying or hooking Antigravity."""

    name = "antigravity"

    def __init__(
        self,
        privacy: Optional[PrivacyFilter] = None,
        brain_dir: Optional[Path] = None,
        brain_dirs: Optional[List[Path]] = None,
        lookback_seconds: float = 1800.0,
        max_sessions: int = 28,
        idle_decay_seconds: float = 300.0,
        subagent_retire_seconds: float = 25.0,
        idle_retire_seconds: float = 720.0,
        min_keep_ready: int = 2,
        projects_config_dir: Optional[Path] = None,
    ) -> None:
        self.privacy = privacy or PrivacyFilter()
        if brain_dirs is not None:
            self.brain_dirs: List[Path] = [Path(d) for d in brain_dirs]
        elif brain_dir is not None:
            self.brain_dirs = [Path(brain_dir)]
        else:
            # Support all 3 official Antigravity surfaces seamlessly (Antigravity 2.0 App, IDE, and CLI `agy`)
            gemini_root = Path.home() / ".gemini"
            self.brain_dirs = [
                gemini_root / "antigravity" / "brain",
                gemini_root / "antigravity-ide" / "brain",
                gemini_root / "antigravity-cli" / "brain",
            ]
        self.brain_dir: Path = self.brain_dirs[0] if self.brain_dirs else (Path.home() / ".gemini" / "antigravity" / "brain")
        self.lookback_seconds = lookback_seconds
        self.max_sessions = max_sessions
        self.idle_decay_seconds = idle_decay_seconds
        self.subagent_retire_seconds = subagent_retire_seconds
        self.idle_retire_seconds = idle_retire_seconds
        self.min_keep_ready = min_keep_ready
        self._tracks: Dict[str, _SessionTrack] = {}
        self._child_meta: Dict[str, Tuple[str, str, str, float]] = {}
        self._pulse_seq = 0
        self._last_discover_at: float = 0.0
        self._last_discover_mono: Optional[float] = None
        self._discover_interval: float = 5.0
        self._recent_cache: List[Tuple[str, Path]] = []
        self._brain_dir_index: Dict[str, Tuple[int, int, Set[str]]] = {}
        self._pending_new_dirs: Dict[str, float] = {}
        self._db_recent_sig: Dict[str, Tuple[int, int, int, int]] = {}
        self._db_recent_cache: Dict[str, Set[str]] = {}
        self._titles_cache_path: Path = get_config_dir() / "session_titles_cache.json"
        self._projects_cache_path: Path = get_config_dir() / "session_projects_cache.json"
        self._projects_config_dir: Path = (
            Path(projects_config_dir)
            if projects_config_dir is not None
            else (Path.home() / ".gemini" / "config" / "projects")
        )
        self._project_cfg_cache: Dict[str, Tuple[float, str]] = {}
        self._ann_title_cache: Dict[str, Tuple[float, str]] = {}
        self._db_summary_sig: Dict[str, Tuple[float, int, float, int, Tuple[str, ...]]] = {}
        self._db_summary_cache: Dict[str, Dict[str, Tuple[str, str, str, str, str, str]]] = {}
        self._db_has_parent_cols: Dict[str, Tuple[float, bool]] = {}
        self._sync_log_path: Path = get_logs_dir() / "sync_debug.jsonl"
        self._last_logged_state: Dict[str, Tuple[str, str, str, Optional[float], Optional[str]]] = {}
        self._titles_cache_mtime: float = -1.0
        self._projects_cache_mtime: float = -1.0
        self._session_titles: Dict[str, str] = {}
        self._session_projects: Dict[str, str] = {}
        self._titles_lock = threading.Lock()
        self._titles_io_lock = threading.Lock()
        self._titles_fetching: bool = False
        self._titles_thread: Optional[threading.Thread] = None
        self._closed: bool = False
        self._last_api_titles_mono: Optional[float] = None
        self._refresh_session_titles(time.time(), allow_bg_fetch=False)

    def close(self) -> None:
        """Fence off background title cache writes so shutdown never recreates deleted files."""
        with self._titles_io_lock:
            with self._titles_lock:
                self._closed = True
                th = self._titles_thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            try:
                th.join(timeout=0.05)
            except Exception:
                pass

    @staticmethod
    def _uri_basename(uri: str) -> str:
        """Extract clean workspace folder basename from a file:// URI or filesystem path."""
        u = (uri or "").strip()
        if not u:
            return ""
        try:
            parsed = urllib.parse.urlsplit(u)
            path_part = urllib.parse.unquote(parsed.path if parsed.scheme else u).rstrip("/\\")
            base = path_part.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].strip()
            if base and base.lower() not in _IGNORED_PROJ_NAMES:
                return base
        except Exception:
            return ""
        return ""

    @staticmethod
    def _decode_pbtxt_string(raw_s: str) -> str:
        """Decode protobuf text-format string literal (UTF-8, standard escapes, and octal byte escapes)."""
        if "\\" not in raw_s:
            return raw_s.strip()
        out = bytearray()
        i = 0
        n = len(raw_s)
        esc_map = {
            "n": b" ",
            "r": b" ",
            "t": b" ",
            '"': b'"',
            "'": b"'",
            "\\": b"\\",
        }
        while i < n:
            ch = raw_s[i]
            if ch == "\\" and i + 1 < n:
                nxt = raw_s[i + 1]
                if nxt in esc_map:
                    out.extend(esc_map[nxt])
                    i += 2
                    continue
                if "0" <= nxt <= "7":
                    j = i + 1
                    while j < min(i + 4, n) and "0" <= raw_s[j] <= "7":
                        j += 1
                    try:
                        out.append(int(raw_s[i + 1 : j], 8) & 0xFF)
                        i = j
                        continue
                    except ValueError:
                        pass
                out.extend(nxt.encode("utf-8", errors="ignore"))
                i += 2
            else:
                out.extend(ch.encode("utf-8", errors="ignore"))
                i += 1
        return out.decode("utf-8", errors="ignore").strip()

    @staticmethod
    def _app_root_from_transcript(transcript_path: Path) -> Optional[Path]:
        parents = transcript_path.parents
        if len(parents) >= 5 and parents[3].name.lower() == "brain":
            return parents[4]
        if len(parents) >= 3 and parents[1].name.lower() == "brain":
            return parents[2]
        return None

    def _read_annotation_title(self, app_root: Path, cid: str) -> str:
        """Read live user/sidebar title directly from <app_root>/annotations/<cid>.pbtxt (mtime-cached)."""
        if not cid or not _SAFE_PID_RE.match(cid):
            return ""
        ann_path = app_root / "annotations" / f"{cid}.pbtxt"
        key = str(ann_path)
        try:
            st = ann_path.stat()
        except OSError:
            self._ann_title_cache.pop(key, None)
            return ""
        cached = self._ann_title_cache.get(key)
        if cached is not None and cached[0] == st.st_mtime:
            return cached[1]
        try:
            raw = ann_path.read_text(encoding="utf-8", errors="ignore")
            m = _PBTXT_TITLE_RE.search(raw)
            title = self._decode_pbtxt_string(m.group(1)) if m else ""
        except OSError:
            # Preserve last known title on transient Windows lock instead of poisoning cache with ""!
            return cached[1] if cached is not None else ""
        self._ann_title_cache[key] = (st.st_mtime, title)
        while len(self._ann_title_cache) > 512:
            self._ann_title_cache.pop(next(iter(self._ann_title_cache)), None)
        return title

    def _read_local_summaries_db(self, app_root: Path, cids: List[str]) -> Dict[str, Tuple[str, str, str, str, str, str]]:
        """Read-only PK lookup from <app_root>/conversation_summaries.db (0ms steady-state via DB+WAL stat cache).

        Returns {cid: (explicit_title, clean_preview, project_id, workspace_proj_name, parent_cid, agent_name)}.
        """
        if not cids:
            return {}
        db_path = app_root / "conversation_summaries.db"
        root_key = str(app_root)
        try:
            db_st = db_path.stat()
        except OSError:
            self._db_summary_sig.pop(root_key, None)
            self._db_summary_cache.pop(root_key, None)
            self._db_has_parent_cols.pop(root_key, None)
            return {}
        wal_path = app_root / "conversation_summaries.db-wal"
        shm_path = app_root / "conversation_summaries.db-shm"
        wal_exists = wal_path.exists()
        try:
            wal_st = wal_path.stat()
            wal_mtime, wal_size = wal_st.st_mtime_ns, wal_st.st_size
        except OSError:
            wal_mtime, wal_size = 0, 0
        try:
            shm_st = shm_path.stat()
            shm_mtime = shm_st.st_mtime_ns
        except OSError:
            shm_mtime = 0

        sorted_cids = tuple(sorted(set(cids)))
        sig = (db_st.st_mtime_ns, db_st.st_size, wal_mtime, wal_size, shm_mtime, sorted_cids)
        if self._db_summary_sig.get(root_key) == sig:
            return self._db_summary_cache.get(root_key, {})

        base_uri = db_path.resolve().as_uri()
        placeholders = ",".join("?" for _ in sorted_cids)

        def _query_uri(uri: str) -> List[tuple]:
            conn = sqlite3.connect(uri, uri=True, timeout=0.25)
            try:
                cached_cols = self._db_has_parent_cols.get(root_key)
                if cached_cols is not None and cached_cols[0] == db_st.st_mtime:
                    has_parent = cached_cols[1]
                else:
                    cols = {str(r[1]).lower() for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
                    has_parent = "parent_conversation_id" in cols and "agent_name" in cols
                    self._db_has_parent_cols[root_key] = (db_st.st_mtime, has_parent)
                if has_parent:
                    sql = (
                        f"SELECT conversation_id, title, preview, project_id, workspace_uris, parent_conversation_id, agent_name "
                        f"FROM conversation_summaries WHERE conversation_id IN ({placeholders})"
                    )
                else:
                    sql = (
                        f"SELECT conversation_id, title, preview, project_id, workspace_uris "
                        f"FROM conversation_summaries WHERE conversation_id IN ({placeholders})"
                    )
                return conn.execute(sql, sorted_cids).fetchall()
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        result: Dict[str, Tuple[str, str, str, str, str, str]] = {}
        try:
            try:
                rows = _query_uri(f"{base_uri}?mode=ro")
            except sqlite3.OperationalError:
                if not wal_exists:
                    rows = _query_uri(f"{base_uri}?mode=ro&immutable=1")
                else:
                    raise
            for row in rows:
                r_cid = str(row[0] or "")
                if not r_cid:
                    continue
                r_title = str(row[1] or "").strip()
                r_prev = str(row[2] or "").strip()
                clean_prev = (
                    r_prev
                    if (r_prev and len(r_prev) <= 72 and not r_prev.lower().startswith("you are "))
                    else ""
                )
                r_pid = str(row[3] or "").strip()
                ws_proj = ""
                raw_ws = str(row[4] or "").strip()
                if raw_ws:
                    try:
                        parsed_ws = json.loads(raw_ws)
                        if isinstance(parsed_ws, list):
                            for u in parsed_ws:
                                if isinstance(u, str):
                                    b = self._uri_basename(u)
                                    if b:
                                        ws_proj = b
                                        break
                    except Exception:
                        ws_proj = self._uri_basename(raw_ws)
                r_parent = str(row[5] or "").strip() if len(row) > 5 else ""
                r_agent = str(row[6] or "").strip() if len(row) > 6 else ""
                result[r_cid] = (r_title, clean_prev, r_pid, ws_proj, r_parent, r_agent)
        except Exception:
            # Fail-open on transient lock/schema mismatch: preserve last good cache instead of wiping names!
            return self._db_summary_cache.get(root_key, {})

        self._db_summary_sig[root_key] = sig
        self._db_summary_cache[root_key] = result
        return result

    @staticmethod
    def _extract_project_name_from_config(data: object) -> str:
        """Extract authoritative project name from ~/.gemini/config/projects/<pid>.json."""
        if not isinstance(data, dict):
            return ""
        raw_name = str(data.get("name") or "").strip()
        if raw_name and raw_name.lower() not in ("outside of project", "outside-of-project", "none", "default"):
            return raw_name
        # Fallback: basename of folderUri (top-level or inside projectResources.resources[] / gitFolder)
        uris: List[str] = []
        top_uri = data.get("folderUri")
        if isinstance(top_uri, str) and top_uri.strip():
            uris.append(top_uri.strip())
        pr = data.get("projectResources")
        if isinstance(pr, dict):
            res_list = pr.get("resources")
            if isinstance(res_list, list):
                for item in res_list:
                    if isinstance(item, dict):
                        u = item.get("folderUri") or item.get("uri")
                        if not u and isinstance(item.get("gitFolder"), dict):
                            u = item["gitFolder"].get("folderUri") or item["gitFolder"].get("uri")
                        if isinstance(u, str) and u.strip():
                            uris.append(u.strip())
        for uri in uris:
            base = AntigravityAdapter._uri_basename(uri)
            if base:
                return base
        return ""

    def _resolve_project_config_name(self, api_pid: str) -> str:
        """Read & mtime-cache the real workspace name from ~/.gemini/config/projects/<api_pid>.json."""
        pid = (api_pid or "").strip()
        if not pid or pid.lower() in _NON_PROJECT_IDS or not _SAFE_PID_RE.match(pid):
            return ""
        cfg_path = self._projects_config_dir / f"{pid}.json"
        try:
            st = cfg_path.stat()
        except OSError:
            self._project_cfg_cache.pop(pid, None)
            return ""
        cached = self._project_cfg_cache.get(pid)
        if cached is not None and cached[0] == st.st_mtime:
            return cached[1]
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8", errors="ignore"))
            resolved = self._extract_project_name_from_config(data)
        except Exception:
            # Preserve prior cached project name on transient lock/partial write!
            return cached[1] if cached is not None else ""
        self._project_cfg_cache[pid] = (st.st_mtime, resolved)
        return resolved

    def _log_sync_transition(self, crew: CrewMember, now: float) -> None:
        if not is_debug_logging_enabled():
            return
        key = (crew.zone, crew.activity, crew.tool, crew.progress_pct, crew.consulting_peer_id)
        if self._last_logged_state.get(crew.id) == key:
            return
        self._last_logged_state[crew.id] = key
        try:
            self._sync_log_path.parent.mkdir(parents=True, exist_ok=True)
            if self._sync_log_path.exists() and self._sync_log_path.stat().st_size > 1024 * 1024:
                self._sync_log_path.write_text("", encoding="utf-8")
            rec = {
                "ts": round(now, 2),
                "id": crew.id[:8],
                "name": crew.name,
                "project": crew.project,
                "zone": crew.zone,
                "act": crew.activity,
                "tool": crew.tool,
                "peer": crew.consulting_peer_id[:8] if crew.consulting_peer_id else "",
                "pct": crew.progress_pct,
                "steps": crew.turn_steps,
                "age_s": round(max(0.0, now - crew.updated_at), 1),
            }
            with self._sync_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    @staticmethod
    def _parse_loopback_addr(addr: str) -> Optional[Tuple[str, int]]:
        """Strictly validate a loopback host:port via urlsplit (blocks userinfo/path/SSRF tricks)."""
        import urllib.parse

        a = (addr or "").strip()
        if not a or any(ch in a for ch in ("\r", "\n", "\t", " ", "@", "/", "?", "#")):
            return None
        try:
            u = urllib.parse.urlsplit(f"http://{a}")
            if u.username or u.password or u.path or u.query or u.fragment:
                return None
            host = (u.hostname or "").strip("[]").lower()
            if host not in ("127.0.0.1", "localhost", "::1"):
                return None
            port = int(u.port) if u.port is not None else 80
            if not (1 <= port <= 65535):
                return None
            return ("127.0.0.1" if host == "localhost" else host, port)
        except Exception:
            return None

    @classmethod
    def _is_loopback_addr(cls, addr: str) -> bool:
        return cls._parse_loopback_addr(addr) is not None

    def _fetch_api_titles_bg(self, addr: str, tok: str) -> None:
        """Non-blocking background title sync so slow/closed LS ports NEVER stall poll() or server._lock!"""
        try:
            if self._closed:
                return
            parsed = self._parse_loopback_addr(addr)
            if parsed is None or "\r" in tok or "\n" in tok:
                return
            host, port = parsed
            h_fmt = f"[{host}]" if ":" in host else host
            req = urllib.request.Request(
                f"http://{h_fmt}:{port}/product.v1.ConversationService/ListConversations",
                data=json.dumps({"pageSize": 30, "includeArchived": False}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": tok,
                },
                method="POST",
            )
            with _NO_PROXY_OPENER.open(req, timeout=15.0) as resp:
                payload = json.loads(resp.read(1024 * 1024).decode("utf-8", errors="ignore"))
            if self._closed or not isinstance(payload, dict):
                return
            updates: Dict[str, str] = {}
            proj_updates: Dict[str, str] = {}
            for conv in payload.get("conversations") or ():
                if not isinstance(conv, dict):
                    continue
                cid = str(conv.get("id") or "")
                ann = conv.get("annotations")
                st = conv.get("state")
                meta = conv.get("metadata")
                ann_title = str(ann.get("title") or "").strip() if isinstance(ann, dict) else ""
                sum_title = str(st.get("summary") or "").strip() if isinstance(st, dict) else ""
                clean_sum = sum_title if (sum_title and len(sum_title) <= 72 and not sum_title.lower().startswith("you are ")) else ""
                title = ann_title or clean_sum
                if cid and title:
                    updates[cid] = title
                if cid and isinstance(meta, dict):
                    pid = str(meta.get("projectId") or "").strip()
                    if pid:
                        proj_updates[cid] = pid

            def _atomic_dump(target_p: Path, mapping: Dict[str, str]) -> Optional[float]:
                target_p.parent.mkdir(parents=True, exist_ok=True)
                fd_l, tmp_s = tempfile.mkstemp(dir=str(target_p.parent), prefix=f".{target_p.name}.", suffix=".tmp")
                tp = Path(tmp_s)
                try:
                    with os.fdopen(fd_l, "w", encoding="utf-8") as fh_l:
                        fh_l.write(json.dumps(mapping, indent=2, ensure_ascii=False) + "\n")
                        fh_l.flush()
                        try:
                            os.fsync(fh_l.fileno())
                        except OSError:
                            pass
                    for attempt in range(3):
                        try:
                            os.replace(tp, target_p)
                            tp = None
                            break
                        except PermissionError:
                            if attempt == 2:
                                raise
                            time.sleep(0.03)
                    return target_p.stat().st_mtime
                finally:
                    if tp is not None:
                        try:
                            tp.unlink(missing_ok=True)
                        except OSError:
                            pass

            # Serialize filesystem writes with close() so stopped servers never recreate deleted dirs/files!
            with self._titles_io_lock:
                if self._closed:
                    return
                if not updates and not proj_updates and self._titles_cache_path.exists():
                    return
                changed = False
                proj_changed = False
                snapshot: Dict[str, str] = {}
                proj_snapshot: Dict[str, str] = {}
                with self._titles_lock:
                    if self._closed:
                        return
                    for cid, title in updates.items():
                        if self._session_titles.get(cid) != title:
                            self._session_titles[cid] = title
                            changed = True
                    for cid, pid in proj_updates.items():
                        if self._session_projects.get(cid) != pid:
                            self._session_projects[cid] = pid
                            proj_changed = True
                    snapshot = dict(self._session_titles)
                    proj_snapshot = dict(self._session_projects)
                if changed or not self._titles_cache_path.exists():
                    mt_t = _atomic_dump(self._titles_cache_path, snapshot)
                    if mt_t is not None:
                        with self._titles_lock:
                            self._titles_cache_mtime = mt_t
                if proj_changed or (proj_snapshot and not self._projects_cache_path.exists()):
                    mt_p = _atomic_dump(self._projects_cache_path, proj_snapshot)
                    if mt_p is not None:
                        with self._titles_lock:
                            self._projects_cache_mtime = mt_p
        except Exception:
            pass
        finally:
            with self._titles_lock:
                self._titles_fetching = False

    def _refresh_session_titles(self, now: float, *, allow_bg_fetch: bool = True) -> None:
        """Load real Antigravity sidebar titles from local cache or non-blocking background ConversationService."""
        if self._closed:
            return
        # 1. Reload local title & project caches if modified (commit mtime ONLY after JSON succeeds!)
        try:
            if self._titles_cache_path.exists():
                mt = self._titles_cache_path.stat().st_mtime
                with self._titles_lock:
                    cur_mt = self._titles_cache_mtime
                if mt != cur_mt:
                    raw_txt = self._titles_cache_path.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00")
                    data = json.loads(raw_txt)
                    if isinstance(data, dict):
                        with self._titles_lock:
                            self._session_titles = {str(k): str(v) for k, v in data.items() if v}
                            self._titles_cache_mtime = mt
        except Exception:
            pass
        try:
            if self._projects_cache_path.exists():
                mtp = self._projects_cache_path.stat().st_mtime
                with self._titles_lock:
                    cur_mtp = self._projects_cache_mtime
                if mtp != cur_mtp:
                    raw_p = self._projects_cache_path.read_text(encoding="utf-8-sig").lstrip("\ufeff\x00")
                    datap = json.loads(raw_p)
                    if isinstance(datap, dict):
                        with self._titles_lock:
                            self._session_projects = {str(k): str(v) for k, v in datap.items() if v}
                            self._projects_cache_mtime = mtp
            else:
                with self._titles_lock:
                    if self._projects_cache_mtime != -1.0:
                        self._session_projects = {}
                        self._projects_cache_mtime = -1.0
        except Exception:
            pass

        if not allow_bg_fetch or self._closed:
            return
        # 2. If running with documented LS env vars, refresh asynchronously (NEVER block poll()!)
        addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS")
        tok = os.environ.get("ANTIGRAVITY_CSRF_TOKEN")
        if not addr or not tok:
            return
        mono = time.monotonic()
        with self._titles_lock:
            if self._closed or self._titles_fetching:
                return
            if self._last_api_titles_mono is not None and (mono - self._last_api_titles_mono) < 20.0:
                return
            self._last_api_titles_mono = mono
            self._titles_fetching = True
            th = threading.Thread(
                target=self._fetch_api_titles_bg,
                args=(addr, tok),
                name="idlecrews-titles-bg",
                daemon=True,
            )
            self._titles_thread = th
        try:
            th.start()
        except RuntimeError:
            with self._titles_lock:
                self._titles_fetching = False

    def _next_pulse_id(self) -> str:
        self._pulse_seq += 1
        return f"agy-p-{self._pulse_seq}"

    def _resolve_transcript_path(self, cid: str) -> Optional[Path]:
        """Locate a session's transcript.jsonl across all configured Antigravity product dirs (2.0 / IDE / CLI)."""
        best: Optional[Tuple[float, Path]] = None
        for bdir in self.brain_dirs:
            for cand in (
                bdir / cid / ".system_generated" / "logs" / "transcript.jsonl",
                bdir / cid / "transcript.jsonl",
            ):
                try:
                    mt = cand.stat().st_mtime
                    if best is None or mt > best[0]:
                        best = (mt, cand)
                except OSError:
                    continue
        return best[1] if best is not None else None

    def _query_recent_db_cids(self, app_root: Path, cutoff: float, sub_cutoff: float) -> Optional[Set[str]]:
        """Indexed read-only query against <app_root>/conversation_summaries.db for recent & live-running UUIDs (~1-2ms on 10k+ rows).

        Returns None when the DB is missing, empty, unreadable on cold start, or lacks a UTC ISO `last_modified_time`
        column, signaling `_discover_recent` to fall back cleanly to a full directory scan.
        """
        db_path = app_root / "conversation_summaries.db"
        root_key = str(app_root)
        try:
            db_st = db_path.stat()
        except OSError:
            self._db_recent_sig.pop(root_key, None)
            self._db_recent_cache.pop(root_key, None)
            return None

        wal_path = app_root / "conversation_summaries.db-wal"
        try:
            wal_path.stat()
            wal_exists = True
        except OSError:
            wal_exists = False

        # Only serve a cached DB result when no WAL exists and DB mtime is outside the 2s racy-clean FS window.
        # When WAL exists (live SQLite writes on NTFS/POSIX), run the ~1.3ms indexed query directly on each 5s discovery.
        sig = (db_st.st_mtime_ns, db_st.st_size, int(cutoff // 60), int(sub_cutoff // 30))
        if (
            not wal_exists
            and abs(time.time_ns() - db_st.st_mtime_ns) >= 2_000_000_000
            and self._db_recent_sig.get(root_key) == sig
            and root_key in self._db_recent_cache
        ):
            return self._db_recent_cache[root_key]

        base_uri = db_path.resolve().as_uri()

        def _query_uri(uri: str) -> Optional[Set[str]]:
            conn = sqlite3.connect(uri, uri=True, timeout=0.15)
            try:
                cols = {str(r[1]).lower() for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
                if "conversation_id" not in cols or "last_modified_time" not in cols:
                    return None
                sample = conn.execute(
                    "SELECT MAX(last_modified_time) FROM conversation_summaries "
                    "WHERE last_modified_time IS NOT NULL AND last_modified_time != ''"
                ).fetchone()
                if sample is None or sample[0] is None:
                    return None
                s0 = sample[0]
                if (
                    not isinstance(s0, str)
                    or len(s0) < 20
                    or s0[4] != "-"
                    or s0[7] != "-"
                    or s0[10] not in (" ", "T")
                    or not (s0.endswith("+00:00") or s0.endswith("Z"))
                ):
                    return None

                sep_ch = s0[10]
                fmt = f"%Y-%m-%d{sep_ch}%H:%M:%S"
                cap_iso = datetime.fromtimestamp(max(0.0, cutoff - 600.0), tz=timezone.utc).strftime(fmt)
                sub_iso = datetime.fromtimestamp(max(0.0, sub_cutoff - 120.0), tz=timezone.utc).strftime(fmt)

                has_parent = "parent_conversation_id" in cols and "agent_name" in cols
                cids: Set[str] = set()
                if has_parent:
                    # Query 1: Recent Captains (guaranteed never starved by 1,000+ run_workflow subagents!)
                    for (cid_val,) in conn.execute(
                        "SELECT conversation_id FROM conversation_summaries "
                        "WHERE last_modified_time >= ? "
                        "AND COALESCE(parent_conversation_id, '') = '' "
                        "AND COALESCE(agent_name, '') = '' "
                        "ORDER BY last_modified_time DESC LIMIT 120",
                        (cap_iso,),
                    ).fetchall():
                        s_cid = str(cid_val or "")
                        if UUID_RE.match(s_cid):
                            cids.add(s_cid)
                    # Query 2: Very recent subagents / any active conversation
                    for (cid_val,) in conn.execute(
                        "SELECT conversation_id FROM conversation_summaries "
                        "WHERE last_modified_time >= ? "
                        "ORDER BY last_modified_time DESC LIMIT 250",
                        (sub_iso,),
                    ).fetchall():
                        s_cid = str(cid_val or "")
                        if UUID_RE.match(s_cid):
                            cids.add(s_cid)
                else:
                    for (cid_val,) in conn.execute(
                        "SELECT conversation_id FROM conversation_summaries "
                        "WHERE last_modified_time >= ? "
                        "ORDER BY last_modified_time DESC LIMIT 300",
                        (cap_iso,),
                    ).fetchall():
                        s_cid = str(cid_val or "")
                        if UUID_RE.match(s_cid):
                            cids.add(s_cid)

                # Query 3: Active running sessions whose last_modified_time is still the zero-timestamp '0001-01-01...'
                # NOTE: Must compare against '0002-01-01' (NOT '0002') so SQLite DATETIME/NUMERIC affinity keeps TEXT comparison!
                if "not_fully_idle" in cols and "status" in cols:
                    q3 = (
                        "SELECT conversation_id FROM conversation_summaries "
                        "WHERE last_modified_time < '0002-01-01' "
                        "AND (not_fully_idle != 0 OR COALESCE(status, '') != 'CASCADE_RUN_STATUS_IDLE') "
                        "LIMIT 64"
                    )
                else:
                    q3 = (
                        "SELECT conversation_id FROM conversation_summaries "
                        "WHERE last_modified_time < '0002-01-01' LIMIT 64"
                    )
                for (cid_val,) in conn.execute(q3).fetchall():
                    s_cid = str(cid_val or "")
                    if UUID_RE.match(s_cid):
                        cids.add(s_cid)
                return cids
            finally:
                try:
                    conn.close()
                except Exception:
                    pass

        try:
            try:
                res = _query_uri(f"{base_uri}?mode=ro")
            except sqlite3.OperationalError:
                if not wal_exists:
                    res = _query_uri(f"{base_uri}?mode=ro&immutable=1")
                else:
                    raise
        except sqlite3.OperationalError:
            # Fail-open to warm cache on transient WAL/checkpoint lock instead of triggering a 1.6s full-scan storm!
            if root_key in self._db_recent_cache:
                return self._db_recent_cache[root_key]
            return None
        except Exception:
            return None

        if res is not None:
            self._db_recent_sig[root_key] = sig
            self._db_recent_cache[root_key] = res
        else:
            self._db_recent_sig.pop(root_key, None)
            self._db_recent_cache.pop(root_key, None)
        return res

    def _discover_recent(self, now: float, use_mono: bool = True) -> List[Tuple[str, Path, float, int]]:
        existing_dirs = [d for d in self.brain_dirs if d.exists()]
        if not existing_dirs:
            self._brain_dir_index.clear()
            return []

        mono = time.monotonic()
        clock_now = mono if use_mono else now
        cache_fresh = (
            (self._last_discover_mono is not None and (mono - self._last_discover_mono) < self._discover_interval)
            if use_mono
            else (self._last_discover_at > 0.0 and 0.0 <= (now - self._last_discover_at) < self._discover_interval)
        )
        if cache_fresh:
            fast: List[Tuple[str, Path, float, int]] = []
            for cid, tpath in self._recent_cache:
                try:
                    st = tpath.stat()
                    fast.append((cid, tpath, st.st_mtime, st.st_size))
                except OSError:
                    continue
            return fast

        # Prune expired brand-new folder grace entries (>120s since creation) & removed brain_dirs
        if self._pending_new_dirs:
            self._pending_new_dirs = {
                k: ts for k, ts in self._pending_new_dirs.items() if 0.0 <= (clock_now - ts) <= 120.0
            }
        live_bdir_keys = {str(d) for d in existing_dirs}
        for stale_k in list(self._brain_dir_index.keys()):
            if stale_k not in live_bdir_keys:
                self._brain_dir_index.pop(stale_k, None)

        found_by_id: Dict[str, Tuple[str, Path, float, float, int, bool]] = {}
        cutoff = now - self.lookback_seconds
        sub_cutoff = now - max(self.subagent_retire_seconds + 180.0, 360.0)
        sep = os.sep
        rel_primary = f"{sep}.system_generated{sep}logs{sep}transcript.jsonl"
        rel_fallback = f"{sep}transcript.jsonl"
        hot_ids: Optional[Set[str]] = None

        for bdir in existing_dirs:
            try:
                bdir_str = str(bdir)
                bdir_mtime_ns = os.stat(bdir_str).st_mtime_ns
                cached_idx = self._brain_dir_index.get(bdir_str)
                # Git-style racy-clean guard: always rescan small dirs (<=128, <0.2ms), mtime changes,
                # or when prior scan fell within 2s of bdir_mtime_ns (same coarse NTFS/ext4/HFS+ tick).
                need_dir_scan = (
                    cached_idx is None
                    or len(cached_idx[2]) <= 128
                    or cached_idx[0] != bdir_mtime_ns
                    or abs(cached_idx[1] - cached_idx[0]) < 2_000_000_000
                )
                if need_dir_scan:
                    scan_wall_ns = time.time_ns()
                    cur_names: Set[str] = set()
                    with os.scandir(bdir_str) as entries:
                        for entry in entries:
                            if entry.is_dir() and UUID_RE.match(entry.name):
                                cur_names.add(entry.name)
                    if cached_idx is not None:
                        new_names = cur_names - cached_idx[2]
                        if new_names:
                            for ncid in new_names:
                                self._pending_new_dirs[ncid] = clock_now
                            if hot_ids is not None:
                                hot_ids.update(new_names)
                            if len(self._pending_new_dirs) > 256:
                                oldest_p = sorted(self._pending_new_dirs.items(), key=lambda kv: kv[1])[
                                    : len(self._pending_new_dirs) - 256
                                ]
                                for pk, _ in oldest_p:
                                    self._pending_new_dirs.pop(pk, None)
                    self._brain_dir_index[bdir_str] = (bdir_mtime_ns, scan_wall_ns, cur_names)
                else:
                    cur_names = cached_idx[2]

                # For large brain directories (>128 folders), use SQLite index + new-folder diff (~2ms vs ~1,600ms!)
                # Do NOT intersect with cur_names so a coarse-tick stale dir listing can NEVER mask a valid DB/hot UUID.
                cand_cids: Set[str] = cur_names
                if len(cur_names) > 128:
                    db_cids = self._query_recent_db_cids(bdir.parent, cutoff, sub_cutoff)
                    if db_cids is not None:
                        if hot_ids is None:
                            hot_ids = (
                                {c0 for c0, _ in self._recent_cache}
                                | set(self._tracks.keys())
                                | set(self._child_meta.keys())
                                | set(self._pending_new_dirs.keys())
                            )
                        cand_cids = db_cids | hot_ids

                for cid in cand_cids:
                    base_dir = f"{bdir_str}{sep}{cid}"
                    tpath_str = base_dir + rel_primary
                    try:
                        st = os.stat(tpath_str)
                    except OSError:
                        # Fallback for CLI / IDE layouts that place transcript.jsonl directly inside session dir
                        tpath_str = base_dir + rel_fallback
                        try:
                            st = os.stat(tpath_str)
                        except OSError:
                            continue
                    tr = self._tracks.get(cid)
                    is_live_active = tr is not None and (
                        tr.zone in ("working", "briefing")
                        or bool(tr.active_subagents)
                        or bool(tr.active_bg_tasks)
                        or tr.consulting_peer_id is not None
                        or tr.answering_peer_id is not None
                    )
                    keep_track = is_live_active or (tr is not None and tr.updated_at >= cutoff)
                    clamped_mt = min(st.st_mtime, now)
                    if clamped_mt >= cutoff or keep_track:
                        eff_mtime = max(clamped_mt, tr.updated_at if tr else 0.0)
                        prev = found_by_id.get(cid)
                        if prev is None or eff_mtime > prev[3]:
                            found_by_id[cid] = (cid, Path(tpath_str), st.st_mtime, eff_mtime, st.st_size, is_live_active)
            except OSError:
                continue

        # Prioritize active/working sessions ahead of idle ones so busy crews are NEVER evicted by ready sessions!
        found = sorted(found_by_id.values(), key=lambda item: (item[5], item[3]), reverse=True)
        top = [(cid, tpath, raw_mt, sz) for cid, tpath, raw_mt, _eff_mt, sz, _ in found[: self.max_sessions]]
        self._recent_cache = [(cid, tpath) for cid, tpath, _, _ in top]
        self._last_discover_at = now
        self._last_discover_mono = time.monotonic()
        return top

    def _vote_project_from_text(self, track: _SessionTrack, text: str) -> None:
        if not text or sum(track.project_votes.values()) >= 120:
            return
        for m in PROJ_PATH_RE.finditer(text):
            raw_proj = m.group(1)
            # Only inspect the subpath of THIS matched path (stop at whitespace/quote/delimiter so later paths don't bleed!)
            tail_raw = text[m.end() : m.end() + 80]
            tail = re.split(r'[\s"\'<>|`)\]]', tail_raw, maxsplit=1)[0]
            if _SHARED_TOOL_SUBPATH_RE.search(tail):
                continue
            proj = raw_proj.strip().rstrip(".,;:)]}")
            if not proj or len(proj) > 40 or "  " in proj:
                continue
            low = proj.lower()
            if low in _IGNORED_PROJ_NAMES or _CODE_EXT_RE.search(proj):
                continue
            track.project_votes[proj] += 2

    def _parse_update_steps(self, track: _SessionTrack, steps_arg: object) -> None:
        try:
            steps_list = json.loads(steps_arg) if isinstance(steps_arg, str) else steps_arg
            if not isinstance(steps_list, list) or not steps_list:
                return
            total = len(steps_list)
            done = sum(1 for s in steps_list if isinstance(s, dict) and s.get("status") in ("done", "skipped"))
            track.progress_done = done
            track.progress_total = total
            track.progress_pct = round(done / total, 3)
        except Exception:
            pass

    @staticmethod
    def _is_raw_tool_meta_prefix(prefix: str) -> bool:
        return (
            "Command output:" not in prefix
            and "Showing lines " not in prefix
            and "The tool's output was truncated" not in prefix
        )

    @staticmethod
    def _reset_ephemeral_turn_state(track: _SessionTrack) -> None:
        track.pending_turn_tools.clear()
        track.pending_subagent_queue.clear()
        track.pending_cross_reads.clear()
        track.pending_peer_messages.clear()
        track.pending_peer_replies.clear()
        track.rejected_peer_sends.clear()
        track.active_subagents.clear()
        track.active_bg_tasks.clear()
        track.awaiting_peers.clear()
        track.recent_incoming_senders.clear()
        track.recent_sent_peers.clear()
        track.last_replied_peer_ts.clear()
        track.consulting_peer_id = None
        track.consulting_since = 0.0
        track.answering_peer_id = None
        track.answering_since = 0.0
        track.speculative_wake_from = None
        track.ignore_next_daemon_bg = 0
        track.turn_text_finished = False

    def _rollback_failed_peer_send(
        self,
        track: _SessionTrack,
        recipient: str,
        is_reply: bool,
        sent_ts: float,
        now: float,
        prev_inc_ts: Optional[float] = None,
    ) -> None:
        """Cancel fake peer consultation/reply state when Antigravity rejects send_message."""
        still_has_other_send = any(
            item[1] == "send_message" and item[2] == recipient and item[3] == is_reply
            for item in track.pending_turn_tools
        )
        if is_reply:
            removed_one = False
            kept_rep: List[Tuple[str, float, bool]] = []
            for item in track.pending_peer_replies:
                if not removed_one and item[0] == recipient and abs(item[1] - sent_ts) <= 1.0:
                    removed_one = True
                    continue
                kept_rep.append(item)
            track.pending_peer_replies = kept_rep
            has_remaining_rep = still_has_other_send or any(
                item[0] == recipient and abs(item[1] - sent_ts) <= 1.0 for item in kept_rep
            )
            if not has_remaining_rep:
                if abs(track.last_replied_peer_ts.get(recipient, -9999.0) - sent_ts) <= 1.0:
                    track.last_replied_peer_ts.pop(recipient, None)
                if prev_inc_ts is not None:
                    track.recent_incoming_senders[recipient] = prev_inc_ts
                track.rejected_peer_sends.append((recipient, sent_ts, True))
        else:
            removed_one = False
            kept_msg: List[Tuple[str, float, bool]] = []
            for item in track.pending_peer_messages:
                if not removed_one and item[0] == recipient and abs(item[1] - sent_ts) <= 1.0:
                    removed_one = True
                    continue
                kept_msg.append(item)
            track.pending_peer_messages = kept_msg
            has_remaining_msg = still_has_other_send or any(
                item[0] == recipient and abs(item[1] - sent_ts) <= 1.0 for item in kept_msg
            )
            if not has_remaining_msg:
                if abs(track.awaiting_peers.get(recipient, -9999.0) - sent_ts) <= 1.0:
                    track.awaiting_peers.pop(recipient, None)
                if abs(track.recent_sent_peers.get(recipient, -9999.0) - sent_ts) <= 1.0:
                    track.recent_sent_peers.pop(recipient, None)
                if track.consulting_peer_id == recipient:
                    if track.awaiting_peers:
                        next_peer, next_ts = max(track.awaiting_peers.items(), key=lambda kv: kv[1])
                        track.consulting_peer_id = next_peer
                        track.consulting_since = next_ts
                    else:
                        track.consulting_peer_id = None
                        track.consulting_since = 0.0
                track.rejected_peer_sends.append((recipient, sent_ts, False))

        if track.tool == "send_message" and not track.consulting_peer_id and not track.awaiting_peers:
            track.zone = "working"
            track.activity = "thinking"
            track.last_tool_activity = "thinking"
            track.raw_detail = "Message blocked · rethinking"
            track.last_tool_at = now

    def _parse_line(
        self,
        track: _SessionTrack,
        raw: str,
        now: float,
        emit_pulses: bool,
        pulses_out: List[CommPulse],
    ) -> None:
        clean_raw = raw.lstrip("\ufeff\x00").strip()
        if not clean_raw:
            return
        try:
            ev = json.loads(clean_raw)
        except (json.JSONDecodeError, ValueError, RecursionError):
            return
        if not isinstance(ev, dict):
            return

        ev_type = str(ev.get("type") or "")
        # Any real transcript event supersedes an earlier speculative wake-up from a peer
        if ev_type in ("USER_INPUT", "PLANNER_RESPONSE", "SYSTEM_MESSAGE", "GENERIC", "ERROR_MESSAGE"):
            track.speculative_wake_from = None
        content = str(ev.get("content") or "")
        raw_tc = ev.get("tool_calls")
        tool_calls = [tc for tc in raw_tc if isinstance(tc, dict)] if isinstance(raw_tc, list) else []
        ev_ts = min(_parse_iso_ts(ev.get("created_at"), now), now)
        # Per-event liveness: prevents Demo->Live / sleep-wake catch-up (>2 min old) from bursting stale pulses
        # while allowing real 25-90s Antigravity LLM thinking turns whose created_at is stamped at turn start!
        is_live_ev = bool(emit_pulses and -5.0 <= (now - ev_ts) <= 120.0)

        self._vote_project_from_text(track, content)

        if ev_type == "USER_INPUT":
            m = USER_REQ_RE.search(content)
            if m:
                req_txt = m.group(1).strip()
                if not track.raw_title:
                    track.raw_title = req_txt
            track.activity = "thinking"
            track.zone = "briefing"
            track.tool = ""
            track.raw_detail = "Receiving order"
            track.turn_steps = 0
            track.turn_started_at = ev_ts
            track.last_user_input_at = ev_ts
            track.turn_text_finished = False
            track.workflow_finished = False
            track.pending_finish_report = False
            track.ignore_next_daemon_bg = 0
            track.pending_turn_tools.clear()
            track.pending_subagent_queue.clear()
            # New direct user prompt ends any previous peer wait/reply context
            track.consulting_peer_id = None
            track.consulting_since = 0.0
            track.awaiting_peers.clear()
            track.recent_incoming_senders.clear()
            track.recent_sent_peers.clear()
            track.answering_peer_id = None
            track.answering_since = 0.0
            # Reset old completed checklist % on a new user turn so 100% never sticks forever!
            if track.progress_pct is not None and track.progress_pct >= 0.99:
                track.progress_pct = None
                track.progress_done = 0
                track.progress_total = 0
            return

        if ev_type == "PLANNER_RESPONSE":
            # Read-only AI token accounting directly from existing transcript fields (0 extra tokens!)
            in_tok = _safe_nonneg_int(ev.get("input_tokens"), 0)
            cache_tok = _safe_nonneg_int(ev.get("cache_read_tokens"), 0)
            out_tok = _safe_nonneg_int(ev.get("output_tokens"), 0)
            if in_tok or cache_tok or out_tok:
                track.context_tokens = in_tok + cache_tok
                track.total_input_tokens += in_tok
                track.total_cache_read_tokens += cache_tok
                track.total_output_tokens += out_tok
            if ev.get("model"):
                track.model = str(ev.get("model"))
            track.ignore_next_daemon_bg = 0
            track.pending_turn_tools.clear()
            track.pending_subagent_queue.clear()

            raw_si = ev.get("step_index")
            base_si = int(raw_si) if isinstance(raw_si, int) and not isinstance(raw_si, bool) else None

            if tool_calls:
                track.turn_steps += 1
                track.zone = "working"
                track.turn_text_finished = False
                track.workflow_finished = False
                track.pending_finish_report = False
                # Check all tool calls in this turn for project paths, update_steps, subagents, cross-reads, AND ALL send_message calls!
                sent_peers_this_turn: List[str] = []
                replied_peers_this_turn: List[str] = []
                seen_cross_reads_this_turn: set[str] = set()
                spawned_this_turn = False
                for idx_tc, tc in enumerate(tool_calls):
                    tname = str(tc.get("name") or "")
                    targs = tc.get("args") or {}
                    exp_si = (base_si + 1 + idx_tc) if base_si is not None else None
                    send_peer_rec: Optional[str] = None
                    send_is_reply = False
                    send_prev_inc_ts: Optional[float] = None
                    if isinstance(targs, dict):
                        for v in targs.values():
                            self._vote_project_from_text(track, str(v))
                    if tname == "update_steps" and isinstance(targs, dict):
                        self._parse_update_steps(track, targs.get("steps"))
                    elif tname == "update_focus" and isinstance(targs, dict):
                        ft = _clean_unquote(targs.get("focus"))
                        if ft:
                            track.focus_title = ft
                    elif tname in ("read_file", "view_file") and isinstance(targs, dict):
                        fpath = _clean_unquote(targs.get("Path") or targs.get("AbsolutePath"))
                        bm = BRAIN_UUID_RE.search(fpath)
                        if bm and bm.group(1).lower() != track.session_id.lower() and "transcript" in fpath.lower():
                            target_cid = bm.group(1).lower()
                            if target_cid not in seen_cross_reads_this_turn:
                                seen_cross_reads_this_turn.add(target_cid)
                                if is_live_ev:
                                    track.pending_cross_reads.append(target_cid)
                    elif tname == "run_workflow":
                        track.last_workflow_at = max(track.last_workflow_at, ev_ts)
                    elif tname == "invoke_subagent" and isinstance(targs, dict):
                        spawned_this_turn = True
                        role_name = _clean_unquote(targs.get("Role")) or "Subagent"
                        type_name = _clean_unquote(targs.get("TypeName")) or "subagent"
                        track.pending_subagent_queue.append((role_name, type_name))
                    elif tname == "swarm" and isinstance(targs, dict):
                        s_act = _clean_unquote(targs.get("action")).lower()
                        if s_act == "add":
                            spawned_this_turn = True
                            wname = _clean_unquote(targs.get("name")) or "Swarm Worker"
                            track.pending_subagent_queue.append((wname, "swarm"))
                    elif tname in ("schedule", "run_command") and isinstance(targs, dict):
                        is_d = str(targs.get("IsDaemon") or "").strip().lower()
                        if is_d == "true":
                            track.ignore_next_daemon_bg += 1
                    elif tname == "manage_task" and isinstance(targs, dict):
                        if _clean_unquote(targs.get("Action")).lower() == "kill":
                            tid = _clean_unquote(targs.get("TaskId"))
                            if tid:
                                track.active_bg_tasks.pop(tid, None)
                    elif tname == "manage_subagents" and isinstance(targs, dict):
                        act_sub = _clean_unquote(targs.get("Action")).lower()
                        if act_sub == "kill_all":
                            track.active_subagents.clear()
                        elif act_sub == "kill":
                            raw_cids = targs.get("ConversationIds")
                            if isinstance(raw_cids, str):
                                try:
                                    raw_cids = json.loads(raw_cids)
                                except Exception:
                                    raw_cids = None
                            if isinstance(raw_cids, list):
                                for ksid in raw_cids:
                                    track.active_subagents.pop(_clean_unquote(ksid), None)
                    elif tname == "send_message" and isinstance(targs, dict):
                        rcp = _clean_unquote(targs.get("Recipient"))
                        if rcp and UUID_RE.match(rcp) and rcp != track.session_id:
                            # Authoritative check: did this peer send US a SYSTEM_MESSAGE, or are we a subagent reporting to our own parent?
                            inc_ts = track.recent_incoming_senders.get(rcp)
                            is_to_own_parent = (
                                (track.is_subagent and track.parent_id == rcp)
                                or (track.session_id in self._child_meta and self._child_meta[track.session_id][0] == rcp)
                            )
                            is_reply = (
                                is_to_own_parent
                                or track.answering_peer_id == rcp
                                or (inc_ts is not None and (ev_ts - inc_ts) <= 600.0)
                            )
                            send_peer_rec = rcp
                            send_is_reply = is_reply
                            send_prev_inc_ts = inc_ts
                            if is_reply:
                                replied_peers_this_turn.append(rcp)
                                track.recent_incoming_senders.pop(rcp, None)
                                track.last_replied_peer_ts[rcp] = ev_ts
                                track.pending_peer_replies.append((rcp, ev_ts, is_live_ev))
                            elif is_live_ev or (now - ev_ts) <= 240.0:
                                sent_peers_this_turn.append(rcp)
                                track.awaiting_peers[rcp] = ev_ts
                                track.pending_peer_messages.append((rcp, ev_ts, is_live_ev))
                    track.pending_turn_tools.append((exp_si, tname, send_peer_rec, send_is_reply, ev_ts, send_prev_inc_ts))

                # Pick primary visual tool (prefer `finish` ONLY for known subagents, skip pure meta-updates)
                is_known_sub = bool(track.is_subagent or track.session_id in self._child_meta)
                primary = tool_calls[-1]
                if is_known_sub and any(tc.get("name") == "finish" for tc in tool_calls):
                    primary = next(tc for tc in reversed(tool_calls) if tc.get("name") == "finish")
                else:
                    for tc in reversed(tool_calls):
                        if tc.get("name") not in ("update_focus", "update_steps"):
                            primary = tc
                            break

                tname = str(primary.get("name") or "")
                targs = primary.get("args") or {}
                track.tool = tname
                act: CrewActivity = TOOL_ACTIVITY_MAP.get(tname, "coding")

                if tname in ("read_file", "view_file") and isinstance(targs, dict):
                    fpath = _clean_unquote(targs.get("Path") or targs.get("AbsolutePath"))
                    if IMAGE_EXT_RE.search(fpath):
                        act = "visual_qa"
                        track.raw_detail = f"Visual QA: {os.path.basename(fpath)}"
                    else:
                        bm = BRAIN_UUID_RE.search(fpath)
                        if bm and bm.group(1).lower() != track.session_id.lower() and "transcript" in fpath.lower():
                            act = "communicating"
                            track.raw_detail = "Consulting another session"
                        else:
                            act = "reading"
                            track.raw_detail = f"Reading {os.path.basename(fpath) or 'docs'}"
                elif tname == "invoke_subagent" and isinstance(targs, dict):
                    type_name = _clean_unquote(targs.get("TypeName")) or "subagent"
                    track.raw_detail = f"Calling {type_name}"
                elif tname == "send_message" and isinstance(targs, dict):
                    track.raw_detail = "Replying to peer" if replied_peers_this_turn else "Consulting peer"
                elif tname == "run_command" and isinstance(targs, dict):
                    cmd_str = _clean_unquote(targs.get("CommandLine"))
                    summ_str = _clean_unquote(targs.get("toolSummary"))
                    combined = f"{summ_str} {cmd_str}"
                    is_inspect = bool(LOCAL_AI_INSPECT_RE.search(summ_str) or LOCAL_AI_INSPECT_RE.search(cmd_str[:160]))
                    is_engine_exec = bool(re.search(r"(8188/prompt|ollama\s+run|11434/api|1234/v1|from\s+faster_whisper|WhisperModel\(|torch\.cuda)", cmd_str, re.IGNORECASE))
                    if LOCAL_AI_CMD_RE.search(combined) and (is_engine_exec or not is_inspect):
                        act = "local_ai"
                        track.raw_detail = summ_str or "Running Local GPU AI"
                    else:
                        track.raw_detail = summ_str or "Running command"
                elif tname in ("generate_image", "edit_image") and isinstance(targs, dict):
                    act = "generating"
                    img_name = _clean_unquote(targs.get("ImageName"))
                    track.raw_detail = f"Generating {img_name}" if img_name else "Generating image"
                elif tname in ("edit_file", "write_file", "write_to_file", "replace_file_content", "multi_replace_file_content") and isinstance(targs, dict):
                    fpath = _clean_unquote(targs.get("Path") or targs.get("TargetFile"))
                    track.raw_detail = f"Editing {os.path.basename(fpath) or 'code'}"
                elif tname == "grep_search" and isinstance(targs, dict):
                    q = _clean_unquote(targs.get("Query") or "")
                    track.raw_detail = f"Grep: {q[:20]}" if q else "Searching codebase"
                elif tname == "schedule" and isinstance(targs, dict):
                    dur_s = _clean_unquote(targs.get("DurationSeconds"))
                    cron_s = _clean_unquote(targs.get("CronExpression"))
                    if cron_s:
                        act = "planning"
                        track.raw_detail = "Setting cron schedule"
                    else:
                        track.raw_detail = f"Waiting ({dur_s}s timer)" if dur_s else "Waiting on timer"
                elif tname == "run_workflow" and isinstance(targs, dict):
                    desc = _clean_unquote(targs.get("Description"))
                    track.raw_detail = f"Workflow: {desc[:20]}" if desc else "Running workflow"
                elif tname == "swarm" and isinstance(targs, dict):
                    s_act = _clean_unquote(targs.get("action")) or "sync"
                    wname = _clean_unquote(targs.get("name"))
                    track.raw_detail = f"Swarm {s_act}: {wname}" if wname else f"Swarm: {s_act}"
                elif tname in ("search_web", "read_url_content", "fetch_url", "web_fetch", "browse_url", "webview_browser"):
                    q = _clean_unquote(targs.get("query") or targs.get("Url") or targs.get("url") or "") if isinstance(targs, dict) else ""
                    track.raw_detail = f"Web: {q[:22]}" if q else ("Browsing web" if tname == "webview_browser" else "Searching web")
                elif tname == "ask_question":
                    track.raw_detail = "Waiting for your choice"
                    track.zone = "ready"
                elif tname == "finish":
                    track.workflow_finished = True
                    if is_live_ev:
                        track.pending_finish_report = True
                    if track.is_subagent or track.session_id in self._child_meta:
                        act = "idle"
                        track.raw_detail = "Reported to captain"
                        track.zone = "ready"
                    else:
                        act = "thinking"
                        track.raw_detail = "Finishing task"
                else:
                    track.raw_detail = f"Using {tname}"

                # Walk over & stand beside peer ONLY for focused 1-to-1 consultations (not 1-to-N broadcasts / parallel subagents!)
                if sent_peers_this_turn:
                    for pid in sent_peers_this_turn:
                        track.recent_sent_peers[pid] = ev_ts
                    track.recent_sent_peers = {
                        pid: ts for pid, ts in track.recent_sent_peers.items()
                        if -5.0 <= (ev_ts - ts) <= 300.0
                    }
                    if len(set(sent_peers_this_turn)) == 1 and not spawned_this_turn and len(track.awaiting_peers) == 1:
                        only_peer = sent_peers_this_turn[0]
                        track.consulting_peer_id = only_peer
                        track.consulting_since = ev_ts
                    else:
                        # Broadcasting to multiple peers (or also spawning subagents) -> stay at OWN station supervising!
                        track.consulting_peer_id = None
                        track.consulting_since = 0.0
                elif tname not in ("send_message", "update_focus", "update_steps"):
                    # Moved on to concrete local work -> leave peer's side and return to own pad
                    track.consulting_peer_id = None
                    track.consulting_since = 0.0

                track.activity = act
                track.last_tool_at = now if is_live_ev else ev_ts
                track.last_tool_activity = act
            else:
                track.tool = ""
                if content.strip():
                    ref_ts = now if is_live_ev else ev_ts
                    # If waiting for peers, active subagents, or background tasks -> STAY 'working' (NEVER fake Done!)
                    active_await = any((ref_ts - ts) <= 240.0 for ts in track.awaiting_peers.values())
                    active_subs = [sid for sid, ts in track.active_subagents.items() if (ref_ts - ts) <= 600.0]
                    active_bgs = [tid for tid, ts in track.active_bg_tasks.items() if (ref_ts - ts) <= 600.0]
                    if track.consulting_peer_id and (ref_ts - track.consulting_since) <= 240.0:
                        track.activity = "communicating"
                        track.zone = "working"
                        track.turn_text_finished = True
                        track.raw_detail = "Waiting for peer reply"
                    elif active_await:
                        track.activity = "communicating"
                        track.zone = "working"
                        track.turn_text_finished = True
                        track.raw_detail = "Waiting for peer replies"
                    elif active_subs:
                        track.activity = "commanding"
                        track.zone = "working"
                        track.turn_text_finished = True
                        track.raw_detail = f"Waiting on {len(active_subs)} subagent(s)"
                    elif active_bgs:
                        track.activity = "terminal"
                        track.zone = "working"
                        track.turn_text_finished = True
                        track.raw_detail = "Waiting for background task"
                    else:
                        track.activity = "idle"
                        track.zone = "ready"
                        track.turn_text_finished = False
                        track.raw_detail = "Finished & ready at hub"
                        track.answering_peer_id = None
                        track.answering_since = 0.0
                        if track.progress_total > 0 and track.progress_done == track.progress_total:
                            track.progress_pct = 1.0
                else:
                    track.activity = "thinking"
                    track.zone = "working"
                    track.raw_detail = "Synthesizing"
            return

        if ev_type == "ERROR_MESSAGE":
            err_txt = str(ev.get("error") or content or "").strip()
            is_retry = ("please continue" in err_txt.lower()) or ("interrupted" in err_txt.lower())
            track.zone = "working"
            track.activity = "waiting"
            track.tool = "error"
            track.turn_text_finished = False
            track.raw_detail = "Stream hiccup · retrying" if is_retry else "Hit error · check chat"
            track.last_tool_at = now if is_live_ev else ev_ts
            track.last_tool_activity = "waiting"
            return

        if ev_type == "GENERIC":
            # Note: real Antigravity GENERIC headers have 156+ chars of doubled Created/Completed timestamps,
            # so check up to 600 chars AND exact pre-match prefixes for tool-output markers!
            is_raw_meta_head = self._is_raw_tool_meta_prefix(content[:600])
            ev_status = str(ev.get("status") or "").strip().upper()
            ev_error = str(ev.get("error") or "").strip()
            err_pos = content.find("Encountered error in step execution:")
            has_meta_step_err = 0 <= err_pos < 600 and self._is_raw_tool_meta_prefix(content[:err_pos])
            is_step_error = (
                bool(ev_error)
                or ev_status in ("ERROR", "FAILED", "STEP_STATUS_ERROR")
                or has_meta_step_err
            )
            if not is_step_error:
                track.tasks_done += 1
            matched_tool_name = ""
            if track.pending_turn_tools:
                gen_si = ev.get("step_index")
                gen_si_int = int(gen_si) if isinstance(gen_si, int) and not isinstance(gen_si, bool) else None
                matched_entry: Optional[Tuple[Optional[int], str, Optional[str], bool, float, Optional[float]]] = None
                # Priority 1: Exact step_index correlation (100% accurate even on out-of-order parallel completion!)
                if gen_si_int is not None:
                    for idx_t, item in enumerate(track.pending_turn_tools):
                        if item[0] == gen_si_int:
                            matched_entry = track.pending_turn_tools.pop(idx_t)
                            break
                # Priority 2: Explicit "Message sent to <uuid>." in raw tool metadata (not inside file/command output!)
                if matched_entry is None and not is_step_error:
                    sent_ok_m = SENT_TO_UUID_RE.search(content)
                    if sent_ok_m and self._is_raw_tool_meta_prefix(content[: sent_ok_m.start()]):
                        ok_uuid = sent_ok_m.group(1).lower()
                        for idx_t, item in enumerate(track.pending_turn_tools):
                            if item[1] == "send_message" and item[2] and item[2].lower() == ok_uuid:
                                matched_entry = track.pending_turn_tools.pop(idx_t)
                                break
                # Priority 3: Specific messaging error hint when step_index absent, else FIFO
                if matched_entry is None:
                    err_blob = f"{ev_error}\n{content[:360]}"
                    if is_step_error and track.pending_turn_tools[0][1] != "send_message" and _PEER_SEND_ERR_HINT_RE.search(err_blob):
                        for idx_t, item in enumerate(track.pending_turn_tools):
                            if item[1] == "send_message":
                                matched_entry = track.pending_turn_tools.pop(idx_t)
                                break
                    if matched_entry is None:
                        matched_entry = track.pending_turn_tools.pop(0)
                matched_tool_name = matched_entry[1]
                if is_step_error and matched_entry[1] == "send_message" and matched_entry[2]:
                    self._rollback_failed_peer_send(
                        track,
                        recipient=matched_entry[2],
                        is_reply=matched_entry[3],
                        sent_ts=matched_entry[4],
                        now=now,
                        prev_inc_ts=matched_entry[5],
                    )
                elif is_step_error and matched_entry[1] in ("invoke_subagent", "swarm") and track.pending_subagent_queue:
                    track.pending_subagent_queue.pop(0)
                elif is_step_error and matched_entry[1] == "finish":
                    track.workflow_finished = False
                    track.pending_finish_report = False
                    if track.zone == "ready":
                        track.zone = "working"
                        track.activity = "thinking"
                        track.raw_detail = "Synthesizing result"
            for bg_m in BG_TASK_START_RE.finditer(content):
                tid = bg_m.group(1)
                prefix = content[: bg_m.start()]
                is_own_task = tid.lower().startswith(track.session_id.lower() + "/")
                if is_own_task and self._is_raw_tool_meta_prefix(prefix):
                    if track.ignore_next_daemon_bg > 0:
                        track.ignore_next_daemon_bg -= 1
                    else:
                        track.active_bg_tasks[tid] = now if is_live_ev else ev_ts
            sub_pos = content.find("Created the following subagent")
            is_sub_created = (
                0 <= sub_pos < 600
                and self._is_raw_tool_meta_prefix(content[:sub_pos])
                and bool(track.pending_subagent_queue)
            )
            has_pending_swarm = (
                is_raw_meta_head
                and (not matched_tool_name or matched_tool_name == "swarm")
                and bool(track.pending_subagent_queue and track.pending_subagent_queue[0][1] == "swarm")
            )
            if is_sub_created or has_pending_swarm:
                sub_matches = list(SUBAGENT_ID_RE.finditer(content))
                if sub_matches:
                    for m in sub_matches:
                        child_id = m.group(1)
                        if child_id == track.session_id:
                            continue
                        role_label, type_name = (
                            track.pending_subagent_queue.pop(0)
                            if track.pending_subagent_queue
                            else ("Subagent", "subagent")
                        )
                        self._child_meta[child_id] = (track.session_id, role_label, type_name, now if is_live_ev else ev_ts)
                        track.active_subagents[child_id] = now if is_live_ev else ev_ts
                        if is_live_ev:
                            # Force immediate next-tick discovery only on LIVE spawns (never trigger a redundant full rescan on cold-start replay!)
                            self._last_discover_at = 0.0
                            self._last_discover_mono = None
                            pulses_out.append(
                                CommPulse(
                                    id=self._next_pulse_id(),
                                    from_id=track.session_id,
                                    to_id=child_id,
                                    kind="spawn",
                                    label=_normalize_subagent_role(type_name),
                                    created_at=now,
                                    ttl=3.8,
                                )
                            )
                elif has_pending_swarm:
                    track.pending_subagent_queue.pop(0)
            done_pos = content.find("Task is complete.")
            is_wf_done_msg = (
                0 <= done_pos < 600
                and self._is_raw_tool_meta_prefix(content[:done_pos])
                and not is_step_error
                and (
                    matched_tool_name == "finish"
                    or (
                        matched_tool_name == ""
                        and "Summarize what you did and do not call any more tools." in content[done_pos : done_pos + 140]
                        and (track.is_subagent or track.session_id in self._child_meta or track.tool == "finish")
                    )
                )
            )
            if is_wf_done_msg:
                track.workflow_finished = True
                if track.is_subagent or track.session_id in self._child_meta:
                    track.zone = "ready"
                    track.activity = "idle"
                    track.raw_detail = "Reported to captain"
                return
            if track.zone == "ready" and track.activity == "waiting":
                # User answered ask_question -> resume working immediately instead of staying stuck in waiting!
                track.zone = "working"
                track.activity = "thinking"
                track.raw_detail = "Synthesizing result"
            elif track.zone != "ready":
                track.zone = "working"
                # Keep concrete tool activity visible briefly (~6.5s) so Local AI / Gen Art / Web halos are clearly visible!
                if not track.consulting_peer_id and (now - track.last_tool_at) > 6.5:
                    track.activity = "thinking"
                    track.raw_detail = "Synthesizing result"
            return

        if ev_type == "SYSTEM_MESSAGE":
            if "all your subagents and background tasks have been stopped" in content.lower():
                stopped_ids = set(track.active_subagents.keys())
                track.active_subagents.clear()
                track.active_bg_tasks.clear()
                # Also retire any child tracks of this captain that were killed mid-turn by the server restart!
                # Absorb whole-second ISO truncation & filesystem mtime skew on live restart notices.
                restart_cutoff = (max(ev_ts, now) if is_live_ev else ev_ts) + 2.0
                for cid_c, ctr in self._tracks.items():
                    if ctr.is_subagent and (ctr.parent_id == track.session_id or cid_c in stopped_ids):
                        if ctr.updated_at <= restart_cutoff:
                            ctr.zone = "ready"
                            ctr.activity = "idle"
                            ctr.raw_detail = "Stopped by restart"
                if track.turn_text_finished and not track.consulting_peer_id and not track.awaiting_peers:
                    track.zone = "ready"
                    track.activity = "idle"
                    track.raw_detail = "Finished & ready at hub"
                    track.turn_text_finished = False
                return
            # Check sender header BEFORE generic BG_TASK_DONE_RE so peer messages mentioning "Task id" never hijack peer replies!
            m = SENDER_RE.search(content)
            sender_id = m.group(1) if m else ""
            bg_done = BG_TASK_DONE_RE.search(content)
            is_bg_msg = bool(bg_done) and (
                not sender_id
                or not UUID_RE.match(sender_id)
                or f"sender={bg_done.group(1)}" in content
            )
            if is_bg_msg and bg_done:
                track.active_bg_tasks.pop(bg_done.group(1), None)
                track.zone = "working"
                track.activity = "thinking"
                track.turn_text_finished = False
                track.workflow_finished = False
                track.pending_finish_report = False
                track.raw_detail = "Got background task result"
                track.turn_started_at = now if is_live_ev else ev_ts
                return
            if sender_id and UUID_RE.match(sender_id) and sender_id != track.session_id:
                was_active_sub = track.active_subagents.pop(sender_id, None) is not None
                await_ts = track.awaiting_peers.get(sender_id)
                recent_sent_ts = track.recent_sent_peers.get(sender_id)
                is_reply_to_us = (
                    track.consulting_peer_id == sender_id
                    or (await_ts is not None and -5.0 <= (ev_ts - await_ts) <= 300.0)
                    or (recent_sent_ts is not None and -5.0 <= (ev_ts - recent_sent_ts) <= 300.0)
                )
                if is_reply_to_us:
                    # Peer replied! Clear wait for this peer and return to OWN island to process!
                    track.awaiting_peers.pop(sender_id, None)
                    track.recent_sent_peers.pop(sender_id, None)
                    if track.consulting_peer_id == sender_id:
                        track.consulting_peer_id = None
                        track.consulting_since = 0.0
                    track.zone = "working"
                    track.activity = "thinking"
                    track.turn_text_finished = False
                    track.workflow_finished = False
                    track.pending_finish_report = False
                    track.raw_detail = "Processing peer reply"
                    track.turn_started_at = now if is_live_ev else ev_ts
                else:
                    # Incoming question from another session (or report from subagent) -> WAKE UP even if ready!
                    is_child = (
                        (sender_id in self._child_meta and self._child_meta[sender_id][0] == track.session_id)
                        or was_active_sub
                        or (sender_id in self._tracks and self._tracks[sender_id].parent_id == track.session_id)
                    )
                    track.zone = "working"
                    track.activity = "thinking"
                    track.turn_text_finished = False
                    track.workflow_finished = False
                    track.pending_finish_report = False
                    track.turn_started_at = now if is_live_ev else ev_ts
                    if is_child:
                        track.raw_detail = "Got subagent report"
                        if is_live_ev:
                            pulses_out.append(
                                CommPulse(
                                    id=self._next_pulse_id(),
                                    from_id=sender_id,
                                    to_id=track.session_id,
                                    kind="report",
                                    label="report",
                                    created_at=now,
                                    ttl=3.6,
                                )
                            )
                    else:
                        # Record incoming asker so our eventual send_message back is ALWAYS recognized as a REPLY
                        # (even if we spawn subagents or end interim turns before replying!)
                        track.recent_incoming_senders[sender_id] = ev_ts
                        track.answering_peer_id = sender_id
                        track.answering_since = now if is_live_ev else ev_ts
                        track.raw_detail = "Replying to peer"
            elif track.zone != "ready":
                track.activity = "thinking"
                track.raw_detail = "Got update"

    def _read_incremental(
        self,
        track: _SessionTrack,
        mtime: float,
        size: int,
        now: float,
        pulses_out: List[CommPulse],
    ) -> None:
        if mtime == track.last_mtime and size == track.last_size:
            return
        if size < track.offset:
            # File truncated/rotated -> reset accumulators cleanly to prevent double-counted tokens & pulse replay!
            track.offset = 0
            track.context_tokens = 0
            track.total_input_tokens = 0
            track.total_output_tokens = 0
            track.total_cache_read_tokens = 0
            track.tasks_done = 0
            self._reset_ephemeral_turn_state(track)
            track.emitted_initial = False
            track.partial_eof_size = -1

        MAX_READ_BYTES = 2 * 1024 * 1024
        emit_pulses = track.emitted_initial
        head_only_bytes = b""
        try:
            with open(track.transcript_path, "rb") as fh:
                # Guard huge 50-500MB transcripts on BOTH cold start AND massive catch-up bursts (Demo->Live, sleep/wake)!
                if track.offset == 0 and size > MAX_READ_BYTES:
                    head = fh.read(32768)
                    head_nl = head.rfind(b"\n")
                    head_only_bytes = head[: head_nl + 1] if head_nl != -1 else b""
                    tail_start = max(32768, size - 512 * 1024)
                    fh.seek(tail_start)
                    tail = fh.read(512 * 1024 + 4096)
                    first_nl = tail.find(b"\n")
                    if first_nl != -1:
                        tail = tail[first_nl + 1 :]
                    chunk = tail
                    new_offset = fh.tell()
                    emit_pulses = False
                elif (size - track.offset) > MAX_READ_BYTES:
                    # Huge incremental backlog (>2MB) -> reset ephemeral queues and jump straight to last 512KB tail!
                    self._reset_ephemeral_turn_state(track)
                    tail_start = max(track.offset, size - 512 * 1024)
                    fh.seek(tail_start)
                    tail = fh.read(512 * 1024 + 4096)
                    first_nl = tail.find(b"\n")
                    if first_nl != -1:
                        tail = tail[first_nl + 1 :]
                    chunk = tail
                    new_offset = fh.tell()
                    emit_pulses = False
                else:
                    fh.seek(track.offset)
                    chunk = fh.read(MAX_READ_BYTES + 4096)
                    new_offset = fh.tell()
        except OSError:
            return

        # Extract ONLY static title & initial project votes from skipped head (NEVER replay stateful turn queues across MBs!)
        if head_only_bytes:
            for hline in head_only_bytes.decode("utf-8", errors="ignore").split("\n"):
                hline = hline.strip()
                if not hline:
                    continue
                try:
                    hev = json.loads(hline.lstrip("\ufeff\x00"))
                except Exception:
                    continue
                if not isinstance(hev, dict):
                    continue
                hcontent = str(hev.get("content") or "")
                self._vote_project_from_text(track, hcontent)
                if not track.raw_title and str(hev.get("type") or "") == "USER_INPUT":
                    hm = USER_REQ_RE.search(hcontent)
                    if hm:
                        track.raw_title = hm.group(1).strip()

        # Mid-write partial JSONL protection: NEVER advance offset past an incomplete trailing line!
        if chunk and not chunk.endswith(b"\n"):
            last_nl = chunk.rfind(b"\n")
            if last_nl == -1:
                mono = time.monotonic()
                if track.partial_eof_size != size or track.partial_eof_mtime != mtime:
                    track.partial_eof_size = size
                    track.partial_eof_mtime = mtime
                    track.partial_eof_seen_mono = mono
                    return
                if (mono - track.partial_eof_seen_mono) < 10.0:
                    return
                # Abandoned crashed partial EOF (>10s unchanged): stop spinning without corrupting track.offset!
                track.last_mtime = mtime
                track.last_size = size
                return
            else:
                new_offset -= (len(chunk) - (last_nl + 1))
                chunk = chunk[: last_nl + 1]
        track.partial_eof_size = -1
        track.offset = max(0, new_offset)

        text = chunk.decode("utf-8", errors="ignore")
        # Split strictly on '\n' (NOT .splitlines()!) so valid JSONL strings containing U+2028/U+2029 are never shattered!
        for line in text.split("\n"):
            line = line.strip()
            if line:
                try:
                    self._parse_line(track, line, now, emit_pulses=emit_pulses, pulses_out=pulses_out)
                except Exception:
                    continue

        eff_mtime = min(mtime, now)
        track.last_mtime = mtime
        track.last_size = size
        if chunk or not track.emitted_initial:
            track.updated_at = max(min(track.updated_at, now), eff_mtime)
        if track.turn_started_at == 0.0:
            track.turn_started_at = eff_mtime
        track.emitted_initial = True

    def poll(self, now: Optional[float] = None) -> Tuple[List[CrewMember], List[CommPulse]]:
        custom_now = now is not None
        now = now if custom_now else time.time()
        self._refresh_session_titles(now)
        recent = self._discover_recent(now, use_mono=not custom_now)
        pulses: List[CommPulse] = []
        active_ids = set()

        for cid, tpath, mtime, size in recent:
            active_ids.add(cid)
            track = self._tracks.get(cid)
            if track is None:
                track = _SessionTrack(
                    session_id=cid,
                    transcript_path=tpath,
                    color_index=_stable_color(cid),
                )
                self._tracks[cid] = track
            self._read_incremental(track, mtime, size, now, pulses)

        # Link discovered subagents to their parent crew & eagerly load brand-new/active subagent transcripts (prune stale/crashed _child_meta!)
        for cid, meta in list(self._child_meta.items()):
            parent_id, role_label, type_name = meta[0], meta[1], meta[2]
            spawned_at = meta[3] if len(meta) > 3 else now
            if parent_id not in active_ids:
                tr_old = self._tracks.get(cid)
                if tr_old is None or (now - tr_old.updated_at) > self.lookback_seconds:
                    self._child_meta.pop(cid, None)
                continue
            if cid not in active_ids:
                p_tr = self._tracks.get(parent_id)
                is_active_sub = bool(p_tr and cid in p_tr.active_subagents)
                st_tr = self._tracks.get(cid)
                if st_tr is not None and not is_active_sub and st_tr.zone == "ready" and (now - st_tr.updated_at) > max(self.subagent_retire_seconds + 30.0, 60.0):
                    # Already retired historical child -> stop statting every tick!
                    continue
                cand = st_tr.transcript_path if st_tr is not None else self._resolve_transcript_path(cid)
                if cand is not None:
                    try:
                        st = cand.stat()
                        age_c = max(0.0, now - min(st.st_mtime, now))
                        max_child_age = 300.0 if is_active_sub else max(self.subagent_retire_seconds + 30.0, 60.0)
                        if age_c <= max_child_age:
                            if st_tr is None:
                                st_tr = _SessionTrack(session_id=cid, transcript_path=cand, color_index=_stable_color(cid))
                                self._tracks[cid] = st_tr
                            self._read_incremental(st_tr, st.st_mtime, st.st_size, now, pulses)
                            active_ids.add(cid)
                        elif not is_active_sub and age_c > self.lookback_seconds:
                            self._child_meta.pop(cid, None)
                    except OSError:
                        if not is_active_sub and ((now - spawned_at) > 120.0 or (now - spawned_at) < -5.0):
                            self._child_meta.pop(cid, None)
                elif not is_active_sub and ((now - spawned_at) > 120.0 or (now - spawned_at) < -5.0):
                    self._child_meta.pop(cid, None)

        # Read-only live local Antigravity metadata BEFORE subagent/peer resolution so parent_conversation_id & live titles
        # link accurately even on cold start of multi-MB parents (0 hooks, 0 API tokens required!).
        live_ann_titles: Dict[str, str] = {}
        live_db_meta: Dict[str, Tuple[str, str, str, str, str, str]] = {}
        cids_by_root: Dict[Path, List[str]] = {}
        for cid in list(active_ids):
            tr_r = self._tracks[cid]
            app_root = self._app_root_from_transcript(tr_r.transcript_path)
            if app_root is not None:
                cids_by_root.setdefault(app_root, []).append(cid)
                if tr_r.parent_id and tr_r.parent_id not in active_ids:
                    cids_by_root[app_root].append(tr_r.parent_id)
                ann_t = self._read_annotation_title(app_root, cid)
                if ann_t:
                    live_ann_titles[cid] = ann_t
        for app_root, root_cids in cids_by_root.items():
            db_rows = self._read_local_summaries_db(app_root, root_cids)
            if db_rows:
                live_db_meta.update(db_rows)
        # Hydrate authoritative parent_conversation_id / agent_name from SQLite for cold-started & run_workflow subagents
        for r_cid, (_rt, _rp, _rpid, _rws, r_parent, r_agent) in live_db_meta.items():
            if r_parent and r_parent != r_cid and r_cid not in self._child_meta:
                lbl = r_agent or "Subagent"
                self._child_meta[r_cid] = (r_parent, lbl, lbl, now)

        # Second pass: `run_workflow` child agents populate `agent_name` with empty `parent_conversation_id`.
        # Resolve their parent dynamically from ACTIVE captains ONLY (never stale 2h _tracks, never sticky wrong guess!),
        # ranking active `run_workflow` captains highest so concurrent projects/rooms attach accurately!
        workflow_subs = [
            (r_cid, _rpid, _rws, r_agent)
            for r_cid, (_rt, _rp, _rpid, _rws, r_parent, r_agent) in live_db_meta.items()
            if (not r_parent) and r_agent and (r_cid not in self._child_meta)
        ]
        workflow_parent_map: Dict[str, Tuple[str, str]] = {}
        if workflow_subs:
            with self._titles_lock:
                hyd_proj_map = dict(self._session_projects)
            sub_cid_set = set(self._child_meta.keys()) | {r_cid for r_cid, _, _, _ in workflow_subs}
            caps_by_pid: Dict[str, List[Tuple[Tuple[bool, bool, float, bool, float], str]]] = {}
            caps_by_ws: Dict[str, List[Tuple[Tuple[bool, bool, float, bool, float], str]]] = {}
            active_wf_caps: List[Tuple[Tuple[bool, bool, float, bool, float], str]] = []
            for cap_cid in active_ids:
                cap_tr = self._tracks.get(cap_cid)
                if cap_tr is None or cap_cid in sub_cid_set or cap_tr.is_subagent:
                    continue
                cap_db = live_db_meta.get(cap_cid)
                cap_pid = (cap_db[2] if cap_db and cap_db[2] else "") or hyd_proj_map.get(cap_cid, "")
                cap_ws = (cap_db[3] if cap_db and cap_db[3] else "").lower()
                is_cur_wf = cap_tr.tool == "run_workflow"
                has_wf = bool(
                    is_cur_wf
                    or (cap_tr.last_workflow_at > 0.0 and -5.0 <= (now - cap_tr.last_workflow_at) <= 600.0)
                )
                wf_ts = cap_tr.last_workflow_at if has_wf else 0.0
                rank_key = (is_cur_wf, has_wf, wf_ts, cap_tr.zone in ("working", "briefing"), cap_tr.updated_at)
                if cap_pid and cap_pid.lower() not in _NON_PROJECT_IDS:
                    caps_by_pid.setdefault(cap_pid, []).append((rank_key, cap_cid))
                if cap_ws:
                    caps_by_ws.setdefault(cap_ws, []).append((rank_key, cap_cid))
                if has_wf:
                    active_wf_caps.append((rank_key, cap_cid))
            for bucket in (caps_by_pid, caps_by_ws):
                for k_b in bucket:
                    bucket[k_b].sort(key=lambda item: item[0], reverse=True)
            active_wf_caps.sort(key=lambda item: item[0], reverse=True)
            for r_cid, r_pid, r_ws, r_agent in workflow_subs:
                best_parent = ""
                if r_pid and r_pid.lower() not in _NON_PROJECT_IDS and r_pid in caps_by_pid:
                    best_parent = caps_by_pid[r_pid][0][1]
                elif r_ws and r_ws.lower() in caps_by_ws:
                    best_parent = caps_by_ws[r_ws.lower()][0][1]
                elif active_wf_caps:
                    best_parent = active_wf_caps[0][1]
                if best_parent and best_parent != r_cid:
                    workflow_parent_map[r_cid] = (best_parent, r_agent)
                tr_wf = self._tracks.get(r_cid)
                if tr_wf is not None:
                    tr_wf.is_subagent = True
                    tr_wf.role = _normalize_subagent_role(r_agent)
                    if not tr_wf.raw_title or len(tr_wf.raw_title) > 36:
                        tr_wf.raw_title = r_agent

        for cid, track in self._tracks.items():
            eff_parent: Optional[str] = None
            if cid in self._child_meta:
                meta = self._child_meta[cid]
                parent_id, role_label, type_name = meta[0], meta[1], meta[2]
                eff_parent = parent_id
                track.parent_id = parent_id
                track.is_subagent = True
                track.role = _normalize_subagent_role(type_name)
                if not track.raw_title:
                    track.raw_title = role_label
            elif cid in workflow_parent_map:
                parent_id, r_agent = workflow_parent_map[cid]
                eff_parent = parent_id
                track.parent_id = parent_id
                track.is_subagent = True
                track.role = _normalize_subagent_role(r_agent)

            if track.is_subagent:
                if eff_parent:
                    # A subagent sending its final report to its own parent is NEVER a 240s peer-consultation wait!
                    if track.consulting_peer_id == eff_parent:
                        track.consulting_peer_id = None
                        track.consulting_since = 0.0
                    track.awaiting_peers.pop(eff_parent, None)
                    parent_tr = self._tracks.get(eff_parent)
                    if parent_tr is not None:
                        if parent_tr.answering_peer_id == cid:
                            parent_tr.answering_peer_id = None
                            parent_tr.answering_since = 0.0
                        parent_tr.recent_incoming_senders.pop(cid, None)
                # Mark ready when subagent completed via `finish` / "Task is complete." (only while still un-rewoken)
                # OR explicitly sent send_message report to its parent (NEVER on read_file!)
                if track.zone == "working" and (
                    (track.workflow_finished and track.activity in ("idle", "thinking"))
                    or (
                        eff_parent
                        and track.tool == "send_message"
                        and eff_parent in track.last_replied_peer_ts
                        and track.activity == "communicating"
                        and not track.consulting_peer_id
                        and not track.awaiting_peers
                    )
                ):
                    track.zone = "ready"
                    track.activity = "idle"
                    track.raw_detail = "Reported to captain"
                if track.pending_finish_report and track.workflow_finished:
                    track.pending_finish_report = False
                    if eff_parent:
                        pulses.append(
                            CommPulse(
                                id=self._next_pulse_id(),
                                from_id=cid,
                                to_id=eff_parent,
                                kind="report",
                                label="report",
                                created_at=now,
                                ttl=3.6,
                            )
                        )

        # Prune long-dead tracks (> 2h old and not active) so RAM never grows unboundedly
        stale_tracks = [
            cid for cid, tr in self._tracks.items()
            if cid not in active_ids and (now - tr.updated_at) > 7200.0
        ]
        for cid in stale_tracks:
            evicted = self._tracks.pop(cid, None)
            self._last_logged_state.pop(cid, None)
            if evicted is not None:
                ev_root = self._app_root_from_transcript(evicted.transcript_path)
                if ev_root is not None:
                    self._ann_title_cache.pop(str(ev_root / "annotations" / f"{cid}.pbtxt"), None)

        # Ensure any peer target of a live send_message is loaded on stage even if it was quiet > lookback_seconds!
        def _ensure_peer_loaded(peer_id: str) -> Optional[_SessionTrack]:
            if peer_id in self._tracks:
                pt = self._tracks[peer_id]
                try:
                    st = pt.transcript_path.stat()
                    self._read_incremental(pt, st.st_mtime, st.st_size, now, pulses)
                except OSError:
                    pass
                active_ids.add(peer_id)
                if all(c0 != peer_id for c0, _ in self._recent_cache):
                    self._recent_cache.append((peer_id, pt.transcript_path))
                return pt
            cand = self._resolve_transcript_path(peer_id)
            if cand is not None:
                try:
                    st = cand.stat()
                    pt = _SessionTrack(session_id=peer_id, transcript_path=cand, color_index=_stable_color(peer_id))
                    self._tracks[peer_id] = pt
                    self._read_incremental(pt, st.st_mtime, st.st_size, now, pulses)
                    active_ids.add(peer_id)
                    if all(c0 != peer_id for c0, _ in self._recent_cache):
                        self._recent_cache.append((peer_id, cand))
                    return pt
                except OSError:
                    return None
            return None

        # Cross-track sync for send_message consultations & replies sorted globally by ev_ts (eliminates set-order zombie bugs!)
        # Roll back any cross-tick speculative wake-ups caused by rejected send_message calls
        for cid in list(active_ids):
            tr_rej = self._tracks[cid]
            while tr_rej.rejected_peer_sends:
                rej_peer, _rej_ts, was_rep = tr_rej.rejected_peer_sends.pop(0)
                tgt = self._tracks.get(rej_peer)
                if tgt is None:
                    continue
                if not was_rep:
                    tgt.recent_incoming_senders.pop(cid, None)
                    if tgt.answering_peer_id == cid:
                        tgt.answering_peer_id = None
                        tgt.answering_since = 0.0
                if tgt.speculative_wake_from == cid:
                    tgt.speculative_wake_from = None
                    tgt.zone = "ready"
                    tgt.activity = "idle"
                    tgt.turn_text_finished = False
                    tgt.raw_detail = tgt.speculative_wake_prev_detail or "Finished & ready at hub"
                    if tgt.speculative_wake_prev_updated_at > 0.0:
                        tgt.updated_at = tgt.speculative_wake_prev_updated_at

        peer_events: List[Tuple[float, int, str, str, bool]] = []
        for cid in list(active_ids):
            track = self._tracks[cid]
            while track.pending_peer_messages:
                recipient, ev_ts, was_live = track.pending_peer_messages.pop(0)
                peer_events.append((ev_ts, 0, cid, recipient, was_live))
            while track.pending_peer_replies:
                recipient, ev_ts, was_live = track.pending_peer_replies.pop(0)
                peer_events.append((ev_ts, 1, cid, recipient, was_live))
        peer_events.sort(key=lambda item: (item[0], item[1]))

        replied_pairs: Dict[Tuple[str, str], float] = {}
        for ev_ts, kind_ord, cid, recipient, was_live in peer_events:
            # Track BOTH explicit replies (kind_ord==1) and same-tick reverse send_message (kind_ord==0)
            # so an already-replied peer whose own turn already finished NEVER gets clobbered into zombie working!
            replied_pairs[(cid, recipient)] = max(replied_pairs.get((cid, recipient), -1.0), ev_ts)

        for ev_ts, kind_ord, cid, recipient, was_live in peer_events:
            track = self._tracks.get(cid)
            if track is None:
                continue
            if kind_ord == 0:
                # Guard: NEVER resurrect stale historical sessions/subagents from cold-start replay!
                if not was_live and (now - ev_ts) > 240.0:
                    continue
                target = _ensure_peer_loaded(recipient)
                if target is None:
                    continue
                if recipient in self._child_meta:
                    meta_r = self._child_meta[recipient]
                    p_id, r_lbl, t_name = meta_r[0], meta_r[1], meta_r[2]
                    target.parent_id = p_id
                    target.is_subagent = True
                    target.role = _normalize_subagent_role(t_name)
                    if not target.raw_title:
                        target.raw_title = r_lbl
                # If captain messaged its OWN subagent -> wake subagent on outer ring without pulling captain off island!
                if target.is_subagent and target.parent_id == cid:
                    track.consulting_peer_id = None
                    track.consulting_since = 0.0
                    track.recent_sent_peers.pop(recipient, None)
                    if was_live and target.last_replied_peer_ts.get(cid, -1.0) < ev_ts:
                        target.zone = "working"
                        target.activity = "thinking"
                        target.workflow_finished = False
                        target.pending_finish_report = False
                        target.raw_detail = "Working for captain"
                        target.updated_at = now
                        target.turn_started_at = now
                    continue
                # Causality guard: target can only be awaiting us if target asked BEFORE (or at) our ev_ts!
                # Prevents same-tick ask (t=10) from mis-matching a future reply (t=12) already parsed into target.awaiting_peers!
                t_wait_ts = target.awaiting_peers.get(cid)
                if t_wait_ts is None and target.consulting_peer_id == cid:
                    t_wait_ts = target.consulting_since
                target_awaiting_us = (t_wait_ts is not None) and (t_wait_ts <= ev_ts)
                if target_awaiting_us:
                    track.consulting_peer_id = None
                    track.consulting_since = 0.0
                    track.awaiting_peers.pop(recipient, None)
                    track.answering_peer_id = None
                    target.awaiting_peers.pop(cid, None)
                    if target.consulting_peer_id == cid:
                        target.consulting_peer_id = None
                        target.consulting_since = 0.0
                    if was_live:
                        if target.zone == "ready":
                            target.speculative_wake_from = cid
                            target.speculative_wake_prev_detail = target.raw_detail
                            target.speculative_wake_prev_updated_at = target.updated_at
                        target.zone = "working"
                        target.activity = "thinking"
                        target.turn_text_finished = False
                        target.raw_detail = "Processing peer reply"
                        target.updated_at = now
                        target.turn_started_at = now
                        pulses.append(
                            CommPulse(
                                id=self._next_pulse_id(),
                                from_id=cid,
                                to_id=recipient,
                                kind="reply_live",
                                label="reply",
                                created_at=now,
                                ttl=4.0,
                            )
                        )
                elif was_live:
                    pulses.append(
                        CommPulse(
                            id=self._next_pulse_id(),
                            from_id=cid,
                            to_id=recipient,
                            kind="ping",
                            label="call",
                            created_at=now,
                            ttl=2.4,
                        )
                    )
                    # If target ALREADY replied in the exact same poll tick (ts >= ev_ts), DO NOT overwrite it back into working!
                    already_replied = (
                        replied_pairs.get((recipient, cid), -1.0) >= ev_ts
                        or target.last_replied_peer_ts.get(cid, -1.0) >= ev_ts
                    )
                    if not already_replied:
                        target.recent_incoming_senders[cid] = now
                        if target.zone == "ready":
                            target.speculative_wake_from = cid
                            target.speculative_wake_prev_detail = target.raw_detail
                            target.speculative_wake_prev_updated_at = target.updated_at
                            target.answering_peer_id = cid
                            target.answering_since = now
                            target.zone = "working"
                            target.activity = "thinking"
                            target.turn_text_finished = False
                            target.raw_detail = "Replying to peer"
                            target.updated_at = now
                            target.turn_started_at = now
            else:
                track.answering_peer_id = None
                track.answering_since = 0.0
                if not was_live and (now - ev_ts) > 240.0:
                    continue
                target = _ensure_peer_loaded(recipient)
                if target is None:
                    continue
                target_awaiting_us = (
                    target.consulting_peer_id == cid
                    or cid in target.awaiting_peers
                )
                if target_awaiting_us:
                    target.awaiting_peers.pop(cid, None)
                    if target.consulting_peer_id == cid:
                        target.consulting_peer_id = None
                        target.consulting_since = 0.0
                    if was_live:
                        if target.zone == "ready":
                            target.speculative_wake_from = cid
                            target.speculative_wake_prev_detail = target.raw_detail
                            target.speculative_wake_prev_updated_at = target.updated_at
                        target.zone = "working"
                        target.activity = "thinking"
                        target.turn_text_finished = False
                        target.raw_detail = "Processing peer reply"
                        target.updated_at = now
                        target.turn_started_at = now
                if was_live:
                    pulses.append(
                        CommPulse(
                            id=self._next_pulse_id(),
                            from_id=cid,
                            to_id=recipient,
                            kind="reply_live",
                            label="reply",
                            created_at=now,
                            ttl=4.0,
                        )
                    )

        # Convert pending cross-session transcript reads into live peer vs offline Archive Totem walks!
        active_ids_low = {aid.lower(): aid for aid in active_ids}
        for cid in list(active_ids):
            track = self._tracks[cid]
            while track.pending_cross_reads:
                tgt = track.pending_cross_reads.pop(0)
                matched_live = active_ids_low.get(tgt.lower())
                if matched_live:
                    pulses.append(
                        CommPulse(
                            id=self._next_pulse_id(),
                            from_id=cid,
                            to_id=matched_live,
                            kind="ask_live",
                            label="peer",
                            created_at=now,
                            ttl=4.8,
                        )
                    )
                else:
                    pulses.append(
                        CommPulse(
                            id=self._next_pulse_id(),
                            from_id=cid,
                            to_id="ARCHIVE",
                            kind="ask_archive",
                            label="Past Log",
                            created_at=now,
                            ttl=5.2,
                        )
                    )

        # Authoritative live-child map: ANY actively working subagent keeps its parent captain supervising
        # (even if resumed via send_message OR running > 10 minutes like long Browser/Research runs!)
        live_children_by_parent: Dict[str, List[_SessionTrack]] = {}
        for cid in active_ids:
            ctr = self._tracks[cid]
            if (
                ctr.is_subagent
                and ctr.parent_id
                and ctr.zone in ("working", "briefing")
                and ctr.consulting_peer_id != ctr.parent_id
                and (now - ctr.updated_at) <= 180.0
            ):
                live_children_by_parent.setdefault(ctr.parent_id, []).append(ctr)

        crews: List[CrewMember] = []
        # Refresh metadata for any extra peer sessions loaded mid-poll by _ensure_peer_loaded()
        extra_by_root: Dict[Path, List[str]] = {}
        for cid in active_ids:
            if cid not in live_db_meta:
                tr_r = self._tracks[cid]
                app_root = self._app_root_from_transcript(tr_r.transcript_path)
                if app_root is not None:
                    extra_by_root.setdefault(app_root, []).append(cid)
                    ann_t = self._read_annotation_title(app_root, cid)
                    if ann_t:
                        live_ann_titles[cid] = ann_t
        for app_root, root_cids in extra_by_root.items():
            # Include existing root cids so cache signature remains stable
            all_rc = list(cids_by_root.get(app_root, [])) + root_cids
            db_rows = self._read_local_summaries_db(app_root, all_rc)
            if db_rows:
                live_db_meta.update(db_rows)

        # Hoist real Antigravity projectId -> authoritative config name + fallback vote consensus once per poll()
        with self._titles_lock:
            proj_map_snap = dict(self._session_projects)
            titles_snap = dict(self._session_titles)
        # Live local SQLite project_id takes priority over potentially stale session_projects_cache.json
        for r_cid, (_rt, _rp, r_pid, _rws, _rpar, _rag) in live_db_meta.items():
            if r_pid:
                proj_map_snap[r_cid] = r_pid

        pid_config_names: Dict[str, str] = {}
        pid_consensus: Dict[str, str] = {}
        if proj_map_snap:
            active_pids: set[str] = set()
            for cid in active_ids:
                tr_p = self._tracks[cid]
                p_val = proj_map_snap.get(tr_p.session_id, "")
                if not p_val and tr_p.parent_id:
                    p_val = proj_map_snap.get(tr_p.parent_id, "")
                if p_val and p_val.lower() not in _NON_PROJECT_IDS:
                    active_pids.add(p_val)
            for pid_k in active_pids:
                cfg_name = self._resolve_project_config_name(pid_k)
                if cfg_name:
                    pid_config_names[pid_k] = cfg_name
            pid_buckets: Dict[str, Counter] = {}
            for t_other in self._tracks.values():
                o_pid = proj_map_snap.get(t_other.session_id, "")
                if not o_pid and t_other.parent_id:
                    o_pid = proj_map_snap.get(t_other.parent_id, "")
                if o_pid and o_pid.lower() not in _NON_PROJECT_IDS and o_pid not in pid_config_names and t_other.project_votes:
                    b = pid_buckets.setdefault(o_pid, Counter())
                    b.update(t_other.project_votes)
            for pid_k, cnt in pid_buckets.items():
                if cnt:
                    pid_consensus[pid_k] = str(cnt.most_common(1)[0][0])

        for cid in active_ids:
            track = self._tracks[cid]
            live_children = live_children_by_parent.get(cid) or []
            # Backward NTP clock-jump clamp so wall-clock steps NEVER freeze decay/waits!
            if track.updated_at > now + 5.0:
                track.updated_at = now
            if track.last_user_input_at > now + 5.0:
                track.last_user_input_at = now
            if track.last_tool_at > now + 5.0:
                track.last_tool_at = now
            if track.last_workflow_at > now + 5.0:
                track.last_workflow_at = now
            # Expire stale peer consultation / broadcast / answering waits (> 4 min or backward clock jump) or missing peer target
            if track.awaiting_peers:
                track.awaiting_peers = {
                    pid: ts for pid, ts in track.awaiting_peers.items()
                    if -5.0 <= (now - ts) <= 240.0 and pid in active_ids
                }
            peer_wait_expired = False
            if track.consulting_peer_id:
                if (now - track.consulting_since) > 240.0 or (now - track.consulting_since) < -5.0 or track.consulting_peer_id not in active_ids:
                    if (now - track.consulting_since) > 240.0:
                        peer_wait_expired = True
                    track.consulting_peer_id = None
                    track.consulting_since = 0.0
            if track.answering_peer_id and ((now - track.answering_since) > 240.0 or (now - track.answering_since) < -5.0):
                if (now - track.answering_since) > 240.0:
                    peer_wait_expired = True
                track.answering_peer_id = None
                track.answering_since = 0.0

            # Prune expired or already-retired subagent / background task waits (NEVER drop a still-live working child!)
            if track.active_subagents:
                still_subs: Dict[str, float] = {}
                for sid, ts in track.active_subagents.items():
                    ctr = self._tracks.get(sid)
                    child_alive = ctr is not None and ctr.zone in ("working", "briefing") and -5.0 <= (now - ctr.updated_at) <= 180.0
                    if not child_alive and ((now - ts) > 600.0 or (now - ts) < -5.0):
                        continue
                    if ctr is not None and ctr.zone == "ready" and (now - ctr.updated_at) > 20.0:
                        continue
                    still_subs[sid] = ts
                track.active_subagents = still_subs
            if track.active_bg_tasks:
                track.active_bg_tasks = {
                    tid: ts for tid, ts in track.active_bg_tasks.items()
                    if -5.0 <= (now - ts) <= 600.0
                }

            age = max(0.0, now - track.updated_at)
            # While supervising active/live subagents, keep captain's effective age fresh with child heartbeat!
            for ctr in live_children:
                if ctr.updated_at > 0:
                    age = min(age, max(0.0, now - ctr.updated_at))
            if track.active_subagents:
                for sid in track.active_subagents:
                    ctr = self._tracks.get(sid)
                    if ctr is not None and ctr.updated_at > 0:
                        age = min(age, max(0.0, now - ctr.updated_at))
            activity: CrewActivity = track.activity
            zone: CrewZone = track.zone
            raw_detail = track.raw_detail

            # Auto-transition from brief Center HUB briefing (~2.2s) -> trot OUT to own Project Mini-Island!
            if zone == "briefing" and (now - track.last_user_input_at) >= 2.2:
                zone = "working"
                activity = "thinking"

            # Keep captain actively supervising whenever ANY own child subagent is live & working right now!
            if live_children and not track.is_subagent:
                zone = "working"
                if activity in ("idle", "communicating", "thinking"):
                    activity = "commanding"
                    raw_detail = f"Waiting on {len(live_children)} subagent(s)"
            # Keep 'communicating' steady while physically standing beside peer waiting for reply
            elif track.consulting_peer_id:
                zone = "working"
                activity = "communicating"
            # Keep concrete tool activity visible briefly (~6.5s) so GPU/Web/Gen halos stay clearly readable,
            # while keeping waiting/error alerts & active subagent/bg supervision steady!
            elif zone == "working" and activity != "waiting" and not track.active_subagents and not track.active_bg_tasks and track.last_tool_at > 0 and (now - track.last_tool_at) > 6.5 and age > 6.5:
                activity = "thinking"

            # If captain already finished its text reply and ALL async waits just cleared -> transition cleanly to ready!
            has_any_wait = bool(
                live_children
                or track.active_subagents
                or track.active_bg_tasks
                or track.consulting_peer_id
                or track.awaiting_peers
                or track.answering_peer_id
            )
            if track.turn_text_finished and zone == "working" and not has_any_wait:
                activity = "idle"
                zone = "ready"
                raw_detail = "Finished & ready at hub"
                track.activity = "idle"
                track.zone = "ready"
                track.raw_detail = raw_detail
                track.turn_text_finished = False

            has_async_wait = bool(live_children or track.active_subagents or track.active_bg_tasks)
            decay_limit = 600.0 if has_async_wait else (240.0 if (track.consulting_peer_id or track.answering_peer_id) else self.idle_decay_seconds)
            expired_peer_idle = bool(
                peer_wait_expired
                and not has_async_wait
                and (age >= 240.0 or ((track.turn_text_finished or track.activity == "communicating") and age > 15.0))
            )
            if (age > decay_limit or expired_peer_idle) and zone != "ready":
                activity = "idle"
                zone = "ready"
                raw_detail = "Finished & ready at hub"
                track.activity = "idle"
                track.zone = "ready"
                track.raw_detail = raw_detail
                track.tool = ""
                track.turn_text_finished = False
                track.consulting_peer_id = None
                track.answering_peer_id = None
                track.awaiting_peers.clear()
                track.active_subagents.clear()
                track.active_bg_tasks.clear()

            # Finished subagents report back & gracefully retire after ~25s so dead helpers never linger on stage!
            if track.is_subagent and zone == "ready" and activity != "waiting" and age > self.subagent_retire_seconds:
                continue

            db_row = live_db_meta.get(track.session_id)
            db_title = db_row[0] if db_row else ""
            db_prev = db_row[1] if db_row else ""
            db_ws_proj = db_row[3] if db_row else ""
            if not db_ws_proj and track.parent_id and track.parent_id in live_db_meta:
                db_ws_proj = live_db_meta[track.parent_id][3]

            api_pid = proj_map_snap.get(track.session_id, "")
            if not api_pid and track.parent_id:
                api_pid = proj_map_snap.get(track.parent_id, "")

            if api_pid.lower() in _NON_PROJECT_IDS:
                # Explicitly confirmed outside any project workspace -> standalone crew, NEVER lumped into another project!
                raw_proj = ""
            elif api_pid:
                raw_proj = (
                    pid_config_names.get(api_pid)
                    or db_ws_proj
                    or pid_consensus.get(api_pid)
                    or track.inferred_project()
                )
            else:
                raw_proj = db_ws_proj or track.inferred_project()
                if not raw_proj and track.parent_id and track.parent_id in self._tracks:
                    raw_proj = self._tracks[track.parent_id].inferred_project()

            safe_proj = self.privacy.sanitize_project(raw_proj)

            # Pick cleanest structured title (NEVER dump raw chopped conversational prompt sentences!):
            # Priority: 1. Live local Antigravity sidebar title (annotations/<cid>.pbtxt -> conversation_summaries.db)
            #           2. Cached ConversationService API title (session_titles_cache.json)
            #           3. Subagent role / focus phrase / Clean Project
            #           4. Fallback to PrivacyFilter safe slot (checking raw_title for sensitive keywords!)
            ann_title = live_ann_titles.get(track.session_id, "")
            cache_title = titles_snap.get(track.session_id, "")
            if track.is_subagent:
                api_title = ann_title or db_title or cache_title
            else:
                api_title = ann_title or db_title or db_prev or cache_title
            if api_title:
                candidate_title = api_title
            elif track.is_subagent:
                candidate_title = track.raw_title
            elif track.focus_title:
                candidate_title = track.focus_title
            elif safe_proj:
                candidate_title = safe_proj
            elif self.privacy.mode == "full" and track.raw_title:
                candidate_title = track.raw_title[:64]
            else:
                # Pass raw_title ONLY if it triggers a sensitive bucket in safe mode; otherwise clean slot
                candidate_title = ""

            # Ensure sensitive words in raw_title STILL trigger PrivacyFilter bucket in Safe mode!
            if not track.is_subagent and self.privacy.mode == "safe" and self.privacy._match_sensitive_bucket(track.raw_title):
                candidate_title = track.raw_title

            safe_name = self.privacy.sanitize_session_name(
                session_id=track.session_id,
                raw_title=candidate_title,
                project=raw_proj,
                is_subagent=track.is_subagent,
                role=track.role,
                expanded=False,
            )
            safe_full_name = self.privacy.sanitize_session_name(
                session_id=track.session_id,
                raw_title=candidate_title,
                project=raw_proj,
                is_subagent=track.is_subagent,
                role=track.role,
                expanded=True,
            )
            safe_detail = self.privacy.sanitize_detail(activity, raw_detail)

            member = CrewMember(
                id=track.session_id,
                source=self.name,
                name=safe_name,
                full_name=safe_full_name,
                project=safe_proj,
                role=track.role,
                parent_id=track.parent_id if track.parent_id in active_ids else None,
                consulting_peer_id=track.consulting_peer_id if track.consulting_peer_id in active_ids else None,
                answering_peer_id=track.answering_peer_id if track.answering_peer_id in active_ids else None,
                activity=activity,
                zone=zone,
                detail=safe_detail,
                tool=track.tool,
                color_index=track.color_index,
                is_subagent=track.is_subagent,
                progress_pct=track.progress_pct,
                progress_done=track.progress_done,
                progress_total=track.progress_total,
                turn_steps=track.turn_steps,
                turn_started_at=track.turn_started_at,
                last_user_input_at=track.last_user_input_at,
                context_tokens=track.context_tokens,
                total_input_tokens=track.total_input_tokens,
                total_output_tokens=track.total_output_tokens,
                total_cache_read_tokens=track.total_cache_read_tokens,
                model=self.privacy.sanitize_model(track.model),
                tasks_done=track.tasks_done,
                updated_at=track.updated_at,
            )
            self._log_sync_transition(member, now)
            crews.append(member)

        # Graceful excess-idle retirement: after 12 min idle, retire extra old ready captains so stage stays uncluttered,
        # while ALWAYS keeping at least `min_keep_ready` (2) most-recent resting companions so stage never looks deserted!
        if self.idle_retire_seconds > 0:
            ready_caps = sorted(
                (c for c in crews if not c.is_subagent and c.zone == "ready" and c.activity != "waiting"),
                key=lambda c: c.updated_at,
                reverse=True,
            )
            if len(ready_caps) > self.min_keep_ready:
                referenced_peers = {
                    pid
                    for c in crews
                    for pid in (c.consulting_peer_id, c.answering_peer_id)
                    if pid
                }
                retire_ids = {
                    c.id
                    for c in ready_caps[self.min_keep_ready :]
                    if (now - c.updated_at) > self.idle_retire_seconds and c.id not in referenced_peers
                }
                if retire_ids:
                    crews = [c for c in crews if c.id not in retire_ids and c.parent_id not in retire_ids]

        # Deterministic ordering: captains grouped by project then id so shared Project Islands stay contiguous!
        crews.sort(key=lambda c: (c.is_subagent, c.project or "zzz", c.id))
        return crews, pulses
