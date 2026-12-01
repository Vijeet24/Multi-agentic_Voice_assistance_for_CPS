from pathlib import Path

import yaml

from multi_agent.catalog import AGENT_BY_ID
from multi_agent.charts import render_chart
from multi_agent.datasets import DATASET_BY_NAME, chart_rows, history_report, latest_report, samples
from multi_agent.main import run_query
from multi_agent.paths import charts_dir
from multi_agent.realtime_store import load_snapshot, record_sample
from multi_agent.responder import answer_for
from multi_agent.router import select_agent

CONFIG = Path(__file__).resolve().parents[2] / "multi_agent" / "src" / "multi_agent" / "config"


def test_questions_reach_the_matching_agent():
    cases = {
        "How are the RFID sensors connected to the PLC?": "connection",
        "What is the IP address of the PLC?": "connection",
        "How is the barcode reader connected?": "connection",
        "How do I access TIA Portal from Workstation 2?": "software",
        "How do I test the Cognex camera?": "software",
        "What does enableLogic mean for the RFID reader?": "maintenance",
        "Which stock rack slots are occupied right now?": "realtime",
        "Is the CNC connected?": "realtime",
        "What is the current status of the robots?": "realtime",
        "How often did RFID1 go offline?": "historical",
        "Show the history of device reachability": "historical",
        "Plot RFID1_enableLogic over time": "visualization",
    }
    for question, agent_id in cases.items():
        assert select_agent(question).agent_id == agent_id, question


def test_prompts_cover_every_specialist_and_their_sources():
    agents = yaml.safe_load((CONFIG / "agents.yaml").read_text(encoding="utf-8"))
    assert set(agents) == {"manager", *AGENT_BY_ID}
    assert "AP4 (S3)" in agents["connection"]["backstory"]
    assert "HMI_DATA [DB13]" in agents["software"]["backstory"]
    assert "system_telemetry_log.csv" in agents["realtime"]["backstory"]
    tasks = yaml.safe_load((CONFIG / "tasks.yaml").read_text(encoding="utf-8"))
    assert "{user_query}" in tasks["answer_operator_query"]["description"]


def test_software_answer_includes_test_procedure():
    answer, sources = answer_for(AGENT_BY_ID["software"], "How do I test the Cognex camera?")
    assert "Trigger Enable" in answer
    assert sources[0].endswith("software_doc.txt")


def test_connection_answer_gives_signal_path():
    result = run_query("How is the barcode reader connected?")
    assert result.agent == "connection"
    assert "AP3" in result.answer


def test_samples_merge_device_csv_and_telemetry_log():
    rows = samples("realtime", DATASET_BY_NAME["cnc_status"])
    files = {row["file"] for row in rows}
    assert files == {"cnc_status.csv", "system_telemetry_log.csv"}
    assert rows == sorted(rows, key=lambda row: row["ts"])
    # Prefixed telemetry columns are renamed to the device CSV's field names.
    cognex = samples("realtime", DATASET_BY_NAME["cognex_status"])
    assert any("error" in row["values"] for row in cognex)


def test_latest_report_uses_newest_sample_with_utc_time():
    report = latest_report("realtime", "Is the CNC connected?")
    entry = report["cnc_status"]
    assert entry["sample_time"].endswith("+00:00")
    assert entry["file"] == "system_telemetry_log.csv"
    assert entry["values"]["connected"] == "True"


def test_realtime_answer_lists_occupied_slots():
    result = run_query("Which stock rack slots are occupied right now?")
    assert result.agent == "realtime"
    assert "occupied slots: 1, 18" in result.answer
    assert result.sources[0].endswith("invenory_stock_sensors.csv")


def test_renamed_excel_saved_files_are_found_and_normalized():
    stock = samples(None, DATASET_BY_NAME["stock_sensors"])
    assert stock[0]["file"] == "invenory_stock_sensors.csv"
    assert stock[0]["values"]["Sensor_1_value"] == "True"  # was TRUE
    assert stock[0]["time"].startswith("2026-10-28")         # parsed 1.7932E+12
    mv540 = samples(None, DATASET_BY_NAME["mv540_status"])
    assert mv540[0]["file"] == "mv540_QRreader_status.csv"


def test_live_mqtt_sample_is_included():
    record_sample("icps/rfid", {"RF615R_1": {"readDataAvail": True}})
    assert "icps/rfid" in load_snapshot()["topics"]
    result = run_query("What is the latest RFID status?")
    assert "Live MQTT icps/rfid" in result.answer


def test_history_counts_state_changes():
    report = history_report("historical", "How often did RFID1 go offline?")
    stats = report["rfid_status"]["columns"]["RFID1_enableLogic"]
    assert stats["type"] == "boolean" and stats["changes"] >= 1 and stats["false"] >= 1


def test_visualization_charts_named_boolean_field():
    rows = chart_rows("historical", "Plot RFID1_enableLogic over time")
    assert rows[0]["metric"] == "RFID1_enableLogic"
    assert {row["value"] for row in rows if row["metric"] == "RFID1_enableLogic"} <= {"0", "1"}
    result = run_query("Plot RFID1_enableLogic over time")
    assert result.agent == "visualization" and len(result.charts) == 1
    svg = (charts_dir() / result.charts[0]).read_text(encoding="utf-8")
    assert svg.startswith("<svg") and "RFID1_enableLogic" in svg
    assert f"/api/charts/{result.charts[0]}" in result.answer


def test_chart_skips_non_numeric_rows():
    assert render_chart([{"metric": "x", "value": "on"}], "t") is None
