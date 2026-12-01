import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client():
    from cps_voice_assistant.backend.app import app

    with TestClient(app) as test_client:
        yield test_client


def test_health_reports_offline_ready(client):
    body = client.get("/api/health").json()
    assert body["agent_system"] == "ready"
    assert body["mode"] == "offline"
    assert "visualization" in body["agents"]


def test_query_round_trip(client):
    response = client.post("/api/query", json={"query": "Summarize Cognex camera maintenance guidance"})
    assert response.status_code == 200
    body = response.json()
    assert body["agent"] == "maintenance"
    assert "enableLogic" in body["answer"]
    assert body["conversation_id"]
    assert body["sources"] == ["maintainance_doc.txt"] or body["sources"][0].endswith("maintainance_doc.txt")


def test_query_rejects_blank_and_oversized(client):
    assert client.post("/api/query", json={"query": ""}).status_code == 422
    assert client.post("/api/query", json={"query": "   "}).status_code == 422
    assert client.post("/api/query", json={"query": "x" * 2001}).status_code == 422


def test_chart_is_served(client):
    body = client.post("/api/query", json={"query": "Plot historical RFID RSSI trends"}).json()
    assert body["charts"]
    chart = client.get(body["charts"][0])
    assert chart.status_code == 200
    assert chart.headers["content-type"].startswith("image/svg+xml")
    assert client.get("/api/charts/..%2F..%2F.env").status_code == 404


def test_ingest_validates_topic_and_token(client, monkeypatch):
    assert client.post("/api/ingest", json={"topic": "bad/topic", "payload": {}}).status_code == 400
    ok = client.post("/api/ingest", json={"topic": "plc/sensors", "payload": {"Sensor_1": 1}})
    assert ok.status_code == 200
    assert "plc/sensors" in client.get("/api/realtime").json()["topics"]

    monkeypatch.setenv("INGEST_TOKEN", "secret")
    denied = client.post("/api/ingest", json={"topic": "plc/sensors", "payload": {}})
    assert denied.status_code == 401
    allowed = client.post(
        "/api/ingest",
        json={"topic": "plc/sensors", "payload": {}},
        headers={"X-Ingest-Token": "secret"},
    )
    assert allowed.status_code == 200
