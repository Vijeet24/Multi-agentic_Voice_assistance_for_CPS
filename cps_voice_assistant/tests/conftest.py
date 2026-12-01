"""Run every test offline against a throwaway data folder.

The text documents are copied from the real project. The status CSVs are a small fixed fixture
(so tests don't break when the lab data changes) that mimics the real files: one CSV per device
group, a renamed Excel-saved file, and the wide ``system_telemetry_log.csv``.
"""

import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "multi_agent" / "src"))

T0 = 1793199804000  # 2026-10-28T15:03:24Z, epoch ms like the lab logger

STATUS_FIXTURE = {
    "ap_status.csv": "timestamp,AP1,AP2,AP3,AP4\n"
    f"{T0},True,True,True,True\n{T0 + 5000},True,True,True,True\n",
    "cnc_status.csv": f"timestamp,connected\n{T0},False\n{T0 + 1000},False\n",
    "rfid_status.csv": "readStartTime,RFID1_readDataAvail,RFID1_enableLogic,RFID1_readData\n"
    + "".join(
        f"{T0 + i * 1000},{avail},{logic},{data}\n"
        for i, (avail, logic, data) in enumerate(
            [("False", "True", ""), ("True", "True", "PROD-1"), ("False", "False", ""),
             ("False", "True", ""), ("True", "True", "PROD-2")]
        )
    ),
    # Renamed and saved by Excel: TRUE/FALSE and a rounded scientific-notation timestamp.
    "invenory_stock_sensors.csv": "readStartTime,Sensor_1_value,Sensor_1_connected,Sensor_2_value,"
    "Sensor_2_connected,Sensor_18_value,Sensor_18_connected\n"
    "1.7932E+12,TRUE,TRUE,FALSE,TRUE,TRUE,TRUE\n",
    "mv540_QRreader_status.csv": "timestamp,activity,read_request\n1.7932E+12,data_available,FALSE\n",
    "device_status.csv": f"readStartTime,RFID_1,EdgePC,PLC_CNC\n{T0},True,False,False\n"
    f"{T0 + 9000},True,True,False\n",
    "cognex_status.csv": f"timestamp,enableLogic,cognexError\n{T0},True,False\n",
    "robot_status.csv": f"timestamp,ROSIE_command,ROSIE_error\n{T0},MANIP EXPEDITION SLOT 2,False\n",
    "system_telemetry_log.csv": "timestamp,source_thread,connected,doorMoving,cognex_error,cognex_inspectionID\n"
    f"{T0 + 100000},CNCStatus,True,True,,\n"
    f"{T0 + 100500},CognexPub,,,False,28784\n",
}


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    data_root = tmp_path / "agents"
    shutil.copytree(REPO_ROOT / "multi_agent" / "agents", data_root)
    for folder in ("realtime", "historical"):
        status = data_root / folder / "data"
        shutil.rmtree(status, ignore_errors=True)
        status.mkdir(parents=True)
        for name, content in STATUS_FIXTURE.items():
            (status / name).write_text(content, encoding="utf-8")
    monkeypatch.setenv("MULTI_AGENT_DATA_ROOT", str(data_root))
    monkeypatch.setenv("MQTT_ENABLED", "0")
    monkeypatch.setenv("CREW_MODE", "offline")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    for name in ("INGEST_TOKEN", "STATUS_DATA_DIR", "CSV_READ_RETRIES"):
        monkeypatch.delenv(name, raising=False)
    yield data_root
