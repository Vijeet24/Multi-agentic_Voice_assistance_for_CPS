"""Start the API: ``python cps_voice_assistant/run_api.py`` (from the repository root)."""

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "multi_agent" / "src"))

from multi_agent.env import load_env  # noqa: E402

if __name__ == "__main__":
    import uvicorn

    load_env()
    uvicorn.run(
        "cps_voice_assistant.backend.app:app",
        host=os.environ.get("API_HOST", "127.0.0.1"),
        port=int(os.environ.get("API_PORT", "8000")),
        reload="--reload" in sys.argv,
    )
