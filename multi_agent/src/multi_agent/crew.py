"""IndustrialSystemCrew: hierarchical CrewAI crew (manager + six specialists).

``kickoff`` runs the real CrewAI crew when crewai is installed and an OpenAI key is set.
Otherwise (or with ``CREW_MODE=offline``) it falls back to the offline keyword engine in
``offline.py``, which answers from the same data folders without an LLM.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from multi_agent.catalog import AGENT_BY_ID, AGENTS
from multi_agent.datasets import status_dirs
from multi_agent.offline import run_offline
from multi_agent.paths import agent_data_dir
from multi_agent.realtime_feed import is_connected
from multi_agent.trace import QueryTrace

logger = logging.getLogger("multi_agent.crew")

CONFIG_DIR = Path(__file__).resolve().parent / "config"
SPECIALISTS = ("connection", "software", "maintenance", "realtime", "historical", "visualization")


@dataclass(frozen=True)
class CrewResult:
    answer: str
    agent: str
    role: str
    sources: list[str]
    charts: list[str] = field(default_factory=list)
    mode: str = "offline"


def _load_yaml(name: str) -> dict:
    return yaml.safe_load((CONFIG_DIR / name).read_text(encoding="utf-8"))


def has_openai_key() -> bool:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    return bool(key) and not key.startswith("your_")


def crewai_available() -> bool:
    try:
        import crewai  # noqa: F401
    except Exception:
        return False
    return True


def selected_mode() -> str:
    """'crewai' or 'offline', from CREW_MODE (auto|crewai|offline) and the environment."""
    requested = os.environ.get("CREW_MODE", "auto").strip().lower()
    if requested == "offline":
        return "offline"
    ready = crewai_available() and has_openai_key()
    if requested == "crewai" and not ready:
        raise RuntimeError("CREW_MODE=crewai but crewai is not installed or OPENAI_API_KEY is unset")
    return "crewai" if ready else "offline"


class IndustrialSystemCrew:
    """Build with ``IndustrialSystemCrew().crew()`` then ``kickoff(inputs={'user_query': ...})``."""

    def __init__(self) -> None:
        self.agents_config = _load_yaml("agents.yaml")
        self.tasks_config = _load_yaml("tasks.yaml")

    def crew(self) -> "IndustrialSystemCrew":
        return self

    # ---- CrewAI construction -------------------------------------------------------------

    def _llm(self):
        from crewai import LLM

        return LLM(model=os.environ.get("OPENAI_MODEL_NAME", "gpt-4o-mini"), temperature=0.1)

    def build_crewai(self, trace: QueryTrace):
        from crewai import Agent, Crew, Process, Task

        from multi_agent.tools import build_tools

        llm = self._llm()
        tools = build_tools(trace)
        verbose = os.environ.get("CREW_VERBOSE", "0") == "1"
        specialists = [
            Agent(
                config=self.agents_config[agent_id],
                tools=tools[agent_id],
                llm=llm,
                allow_delegation=False,
                verbose=verbose,
                max_iter=6,
            )
            for agent_id in SPECIALISTS
        ]
        manager = Agent(
            config=self.agents_config["manager"],
            llm=llm,
            allow_delegation=True,
            verbose=verbose,
        )
        task = Task(config=self.tasks_config["answer_operator_query"])
        return Crew(
            agents=specialists,
            tasks=[task],
            process=Process.hierarchical,
            manager_agent=manager,
            verbose=verbose,
        )

    # ---- Execution ------------------------------------------------------------------------

    def kickoff(self, inputs: dict) -> CrewResult:
        question = str(inputs.get("user_query", "")).strip()
        if not question:
            raise ValueError("user_query is empty")
        trace = QueryTrace()

        if selected_mode() == "crewai":
            try:
                output = self.build_crewai(trace).kickoff(inputs={"user_query": question})
                return self._result(str(getattr(output, "raw", output)), trace, "crewai")
            except Exception:
                if os.environ.get("CREW_MODE", "auto").lower() == "crewai":
                    raise
                logger.exception("CrewAI run failed; answering with the offline engine")
                trace = QueryTrace()

        answer, agent_id, role = run_offline(question, trace)
        return CrewResult(
            answer=answer,
            agent=agent_id,
            role=role,
            sources=trace.sources,
            charts=trace.charts,
            mode="offline",
        )

    @staticmethod
    def _result(answer: str, trace: QueryTrace, mode: str) -> CrewResult:
        if len(trace.agents) == 1:
            agent_id = trace.agents[0]
            role = AGENT_BY_ID[agent_id].role
        elif trace.agents:
            agent_id = ",".join(trace.agents)
            role = " + ".join(AGENT_BY_ID[a].role for a in trace.agents)
        else:
            agent_id, role = "manager", "Operations manager"
        return CrewResult(
            answer=answer.strip(),
            agent=agent_id,
            role=role,
            sources=trace.sources,
            charts=trace.charts,
            mode=mode,
        )


def readiness() -> dict:
    required = {
        "connection": "connection_setup.txt",
        "software": "software_doc.txt",
        "maintenance": "maintainance_doc.txt",
    }
    missing = [
        f"{agent_id}/{filename}"
        for agent_id, filename in required.items()
        if not (agent_data_dir(agent_id) / filename).exists()
    ]
    if not any(folder.exists() and any(folder.glob("*.csv")) for folder in status_dirs()):
        missing.append("status CSVs (realtime/historical data folders)")
    try:
        mode = selected_mode()
        mode_error = None
    except RuntimeError as exc:
        mode, mode_error = "unavailable", str(exc)

    base = {
        "realtime_connected": is_connected(),
        "agents": [agent.agent_id for agent in AGENTS],
        "mode": mode,
    }
    if missing or mode_error:
        detail = mode_error or "Missing data files: " + ", ".join(missing)
        return {"status": "degraded", "agent_system": "unavailable", "detail": detail, **base}

    detail = (
        "CrewAI hierarchical crew (LLM) is active."
        if mode == "crewai"
        else "Offline engine: answers come straight from each specialist folder (no LLM crew)."
    )
    if is_connected():
        detail += " Realtime MQTT feed is connected."
    return {"status": "ok", "agent_system": "ready", "detail": detail, **base}
