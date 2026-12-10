# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only native Claude Code transcript adapter (~/.claude/projects/*/*.jsonl).

Zero AI tokens, zero hooks required, zero mutation of ~/.claude/settings.json:
- Discovers active & recent Claude Code JSONL transcripts (including nested
  `*/subagents/agent-*.jsonl` files) by file mtime with incremental byte-offset tailing.
- Maps Claude Code tool_use blocks (Edit/Write/Bash/Read/Grep/WebSearch/TodoWrite/Agent)
  to IdleCrews activities, real TodoWrite step progress, real model & token usage, and
  clean ready/working/error transitions.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from idlecrews.adapters.base import AgentAdapter
from idlecrews.privacy import PrivacyFilter
from idlecrews.schema import CommPulse, CrewActivity, CrewMember, CrewZone

# Ordered specifically so composite tool names match before generic substrings!
_TOOL_ACTIVITY_RULES: Tuple[Tuple[str, CrewActivity], ...] = (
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


def _stable_color(cid: str) -> int:
    return hashlib.md5(cid.encode("utf-8")).digest()[0] % 6


import re

_ISO_FRAC_RE = re.compile(r"(\.\d+)([+-]\d\d:\d\d)?$")


def _parse_iso(ts: object) -> Optional[float]:
    if not isinstance(ts, str) or not ts:
        return None
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # Normalize variable fractional seconds (1..9 digits) to 6 digits for Python 3.8-3.10 compatibility
    m = _ISO_FRAC_RE.search(s)
    if m:
        frac = (m.group(1)[1:] + "000000")[:6]
        s = s[: m.start()] + "." + frac + (m.group(2) or "")
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _default_claude_projects_dir() -> Path:
    cfg_dir = (os.environ.get("CLAUDE_CONFIG_DIR") or "").strip()
    if cfg_dir:
        return Path(cfg_dir).expanduser() / "projects"
    return Path.home() / ".claude" / "projects"


def _map_tool_activity(tool_name: str) -> CrewActivity:
    low = tool_name.strip().lower()
    if low.startswith("mcp__"):
        if any(k in low for k in ("browser", "playwright", "puppeteer", "fetch", "search", "web")):
            return "web"
        if any(k in low for k in ("image", "canvas", "figma", "screenshot")):
            return "visual_qa"
        return "terminal"
    for key, act in _TOOL_ACTIVITY_RULES:
        if key == low or key in low:
            return act
    return "thinking"


def _project_from_cwd(cwd: str, fallback_dir: str) -> str:
    clean = str(cwd or "").strip().rstrip("/\\")
    if clean:
        base = clean.replace("\\", "/").rsplit("/", 1)[-1]
        if base:
            return base[:48]
    fb = str(fallback_dir or "").strip()
    if fb:
        # Claude encodes project folder names like "-Users-alice-MyApp" or "D--Projects-MyApp"
        parts = [p for p in fb.replace("\\", "/").split("-") if p]
        if parts:
            return parts[-1][:48]
    return "Claude"


@dataclass
class _ClaudeTrack:
    crew_id: str
    raw_session_id: str
    path: Path
    is_subagent: bool = False
    parent_crew_id: Optional[str] = None
    offset: int = 0
    last_mtime: float = 0.0
    last_size: int = 0
    project: str = "Claude"
    title: str = ""
    role: str = "captain"
    activity: CrewActivity = "idle"
    zone: CrewZone = "ready"
    raw_detail: str = ""
    tool: str = "claude"
    model: str = ""
    progress_pct: Optional[float] = None
    progress_done: int = 0
    progress_total: int = 0
    turn_steps: int = 0
    turn_started_at: float = 0.0
    last_user_input_at: float = 0.0
    last_tool_at: float = 0.0
    updated_at: float = 0.0
    context_tokens: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_read_tokens: int = 0
    tasks_done: int = 0
    color_index: int = 0
    pending_tool_ids: Dict[str, str] = field(default_factory=dict)
    seen_msg_usage: Dict[str, Tuple[int, int, int]] = field(default_factory=dict)
    tasks_map: Dict[str, str] = field(default_factory=dict)
    task_seq: int = 0
    saw_assistant_text: bool = False
    sensitive_prompt: bool = False


def _is_utility_sidechain_name(fname: str) -> bool:
    low = fname.lower()
    return low.startswith(("agent-acompact-", "agent-aprompt_suggestion-"))


def _read_subagent_meta_type(jsonl_path: Path) -> str:
    meta_path = jsonl_path.with_suffix(".meta.json")
    if not meta_path.is_file():
        return ""
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8", errors="ignore"))
        if isinstance(data, dict):
            at = str(data.get("agentType") or data.get("subagent_type") or "").strip()
            return at[:24]
    except Exception:
        pass
    return ""


def _safe_nonneg_int(val: object, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        import math
        f = float(val)  # type: ignore[arg-type]
        return max(0, int(f)) if math.isfinite(f) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _is_system_xml_block(txt: str) -> bool:
    s = txt.strip()
    if not s.startswith("<"):
        return False
    low = s.lower()
    return low.startswith((
        "<system-reminder>",
        "<command-name>",
        "<command-message>",
        "<command-args>",
        "<local-command-",
        "<task-notification>",
        "<ide_opened_file>",
        "<ide_selection>",
    ))


class ClaudeCodeAdapter(AgentAdapter):
    """Zero-config, read-only adapter for Claude Code JSONL transcripts."""

    name = "claude_code"

    def __init__(
        self,
        projects_dir: Optional[Path] = None,
        privacy: Optional[PrivacyFilter] = None,
        lookback_seconds: float = 3600.0,
        idle_decay_seconds: float = 300.0,
        subagent_retire_seconds: float = 25.0,
        max_sessions: int = 10,
        min_keep_ready: int = 2,
    ) -> None:
        self.projects_dir = projects_dir or _default_claude_projects_dir()
        self.privacy = privacy or PrivacyFilter()
        self.lookback_seconds = lookback_seconds
        self.idle_decay_seconds = idle_decay_seconds
        self.subagent_retire_seconds = subagent_retire_seconds
        self.max_sessions = max_sessions
        self.min_keep_ready = min_keep_ready
        self._tracks: Dict[str, _ClaudeTrack] = {}
        self._last_discover: float = 0.0
        self._last_discover_empty: bool = True

    def is_installed(self) -> bool:
        return self.projects_dir.exists() or self.projects_dir.parent.exists()

    def _discover_files(self, now: float) -> List[Tuple[Path, float, int, bool, Optional[str]]]:
        if not self.projects_dir.exists():
            return []
        captains: List[Tuple[Path, float, int, bool, Optional[str]]] = []
        subagents: List[Tuple[Path, float, int, bool, Optional[str]]] = []
        cutoff = now - self.lookback_seconds
        try:
            with os.scandir(self.projects_dir) as proj_it:
                for p_ent in proj_it:
                    if not p_ent.is_dir(follow_symlinks=False):
                        continue
                    try:
                        with os.scandir(p_ent.path) as ent_it:
                            for ent in ent_it:
                                if ent.is_file(follow_symlinks=False) and ent.name.endswith(".jsonl"):
                                    if _is_utility_sidechain_name(ent.name):
                                        continue
                                    try:
                                        st = ent.stat(follow_symlinks=False)
                                    except OSError:
                                        continue
                                    clamped_mt = min(st.st_mtime, now)
                                    if ent.name.lower().startswith("agent-"):
                                        # Legacy Claude Code root-level sidechain file — skip as captain
                                        continue
                                    if clamped_mt >= cutoff:
                                        captains.append((Path(ent.path), clamped_mt, st.st_size, False, None))
                                elif ent.is_dir(follow_symlinks=False):
                                    sub_dir = os.path.join(ent.path, "subagents")
                                    if os.path.isdir(sub_dir):
                                        parent_sid = ent.name
                                        try:
                                            with os.scandir(sub_dir) as sub_it:
                                                for s_ent in sub_it:
                                                    if (
                                                        s_ent.is_file(follow_symlinks=False)
                                                        and s_ent.name.endswith(".jsonl")
                                                        and not _is_utility_sidechain_name(s_ent.name)
                                                    ):
                                                        try:
                                                            sst = s_ent.stat(follow_symlinks=False)
                                                        except OSError:
                                                            continue
                                                        s_mt = min(sst.st_mtime, now)
                                                        if s_mt >= now - 600.0:
                                                            subagents.append((Path(s_ent.path), s_mt, sst.st_size, True, parent_sid))
                                        except OSError:
                                            continue
                    except OSError:
                        continue
        except OSError:
            return []
        captains.sort(key=lambda item: item[1], reverse=True)
        kept_caps = captains[: self.max_sessions * 2]
        kept_parent_sids = {item[0].stem for item in kept_caps}
        subagents = [s for s in subagents if s[4] in kept_parent_sids]
        subagents.sort(key=lambda item: item[1], reverse=True)
        return kept_caps + subagents[: self.max_sessions * 3]

    def _consume_line(self, track: _ClaudeTrack, raw_line: str, now: float) -> None:
        line = raw_line.strip()
        if not line:
            return
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(ev, dict):
            return

        ts = _parse_iso(ev.get("timestamp")) or track.last_mtime or now
        if ts > now + 5.0:
            ts = now

        cwd = ev.get("cwd")
        if isinstance(cwd, str) and cwd.strip():
            track.project = _project_from_cwd(cwd, track.path.parent.name)

        ev_type = str(ev.get("type") or "").strip().lower()
        if ev_type == "summary":
            summ = str(ev.get("summary") or "").strip()
            if summ:
                if self.privacy.is_sensitive_text(summ):
                    track.sensitive_prompt = True
                elif not track.sensitive_prompt:
                    track.title = summ[:80]
            return
        if ev_type == "ai-title":
            ait = str(ev.get("aiTitle") or ev.get("title") or "").strip()
            if ait:
                if self.privacy.is_sensitive_text(ait):
                    track.sensitive_prompt = True
                elif not track.sensitive_prompt:
                    track.title = ait[:80]
            return

        if ev_type == "user":
            msg = ev.get("message")
            content = msg.get("content") if isinstance(msg, dict) else ev.get("content")
            if isinstance(content, list):
                has_tool_res = False
                has_user_text = False
                had_err = False
                for blk in content:
                    if not isinstance(blk, dict):
                        continue
                    btype = str(blk.get("type") or "").lower()
                    if btype == "tool_result":
                        has_tool_res = True
                        tid = str(blk.get("tool_use_id") or "")
                        if tid:
                            track.pending_tool_ids.pop(tid, None)
                        if blk.get("is_error") is True:
                            had_err = True
                    elif btype == "text":
                        tval = str(blk.get("text") or "").strip()
                        if tval and not _is_system_xml_block(tval):
                            has_user_text = True
                if has_tool_res and not has_user_text:
                    track.updated_at = max(track.updated_at, ts)
                    if had_err:
                        track.activity = "waiting"
                        track.zone = "working"
                        track.raw_detail = "Hit error · check chat"
                    elif track.zone == "working":
                        track.activity = "thinking"
                        track.raw_detail = "Synthesizing result"
                    return
                if not has_user_text:
                    return
                text_snip = " ".join(
                    str(b.get("text") or "").strip()
                    for b in content
                    if isinstance(b, dict)
                    and str(b.get("type") or "").lower() == "text"
                    and not _is_system_xml_block(str(b.get("text") or ""))
                ).strip()
            elif isinstance(content, str):
                text_snip = content.strip()
            else:
                return

            if not text_snip or ev.get("isMeta") is True or _is_system_xml_block(text_snip):
                return
            if text_snip.startswith("[Request interrupted by user"):
                track.pending_tool_ids.clear()
                track.zone = "ready"
                track.activity = "idle"
                track.raw_detail = "Finished & ready at hub"
                track.updated_at = max(track.updated_at, ts)
                return
            if self.privacy.is_sensitive_text(text_snip):
                track.sensitive_prompt = True
            elif not track.title:
                first_line = text_snip.splitlines()[0].strip()
                if first_line and not first_line.startswith("<"):
                    track.title = first_line[:64]
            track.zone = "briefing" if (now - ts) < 2.2 else "working"
            track.activity = "thinking"
            track.raw_detail = "Thinking"
            track.turn_started_at = ts
            track.last_user_input_at = ts
            track.updated_at = max(track.updated_at, ts)
            track.turn_steps = 1
            track.saw_assistant_text = False
            track.pending_tool_ids.clear()
            track.tasks_map.clear()
            track.task_seq = 0
            track.progress_pct = None
            track.progress_done = 0
            track.progress_total = 0
            return

        if ev_type == "system":
            sub = str(ev.get("subtype") or "").lower()
            if sub == "turn_duration":
                if track.zone != "ready":
                    track.tasks_done += 1
                track.pending_tool_ids.clear()
                track.zone = "ready"
                track.activity = "idle"
                track.raw_detail = "Finished & ready at hub"
                track.updated_at = max(track.updated_at, ts)
            return

        if ev_type == "assistant":
            msg = ev.get("message")
            if not isinstance(msg, dict):
                return
            model = msg.get("model")
            if isinstance(model, str) and model.strip():
                track.model = model.strip()[:64]
            usage = msg.get("usage")
            if isinstance(usage, dict):
                inp = _safe_nonneg_int(usage.get("input_tokens"))
                out = _safe_nonneg_int(usage.get("output_tokens"))
                cread = _safe_nonneg_int(usage.get("cache_read_input_tokens"))
                ccreate = _safe_nonneg_int(usage.get("cache_creation_input_tokens"))
                eff_inp = inp + ccreate
                ctx = inp + cread + ccreate
                if ctx > 0:
                    track.context_tokens = ctx
                msg_id = str(msg.get("id") or "").strip()
                if msg_id:
                    prev_in, prev_out, prev_cr = track.seen_msg_usage.get(msg_id, (0, 0, 0))
                    if eff_inp > prev_in:
                        track.total_input_tokens += (eff_inp - prev_in)
                    if out > prev_out:
                        track.total_output_tokens += (out - prev_out)
                    if cread > prev_cr:
                        track.total_cache_read_tokens += (cread - prev_cr)
                    track.seen_msg_usage[msg_id] = (max(prev_in, eff_inp), max(prev_out, out), max(prev_cr, cread))
                    if len(track.seen_msg_usage) > 128:
                        track.seen_msg_usage.pop(next(iter(track.seen_msg_usage)))
                else:
                    if eff_inp > 0:
                        track.total_input_tokens += eff_inp
                    if out > 0:
                        track.total_output_tokens += out
                    if cread > 0:
                        track.total_cache_read_tokens += cread

            blocks = msg.get("content")
            if not isinstance(blocks, list):
                blocks = []
            saw_tool = False
            saw_text = False
            saw_thinking = False
            for blk in blocks:
                if not isinstance(blk, dict):
                    continue
                btype = str(blk.get("type") or "").lower()
                if btype == "tool_use":
                    saw_tool = True
                    tname = str(blk.get("name") or "tool")
                    tid = str(blk.get("id") or "")
                    if tid:
                        track.pending_tool_ids[tid] = tname
                    act = _map_tool_activity(tname)
                    track.activity = act
                    track.zone = "working"
                    track.tool = tname[:48]
                    track.turn_steps += 1
                    track.last_tool_at = ts
                    track.updated_at = max(track.updated_at, ts)
                    tinput = blk.get("input")
                    tlow = tname.lower()
                    if tlow == "todowrite" and isinstance(tinput, dict):
                        todos = tinput.get("todos")
                        if isinstance(todos, list) and todos:
                            done_c = sum(
                                1 for td in todos
                                if isinstance(td, dict) and str(td.get("status") or "").lower() == "completed"
                            )
                            track.progress_done = done_c
                            track.progress_total = len(todos)
                            track.progress_pct = max(0.0, min(1.0, done_c / max(1, len(todos))))
                            track.raw_detail = f"Updating plan ({done_c}/{len(todos)})"
                        else:
                            track.raw_detail = "Planning steps"
                    elif tlow in ("taskcreate", "taskupdate") and isinstance(tinput, dict):
                        if tlow == "taskcreate":
                            track.task_seq += 1
                            tid_k = str(
                                tinput.get("taskId")
                                or tinput.get("id")
                                or str(track.task_seq)
                            )
                            track.tasks_map[tid_k] = str(tinput.get("status") or "pending").lower()
                        else:
                            tid_k = str(
                                tinput.get("taskId")
                                or tinput.get("id")
                                or ""
                            )
                            st_val = str(tinput.get("status") or "").lower()
                            if tid_k:
                                if st_val == "deleted":
                                    track.tasks_map.pop(tid_k, None)
                                elif st_val:
                                    track.tasks_map[tid_k] = st_val
                        tot_t = len(track.tasks_map)
                        if tot_t > 0:
                            done_t = sum(1 for v in track.tasks_map.values() if v == "completed")
                            track.progress_done = done_t
                            track.progress_total = tot_t
                            track.progress_pct = max(0.0, min(1.0, done_t / max(1, tot_t)))
                            track.raw_detail = f"Updating plan ({done_t}/{tot_t})"
                        else:
                            track.raw_detail = "Planning steps"
                    elif act == "waiting":
                        track.raw_detail = "Waiting for your choice"
                    else:
                        track.raw_detail = f"Running {tname}"
                elif btype == "thinking":
                    saw_thinking = True
                elif btype == "text" and str(blk.get("text") or "").strip():
                    saw_text = True
                    track.saw_assistant_text = True

            stop_reason = str(msg.get("stop_reason") or "").lower()
            track.updated_at = max(track.updated_at, ts)
            if saw_tool:
                return
            if saw_text and stop_reason in ("end_turn", "stop_sequence", "max_tokens", "refusal"):
                track.pending_tool_ids.clear()
                if track.zone != "ready":
                    track.tasks_done += 1
                track.zone = "ready"
                track.activity = "idle"
                track.raw_detail = "Finished & ready at hub"
            elif saw_thinking or saw_text:
                if track.zone != "ready":
                    track.zone = "working"
                    track.activity = "thinking"
                    track.raw_detail = "Thinking"

    def _read_incremental(self, track: _ClaudeTrack, size: int, mtime: float, now: float) -> None:
        if size < track.offset:
            track.offset = 0
            track.tasks_done = 0
            track.pending_tool_ids.clear()
            track.tasks_map.clear()
            track.task_seq = 0
            track.seen_msg_usage.clear()
            track.total_input_tokens = 0
            track.total_output_tokens = 0
            track.total_cache_read_tokens = 0
            track.context_tokens = 0
            track.progress_pct = None
            track.progress_done = 0
            track.progress_total = 0
            track.turn_steps = 0
            track.saw_assistant_text = False
        if size == track.last_size and mtime <= track.last_mtime and track.last_size > 0:
            return
        track.last_mtime = mtime
        track.last_size = size
        valid = b""
        head_meta = b""
        try:
            with track.path.open("rb") as fh:
                if track.offset == 0 and size > 262_144:
                    # Extract bounded top-of-file metadata (cwd/summary/title) before seeking to the latest 256 KB tail!
                    hb = fh.read(16384)
                    hnl = hb.rfind(b"\n")
                    if hnl != -1:
                        head_meta = hb[: hnl + 1]
                    fh.seek(size - 262_144)
                    fh.readline()
                    track.offset = fh.tell()
                else:
                    fh.seek(track.offset)
                for _ in range(4):
                    chunk = fh.read(524_288)
                    if not chunk:
                        break
                    last_nl = chunk.rfind(b"\n")
                    if last_nl == -1:
                        if len(chunk) >= 524_288:
                            # Single JSONL line >512 KB (e.g. base64 screenshot): skip past next newline & clear pending tool wait!
                            skipped = False
                            while True:
                                more = fh.read(131_072)
                                if not more:
                                    break
                                nl = more.find(b"\n")
                                if nl != -1:
                                    next_off = fh.tell() - (len(more) - nl - 1)
                                    track.offset = next_off
                                    track.pending_tool_ids.clear()
                                    fh.seek(next_off)
                                    skipped = True
                                    break
                            if skipped:
                                continue
                        break
                    valid += chunk[: last_nl + 1]
                    next_off = fh.tell() - (len(chunk) - (last_nl + 1))
                    track.offset = next_off
                    if len(chunk) < 524_288:
                        break
                    fh.seek(next_off)
        except OSError:
            return
        if head_meta:
            for hline in head_meta.decode("utf-8", errors="replace").split("\n"):
                hline = hline.strip()
                if not hline:
                    continue
                try:
                    hev = json.loads(hline)
                except json.JSONDecodeError:
                    continue
                if not isinstance(hev, dict):
                    continue
                hcwd = hev.get("cwd")
                if isinstance(hcwd, str) and hcwd.strip():
                    track.project = _project_from_cwd(hcwd, track.path.parent.name)
                hev_t = str(hev.get("type") or "").lower()
                if hev_t == "summary":
                    hs = str(hev.get("summary") or "").strip()
                    if hs:
                        if self.privacy.is_sensitive_text(hs):
                            track.sensitive_prompt = True
                        elif not track.sensitive_prompt:
                            track.title = hs[:80]
                elif hev_t == "ai-title":
                    ha = str(hev.get("aiTitle") or hev.get("title") or "").strip()
                    if ha:
                        if self.privacy.is_sensitive_text(ha):
                            track.sensitive_prompt = True
                        elif not track.sensitive_prompt:
                            track.title = ha[:80]
        if not valid:
            return
        for raw_line in valid.decode("utf-8", errors="replace").split("\n"):
            self._consume_line(track, raw_line, now)

    def poll(self, now: Optional[float] = None) -> Tuple[List[CrewMember], List[CommPulse]]:
        now = now if now is not None else time.time()
        discover_gap = 4.5 if self._tracks else 2.0
        if (now - self._last_discover) >= discover_gap or (now - self._last_discover) < -5.0:
            self._last_discover = now
            files = self._discover_files(now)
            self._last_discover_empty = not files
            seen_ids = set()
            for fpath, mtime, size, is_sub, parent_sid in files:
                raw_sid = fpath.stem
                sub_key = raw_sid[6:] if (is_sub and raw_sid.startswith("agent-")) else raw_sid
                cid = f"claude-sub-{sub_key[:24]}" if is_sub else f"claude-{raw_sid[:36]}"
                seen_ids.add(cid)
                tr = self._tracks.get(cid)
                if tr is None:
                    proj_dir_name = fpath.parent.parent.parent.name if is_sub else fpath.parent.name
                    parent_cid = f"claude-{parent_sid[:36]}" if (is_sub and parent_sid) else None
                    parent_tr = self._tracks.get(parent_cid) if parent_cid else None
                    init_proj = parent_tr.project if parent_tr is not None else _project_from_cwd("", proj_dir_name)
                    init_title = _read_subagent_meta_type(fpath) if is_sub else ""
                    tr = _ClaudeTrack(
                        crew_id=cid,
                        raw_session_id=raw_sid,
                        path=fpath,
                        is_subagent=is_sub,
                        parent_crew_id=parent_cid,
                        project=init_proj,
                        title=init_title,
                        role="subagent" if is_sub else "captain",
                        color_index=_stable_color(cid),
                        updated_at=mtime,
                        turn_started_at=mtime,
                    )
                    self._tracks[cid] = tr
                self._read_incremental(tr, size, mtime, now)
            # Prune tracks whose files vanished or aged out
            active_sub_parents = {
                tr_s.parent_crew_id
                for tr_s in self._tracks.values()
                if tr_s.is_subagent and tr_s.parent_crew_id and tr_s.zone != "ready" and (now - tr_s.updated_at) <= self.idle_decay_seconds
            }
            for cid in list(self._tracks.keys()):
                tr_c = self._tracks[cid]
                if not tr_c.path.exists() or (cid not in seen_ids and cid not in active_sub_parents and (now - tr_c.updated_at) > self.lookback_seconds):
                    del self._tracks[cid]
        else:
            # Fast stat check on already-tracked active files
            for cid, tr in list(self._tracks.items()):
                try:
                    st = tr.path.stat()
                except OSError:
                    del self._tracks[cid]
                    continue
                mt = min(st.st_mtime, now)
                if st.st_size != tr.offset or mt > tr.last_mtime:
                    self._read_incremental(tr, st.st_size, mt, now)

        crews: List[CrewMember] = []
        active_caps = set()
        parents_with_active_subs = set()
        for tr in self._tracks.values():
            if not tr.is_subagent:
                active_caps.add(tr.crew_id)
        for tr in self._tracks.values():
            if tr.is_subagent and tr.zone != "ready" and (now - tr.updated_at) <= self.idle_decay_seconds:
                if tr.parent_crew_id and tr.parent_crew_id in self._tracks:
                    p_tr = self._tracks[tr.parent_crew_id]
                    p_tr.updated_at = max(p_tr.updated_at, tr.updated_at)
                    parents_with_active_subs.add(tr.parent_crew_id)

        for tr in sorted(self._tracks.values(), key=lambda x: x.updated_at, reverse=True):
            age = max(0.0, now - tr.updated_at)
            zone = tr.zone
            activity = tr.activity
            raw_detail = tr.raw_detail
            if zone == "briefing" and (now - tr.last_user_input_at) >= 2.2:
                zone = "working"
                tr.zone = "working"
            eff_decay = (
                45.0
                if (tr.is_subagent and tr.saw_assistant_text and not tr.pending_tool_ids)
                else self.idle_decay_seconds
            )
            if zone == "working" and age > eff_decay:
                zone = "ready"
                activity = "idle"
                raw_detail = "Finished & ready at hub"
                if tr.activity != "waiting":
                    tr.tasks_done += 1
                tr.zone = "ready"
                tr.activity = "idle"
                tr.raw_detail = raw_detail
                tr.pending_tool_ids.clear()
            if tr.is_subagent and zone == "ready" and age > self.subagent_retire_seconds:
                # Keep retired subagent cached at its current EOF offset until _discover_files() ages it out
                # so we NEVER re-read the whole JSONL from byte 0 or resurrect decayed subagents every 4.5s!
                continue
            if tr.is_subagent and tr.parent_crew_id and tr.parent_crew_id not in active_caps:
                continue
            if tr.is_subagent and tr.parent_crew_id and tr.parent_crew_id in self._tracks:
                parent_proj = self._tracks[tr.parent_crew_id].project
                if parent_proj:
                    tr.project = parent_proj

            raw_name = (
                ("Subagent" if tr.is_subagent else f"Claude · {tr.project}")
                if (tr.sensitive_prompt and self.privacy.mode == "safe")
                else (tr.title or ("Subagent" if tr.is_subagent else f"Claude · {tr.project}"))
            )
            safe_proj = self.privacy.sanitize_project(tr.project)
            safe_name = self.privacy.sanitize_session_name(
                session_id=tr.crew_id,
                raw_title=raw_name,
                project=tr.project,
                is_subagent=tr.is_subagent,
                role=tr.role,
                expanded=False,
            )
            safe_full = self.privacy.sanitize_session_name(
                session_id=tr.crew_id,
                raw_title=raw_name,
                project=tr.project,
                is_subagent=tr.is_subagent,
                role=tr.role,
                expanded=True,
            )
            safe_detail = self.privacy.sanitize_detail(activity, raw_detail)
            crews.append(
                CrewMember(
                    id=tr.crew_id,
                    source=self.name,
                    name=safe_name,
                    full_name=safe_full,
                    project=safe_proj,
                    role=tr.role,
                    parent_id=tr.parent_crew_id if tr.is_subagent else None,
                    activity=activity,
                    zone=zone,
                    detail=safe_detail,
                    tool=tr.tool,
                    color_index=tr.color_index,
                    is_subagent=tr.is_subagent,
                    progress_pct=tr.progress_pct,
                    progress_done=tr.progress_done,
                    progress_total=tr.progress_total,
                    turn_steps=tr.turn_steps,
                    turn_started_at=tr.turn_started_at,
                    last_user_input_at=tr.last_user_input_at,
                    context_tokens=tr.context_tokens,
                    total_input_tokens=tr.total_input_tokens,
                    total_output_tokens=tr.total_output_tokens,
                    total_cache_read_tokens=tr.total_cache_read_tokens,
                    model=self.privacy.sanitize_model(tr.model),
                    tasks_done=tr.tasks_done,
                    updated_at=tr.updated_at,
                )
            )

        # Keep working captains (and captains with active subagents) + up to min_keep_ready finished captains
        working_caps = [c for c in crews if not c.is_subagent and (c.zone != "ready" or c.id in parents_with_active_subs)]
        ready_caps = [c for c in crews if not c.is_subagent and c.zone == "ready" and c.id not in parents_with_active_subs]
        keep_ids = {c.id for c in working_caps[: self.max_sessions]}
        keep_ids.update(c.id for c in ready_caps[: max(self.min_keep_ready, self.max_sessions - len(keep_ids))])
        filtered = [c for c in crews if (c.id in keep_ids) or (c.is_subagent and c.parent_id in keep_ids)]
        return filtered, []
