"""Per-query record of which specialists ran and which files they read."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field


@dataclass
class QueryTrace:
    agents: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    charts: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def used(self, agent_id: str, *sources: str) -> None:
        with self._lock:
            if agent_id not in self.agents:
                self.agents.append(agent_id)
            for source in sources:
                if source not in self.sources:
                    self.sources.append(source)

    def chart(self, name: str) -> None:
        with self._lock:
            if name not in self.charts:
                self.charts.append(name)
