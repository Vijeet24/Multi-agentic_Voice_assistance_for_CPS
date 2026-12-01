"""CrewAI tools. Every tool is read-only: nothing here writes to a PLC or device."""

from __future__ import annotations

import json

from crewai.tools import BaseTool
from pydantic import BaseModel, Field, PrivateAttr

from multi_agent.charts import chart_url, render_chart
from multi_agent.datasets import (
    TELEMETRY_FILE,
    chart_rows,
    dataset_files,
    history_report,
    latest_report,
    select,
    status_dirs,
)
from multi_agent.documents import read_text, relevant_paragraphs
from multi_agent.paths import agent_data_dir
from multi_agent.realtime_feed import is_connected
from multi_agent.realtime_store import focus_topics, load_snapshot
from multi_agent.trace import QueryTrace


class QueryInput(BaseModel):
    query: str = Field(..., description="The operator's question, or the specific facts you need.")


class TracedTool(BaseTool):
    """Base tool that records which specialist ran and which files it read."""

    _trace: QueryTrace = PrivateAttr()
    _agent_id: str = PrivateAttr()

    def bind(self, trace: QueryTrace, agent_id: str) -> "TracedTool":
        self._trace = trace
        self._agent_id = agent_id
        return self


class DocumentSearchTool(TracedTool):
    name: str = "search_document"
    description: str = "Search this specialist's reference document."
    args_schema: type[BaseModel] = QueryInput
    _filename: str = PrivateAttr()

    def for_file(self, filename: str) -> "DocumentSearchTool":
        self._filename = filename
        return self

    def _run(self, query: str) -> str:
        source = agent_data_dir(self._agent_id) / self._filename
        self._trace.used(self._agent_id, str(source))
        document = read_text(self._agent_id, self._filename)
        if not document.strip():
            return f"The document {self._filename} is empty or missing."
        if len(document) <= 12000:
            return document
        return "\n\n".join(relevant_paragraphs(query, document, limit=5))


class RealtimeStatusTool(TracedTool):
    name: str = "read_realtime_status"
    description: str = (
        "Return the newest recorded sample (UTC time, age, live/stale, source file, values) for the device "
        "groups named in the query: access points, device reachability, stock sensors, RFID, "
        "MV540, Cognex, CNC, robots. Plus live MQTT topics when the broker feed is running."
    )
    args_schema: type[BaseModel] = QueryInput

    def _run(self, query: str) -> str:
        report = latest_report("realtime", query)
        self._trace.used("realtime", *sorted({entry["path"] for entry in report.values()}))
        snapshot = load_snapshot()
        live_topics = snapshot.get("topics") or {}
        if live_topics:
            wanted = [name for name in focus_topics(query) if name in live_topics] or list(live_topics)
            report["live_mqtt"] = {
                "updated_at": snapshot.get("updated_at"),
                "topics": {name: live_topics[name] for name in wanted},
            }
        if not report:
            return "No status samples were found in the realtime folder. Say so; do not guess values."
        return json.dumps({"broker_connected": is_connected(), "devices": report}, indent=2)


class HistoricalQueryTool(TracedTool):
    name: str = "query_historical_data"
    description: str = (
        "Summarize recorded device history for the device groups named in the query (access "
        "points, device reachability, stock sensors, RFID, MV540, Cognex, CNC, robots): time "
        "span, sample count, True/False counts and state-change times per field, numeric "
        "ranges, and distinct text values. Mention field names to narrow the summary."
    )
    args_schema: type[BaseModel] = QueryInput

    def _run(self, query: str) -> str:
        focus = [word for word in query.replace(",", " ").split() if "_" in word]
        report = history_report("historical", query, focus or None)
        self._trace.used(
            self._agent_id, *sorted({p for entry in report.values() for p in entry["paths"]})
        )
        if not report:
            return "The historical folder has no device history."
        return json.dumps(report, indent=2)


class ChartTool(TracedTool):
    name: str = "plot_historical_chart"
    description: str = (
        "Draw a line chart of recorded device history matching the query (device or field "
        "names, e.g. 'RFID1_enableLogic' or 'EdgePC PLC_Principal'). Booleans are plotted as "
        "1/0. Returns a markdown image link that must be copied verbatim into the final answer."
    )
    args_schema: type[BaseModel] = QueryInput

    def _run(self, query: str) -> str:
        rows = chart_rows("historical", query)
        self._trace.used(
            "visualization",
            *(
                str(folder / name)
                for folder in status_dirs()
                for name in [
                    *(p.name for d in select(query) for p in dataset_files(folder, d)),
                    TELEMETRY_FILE,
                ]
                if (folder / name).exists()
            ),
        )
        name = render_chart(rows, f"Recorded history: {query[:60]}")
        if not name:
            return "No numeric rows match that query, so no chart was drawn."
        self._trace.chart(name)
        return (
            "Chart created. Include this line exactly in the answer:\n"
            f"![Historical chart]({chart_url(name)})"
        )


def build_tools(trace: QueryTrace) -> dict[str, list[BaseTool]]:
    """Tools per specialist id, all bound to this query's trace."""

    def doc(agent_id: str, filename: str, label: str) -> DocumentSearchTool:
        tool = DocumentSearchTool(
            name=f"search_{agent_id}_document",
            description=f"Search the {label} ({filename}).",
        )
        tool.for_file(filename).bind(trace, agent_id)
        return tool

    return {
        "connection": [doc("connection", "connection_setup.txt", "network and connection setup document")],
        "software": [doc("software", "software_doc.txt", "lab software documentation")],
        "maintenance": [doc("maintenance", "maintainance_doc.txt", "maintenance guidance document")],
        "realtime": [RealtimeStatusTool().bind(trace, "realtime")],
        "historical": [HistoricalQueryTool().bind(trace, "historical")],
        "visualization": [
            HistoricalQueryTool().bind(trace, "visualization"),
            ChartTool().bind(trace, "visualization"),
        ],
    }
