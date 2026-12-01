from typing import Any, Optional

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    conversation_id: Optional[str] = Field(default=None, max_length=100)


class QueryResponse(BaseModel):
    answer: str
    conversation_id: Optional[str] = None
    duration_ms: Optional[int] = None
    agent: Optional[str] = None
    role: Optional[str] = None
    sources: list[str] = Field(default_factory=list)
    charts: list[str] = Field(default_factory=list)
    mode: Optional[str] = None


class HealthResponse(BaseModel):
    status: str
    agent_system: str
    detail: Optional[str] = None
    realtime_connected: bool = False
    agents: list[str] = Field(default_factory=list)
    mode: Optional[str] = None


class IngestRequest(BaseModel):
    topic: str = Field(..., min_length=1)
    payload: dict[str, Any]
