"""Abstract adapter interface so IdleCrews stays agent-agnostic."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List, Optional, Tuple

from idlecrews.schema import CommPulse, CrewMember


class AgentAdapter(ABC):
    """Produces normalized CrewMember states and transient CommPulse events."""

    name: str = "base"

    @abstractmethod
    def poll(self, now: Optional[float] = None) -> Tuple[List[CrewMember], List[CommPulse]]:
        """Collect current crew states and any new communication pulses."""
        raise NotImplementedError
