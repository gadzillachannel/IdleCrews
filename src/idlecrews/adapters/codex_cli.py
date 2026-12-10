# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only native OpenAI Codex CLI rollout adapter (~/.codex/sessions/**/*.jsonl).

Zero AI tokens, zero hooks required, pure stdlib incremental tailing:
- Watches `~/.codex/sessions` (or `$CODEX_HOME/sessions`) for recent `rollout-*.jsonl` files.
- Extracts project (`cwd`), model, live tool calls (`shell`/`apply_patch`/`web_search`/`update_plan`),
  token usage, and clean working/ready transitions.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from idlecrews.adapters.base import AgentAdapter
from idlecrews.privacy import PrivacyFilter
from idlecrews.schema import CommPulse, CrewActivity, CrewMember, CrewZone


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


def _default_codex_sessions_dir() -> Path:
    codex_home = (os.environ.get("CODEX_HOME") or "").strip()
    if codex_home:
        return Path(codex_home).expanduser() / "sessions"
    return Path.home() / ".codex" / "sessions"


def _safe_nonneg_int(val: object, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        import math
        f = float(val)  # type: ignore[arg-type]
        return max(0, int(f)) if math.isfinite(f) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _map_codex_tool(name: str) -> CrewActivity:
    low = name.strip().lower()
    if any(k in low for k in ("spawn_agent", "delegate", "subagent")):
        return "commanding"
    if any(k in low for k in ("view_image", "screenshot", "image")):
        return "visual_qa"
    if any(k in low for k in ("write_stdin", "shell", "exec", "command", "bash", "terminal")):
        return "terminal"
    if any(k in low for k in ("patch", "write", "edit", "create_file")):
        return "coding"
    if any(k in low for k in ("web_search", "web", "fetch", "browser")):
        return "web"
    if any(k in low for k in ("plan", "todo")):
        return "planning"
    if any(k in low for k in ("read", "view", "list", "find", "grep", "search")):
        return "reading"
    return "thinking"


@dataclass
class _CodexTrack:
    crew_id: str
    path: Path
    offset: int = 0
    last_mtime: float = 0.0
    last_size: int = 0
    project: str = "Codex"
    title: str = ""
    sensitive_prompt: bool = False
    activity: CrewActivity = "idle"
    zone: CrewZone = "ready"
    raw_detail: str = ""
    tool: str = "codex"
    model: str = ""
    turn_steps: int = 0
    turn_started_at: float = 0.0
    last_user_input_at: float = 0.0
    updated_at: float = 0.0
    context_tokens: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_read_tokens: int = 0
    tasks_done: int = 0
    color_index: int = 0
    thread_id: str = ""
    parent_thread_id: Optional[str] = None
    is_subagent: bool = False
    subagent_role: str = ""


class CodexCliAdapter(AgentAdapter):
    """Zero-config, read-only adapter for OpenAI Codex CLI rollout JSONL logs."""

    name = "codex_cli"

    def __init__(
        self,
        sessions_dir: Optional[Path] = None,
        privacy: Optional[PrivacyFilter] = None,
        lookback_seconds: float = 3600.0,
        idle_decay_seconds: float = 300.0,
        max_sessions: int = 8,
        min_keep_ready: int = 2,
    ) -> None:
        self.sessions_dir = sessions_dir or _default_codex_sessions_dir()
        self.privacy = privacy or PrivacyFilter()
        self.lookback_seconds = lookback_seconds
        self.idle_decay_seconds = idle_decay_seconds
        self.max_sessions = max_sessions
        self.min_keep_ready = min_keep_ready
        self._tracks: Dict[str, _CodexTrack] = {}
        self._last_discover: float = 0.0
        self._last_discover_empty: bool = True

    def is_installed(self) -> bool:
        return self.sessions_dir.exists() or self.sessions_dir.parent.exists()

    def _discover_files(self, now: float) -> List[Tuple[Path, float, int]]:
        if not self.sessions_dir.exists():
            return []
        cutoff = now - self.lookback_seconds
        # Prune old YYYY / MM / DD date folders (>14 days old) so months of Codex archives never stall discovery,
        # while still picking up multi-day resumed sessions whose file mtime is fresh!
        try:
            min_date = datetime.fromtimestamp(max(0.0, now - max(self.lookback_seconds, 14.0 * 86400.0))).date()
        except (OSError, OverflowError, ValueError):
            min_date = None
        found: List[Tuple[Path, float, int]] = []
        # Walk max depth 4 (sessions/YYYY/MM/DD/rollout-*.jsonl) safely
        stack: List[Tuple[Path, int, Tuple[int, ...]]] = [(self.sessions_dir, 0, ())]
        while stack:
            cur, depth, date_parts = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for ent in it:
                        if ent.is_file(follow_symlinks=False) and ent.name.endswith(".jsonl"):
                            try:
                                st = ent.stat(follow_symlinks=False)
                            except OSError:
                                continue
                            mt = min(st.st_mtime, now)
                            if mt >= cutoff:
                                found.append((Path(ent.path), mt, st.st_size))
                        elif ent.is_dir(follow_symlinks=False) and depth < 4:
                            next_parts = date_parts
                            if min_date is not None and ent.name.isdigit():
                                num = int(ent.name)
                                if depth == 0 and len(ent.name) == 4:
                                    if num < min_date.year:
                                        continue
                                    next_parts = (num,)
                                elif depth == 1 and len(date_parts) == 1 and 1 <= num <= 12:
                                    if (date_parts[0], num) < (min_date.year, min_date.month):
                                        continue
                                    next_parts = (date_parts[0], num)
                                elif depth == 2 and len(date_parts) == 2 and 1 <= num <= 31:
                                    if (date_parts[0], date_parts[1], num) < (min_date.year, min_date.month, min_date.day):
                                        continue
                                    next_parts = (date_parts[0], date_parts[1], num)
                            stack.append((Path(ent.path), depth + 1, next_parts))
            except OSError:
                continue
        found.sort(key=lambda x: x[1], reverse=True)
        return found[: self.max_sessions * 3]

    def _consume_line(self, track: _CodexTrack, raw_line: str, now: float) -> None:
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

        ev_type = str(ev.get("type") or "").strip().lower()
        payload = ev.get("payload")
        if not isinstance(payload, dict):
            payload = {}

        if ev_type in ("session_meta", "turn_context"):
            if ev_type == "session_meta":
                tid = payload.get("id")
                if isinstance(tid, str) and tid.strip():
                    track.thread_id = tid.strip()[:64]
            top_role = payload.get("agent_role") or payload.get("agent_nickname")
            if isinstance(top_role, str) and top_role.strip() and not track.subagent_role:
                track.subagent_role = top_role.strip()[:24]
            src_obj = payload.get("source")
            if isinstance(src_obj, dict):
                sub_obj = src_obj.get("subagent")
                if isinstance(sub_obj, dict):
                    track.is_subagent = True
                    ts_obj = sub_obj.get("thread_spawn")
                    if isinstance(ts_obj, dict):
                        ptid = ts_obj.get("parent_thread_id")
                        if isinstance(ptid, str) and ptid.strip():
                            track.parent_thread_id = ptid.strip()[:64]
                        srole = ts_obj.get("agent_role") or ts_obj.get("agent_nickname")
                        if isinstance(srole, str) and srole.strip():
                            track.subagent_role = srole.strip()[:24]
            elif str(payload.get("thread_source") or "").strip().lower() == "subagent":
                track.is_subagent = True
                ptid_top = payload.get("parent_thread_id")
                if isinstance(ptid_top, str) and ptid_top.strip():
                    track.parent_thread_id = ptid_top.strip()[:64]
            cwd = payload.get("cwd")
            if isinstance(cwd, str) and cwd.strip():
                base = cwd.strip().rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1]
                if base:
                    track.project = base[:48]
            model = payload.get("model")
            if isinstance(model, str) and model.strip():
                track.model = model.strip()[:64]
            return

        if ev_type == "event_msg":
            ptype = str(payload.get("type") or "").strip().lower()
            if ptype == "user_message":
                msg = str(payload.get("message") or payload.get("text") or "").strip()
                if msg:
                    if self.privacy.is_sensitive_text(msg):
                        track.sensitive_prompt = True
                    elif not track.title:
                        track.title = msg.splitlines()[0].strip()[:64]
                track.zone = "briefing" if (now - ts) < 2.2 else "working"
                track.activity = "thinking"
                track.raw_detail = "Thinking"
                track.turn_started_at = ts
                track.last_user_input_at = ts
                track.turn_steps = 1
                track.updated_at = max(track.updated_at, ts)
            elif ptype == "task_started":
                track.zone = "working"
                track.activity = "thinking"
                track.raw_detail = "Thinking"
                track.turn_started_at = ts
                track.updated_at = max(track.updated_at, ts)
            elif ptype in ("task_complete", "turn_complete", "turn_aborted"):
                if track.zone != "ready" and ptype != "turn_aborted":
                    track.tasks_done += 1
                track.zone = "ready"
                track.activity = "idle"
                track.raw_detail = "Finished & ready at hub"
                track.updated_at = max(track.updated_at, ts)
            elif ptype in ("exec_approval_request", "apply_patch_approval_request"):
                track.zone = "working"
                track.activity = "waiting"
                track.raw_detail = "Waiting for your choice"
                track.updated_at = max(track.updated_at, ts)
            elif ptype in ("exec_command_begin", "patch_apply_begin"):
                track.zone = "working"
                track.activity = "coding" if "patch" in ptype else "terminal"
                track.raw_detail = "Applying patch" if "patch" in ptype else "Running command"
                track.turn_steps += 1
                track.updated_at = max(track.updated_at, ts)
            elif ptype in ("exec_command_end", "patch_apply_end"):
                if track.zone == "working":
                    track.activity = "thinking"
                    track.raw_detail = "Thinking"
                    track.updated_at = max(track.updated_at, ts)
            elif ptype in ("agent_reasoning", "agent_message"):
                track.zone = "working"
                track.activity = "thinking"
                track.raw_detail = "Thinking"
                track.updated_at = max(track.updated_at, ts)
            elif ptype == "token_count":
                info = payload.get("info")
                if isinstance(info, dict):
                    last_u = info.get("last_token_usage")
                    tot_u = info.get("total_token_usage")
                    # OpenAI input_tokens ALREADY includes cached_input_tokens -> never double-add!
                    if isinstance(last_u, dict):
                        linp = _safe_nonneg_int(last_u.get("input_tokens"))
                        if linp > 0:
                            track.context_tokens = linp
                    elif isinstance(tot_u, dict) and track.context_tokens == 0:
                        tinp = _safe_nonneg_int(tot_u.get("input_tokens"))
                        if tinp > 0:
                            track.context_tokens = tinp
                    cum = tot_u if isinstance(tot_u, dict) else (last_u if isinstance(last_u, dict) else None)
                    if isinstance(cum, dict):
                        inp = _safe_nonneg_int(cum.get("input_tokens"))
                        out = _safe_nonneg_int(cum.get("output_tokens"))
                        cached = _safe_nonneg_int(cum.get("cached_input_tokens"))
                        if inp > 0:
                            track.total_input_tokens = max(track.total_input_tokens, inp)
                        if out > 0:
                            track.total_output_tokens = max(track.total_output_tokens, out)
                        if cached > 0:
                            track.total_cache_read_tokens = max(track.total_cache_read_tokens, cached)
            return

        if ev_type == "response_item":
            ptype = str(payload.get("type") or "").strip().lower()
            if ptype in ("function_call", "custom_tool_call"):
                tname = str(payload.get("name") or "tool")
                track.zone = "working"
                track.activity = _map_codex_tool(tname)
                track.tool = tname[:48]
                track.raw_detail = f"Running {tname}"
                track.turn_steps += 1
                track.updated_at = max(track.updated_at, ts)
            elif ptype == "local_shell_call":
                track.zone = "working"
                track.activity = "terminal"
                track.tool = "shell"
                track.raw_detail = "Running command"
                track.turn_steps += 1
                track.updated_at = max(track.updated_at, ts)
            elif ptype == "web_search_call":
                track.zone = "working"
                track.activity = "web"
                track.tool = "web_search"
                track.raw_detail = "Searching web"
                track.turn_steps += 1
                track.updated_at = max(track.updated_at, ts)
            elif ptype.endswith("_call_output"):
                track.zone = "working"
                track.activity = "thinking"
                track.raw_detail = "Thinking"
                track.updated_at = max(track.updated_at, ts)
            elif ptype == "reasoning":
                track.zone = "working"
                track.activity = "thinking"
                track.raw_detail = "Thinking"
                track.updated_at = max(track.updated_at, ts)
            elif ptype == "message" and str(payload.get("role") or "").lower() == "assistant":
                track.updated_at = max(track.updated_at, ts)

    def _read_incremental(self, track: _CodexTrack, size: int, mtime: float, now: float) -> None:
        if size < track.offset:
            track.offset = 0
            track.tasks_done = 0
            track.total_input_tokens = 0
            track.total_output_tokens = 0
            track.total_cache_read_tokens = 0
            track.context_tokens = 0
            track.turn_steps = 0
        if size == track.last_size and mtime <= track.last_mtime and track.last_size > 0:
            return
        track.last_mtime = mtime
        track.last_size = size
        valid = b""
        head_meta = b""
        try:
            with track.path.open("rb") as fh:
                if track.offset == 0 and size > 262_144:
                    hb = fh.read(65536)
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
                            # Single JSONL line >512 KB: skip past next newline & keep reading!
                            skipped = False
                            while True:
                                more = fh.read(131_072)
                                if not more:
                                    break
                                nl = more.find(b"\n")
                                if nl != -1:
                                    next_off = fh.tell() - (len(more) - nl - 1)
                                    track.offset = next_off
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
                if isinstance(hev, dict) and str(hev.get("type") or "").lower() in ("session_meta", "turn_context"):
                    self._consume_line(track, hline, now)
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
            for fpath, mtime, size in files:
                cid = f"codex-{hashlib.md5(str(fpath).encode('utf-8')).hexdigest()[:16]}"
                seen_ids.add(cid)
                tr = self._tracks.get(cid)
                if tr is None:
                    tr = _CodexTrack(
                        crew_id=cid,
                        path=fpath,
                        color_index=_stable_color(cid),
                        updated_at=mtime,
                        turn_started_at=mtime,
                    )
                    self._tracks[cid] = tr
                self._read_incremental(tr, size, mtime, now)
            active_sub_parent_threads = {
                tr_s.parent_thread_id
                for tr_s in self._tracks.values()
                if tr_s.is_subagent and tr_s.parent_thread_id and tr_s.zone != "ready" and (now - tr_s.updated_at) <= self.idle_decay_seconds
            }
            for cid in list(self._tracks.keys()):
                tr_c = self._tracks[cid]
                keep_parent = bool(tr_c.thread_id and tr_c.thread_id in active_sub_parent_threads)
                if not tr_c.path.exists() or (cid not in seen_ids and not keep_parent and (now - tr_c.updated_at) > self.lookback_seconds):
                    del self._tracks[cid]
        else:
            for cid, tr in list(self._tracks.items()):
                try:
                    st = tr.path.stat()
                except OSError:
                    del self._tracks[cid]
                    continue
                mt = min(st.st_mtime, now)
                if st.st_size != tr.offset or mt > tr.last_mtime:
                    self._read_incremental(tr, st.st_size, mt, now)

        thread_to_crew: Dict[str, str] = {}
        active_caps = set()
        parents_with_active_subs = set()
        for tr in self._tracks.values():
            if not tr.is_subagent:
                active_caps.add(tr.crew_id)
                if tr.thread_id:
                    thread_to_crew[tr.thread_id] = tr.crew_id
        for tr in self._tracks.values():
            if tr.is_subagent and tr.parent_thread_id and tr.zone != "ready" and (now - tr.updated_at) <= self.idle_decay_seconds:
                pcid = thread_to_crew.get(tr.parent_thread_id)
                if pcid and pcid in self._tracks:
                    self._tracks[pcid].updated_at = max(self._tracks[pcid].updated_at, tr.updated_at)
                    parents_with_active_subs.add(pcid)

        crews: List[CrewMember] = []
        for tr in sorted(self._tracks.values(), key=lambda x: x.updated_at, reverse=True):
            age = max(0.0, now - tr.updated_at)
            zone = tr.zone
            activity = tr.activity
            raw_detail = tr.raw_detail
            if zone == "briefing" and (now - tr.last_user_input_at) >= 2.2:
                zone = "working"
                tr.zone = "working"
            if zone == "working" and age > self.idle_decay_seconds:
                zone = "ready"
                activity = "idle"
                raw_detail = "Finished & ready at hub"
                tr.zone = "ready"
                tr.activity = "idle"
                tr.raw_detail = raw_detail

            parent_cid: Optional[str] = None
            eff_is_sub = tr.is_subagent
            if tr.is_subagent:
                if tr.parent_thread_id:
                    if zone == "ready" and age > 25.0:
                        continue
                    parent_cid = thread_to_crew.get(tr.parent_thread_id)
                    if parent_cid is None or parent_cid not in active_caps:
                        continue
                    parent_tr = self._tracks.get(parent_cid)
                    if parent_tr is not None and parent_tr.project:
                        tr.project = parent_tr.project
                else:
                    # Subagent transcript without parent_thread_id -> surface cleanly as standalone captain rather than dropping!
                    eff_is_sub = False

            role_str = "subagent" if eff_is_sub else "captain"
            raw_name = (
                (tr.subagent_role or ("Subagent" if (tr.sensitive_prompt and self.privacy.mode == "safe") else (tr.title or "Subagent")))
                if eff_is_sub
                else (f"Codex · {tr.project}" if (tr.sensitive_prompt and self.privacy.mode == "safe") else (tr.title or f"Codex · {tr.project}"))
            )
            safe_proj = self.privacy.sanitize_project(tr.project)
            safe_name = self.privacy.sanitize_session_name(
                session_id=tr.crew_id,
                raw_title=raw_name,
                project=tr.project,
                is_subagent=eff_is_sub,
                role=role_str,
                expanded=False,
            )
            safe_full = self.privacy.sanitize_session_name(
                session_id=tr.crew_id,
                raw_title=raw_name,
                project=tr.project,
                is_subagent=eff_is_sub,
                role=role_str,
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
                    role=role_str,
                    parent_id=parent_cid,
                    is_subagent=eff_is_sub,
                    activity=activity,
                    zone=zone,
                    detail=safe_detail,
                    tool=tr.tool,
                    color_index=tr.color_index,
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

        working_caps = [c for c in crews if not c.is_subagent and (c.zone != "ready" or c.id in parents_with_active_subs)]
        ready_caps = [c for c in crews if not c.is_subagent and c.zone == "ready" and c.id not in parents_with_active_subs]
        kept_caps = working_caps[: self.max_sessions] + ready_caps[: max(self.min_keep_ready, self.max_sessions - len(working_caps))]
        keep_ids = {c.id for c in kept_caps}
        keep = [c for c in crews if (c.id in keep_ids) or (c.is_subagent and c.parent_id in keep_ids)]
        return keep, []
