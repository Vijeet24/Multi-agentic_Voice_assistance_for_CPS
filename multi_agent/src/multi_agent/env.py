"""Load ``.env`` from the repository root and ``multi_agent/`` (existing variables win)."""

from __future__ import annotations

import os

from multi_agent.paths import PACKAGE_ROOT, REPO_ROOT


def load_env() -> None:
    for env_path in (REPO_ROOT / ".env", PACKAGE_ROOT / ".env"):
        if not env_path.exists():
            continue
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
