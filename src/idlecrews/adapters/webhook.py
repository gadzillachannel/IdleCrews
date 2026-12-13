"""Universal Local-AI / GPU Worker / AI-to-AI Push Adapter (`POST /api/event`).

Lets any local GPU pipeline (ComfyUI, Ollama, LM Studio, FFmpeg/DaVinci scripts,
n8n, Claude Code hooks, or AI-to-AI chains) appear on the same 3D stage alongside
Antigravity sessions via a single tiny HTTP JSON POST (0 extra AI tokens!).
"""

from __future__ import annotations

import hashlib
import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


def _safe_int(val: Any, default: int = 0, min_val: Optional[int] = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        f = float(val)
        if not math.isfinite(f):
            return default
        iv = int(f)
        return max(min_val, iv) if min_val is not None else iv
    except (TypeError, ValueError, OverflowError):
        return default

from idlecrews.adapters.base import AgentAdapter
from idlecrews.privacy import PrivacyFilter
from idlecrews.schema import CommPulse, CrewActivity, CrewMember, CrewZone

VALID_ACTIVITIES = {
    "idle", "thinking", "coding", "terminal", "local_ai", "generating", "web",
    "reading", "visual_qa", "planning", "commanding", "communicating", "waiting",
}


def _stable_color(cid: str) -> int:
    return hashlib.md5(cid.encode("utf-8")).digest()[0] % 6


@dataclass
class _PushEntry:
    member: CrewMember
    raw_name: str
    raw_project: str
    raw_detail: str
    expires_at: float
    expires_mono: float = 0.0
    use_mono: bool = True
    decayed_at: Optional[float] = None


class WebhookAdapter(AgentAdapter):
    """Stores ephemeral pushed local-GPU / external-AI crews & AI-to-AI handoff pulses."""

    name = "webhook"

    def __init__(
        self,
        privacy: Optional[PrivacyFilter] = None,
        default_ttl: float = 900.0,
        ready_ttl: float = 3600.0,
        working_idle_decay_seconds: float = 360.0,
        subagent_retire_seconds: float = 25.0,
    ) -> None:
        self.privacy = privacy or PrivacyFilter()
        self.default_ttl = default_ttl
        self.ready_ttl = ready_ttl
        self.working_idle_decay_seconds = working_idle_decay_seconds
        self.subagent_retire_seconds = subagent_retire_seconds
        self._lock = threading.RLock()
        self._entries: Dict[str, _PushEntry] = {}
        self._removed_at: Dict[str, float] = {}
        self._pending_pulses: List[CommPulse] = []
        self._pulse_seq = 0
        self._cursor_proc_seen: bool = False
        self._cursor_proc_miss: int = 0
        self._last_cursor_proc_check: float = -10.0
        self._cursor_ingest_seq: int = 0

    @staticmethod
    def _is_cursor_process_running() -> Optional[bool]:
        """Return True/False if psutil can inspect processes, or None if unavailable."""
        try:
            import psutil  # type: ignore

            for p in psutil.process_iter(["name"]):
                nm = (p.info.get("name") or "").lower()
                if nm in ("cursor.exe", "cursor", "grok build.exe", "grokbuild.exe", "grok build", "grok-build"):
                    return True
            return False
        except Exception:
            return None

    def get_raw_project(self, cid: str) -> str:
        """Thread-safe lookup of a webhook entry's raw project hint (used by focus-session)."""
        with self._lock:
            ent = self._entries.get(cid)
            return ent.raw_project if ent is not None else ""

    def is_recently_removed(self, cid: str, member_updated_at: float, now: Optional[float] = None) -> bool:
        with self._lock:
            rem_ts = self._removed_at.get(cid)
            if rem_ts is None:
                return False
            cur_now = now if now is not None else time.time()
            if (cur_now - rem_ts) > 600.0:
                self._removed_at.pop(cid, None)
                return False
            # Suppress stale native transcript resurrection until the file gets a newer event than the remove hook!
            return member_updated_at <= (rem_ts + 2.0)

    def _retire_children(self, parent_cid: str, now: float) -> int:
        removed = 0
        for child_id, ent in list(self._entries.items()):
            if ent.member.is_subagent and ent.member.parent_id == parent_cid:
                del self._entries[child_id]
                self._removed_at[child_id] = now
                removed += 1
        return removed

    def _next_pulse_id(self) -> str:
        self._pulse_seq += 1
        return f"wh-p-{self._pulse_seq}"

    def clear_pulses(self) -> None:
        with self._lock:
            self._pending_pulses.clear()

    def ingest_event(self, data: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
        """Upsert a local AI/GPU worker or emit an AI-to-AI handoff pulse (fast & non-blocking; zero OS process scans)."""
        custom_now = now is not None
        now = now if custom_now else time.time()
        mono = time.monotonic()

        with self._lock:
            retire_parent = str(data.get("retire_children_of") or "").strip()[:96]
            if retire_parent:
                n_ret = self._retire_children(retire_parent, now)
                return {"ok": True, "retired_children": n_ret}

            cid = str(data.get("id") or data.get("session_id") or "").strip()[:96]
            if not cid:
                return {"ok": False, "error": "missing id"}

            if data.get("remove") is True:
                self._entries.pop(cid, None)
                self._removed_at[cid] = now
                self._retire_children(cid, now)
                extra_rem = data.get("also_remove")
                if isinstance(extra_rem, list):
                    for xid in extra_rem[:8]:
                        xs = str(xid or "").strip()[:96]
                        if xs:
                            self._entries.pop(xs, None)
                            self._removed_at[xs] = now
                self._prune_removed_at(now)
                return {"ok": True, "removed": cid}

            self._removed_at.pop(cid, None)

            prev = self._entries.get(cid)
            act_raw = str(data.get("activity") or (prev.member.activity if prev else "terminal"))
            activity: CrewActivity = act_raw if act_raw in VALID_ACTIVITIES else "terminal"  # type: ignore[assignment]

            zone_raw = str(data.get("zone") or ("ready" if activity == "idle" else "working"))
            zone: CrewZone = zone_raw if zone_raw in ("working", "ready", "briefing") else "working"  # type: ignore[assignment]

            raw_name = str(data.get("name") or (prev.raw_name if prev else cid[:14]))[:128]
            raw_project = str(data.get("project") or "")[:64] if "project" in data else (prev.raw_project if prev else "")
            if "detail" in data and data.get("detail") is not None:
                raw_detail = str(data.get("detail"))[:160]
            elif zone == "ready":
                raw_detail = "Ready at hub"
            else:
                raw_detail = prev.raw_detail if prev else ""
            source = str(data.get("source") or (prev.member.source if prev else "webhook"))[:32]
            parent_id_raw = data.get("parent_id", prev.member.parent_id if prev else None)
            parent_id = str(parent_id_raw).strip()[:96] if parent_id_raw else None
            is_sub = bool(data.get("is_subagent", bool(parent_id)))
            tool_hint = str(data.get("tool") or (prev.member.tool if prev else "")).strip().lower()
            default_role = (
                "gpu"
                if (activity == "local_ai" or tool_hint in ("ollama", "comfyui", "lmstudio", "gpu"))
                else ("subagent" if is_sub else "captain")
            )
            role = str(data.get("role") or (prev.member.role if prev else default_role)).lower()[:24]
            restarting_turn = bool(
                data.get("new_turn") is True
                or zone == "briefing"
                or (prev is not None and prev.member.zone == "ready" and zone == "working")
            )
            completed_turn = bool(prev is not None and prev.member.zone != "ready" and zone == "ready")
            prev_tasks_done = prev.member.tasks_done if prev else 0
            tasks_done = _safe_int(data.get("tasks_done"), prev_tasks_done + (1 if completed_turn else 0))

            if "progress_pct" in data:
                pct = data.get("progress_pct")
            elif zone == "ready" or restarting_turn:
                pct = None
            else:
                pct = prev.member.progress_pct if prev else None
            if pct is not None:
                try:
                    f_pct = float(pct)
                    pct = max(0.0, min(1.0, f_pct)) if math.isfinite(f_pct) else None
                except (TypeError, ValueError, OverflowError):
                    pct = None

            if zone == "ready" and not is_sub:
                # Parent finished turn -> cleanly retire any orphaned child subagents of this parent
                self._retire_children(cid, now)

            base_ttl = (
                self.subagent_retire_seconds
                if (zone == "ready" and is_sub)
                else (self.ready_ttl if (zone == "ready" and not is_sub) else self.default_ttl)
            )
            try:
                f_ttl = float(data.get("ttl") or base_ttl)
                ttl = f_ttl if math.isfinite(f_ttl) else base_ttl
            except (TypeError, ValueError, OverflowError):
                ttl = base_ttl
            default_steps = (
                (prev.member.turn_steps if prev else 0)
                if zone == "ready"
                else (1 if (prev is None or restarting_turn) else (prev.member.turn_steps + 1))
            )
            member = CrewMember(
                id=cid,
                source=source,
                name=raw_name,
                project=raw_project,
                role=role,
                parent_id=parent_id,
                activity=activity,
                zone=zone,
                detail=raw_detail,
                tool=str(data.get("tool") or (prev.member.tool if prev else source))[:48],
                color_index=_safe_int(data.get("color_index"), prev.member.color_index if prev else _stable_color(cid), min_val=None) % 6,
                is_subagent=is_sub,
                progress_pct=pct,
                progress_done=_safe_int(data.get("progress_done"), 0 if (restarting_turn or zone == "ready") else (prev.member.progress_done if prev else 0)),
                progress_total=_safe_int(data.get("progress_total"), 0 if (restarting_turn or zone == "ready") else (prev.member.progress_total if prev else 0)),
                turn_steps=_safe_int(data.get("turn_steps"), default_steps),
                turn_started_at=now if (prev is None or restarting_turn or not prev.member.turn_started_at) else prev.member.turn_started_at,
                last_user_input_at=now if (prev is None or restarting_turn) else prev.member.last_user_input_at,
                context_tokens=_safe_int(data.get("context_tokens"), prev.member.context_tokens if prev else 0),
                total_input_tokens=_safe_int(data.get("total_input_tokens"), prev.member.total_input_tokens if prev else 0),
                total_output_tokens=_safe_int(data.get("total_output_tokens"), prev.member.total_output_tokens if prev else 0),
                total_cache_read_tokens=_safe_int(data.get("total_cache_read_tokens"), prev.member.total_cache_read_tokens if prev else 0),
                model=str(data.get("model") or (prev.member.model if prev else ""))[:64],
                tasks_done=max(0, tasks_done),
                updated_at=now,
            )
            eff_ttl = max(10.0, min(86400.0, ttl))
            # Prune expired & cap storage so Demo-mode webhook bursts can never grow RAM unboundedly
            for k, entry in list(self._entries.items()):
                expired = (mono >= entry.expires_mono) if (not custom_now and entry.use_mono) else (now >= entry.expires_at)
                if expired:
                    self._entries.pop(k, None)
            if cid not in self._entries and len(self._entries) >= 64:
                oldest_k = min(
                    self._entries.keys(),
                    key=lambda k: self._entries[k].expires_at if custom_now else self._entries[k].expires_mono,
                )
                self._entries.pop(oldest_k, None)
            if source == "cursor" and not custom_now:
                # Increment exact lock-protected sequence so a concurrent unlocked psutil probe in poll() never deletes a fresh relaunch
                self._cursor_ingest_seq += 1
                self._cursor_proc_miss = 0

            self._entries[cid] = _PushEntry(
                member=member,
                raw_name=raw_name,
                raw_project=raw_project,
                raw_detail=raw_detail,
                expires_at=now + eff_ttl,
                expires_mono=mono + eff_ttl,
                use_mono=not custom_now,
            )

            # Optional AI-to-AI handoff pulse (peer_to -> target crew ID or "ARCHIVE")
            peer_to = str(data.get("peer_to") or "").strip()[:96]
            if peer_to:
                pkind = str(data.get("peer_kind") or ("ask_archive" if peer_to == "ARCHIVE" else "ask_live"))
                if pkind not in ("message", "spawn", "report", "ask_live", "ask_archive"):
                    pkind = "ask_live"
                raw_plabel = str(data.get("peer_label") or ("Past Log" if peer_to == "ARCHIVE" else "handoff"))[:128]
                if self.privacy.mode == "minimal" or (self.privacy.mode == "safe" and raw_plabel in ("Past Log", "handoff")):
                    safe_plabel = "Past Log" if peer_to == "ARCHIVE" else (raw_plabel if raw_plabel in ("Past Log", "handoff") else "handoff")
                else:
                    san = self.privacy.sanitize_detail("communicating", raw_plabel)
                    safe_plabel = self.privacy._thai_safe_trim(san, 16) if len(san) > 16 else (san or "handoff")
                self._pending_pulses.append(
                    CommPulse(
                        id=self._next_pulse_id(),
                        from_id=cid,
                        to_id=peer_to,
                        kind=pkind,  # type: ignore[arg-type]
                        label=safe_plabel,
                        created_at=now,
                        ttl=4.8,
                    )
                )
                if len(self._pending_pulses) > 64:
                    self._pending_pulses = self._pending_pulses[-64:]

            return {"ok": True, "id": cid, "active_pushed": len(self._entries)}

    def _prune_removed_at(self, now: float) -> None:
        if not self._removed_at:
            return
        for rk, rts in list(self._removed_at.items()):
            if (now - rts) > 600.0:
                del self._removed_at[rk]
        if len(self._removed_at) > 256:
            oldest = sorted(self._removed_at.items(), key=lambda kv: kv[1])[: len(self._removed_at) - 256]
            for rk, _ in oldest:
                self._removed_at.pop(rk, None)

    def poll(self, now: Optional[float] = None) -> Tuple[List[CrewMember], List[CommPulse]]:
        custom_now = now is not None
        now = now if custom_now else time.time()
        mono = time.monotonic()

        # Run psutil Cursor process probe OUTSIDE self._lock so periodic checks never block concurrent POST /api/event
        need_cursor_check = False
        probe_seq = 0
        if not custom_now:
            with self._lock:
                if (mono - self._last_cursor_proc_check) >= 4.0 and any(
                    e.member.source == "cursor" for e in self._entries.values()
                ):
                    self._last_cursor_proc_check = mono
                    probe_seq = self._cursor_ingest_seq
                    need_cursor_check = True
        cursor_alive: Optional[bool] = self._is_cursor_process_running() if need_cursor_check else None
        if need_cursor_check and not custom_now:
            # Refresh wall/mono timestamps after unlocked OS process scan (cold psutil can take ~1s on Windows)
            now = time.time()
            mono = time.monotonic()

        with self._lock:
            expired = [
                k for k, v in self._entries.items()
                if ((now > v.expires_at) if (custom_now or not v.use_mono) else (mono > v.expires_mono))
            ]
            for k in expired:
                ent_exp = self._entries.pop(k, None)
                if ent_exp is not None and not ent_exp.member.is_subagent:
                    self._retire_children(k, now)

            self._prune_removed_at(now)

            pulses = list(self._pending_pulses)
            self._pending_pulses.clear()

            # Auto-retire leftover Cursor / Grok Build crews ~8s after the desktop app exits
            # (ONLY if a Cursor process was previously observed running & no fresh Cursor hook arrived during the probe!)
            if need_cursor_check:
                self._last_cursor_proc_check = mono
                if cursor_alive is True:
                    self._cursor_proc_seen = True
                    self._cursor_proc_miss = 0
                elif cursor_alive is False and self._cursor_proc_seen and self._cursor_ingest_seq == probe_seq:
                    self._cursor_proc_miss += 1
                    if self._cursor_proc_miss >= 2:
                        for ck in [k for k, e in self._entries.items() if e.member.source == "cursor"]:
                            del self._entries[ck]
                        self._cursor_proc_seen = False
                        self._cursor_proc_miss = 0

            # Propagate active child subagent heartbeats to their parent captain so a captain waiting on a long-running
            # subagent (>90s) never decays & prematurely kills its actively-working child!
            for child_ent in self._entries.values():
                if (
                    child_ent.member.is_subagent
                    and child_ent.member.parent_id
                    and child_ent.member.zone != "ready"
                    and (now - child_ent.member.updated_at) <= self.working_idle_decay_seconds
                ):
                    cap_ent = self._entries.get(child_ent.member.parent_id)
                    if cap_ent is not None and cap_ent.member.zone != "ready":
                        cap_ent.member.updated_at = max(cap_ent.member.updated_at, child_ent.member.updated_at)

            # Pass 1: decay/retire entries safely before building output (prevents KeyError & ghost subagents!)
            decayed_captains: List[str] = []
            for cid_k in list(self._entries.keys()):
                entry = self._entries.get(cid_k)
                if entry is None:
                    continue
                if entry.member.zone == "briefing" and (now - entry.member.last_user_input_at) >= 2.2:
                    entry.member.zone = "working"
                eff_decay = (
                    90.0
                    if (
                        entry.member.source == "cursor"
                        and entry.member.activity == "thinking"
                        and entry.member.turn_steps <= 1
                    )
                    else self.working_idle_decay_seconds
                )
                if (
                    entry.member.zone == "working"
                    and (now - entry.member.updated_at) > eff_decay
                ):
                    entry.member.zone = "ready"
                    entry.member.activity = "idle"
                    entry.raw_detail = "Ready at hub"
                    entry.decayed_at = now
                    if entry.member.is_subagent:
                        entry.expires_at = min(entry.expires_at, now + self.subagent_retire_seconds)
                        entry.expires_mono = min(entry.expires_mono, mono + self.subagent_retire_seconds)
                    else:
                        decayed_captains.append(cid_k)

            # When a captain decays to ready, transition any still-working child subagents cleanly to ready so they
            # linger briefly for subagent_retire_seconds and then retire automatically (zero orphaned working subs, zero ghosts!).
            if decayed_captains:
                cap_set = set(decayed_captains)
                for child_ent in self._entries.values():
                    if child_ent.member.is_subagent and child_ent.member.parent_id in cap_set:
                        if child_ent.member.zone != "ready":
                            child_ent.member.zone = "ready"
                            child_ent.member.activity = "idle"
                            child_ent.raw_detail = "Ready at hub"
                            child_ent.decayed_at = now
                            child_ent.expires_at = min(child_ent.expires_at, now + self.subagent_retire_seconds)
                            child_ent.expires_mono = min(child_ent.expires_mono, mono + self.subagent_retire_seconds)

            for cid_k in list(self._entries.keys()):
                entry = self._entries.get(cid_k)
                if entry is None:
                    continue
                retire_ref = entry.decayed_at if entry.decayed_at is not None else entry.member.updated_at
                if (
                    entry.member.is_subagent
                    and entry.member.zone == "ready"
                    and (now - retire_ref) > self.subagent_retire_seconds
                ):
                    self._entries.pop(cid_k, None)

            # Pass 2: emit only surviving entries
            crews: List[CrewMember] = []
            for entry in list(self._entries.values()):
                m = CrewMember(**entry.member.to_dict())
                m.project = self.privacy.sanitize_project(entry.raw_project)
                is_loc = (m.source == "local_ai" and not m.is_subagent)
                m.name = self.privacy.sanitize_session_name(
                    m.id,
                    entry.raw_name,
                    project=entry.raw_project,
                    is_subagent=m.is_subagent,
                    role=m.role,
                    expanded=False,
                    is_local_station=is_loc,
                )
                m.full_name = self.privacy.sanitize_session_name(
                    m.id,
                    entry.raw_name,
                    project=entry.raw_project,
                    is_subagent=m.is_subagent,
                    role=m.role,
                    expanded=True,
                    is_local_station=is_loc,
                )
                m.detail = self.privacy.sanitize_detail(m.activity, entry.raw_detail)
                m.model = self.privacy.sanitize_model(m.model)
                crews.append(m)

            return crews, pulses
