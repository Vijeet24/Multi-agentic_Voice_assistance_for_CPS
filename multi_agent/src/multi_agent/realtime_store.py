"""Live samples land in the realtime agent's folder and the historical log."""

from __future__ import annotations

import csv
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from multi_agent.paths import agent_data_dir

_LOCK = threading.Lock()
_MAX_HISTORY_ROWS = 5000

_TOPIC_FOCUS = {
    "rfid": "icps/rfid",
    "occupancy": "plc/sensors",
    "sensor": "plc/sensors",
    "robot": "icps/robots",
    "scout": "icps/robots",
    "rosie": "icps/robots",
    "cnc": "cnc/status",
    "door": "cnc/status",
    "cognex": "icps/cognex",
    "camera": "icps/cognex",
    "device": "icps/device_status",
    "access point": "icps/ap_status",
    "ap1": "icps/ap_status",
    "mv540": "icps/mv540",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _realtime_path() -> Path:
    path = agent_data_dir("realtime")
    path.mkdir(parents=True, exist_ok=True)
    return path / "current_data.json"


def _history_path() -> Path:
    path = agent_data_dir("historical")
    path.mkdir(parents=True, exist_ok=True)
    return path / "historical_data.csv"


def load_snapshot() -> dict:
    path = _realtime_path()
    if not path.exists():
        return {"live": False, "updated_at": None, "topics": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def focus_topics(question: str) -> list[str]:
    text = question.lower()
    found = [topic for word, topic in _TOPIC_FOCUS.items() if word in text]
    if found:
        return list(dict.fromkeys(found))
    return list(load_snapshot().get("topics", {}))


def record_sample(topic: str, payload: dict, *, origin: str = "live") -> None:
    """Store one read-only sample. This never writes to a PLC."""
    received_at = _now()
    with _LOCK:
        snapshot = load_snapshot()
        topics = snapshot.setdefault("topics", {})
        topics[topic] = {"received_at": received_at, "payload": payload}
        snapshot["live"] = origin == "live"
        snapshot["updated_at"] = received_at
        snapshot["origin"] = origin
        _write_json(_realtime_path(), snapshot)
        _append_history(topic, payload, received_at, origin)


def _write_json(path: Path, payload: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    temporary.replace(path)


def _append_history(topic: str, payload: dict, received_at: str, origin: str) -> None:
    path = _history_path()
    rows = []
    if path.exists():
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
    for metric, value, note in _flatten(topic, payload):
        rows.append(
            {
                "timestamp": received_at,
                "origin": origin,
                "source": topic,
                "metric": metric,
                "value": value,
                "unit": "",
                "note": note,
            }
        )
    fieldnames = ["timestamp", "origin", "source", "metric", "value", "unit", "note"]
    tail = rows[-_MAX_HISTORY_ROWS:]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(tail)


def _flatten(topic: str, payload: dict, prefix: str = "") -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    for key, value in payload.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            rows.extend(_flatten(topic, value, f"{name}."))
        elif isinstance(value, (str, int, float, bool)) or value is None:
            rows.append((name, "" if value is None else str(value), topic))
    return rows[:40]
