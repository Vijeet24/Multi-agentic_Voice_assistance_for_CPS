"""Thin wrapper that calls the existing multi-agent execution path."""

from __future__ import annotations

import logging
import sys
import time
import uuid
from pathlib import Path

from cps_voice_assistant.backend.schemas import HealthResponse, QueryResponse

logger = logging.getLogger("cps_voice_assistant")

REPO_ROOT = Path(__file__).resolve().parents[2]
MULTI_AGENT_SRC = REPO_ROOT / "multi_agent" / "src"

# Make ``import multi_agent`` work even when the package was not pip-installed.
if MULTI_AGENT_SRC.exists() and str(MULTI_AGENT_SRC) not in sys.path:
    sys.path.insert(0, str(MULTI_AGENT_SRC))


def load_env() -> None:
    from multi_agent.env import load_env as _load

    _load()


def health_status() -> HealthResponse:
    from multi_agent.crew import readiness

    return HealthResponse(**readiness())


def run_multi_agent_query(user_query: str, conversation_id: str | None = None) -> QueryResponse:
    from multi_agent.charts import chart_url
    from multi_agent.conversation import respond

    started = time.perf_counter()
    result = respond(user_query, conversation_id or str(uuid.uuid4()))
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    logger.info("query answered by %s (%s) in %d ms", result.agent, result.mode, elapsed_ms)
    return QueryResponse(
        answer=result.answer,
        conversation_id=result.conversation_id,
        duration_ms=elapsed_ms,
        agent=result.agent,
        role=result.role,
        sources=[_display_path(source) for source in result.sources],
        charts=[chart_url(name) for name in result.charts],
        mode=result.mode,
    )


def _display_path(source: str) -> str:
    try:
        return Path(source).resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return Path(source).name
