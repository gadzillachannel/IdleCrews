"""All-in-One Living Studio Demo Adapter with 3 Rim Tool Stations (LOCAL AI, WEB, ARCHIVE).

Showcases a rich multi-agent workspace with 5 Captains + 2 Subagents:
- ML Pipeline walks out to the LOCAL AI Rim Station -> wakes VR-goggled Local AI Sprite, carries result back!
- Research & QA also walks to LOCAL AI Station for Whisper transcription!
- Web Analytics & Browser subagent walk out to the WEB Rim Station -> spinning cyan globe + radar waves!
- Frontend UI walks out to the ARCHIVE Memory Totem -> wakes translucent Ghost Stickman (Past Log)!
- Polite Call-Ping (flying spark -> wait while teammate is busy -> meet face-to-face in Midpoint Huddle Ring!)
- Physical Subagent run-back deliveries + Cozy Procedural Idle Life in the Lounge!
"""

from __future__ import annotations

import time
from typing import Dict, List, Optional, Tuple

from idlecrews.adapters.base import AgentAdapter
from idlecrews.privacy import PrivacyFilter
from idlecrews.schema import CommPulse, CrewActivity, CrewMember


class DemoAdapter(AgentAdapter):
    """Self-running Living Studio simulation faithful to real Antigravity + Rim Tool Station workflows."""

    name = "demo"

    def __init__(self, privacy: Optional[PrivacyFilter] = None) -> None:
        self.privacy = privacy or PrivacyFilter()
        self._pulse_seq = 0
        self.reset()

    def reset(self, now: Optional[float] = None) -> None:
        """Reset demo choreography cleanly to Beat 0 with fresh timers (used whenever switching to Demo Mode!)."""
        now = now if now is not None else time.time()
        self._start = now
        self._last_beat = -1
        self._manual_pulses: List[CommPulse] = []
        self._manual_huddle_stage: Optional[Tuple[str, str, float]] = None
        self._crews: Dict[str, CrewMember] = {
            "demo-ui": CrewMember(
                id="demo-ui",
                source="demo",
                name="Frontend UI",
                project="WebApp",
                role="captain",
                activity="coding",
                zone="working",
                detail="Editing stage.js",
                tool="edit_file",
                color_index=0,
                turn_steps=8,
                turn_started_at=now - 14,
                last_user_input_at=now - 2,
                context_tokens=118400,
                total_input_tokens=14200,
                total_output_tokens=4800,
                total_cache_read_tokens=104200,
                model="demo-model",
                tasks_done=12,
            ),
            "demo-video": CrewMember(
                id="demo-video",
                source="demo",
                name="ML Pipeline",
                project="MLStudio",
                role="captain",
                activity="local_ai",
                zone="working",
                detail="Running ComfyUI GPU",
                tool="run_command",
                color_index=2,
                progress_pct=0.45,
                progress_done=2,
                progress_total=4,
                turn_steps=5,
                turn_started_at=now - 21,
                context_tokens=92100,
                total_input_tokens=9800,
                total_output_tokens=3100,
                total_cache_read_tokens=82300,
                model="demo-model",
                tasks_done=9,
            ),
            "demo-chan": CrewMember(
                id="demo-chan",
                source="demo",
                name="Web Analytics",
                project="MLStudio",
                role="captain",
                activity="planning",
                zone="working",
                detail="Updating plan (2/4)",
                tool="update_steps",
                color_index=1,
                progress_pct=0.50,
                progress_done=2,
                progress_total=4,
                turn_steps=4,
                turn_started_at=now - 12,
                context_tokens=74500,
                total_input_tokens=8400,
                total_output_tokens=2600,
                total_cache_read_tokens=66100,
                model="demo-model",
                tasks_done=7,
            ),
            "demo-res": CrewMember(
                id="demo-res",
                source="demo",
                name="Research & QA",
                project="Research",
                role="captain",
                activity="reading",
                zone="working",
                detail="Reading specs",
                tool="read_file",
                color_index=4,
                turn_steps=6,
                turn_started_at=now - 18,
                context_tokens=68200,
                total_input_tokens=7100,
                total_output_tokens=2300,
                total_cache_read_tokens=61100,
                model="demo-model",
                tasks_done=8,
            ),
            "demo-life": CrewMember(
                id="demo-life",
                source="demo",
                name="Docs & Notes",
                project="Docs",
                role="captain",
                activity="idle",
                zone="ready",
                detail="Ready at hub",
                color_index=5,
                progress_pct=1.0,
                progress_done=4,
                progress_total=4,
                context_tokens=45200,
                total_input_tokens=5100,
                total_output_tokens=1900,
                total_cache_read_tokens=40100,
                model="demo-model",
                tasks_done=5,
                updated_at=now - 62,
            ),
            "demo-sub-browser": CrewMember(
                id="demo-sub-browser",
                source="demo",
                name="Browser",
                project="WebApp",
                role="browser",
                parent_id="demo-ui",
                activity="reading",
                zone="working",
                detail="Checking studio",
                tool="read_file",
                color_index=0,
                is_subagent=True,
                turn_steps=3,
                turn_started_at=now - 8,
                context_tokens=22100,
                total_input_tokens=3200,
                total_output_tokens=850,
                total_cache_read_tokens=18900,
                tasks_done=3,
            ),
            "demo-sub-artist": CrewMember(
                id="demo-sub-artist",
                source="demo",
                name="Art Gen",
                project="MLStudio",
                role="artist",
                parent_id="demo-video",
                activity="generating",
                zone="working",
                detail="Generating keyframe",
                tool="generate_image",
                color_index=2,
                is_subagent=True,
                turn_steps=2,
                turn_started_at=now - 6,
                context_tokens=14800,
                total_input_tokens=2100,
                total_output_tokens=620,
                total_cache_read_tokens=12700,
                tasks_done=2,
            ),
        }

    def _next_pulse_id(self) -> str:
        self._pulse_seq += 1
        return f"demo-p-{self._pulse_seq}"

    def _clear_all_huddles(self) -> None:
        self._manual_huddle_stage = None
        for c in self._crews.values():
            c.consulting_peer_id = None
            c.answering_peer_id = None

    def trigger_action(self, action: str, now: Optional[float] = None) -> None:
        now = now if now is not None else time.time()
        if action == "ask_archive":
            self._clear_all_huddles()
            self._crews["demo-ui"].activity = "communicating"
            self._crews["demo-ui"].zone = "working"
            self._crews["demo-ui"].detail = "Checking past log"
            self._manual_pulses.append(
                CommPulse(
                    id=self._next_pulse_id(),
                    from_id="demo-ui",
                    to_id="ARCHIVE",
                    kind="ask_archive",
                    label="Past Log",
                    created_at=now,
                    ttl=5.2,
                )
            )
        elif action in ("huddle", "ask_live"):
            self._clear_all_huddles()
            a = self._crews["demo-chan"]
            b = self._crews["demo-res"]
            a.zone, a.activity, a.detail = "working", "communicating", "Pinging Research…"
            a.consulting_peer_id = b.id
            b.zone, b.activity, b.detail = "working", "terminal", "Finishing step…"
            b.answering_peer_id = None
            self._manual_huddle_stage = (a.id, b.id, now + 2.2)
            self._manual_pulses.append(
                CommPulse(
                    id=self._next_pulse_id(),
                    from_id=a.id,
                    to_id=b.id,
                    kind="ping",
                    label="call",
                    created_at=now,
                    ttl=2.4,
                )
            )
        elif action == "sub_report":
            sub = self._crews.get("demo-sub-artist") or self._crews.get("demo-sub-browser")
            if sub and sub.parent_id:
                self._manual_pulses.append(
                    CommPulse(
                        id=self._next_pulse_id(),
                        from_id=sub.id,
                        to_id=sub.parent_id,
                        kind="report",
                        label="deliver",
                        created_at=now,
                        ttl=4.0,
                    )
                )
        elif action == "local_ai":
            # Send Video Pipeline straight out to the LOCAL AI Rim Station (wakes VR-goggled Sprite!)
            vid = self._crews["demo-video"]
            vid.consulting_peer_id = None
            vid.answering_peer_id = None
            vid.zone = "working"
            vid.activity = "local_ai"
            vid.progress_pct = 0.60
            vid.detail = "Running ComfyUI GPU"
        elif action == "reset":
            self.reset(now=now)
        elif action == "spawn_subagent":
            # Prioritize unused roles first so Demo NEVER spawns a duplicate 'Artist' next to existing demo-sub-artist!
            roles = ["research", "clone", "browser", "artist"]
            acts: Dict[str, CrewActivity] = {
                "artist": "generating",
                "browser": "web",
                "research": "reading",
                "clone": "coding",
            }
            extras = [k for k in self._crews if k.startswith("demo-sub-extra-")]
            if len(extras) >= 2:
                del self._crews[extras[0]]
            existing_roles = {m.role for m in self._crews.values() if m.is_subagent}
            unused = [r for r in roles if r not in existing_roles]
            role = unused[0] if unused else roles[self._pulse_seq % len(roles)]
            cid = f"demo-sub-extra-{self._pulse_seq + 1}"
            parent = "demo-video" if role in ("artist", "research") else "demo-ui"
            self._crews[cid] = CrewMember(
                id=cid,
                source="demo",
                name="Art Gen" if role == "artist" else role.capitalize(),
                project=self._crews[parent].project,
                role=role,
                parent_id=parent,
                activity=acts[role],
                zone="working",
                detail="Generating keyframe" if role == "artist" else ("Web: live docs" if role == "browser" else "Subagent working"),
                color_index=self._crews[parent].color_index,
                is_subagent=True,
                turn_steps=1,
                turn_started_at=now,
                updated_at=now,
            )
            self._manual_pulses.append(
                CommPulse(
                    id=self._next_pulse_id(),
                    from_id=parent,
                    to_id=cid,
                    kind="spawn",
                    label=role,
                    created_at=now,
                    ttl=3.6,
                )
            )
        elif action == "order":
            c = self._crews["demo-life"]
            c.zone, c.activity, c.detail = "briefing", "thinking", "Getting briefing"
            c.last_user_input_at = now
        elif action == "done":
            c = self._crews["demo-ui"]
            c.consulting_peer_id = None
            c.answering_peer_id = None
            c.zone, c.activity, c.detail, c.progress_pct = "ready", "idle", "Ready at hub", 1.0
        elif action in ("coding", "terminal", "web", "reading", "visual_qa", "planning", "thinking", "generating"):
            c = self._crews["demo-ui"]
            c.consulting_peer_id = None
            c.answering_peer_id = None
            c.activity = action  # type: ignore[assignment]
            c.zone = "working"
            c.detail = "Web: live docs" if action == "web" else f"Running {action}"
            c.progress_pct = 0.65 if action == "planning" else None
            c.progress_done, c.progress_total = (2, 3) if action == "planning" else (0, 0)

    def poll(self, now: Optional[float] = None) -> Tuple[List[CrewMember], List[CommPulse]]:
        now = now if now is not None else time.time()
        elapsed = max(0.0, now - self._start)
        beat = int(elapsed // 5.0)
        pulses: List[CommPulse] = list(self._manual_pulses)
        self._manual_pulses.clear()

        if self._manual_huddle_stage is not None:
            aid, bid, trigger_at = self._manual_huddle_stage
            if now >= trigger_at:
                self._manual_huddle_stage = None
                if (
                    aid in self._crews
                    and bid in self._crews
                    and self._crews[aid].zone == "working"
                    and self._crews[aid].consulting_peer_id == bid
                ):
                    self._crews[bid].answering_peer_id = aid
                    self._crews[bid].activity = "communicating"
                    self._crews[bid].detail = "Huddling with peer"

        if beat != self._last_beat:
            self._last_beat = beat
            phase = beat % 8
            ui = self._crews["demo-ui"]
            vid = self._crews["demo-video"]
            chan = self._crews["demo-chan"]
            res = self._crews["demo-res"]
            life = self._crews["demo-life"]
            sub_b = self._crews.get("demo-sub-browser")

            if phase == 0:
                # Showcase hero moment right away: Frontend coding, ML Pipeline on ComfyUI GPU, Web Analytics planning on MLStudio, Docs chilling in Lounge!
                self._clear_all_huddles()
                ui.zone, ui.activity, ui.detail, ui.turn_started_at = "working", "coding", "Editing stage.js", now - 8
                vid.zone, vid.activity, vid.progress_pct, vid.detail, vid.turn_started_at = "working", "local_ai", 0.50, "Running ComfyUI GPU", now - 12
                chan.zone, chan.activity, chan.progress_pct, chan.detail, chan.turn_started_at = "working", "web", None, "Web: API benchmarks", now - 6
                res.zone, res.activity, res.detail, res.turn_started_at = "working", "reading", "Reading specs", now - 10
                life.zone, life.activity, life.detail = "ready", "idle", "Ready at hub"
                if sub_b:
                    sub_b.activity, sub_b.detail = "reading", "Checking UI docs"

            elif phase == 1:
                vid.activity, vid.progress_pct, vid.detail = "visual_qa", 0.80, "Visual QA: Render"
                chan.zone, chan.activity, chan.detail = "working", "communicating", "Waiting for Research…"
                chan.consulting_peer_id = res.id
                res.zone, res.activity, res.detail = "working", "terminal", "Running tests…"
                res.answering_peer_id = None
                pulses.append(CommPulse(id=self._next_pulse_id(), from_id=chan.id, to_id=res.id, kind="ping", label="call", created_at=now, ttl=2.4))
                if "demo-sub-artist" in self._crews:
                    pulses.append(CommPulse(id=self._next_pulse_id(), from_id="demo-sub-artist", to_id=vid.id, kind="report", label="keyframe", created_at=now, ttl=4.0))
                if sub_b:
                    sub_b.activity, sub_b.detail = "web", "Web: Live dashboard"
                # Organically showcase a live Subagent spawn once per cycle so launch videos capture it automatically!
                if beat == 1 and not any(k.startswith("demo-sub-extra-") for k in self._crews):
                    self.trigger_action("spawn_subagent", now=now)
                    pulses.extend(self._manual_pulses)
                    self._manual_pulses.clear()

            elif phase == 2:
                # 1) Research answers -> BOTH Channel Analytics & Research meet in open Midpoint Huddle Ring!
                # 2) Overlay UI walks to ARCHIVE Totem -> wakes Ghost Stickman (Past Log)!
                # 3) Browser subagent is at the WEB Rim Station pulling live stats!
                res.answering_peer_id = chan.id
                res.activity, res.detail = "communicating", "Huddling face-to-face"
                chan.detail = "Discussing with Research"
                pulses.append(CommPulse(id=self._next_pulse_id(), from_id=ui.id, to_id="ARCHIVE", kind="ask_archive", label="Past Log", created_at=now, ttl=5.2))

            elif phase == 3:
                # 1) Huddle wraps up -> Channel Analytics carries reply back to island (planning 75%)!
                # 2) Research walks over to LOCAL AI Rim Station for Whisper transcription!
                # 3) Browser subagent runs back from WEB Station to hand findings to Overlay UI!
                pulses.append(CommPulse(id=self._next_pulse_id(), from_id=res.id, to_id=chan.id, kind="reply_live", label="reply", created_at=now, ttl=3.8))
                chan.consulting_peer_id = None
                res.answering_peer_id = None
                chan.activity, chan.progress_pct, chan.detail = "planning", 0.75, "Updating plan (3/4)"
                chan.progress_done, chan.progress_total = 3, 4
                res.activity, res.detail = "local_ai", "Whisper transcribe"
                if sub_b:
                    sub_b.activity, sub_b.detail = "reading", "Handing web info"
                    pulses.append(CommPulse(id=self._next_pulse_id(), from_id=sub_b.id, to_id=ui.id, kind="report", label="web", created_at=now, ttl=4.0))

            elif phase == 4:
                # 1) Video Pipeline finishes QA -> carries deliverable to Center HUB & waves!
                # 2) Research carries Whisper transcript back from LOCAL AI Station to Research island!
                # 3) Personal Notes gets a brief user briefing at HUB!
                vid.zone, vid.activity, vid.progress_pct, vid.detail = "ready", "idle", 1.0, "Ready at hub"
                res.activity, res.detail = "reading", "Reviewing Whisper"
                life.zone, life.activity, life.detail, life.last_user_input_at = "briefing", "thinking", "Getting briefing", now

            elif phase == 5:
                # 1) Web Analytics finishes plan -> joins ML Pipeline chilling in Lounge!
                # 2) Docs & Notes heads out to Docs island to work!
                # 3) Frontend UI walks to WEB Rim Station to look up API docs!
                self._clear_all_huddles()
                chan.zone, chan.activity, chan.progress_pct, chan.detail = "ready", "idle", 1.0, "Ready at hub"
                chan.progress_done, chan.progress_total = 4, 4
                life.zone, life.activity, life.detail = "working", "reading", "Organizing notes"
                ui.activity, ui.detail = "web", "Web: Canvas 2D API"

            elif phase == 6:
                vid.zone, vid.activity, vid.progress_pct, vid.detail, vid.turn_started_at = "working", "local_ai", 0.35, "Running ComfyUI GPU", now
                ui.activity, ui.detail = "coding", "Editing stage.js"
                life.zone, life.activity, life.progress_pct, life.detail = "ready", "idle", 1.0, "Ready at hub"
                life.updated_at = now - 60
                if "demo-sub-artist" in self._crews:
                    pulses.append(CommPulse(id=self._next_pulse_id(), from_id="demo-sub-artist", to_id=vid.id, kind="report", label="render", created_at=now, ttl=4.0))

            else:
                self._clear_all_huddles()
                chan.zone, chan.activity, chan.progress_pct, chan.detail = "working", "web", None, "Web: Release notes"
                vid.progress_pct = 0.75
                res.activity, res.detail = "reading", "Reading specs"

        out: List[CrewMember] = []
        for c in self._crews.values():
            if c.zone == "briefing" and (now - c.last_user_input_at) >= 2.2:
                c.zone = "working"
            if c.zone != "ready":
                c.updated_at = now
            copy = CrewMember(**c.to_dict())
            copy.project = self.privacy.sanitize_project(c.project)
            copy.name = self.privacy.sanitize_session_name(
                c.id, c.name, project=c.project, is_subagent=c.is_subagent, role=c.role, expanded=False
            )
            copy.full_name = self.privacy.sanitize_session_name(
                c.id, c.name, project=c.project, is_subagent=c.is_subagent, role=c.role, expanded=True
            )
            copy.detail = self.privacy.sanitize_detail(c.activity, c.detail, allow_demo=True)
            copy.model = self.privacy.sanitize_model(c.model)
            out.append(copy)

        out.sort(key=lambda c: (c.is_subagent, c.project or "zzz", c.id))
        return out, pulses
