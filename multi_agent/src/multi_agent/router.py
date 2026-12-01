"""Offline router: choose the specialist whose data source matches the question."""

import re

from multi_agent.catalog import AGENT_BY_ID, AGENTS, AgentSpec

# Strong intent words outrank device names (a device name appears in many kinds of question).
_BOOST = {
    "visualization": (("plot", "chart", "graph", "visualiz", "draw"), 5),
    "historical": (("histor", "trend", "over time", "uptime", "how often", "how many times", "telemetry"), 3),
    "software": (("tia", "how do i", "how to", "steps", "procedure", "remote desktop", "hmi", "login", "password"), 3),
    "connection": (("path", "topology", "wired", "wiring", "connected to", "ip address", "ip ", "subnet", "power supply"), 3),
    "maintenance": (("maintenance", "maintain", "need attention", "troubleshoot", "what does", "mean"), 3),
    "realtime": (("latest", "current", "live", "right now", "status", "online", "offline", "occupied"), 2),
}
# "Is the CNC connected?" / "Are the APs up?" ask about the present state.
_STATE_QUESTION = re.compile(r"^(is|are|was|were)\b.*\b(connected|online|offline|up|down|reachable|running|occupied|ok)\b")


def _contains(text: str, word: str) -> bool:
    if " " in word or len(word) > 4:
        return word in text
    return re.search(rf"\b{re.escape(word)}\b", text) is not None


def rank_agent(question: str) -> tuple[AgentSpec, int]:
    """Best specialist for the question and its score (0 means nothing matched)."""
    text = question.lower()
    best, best_score = AGENT_BY_ID["realtime"], 0
    for agent in AGENTS:
        score = sum(1 for word in agent.keywords if _contains(text, word))
        words, weight = _BOOST.get(agent.agent_id, ((), 0))
        if any(word in text for word in words):
            score += weight
        if agent.agent_id == "realtime" and _STATE_QUESTION.search(text.strip()):
            score += 4
        if score > best_score:
            best, best_score = agent, score
    return best, best_score


def select_agent(question: str) -> AgentSpec:
    return rank_agent(question)[0]
