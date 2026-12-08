"""Universal Local-AI / GPU Worker / AI-to-AI Push Adapter (`POST /api/event`).

Lets any local GPU pipeline (ComfyUI, Ollama, LM Studio, FFmpeg/DaVinci scripts,
n8n, Claude Code hooks, or AI-to-AI chains) appear on the same 3D stage alongside
Antigravity sessions via a single tiny HTTP JSON POST (0 extra AI tokens!).
"""

from __future__ import annotations

import hashlib
import math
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


class WebhookAdapter(AgentAdapter):
    """Stores ephemeral pushed local-GPU / external-AI crews & AI-to-AI handoff pulses."""

    name = "webhook"

    def __init__(self, privacy: Optional[PrivacyFilter] = None, default_ttl: float = 900.0, ready_ttl: float = 3600.0) -> None:
        self.privacy = privacy or PrivacyFilter()
        self.default_ttl = default_ttl
        self.ready_ttl = ready_ttl
        self._entries: Dict[str, _PushEntry] = {}
        self._pending_pulses: List[CommPulse] = []
        self._pulse_seq = 0

    def _next_pulse_id(self) -> str:
        self._pulse_seq += 1
        return f"wh-p-{self._pulse_seq}"

    def clear_pulses(self) -> None:
        self._pending_pulses.clear()

    def ingest_event(self, data: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
        """Upsert a local AI/GPU worker or emit an AI-to-AI handoff pulse."""
        custom_now = now is not None
        now = now if custom_now else time.time()
        mono = time.monotonic()
        cid = str(data.get("id") or data.get("session_id") or "").strip()[:96]
        if not cid:
            return {"ok": False, "error": "missing id"}

        if data.get("remove") is True:
            self._entries.pop(cid, None)
            return {"ok": True, "removed": cid}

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

        base_ttl = self.ready_ttl if (zone == "ready" and not is_sub) else self.default_ttl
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

    def poll(self, now: Optional[float] = None) -> Tuple[List[CrewMember], List[CommPulse]]:
        custom_now = now is not None
        now = now if custom_now else time.time()
        mono = time.monotonic()
        expired = [
            k for k, v in self._entries.items()
            if ((now > v.expires_at) if (custom_now or not v.use_mono) else (mono > v.expires_mono))
        ]
        for k in expired:
            del self._entries[k]

        pulses = list(self._pending_pulses)
        self._pending_pulses.clear()

        crews: List[CrewMember] = []
        for entry in self._entries.values():
            if entry.member.zone == "briefing" and (now - entry.member.last_user_input_at) >= 2.2:
                entry.member.zone = "working"
            m = CrewMember(**entry.member.to_dict())
            m.project = self.privacy.sanitize_project(entry.raw_project)
            m.name = self.privacy.sanitize_session_name(
                m.id, entry.raw_name, project=entry.raw_project, is_subagent=m.is_subagent, role=m.role, expanded=False
            )
            m.full_name = self.privacy.sanitize_session_name(
                m.id, entry.raw_name, project=entry.raw_project, is_subagent=m.is_subagent, role=m.role, expanded=True
            )
            m.detail = self.privacy.sanitize_detail(m.activity, entry.raw_detail)
            crews.append(m)

        return crews, pulses
