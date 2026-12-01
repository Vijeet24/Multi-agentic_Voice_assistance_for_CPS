"""Offline engine: build an answer strictly from the selected agent's data folder."""

from __future__ import annotations

import json
import os
import urllib.request
from functools import lru_cache
from pathlib import Path

import yaml

from multi_agent.catalog import AgentSpec
from multi_agent.charts import chart_url, render_chart
from multi_agent.datasets import (
    chart_rows,
    history_report,
    latest_report,
    select,
    status_dirs,
)
from multi_agent.documents import read_text, relevant_paragraphs
from multi_agent.paths import agent_data_dir
from multi_agent.realtime_store import focus_topics, load_snapshot
from multi_agent.trace import QueryTrace

CONFIG_DIR = Path(__file__).resolve().parent / "config"


def answer_for(
    agent: AgentSpec, question: str, trace: QueryTrace | None = None, history: str = ""
) -> tuple[str, list[str]]:
    chart_name = None
    if agent.agent_id == "realtime":
        draft, sources = _realtime_answer(question)
    elif agent.agent_id == "historical":
        draft, sources = _history_answer(question)
    elif agent.agent_id == "visualization":
        draft, sources = _history_answer(question, title="Visualization specialist")
        chart_name = render_chart(chart_rows("historical", question), _chart_title(question))
        if chart_name:
            draft += "\n\nThe chart plots True as 1 and False as 0."
    else:
        draft, sources = _document_answer(agent, question)
    answer = _phrase_with_model(agent.agent_id, agent.role, question, draft, history) or draft
    if trace is not None:
        trace.used(agent.agent_id, *sources)
    if chart_name:
        if trace is not None:
            trace.chart(chart_name)
        answer += f"\n\n![Historical chart]({chart_url(chart_name)})"
    return answer, sources


def _chart_title(question: str) -> str:
    labels = [dataset.name.replace("_", " ") for dataset in select(question)]
    if len(labels) > 3:
        return "Recorded device history"
    return "Recorded history: " + ", ".join(labels)


def _document_answer(agent: AgentSpec, question: str) -> tuple[str, list[str]]:
    filename = agent.data_files[0]
    document = read_text(agent.agent_id, filename)
    source = str(agent_data_dir(agent.agent_id) / filename)
    if not document.strip():
        return (f"{agent.role} has no document in its data folder yet.", [source])
    body = "\n\n".join(relevant_paragraphs(question, document))
    return (f"**{agent.role}**\n\n{body}", [source])


def _fmt(values: dict[str, str], limit: int = 14) -> str:
    items = list(values.items())
    shown = ", ".join(f"`{key}`={value}" for key, value in items[:limit])
    return shown + (f" (+{len(items) - limit} more)" if len(items) > limit else "")


def _stock_line(values: dict[str, str]) -> str:
    occupied = [k.split("_")[1] for k, v in values.items() if k.endswith("_value") and v == "True"]
    missing = [k.split("_")[1] for k, v in values.items() if k.endswith("_connected") and v == "False"]
    line = "occupied slots: " + (", ".join(occupied) if occupied else "none")
    if missing:
        line += "; sensors not connected: " + ", ".join(missing)
    return line


def _realtime_answer(question: str) -> tuple[str, list[str]]:
    report = latest_report("realtime", question)
    lines = []
    for name, entry in report.items():
        values = entry["values"]
        detail = _stock_line(values) if name == "stock_sensors" else _fmt(values)
        when = "live" if entry["freshness"] == "live" else "last recorded"
        lines.append(
            f"- **{entry['label']}**, {when} {entry['sample_time']} ({entry['age']}, "
            f"{entry['file']}): {detail}"
        )
    sources = sorted({entry["path"] for entry in report.values()})
    if report and all(entry["freshness"] == "stale" for entry in report.values()):
        lines.append(
            "\nNote: no device group has reported recently; these are the last recorded values."
        )
    snapshot = load_snapshot()
    topics = snapshot.get("topics") or {}
    for topic in [t for t in focus_topics(question) if t in topics]:
        summary = describe_payload(topics[topic].get("payload", {}))
        lines.append(f"- **Live MQTT {topic}** at {topics[topic].get('received_at')}: {summary}")
    if not lines:
        return (
            "The real-time status analyst found no status samples in its data folder.",
            [str(folder) for folder in status_dirs()],
        )
    return ("**Real-time status analyst** (UTC)\n\n" + "\n".join(lines), sources)


def _flag_value(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _describe_device(name: str, values: dict) -> str:
    """One readable phrase for a device's status dict (RFID reader, camera, robot, ...)."""
    parts = []
    if "enableLogic" in values:
        parts.append("online" if values["enableLogic"] else "**offline**")
    for key, value in values.items():
        if "error" in key.lower() and value and not key.lower().endswith("id"):
            detail = values.get(key.replace("Error", "ErrorMsg")) or values.get(f"{key}ID")
            parts.append(f"**{key}**" + (f" ({detail})" if detail and detail is not value else ""))
    active = [
        key for key, value in values.items()
        if value is True and key != "enableLogic" and "error" not in key.lower()
    ]
    if active:
        parts.append("active: " + ", ".join(f"`{key}`" for key in active[:6]))
    scalars = [
        f"{key} {_flag_value(value)}" for key, value in values.items()
        if not isinstance(value, (bool, dict, list)) and "error" not in key.lower()
        and value not in ("", None) and key.lower() not in {"readdatalen"}
    ]
    if scalars and not parts:
        parts.append(", ".join(scalars[:4]))
    if not parts:
        parts.append("idle, no errors")
    return f"{name}: " + "; ".join(parts)


def describe_payload(payload: object) -> str:
    """Turn a raw MQTT payload into a short sentence instead of a JSON dump."""
    if not isinstance(payload, dict) or not payload:
        return "no values in the sample"
    devices = {k: v for k, v in payload.items() if isinstance(v, dict)}
    plain = {k: v for k, v in payload.items() if not isinstance(v, dict)}
    pieces = []
    if devices and all({"value", "connected"} <= set(v) for v in devices.values()):
        occupied = [k.split("_")[-1] for k, v in devices.items() if v.get("value") is True]
        missing = [k.split("_")[-1] for k, v in devices.items() if v.get("connected") is False]
        pieces.append("occupied slots: " + (", ".join(occupied) if occupied else "none"))
        pieces.append(
            "sensors not connected: " + ", ".join(missing) if missing
            else f"all {len(devices)} sensors connected"
        )
    else:
        pieces.extend(_describe_device(name, values) for name, values in list(devices.items())[:8])
    for key, value in list(plain.items())[:8]:
        if key.lower().endswith(("time", "timestamp")):
            continue
        pieces.append(f"{key}: **{_flag_value(value)}**")
    return "; ".join(pieces) or "no values in the sample"


def _history_answer(question: str, title: str = "Historical analysis specialist") -> tuple[str, list[str]]:
    report = history_report("historical", question)
    if not report:
        return (f"**{title}**\n\nNo device history was found.", [str(f) for f in status_dirs()])
    blocks = []
    for name, entry in report.items():
        notes, steady_true, steady_false = [], [], []
        for column, stats in entry["columns"].items():
            if stats["type"] == "boolean" and stats["changes"]:
                when = stats["change_times"][-1].split(" -> ")[0]
                notes.append(
                    f"`{column}` True in {stats['true']}/{stats['true'] + stats['false']} samples, "
                    f"{stats['changes']} change(s), last change {when}, now {stats['last']}"
                )
            elif stats["type"] == "boolean":
                (steady_true if stats["last"] == "True" else steady_false).append(column)
            elif stats["type"] == "text" and len(stats["distinct"]) > 1:
                notes.append(f"`{column}` values: " + ", ".join(list(stats["distinct"])[:4]))
        if steady_false and len(steady_false) <= 8:
            notes.append("always False: " + ", ".join(f"`{c}`" for c in steady_false))
        steady = "; ".join(notes[:8]) if notes else "all fields steady"
        blocks.append(
            f"- **{entry['label']}**: {entry['samples']} samples, {entry['from']} to {entry['to']}. {steady}"
        )
    paths = sorted({p for entry in report.values() for p in entry["paths"]})
    return (f"**{title}** (UTC)\n\n" + "\n".join(blocks), paths)


@lru_cache(maxsize=1)
def _agent_prompts() -> dict:
    try:
        return yaml.safe_load((CONFIG_DIR / "agents.yaml").read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _phrase_with_model(
    agent_id: str, role: str, question: str, draft: str, history: str = ""
) -> str | None:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key or api_key.startswith("your_"):
        return None
    prompt = _agent_prompts().get(agent_id, {})
    model = os.environ.get("OPENAI_MODEL_NAME", "gpt-4o-mini")
    body = {
        "model": model,
        "temperature": 0.1,
        "messages": [
            {
                "role": "system",
                "content": (
                    f"You are the {role} of the I-CPS lab voice assistant.\n"
                    f"Goal: {prompt.get('goal', '').strip()}\n\n{prompt.get('backstory', '').strip()}\n\n"
                    "Answer only from the supplied evidence. If it does not contain the fact, "
                    "say so. Talk like a friendly, knowledgeable lab colleague in a spoken "
                    "conversation: answer the question directly in the first sentence, use "
                    "plain sentences rather than raw field dumps, keep it short enough to read "
                    "aloud, and end with a brief offer of a natural next step when useful. "
                    "Use the earlier conversation to resolve words like 'it' or 'that'."
                ),
            },
            {"role": "user", "content": f"Question:\n{question}\n\nEvidence:\n{draft}"},
        ],
    }
    request = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
        text = payload["choices"][0]["message"]["content"].strip()
        return text or None
    except Exception:
        return None

