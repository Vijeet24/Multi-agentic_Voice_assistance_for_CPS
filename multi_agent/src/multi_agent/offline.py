"""Offline engine: keyword routing to one specialist, answered from its data folder.

Used when CrewAI is not installed, no OpenAI key is configured, or ``CREW_MODE=offline``.
"""

from __future__ import annotations

from multi_agent.responder import answer_for
from multi_agent.router import select_agent
from multi_agent.trace import QueryTrace


def run_offline(question: str, trace: QueryTrace) -> tuple[str, str, str]:
    """Return (answer, agent_id, role)."""
    agent = select_agent(question)
    answer, _ = answer_for(agent, question, trace)
    return answer, agent.agent_id, agent.role
