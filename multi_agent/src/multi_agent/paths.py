"""Locations for each specialist's own data folder.

Set ``MULTI_AGENT_DATA_ROOT`` to point the crew at a different ``agents/``
directory (the tests use this so they never touch the real lab data).
"""

import os
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = PACKAGE_ROOT.parent
DEFAULT_AGENTS_ROOT = PACKAGE_ROOT / "agents"


def agents_root() -> Path:
    override = os.environ.get("MULTI_AGENT_DATA_ROOT", "").strip()
    return Path(override) if override else DEFAULT_AGENTS_ROOT


def agent_data_dir(agent_id: str) -> Path:
    return agents_root() / agent_id / "data"


def charts_dir() -> Path:
    path = agent_data_dir("visualization") / "charts"
    path.mkdir(parents=True, exist_ok=True)
    return path
