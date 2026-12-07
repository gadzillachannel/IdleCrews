"""Agent-agnostic data models shared between adapters, world engine, and 3D UI."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Literal, Optional

CrewActivity = Literal[
    "idle",
    "thinking",
    "coding",
    "terminal",
    "local_ai",
    "generating",
    "web",
    "reading",
    "visual_qa",
    "planning",
    "commanding",
    "communicating",
    "waiting",
]

CrewZone = Literal["working", "ready", "briefing"]


@dataclass
class CrewMember:
    """Represents a single session captain or spawned subagent mini-crew."""

    id: str
    source: str  # e.g. "antigravity", "claude-code", "demo"
    name: str  # compact short label for default 3D view
    full_name: str = ""  # privacy-safe full title shown when hovering over crew
    project: str = ""
    role: str = "captain"  # "captain", "browser", "research", "artist", "clone", "subagent"
    parent_id: Optional[str] = None
    consulting_peer_id: Optional[str] = None  # Non-null while waiting on / huddling with another session
    answering_peer_id: Optional[str] = None   # Non-null when this session is actively answering a peer's call
    activity: CrewActivity = "idle"
    zone: CrewZone = "working"
    detail: str = ""
    tool: str = ""
    color_index: int = 0
    is_subagent: bool = False
    progress_pct: Optional[float] = None  # Real 0..1 ONLY when update_steps exists; None otherwise
    progress_done: int = 0
    progress_total: int = 0
    turn_steps: int = 0
    turn_started_at: float = 0.0
    last_user_input_at: float = 0.0
    context_tokens: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_read_tokens: int = 0
    model: str = ""
    tasks_done: int = 0
    updated_at: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class CommPulse:
    """A transient visual interaction between crews or with the Archive Memory Totem."""

    id: str
    from_id: str
    to_id: str  # target session id, or "ARCHIVE" when consulting an offline/closed session
    kind: Literal["message", "ping", "spawn", "report", "ask_live", "ask_archive", "reply_live"] = "message"
    label: str = ""
    created_at: float = 0.0
    ttl: float = 4.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class WorldSnapshot:
    """Complete lightweight state pushed to the 3D stage renderer."""

    mode: Literal["live", "demo"]
    timestamp: float
    crews: List[CrewMember] = field(default_factory=list)
    pulses: List[CommPulse] = field(default_factory=list)
    stats: Dict[str, Any] = field(default_factory=dict)
    telemetry: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "timestamp": self.timestamp,
            "crews": [c.to_dict() for c in self.crews],
            "pulses": [p.to_dict() for p in self.pulses],
            "stats": self.stats,
            "telemetry": self.telemetry,
        }
