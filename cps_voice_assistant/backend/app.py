"""FastAPI layer: UI → /api/query → multi_agent.main.run_query → IndustrialSystemCrew.kickoff."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from cps_voice_assistant.backend.schemas import (
    HealthResponse,
    IngestRequest,
    QueryRequest,
    QueryResponse,
)
from cps_voice_assistant.backend.service import health_status, load_env, run_multi_agent_query

logger = logging.getLogger("cps_voice_assistant")
logging.basicConfig(level=logging.INFO)

load_env()

CHART_NAME = re.compile(r"^chart-[0-9a-f]{12}\.svg$")
DEFAULT_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"


@asynccontextmanager
async def lifespan(app: FastAPI):
    from multi_agent.realtime_feed import start_realtime_feed, stop_realtime_feed

    start_realtime_feed()
    yield
    stop_realtime_feed()


app = FastAPI(title="CPS Voice Assistant API", version="1.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.environ.get("CORS_ORIGINS", DEFAULT_ORIGINS).split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return health_status()


@app.get("/api/realtime")
def realtime() -> dict:
    from multi_agent.realtime_feed import is_connected
    from multi_agent.realtime_store import load_snapshot

    snapshot = load_snapshot()
    snapshot["connected"] = is_connected()
    return snapshot


@app.post("/api/ingest")
def ingest(payload: IngestRequest, x_ingest_token: str | None = Header(default=None)) -> dict:
    """Store one read-only sample (for publishers that cannot reach the MQTT broker)."""
    from multi_agent.realtime_feed import TOPICS
    from multi_agent.realtime_store import record_sample

    expected = os.environ.get("INGEST_TOKEN", "").strip()
    if expected and not secrets.compare_digest(x_ingest_token or "", expected):
        raise HTTPException(status_code=401, detail="Invalid ingest token")
    if payload.topic not in TOPICS:
        raise HTTPException(status_code=400, detail="Unknown realtime topic")
    record_sample(payload.topic, payload.payload, origin="live")
    return {"stored": payload.topic}


@app.get("/api/charts/{name}")
def chart(name: str) -> FileResponse:
    from multi_agent.paths import charts_dir

    if not CHART_NAME.match(name):
        raise HTTPException(status_code=404, detail="Chart not found")
    path = charts_dir() / name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Chart not found")
    return FileResponse(path, media_type="image/svg+xml")


@app.post("/api/query", response_model=QueryResponse)
async def query(payload: QueryRequest) -> QueryResponse:
    text = payload.query.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Query is empty")
    try:
        return await asyncio.get_running_loop().run_in_executor(
            None, lambda: run_multi_agent_query(text, payload.conversation_id)
        )
    except Exception as exc:
        logger.exception("Agent query failed")
        raise HTTPException(status_code=500, detail=f"Agent query failed: {exc}") from exc


dist_dir = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if dist_dir.exists():
    app.mount("/", StaticFiles(directory=dist_dir, html=True), name="ui")
