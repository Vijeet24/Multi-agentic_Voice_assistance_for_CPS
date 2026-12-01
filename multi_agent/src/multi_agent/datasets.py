"""The lab's per-device status CSVs and the combined telemetry log.

Both the realtime and historical folders hold the same layout:

* one CSV per device group (``ap_status.csv``, ``rfid_status.csv`` ...), one row per sample;
* ``system_telemetry_log.csv``: a wide log where ``source_thread`` says which device group
  wrote the row and only that group's columns are filled.

The first column of every file is an epoch timestamp in milliseconds.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from multi_agent.paths import agent_data_dir

logger = logging.getLogger("multi_agent.datasets")

TELEMETRY_FILE = "system_telemetry_log.csv"
MAX_CHART_POINTS = 300


@dataclass(frozen=True)
class Dataset:
    name: str
    filename: str
    source_thread: str
    label: str
    keywords: tuple[str, ...]
    # Column prefix used for this group inside the telemetry log (e.g. "cognex_").
    log_prefix: str = ""
    # Columns from the telemetry log that belong to this group.
    log_columns: tuple[str, ...] = ()


def _sensor_cols() -> tuple[str, ...]:
    return tuple(f"Sensor_{i}_{kind}" for i in range(1, 19) for kind in ("value", "connected"))


def _rfid_cols() -> tuple[str, ...]:
    fields = (
        "readRequest readDataAvail readDataLen readData readError readErrorMsg readReset "
        "writeRequest writeData writeDone writeError writeErrorMsg writeReset enableLogic"
    ).split()
    return tuple(f"RFID{n}_{field}" for n in (1, 2) for field in fields)


def _robot_cols() -> tuple[str, ...]:
    fields = ("command", "execute", "done", "error", "posX", "posY")
    return tuple(f"{robot}_{field}" for robot in ("SCOUT_1", "SCOUT_2", "ROSIE") for field in fields)


DATASETS: tuple[Dataset, ...] = (
    Dataset(
        "ap_status", "ap_status.csv", "APStatus", "Access points AP1-AP4 (ping reachable)",
        ("access point", "ap1", "ap2", "ap3", "ap4", "wifi", "wi-fi", "wireless"),
        log_columns=("AP1", "AP2", "AP3", "AP4"),
    ),
    Dataset(
        "device_status", "device_status.csv", "DeviceStatus",
        "Device reachability (IO-Link masters, MV540, RFID readers, Cognex, Edge PC, PLCs, CNC, switch)",
        ("device", "reachab", "online", "offline", "edge pc", "edgepc", "plc", "switch",
         "io-link", "iol", "master", "network"),
        log_columns=("IOL_Master_1", "IOL_Master_2", "IOL_Master_3", "MV540", "RFID_1", "RFID_2",
                     "Cognex_Camera", "EdgePC", "PLC_Principal", "PLC_CNC", "CNC", "SWITCH"),
    ),
    Dataset(
        "stock_sensors", "stock_sensors.csv", "StockSensors",
        "Storage-rack proximity sensors 1-18 (value = occupied, connected = sensor present)",
        ("stock", "rack", "occupan", "proximity", "sensor", "slot", "storage", "inventory"),
        log_columns=_sensor_cols(),
    ),
    Dataset(
        "rfid_status", "rfid_status.csv", "RFIDStatus", "RFID readers RFID1/RFID2 (read/write handshake)",
        ("rfid", "tag", "reader", "rf615"),
        log_columns=_rfid_cols(),
    ),
    Dataset(
        "mv540_status", "mv540_status.csv", "MV540Status", "MV540 QR/barcode reader",
        ("mv540", "qr", "barcode", "bar code", "code reader"),
        log_prefix="mv540_",
        log_columns=("mv540_activity", "mv540_readRequest", "mv540_readAvail", "mv540_readData",
                     "mv540_readError"),
    ),
    Dataset(
        "cognex_status", "cognex_status.csv", "CognexPub", "Cognex inspection camera",
        ("cognex", "camera", "inspection", "vision"),
        log_prefix="cognex_",
        log_columns=("cognex_triggerEnable", "cognex_trigger", "cognex_inspectionComplete",
                     "cognex_inspectionID", "cognex_resultValid", "cognex_error"),
    ),
    Dataset(
        "cnc_status", "cnc_status.csv", "CNCStatus", "CNC machine (connection, door, chuck, alarm, cycle)",
        ("cnc", "door", "chuck", "alarm", "machine", "cycle", "blower"),
        log_columns=("connected", "doorUp", "doorDown", "doorMoving", "chuckClamped",
                     "chuckUnclamped", "alarm", "machineReady", "cycleStart", "airBlower"),
    ),
    Dataset(
        "robot_status", "robot_status.csv", "RobotStatus", "Mobile robots SCOUT_1, SCOUT_2 and arm ROSIE",
        ("robot", "scout", "rosie", "arm", "agv", "mobile"),
        log_columns=_robot_cols(),
    ),
)

DATASET_BY_NAME = {dataset.name: dataset for dataset in DATASETS}


# ---- reading --------------------------------------------------------------------------------


def to_iso(epoch_ms: str | int | float | None) -> str:
    try:
        value = float(epoch_ms)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return str(epoch_ms or "")
    if value > 1e11:  # milliseconds
        value /= 1000
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")


def status_dirs() -> list[Path]:
    """Folders holding the status CSVs.

    ``STATUS_DATA_DIR`` points every status agent at one folder. Otherwise both the realtime and
    historical folders are read and merged, so the agents see new rows whichever folder the
    lab logger writes to.
    """
    override = os.environ.get("STATUS_DATA_DIR", "").strip()
    if override:
        return [Path(override)]
    return [agent_data_dir("realtime"), agent_data_dir("historical")]


# ---- live-safe CSV reading --------------------------------------------------------------------
#
# The CSVs may be appended to (or rewritten) while a question is being answered. Each file is
# parsed once and then only the bytes appended since the last read are parsed. A trailing line
# without a newline is treated as "still being written" and left for the next read. Locked or
# momentarily empty files are retried, then the last good copy is used.


@dataclass
class _Parsed:
    stamp: tuple[int, int]          # (mtime_ns, size) when parsed
    offset: int                     # byte offset just after the last complete line
    header: list[str]
    rows: list[dict[str, str]]


_CACHE: dict[Path, _Parsed] = {}
_CACHE_LOCK = threading.Lock()


def _retries() -> int:
    return max(1, int(os.environ.get("CSV_READ_RETRIES", "4")))


def _max_rows() -> int:
    return max(100, int(os.environ.get("CSV_MAX_ROWS", "200000")))


def _complete_part(raw: bytes) -> tuple[bytes, int]:
    """Return the bytes up to and including the last newline, and that length."""
    end = raw.rfind(b"\n")
    if end < 0:
        return b"", 0
    return raw[: end + 1], end + 1


def _parse_lines(text: str, header: list[str] | None) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.reader(io.StringIO(text))
    if header is None:
        header = next(reader, [])
    rows = []
    for fields in reader:
        if len(fields) != len(header):  # malformed or half-written line
            continue
        rows.append(dict(zip(header, fields)))
    return header, rows


def _read(path: Path) -> list[dict[str, str]]:
    cached = _CACHE.get(path)
    for attempt in range(_retries()):
        try:
            stat = path.stat()
        except FileNotFoundError:
            return []
        except OSError:
            time.sleep(0.1)
            continue
        stamp = (stat.st_mtime_ns, stat.st_size)
        if cached and cached.stamp == stamp:
            return cached.rows
        try:
            appended = cached is not None and stat.st_size > cached.offset
            with path.open("rb") as handle:
                if appended:
                    handle.seek(cached.offset)
                raw = handle.read()
        except OSError:  # locked by the writer (or Excel) on Windows
            time.sleep(0.1 * (attempt + 1))
            continue
        if not appended and not raw.strip():
            if attempt < _retries() - 1:  # file being rewritten: wait for content
                time.sleep(0.1 * (attempt + 1))
                continue
            return cached.rows if cached else []
        complete, length = _complete_part(raw)
        text = complete.decode("utf-8", errors="replace")
        if appended:
            _, new_rows = _parse_lines(text, cached.header)
            rows = (cached.rows + new_rows)[-_max_rows():]
            parsed = _Parsed(stamp, cached.offset + length, cached.header, rows)
        else:
            header, rows = _parse_lines(text, None)
            parsed = _Parsed(stamp, length, header, rows[-_max_rows():])
        with _CACHE_LOCK:
            _CACHE[path] = parsed
        return parsed.rows
    logger.warning("Could not read %s (locked or busy); using the last good copy", path)
    return cached.rows if cached else []


def _stamp(row: dict[str, str]) -> float:
    first = next(iter(row.values()), "")
    try:
        return float(first)
    except (TypeError, ValueError):
        return 0.0


def samples(agent_id: str | None, dataset: Dataset) -> list[dict]:
    """All samples for one device group, oldest first, from its CSV and the telemetry log in
    every status folder (duplicates removed).

    Each sample is ``{"ts": epoch_ms, "time": iso, "file": name, "path": full path,
    "values": {col: str}}``; telemetry-log columns are renamed to the device CSV's names where
    they carry a prefix. ``agent_id`` is kept for compatibility; all status agents share data.
    """
    merged: dict[tuple, dict] = {}

    def add(index: int, row: dict[str, str], path: Path, values: dict[str, str]) -> None:
        # The same file name in both folders is one stream: row N of each copy is one sample.
        ts = _stamp(row)
        values = {k: _normalize(v) for k, v in values.items()}
        key = (path.name, index, ts, tuple(sorted(values.items())))
        if key not in merged:
            merged[key] = {
                "ts": ts, "time": to_iso(ts), "file": path.name, "path": str(path), "values": values,
            }

    for folder in status_dirs():
        for device_path in dataset_files(folder, dataset):
            for index, row in enumerate(_read(device_path)):
                first = next(iter(row), None)
                values = {k: v for k, v in row.items() if k != first and v not in ("", None)}
                add(index, row, device_path, values)
        log_path = folder / TELEMETRY_FILE
        for index, row in enumerate(_read(log_path)):
            if row.get("source_thread") != dataset.source_thread:
                continue
            values = {}
            for column in dataset.log_columns:
                value = row.get(column, "")
                if value != "":
                    name = column[len(dataset.log_prefix):] if dataset.log_prefix else column
                    values[name] = value
            add(index, row, log_path, values)
    # Stable sort: rows with equal timestamps keep their file order.
    return sorted(merged.values(), key=lambda sample: sample["ts"])


# Words that identify each device group's file, so renamed files are still found
# (e.g. "invenory_stock_sensors.csv", "mv540_QRreader_status.csv").
FILE_MATCH = {
    "ap_status": "ap_status",
    "device_status": "device_status",
    "stock_sensors": "stock_sensor",
    "rfid_status": "rfid",
    "mv540_status": "mv540",
    "cognex_status": "cognex",
    "cnc_status": "cnc",
    "robot_status": "robot",
}


def dataset_files(folder: Path, dataset: Dataset) -> list[Path]:
    """The device CSV(s) for one group in ``folder``: the standard name, else any CSV whose
    name contains the group's keyword."""
    exact = folder / dataset.filename
    if exact.exists():
        return [exact]
    if not folder.exists():
        return []
    word = FILE_MATCH.get(dataset.name, dataset.name).lower()
    return sorted(
        path
        for path in folder.glob("*.csv")
        if word in path.name.lower() and path.name != TELEMETRY_FILE
    )


def _normalize(value: str) -> str:
    """Spreadsheet exports write TRUE/FALSE; use the logger's True/False everywhere."""
    lowered = value.strip().lower()
    if lowered == "true":
        return "True"
    if lowered == "false":
        return "False"
    return value


def freshness(epoch_ms: float) -> tuple[float, str]:
    """(age in seconds, 'live' | 'stale') using STATUS_LIVE_SECONDS (default 60)."""
    age = max(0.0, time.time() - epoch_ms / 1000)
    window = float(os.environ.get("STATUS_LIVE_SECONDS", "60"))
    return round(age, 1), ("live" if age <= window else "stale")


def describe_age(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} s ago"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min ago"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} h ago"
    return f"{seconds / 86400:.0f} days ago"


def select(question: str) -> list[Dataset]:
    text = question.lower()
    chosen = [dataset for dataset in DATASETS if any(word in text for word in dataset.keywords)]
    return chosen or list(DATASETS)


# ---- summaries ------------------------------------------------------------------------------


def _is_bool(values: list[str]) -> bool:
    return bool(values) and all(value in ("True", "False") for value in values)


def _as_float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def summarize(rows: list[dict], focus: list[str] | None = None, max_changes: int = 8) -> dict:
    """Per-column summary of a sample list: True/False counts and state changes for booleans,
    min/max/mean for numbers, distinct values for text."""
    columns: dict[str, list[tuple[str, str]]] = {}
    for sample in rows:
        for column, value in sample["values"].items():
            columns.setdefault(column, []).append((sample["time"], value))
    if focus:
        def norm(text: str) -> str:
            return text.lower().replace("_", "")

        wanted = {c for c in columns if any(norm(f) in norm(c) for f in focus)}
        columns = {c: v for c, v in columns.items() if c in wanted} or columns

    result: dict[str, dict] = {}
    for column, points in columns.items():
        values = [value for _, value in points]
        if _is_bool(values):
            changes = [
                f"{points[i][0]} -> {points[i][1]}"
                for i in range(1, len(points))
                if points[i][1] != points[i - 1][1]
            ]
            result[column] = {
                "type": "boolean",
                "true": values.count("True"),
                "false": values.count("False"),
                "last": values[-1],
                "changes": len(changes),
                "change_times": changes[-max_changes:],
            }
            continue
        numbers = [n for n in (_as_float(v) for v in values) if n is not None]
        if numbers and len(numbers) == len(values):
            result[column] = {
                "type": "number",
                "min": min(numbers),
                "max": max(numbers),
                "mean": round(sum(numbers) / len(numbers), 3),
                "last": values[-1],
            }
        else:
            distinct: dict[str, int] = {}
            for value in values:
                distinct[value] = distinct.get(value, 0) + 1
            result[column] = {"type": "text", "distinct": distinct, "last": values[-1]}
    return result


def focus_words(question: str) -> list[str]:
    """Question words that look like field names or device ids (RFID1, Sensor_3, EdgePC ...)."""
    words = re.findall(r"[A-Za-z][A-Za-z0-9_]{3,}", question)
    return [w for w in words if "_" in w or any(c.isdigit() for c in w) or w[1:] != w[1:].lower()]


def history_report(agent_id: str, question: str, focus: list[str] | None = None) -> dict:
    focus = focus or focus_words(question) or None
    report = {}
    for dataset in select(question):
        rows = samples(agent_id, dataset)
        if not rows:
            continue
        report[dataset.name] = {
            "label": dataset.label,
            "samples": len(rows),
            "from": rows[0]["time"],
            "to": rows[-1]["time"],
            "files": sorted({row["file"] for row in rows}),
            "paths": sorted({row["path"] for row in rows}),
            "columns": summarize(rows, focus),
        }
    return report


def latest_report(agent_id: str, question: str) -> dict:
    report = {}
    for dataset in select(question):
        rows = samples(agent_id, dataset)
        if not rows:
            continue
        newest = rows[-1]
        age, state = freshness(newest["ts"])
        report[dataset.name] = {
            "label": dataset.label,
            "sample_time": newest["time"],
            "age_seconds": age,
            "age": describe_age(age),
            "freshness": state,
            "file": newest["file"],
            "path": newest["path"],
            "values": newest["values"],
        }
    return report


def _thin(points: list[tuple[str, float]], limit: int = MAX_CHART_POINTS) -> list[tuple[str, float]]:
    """Keep at most ``limit`` points: every state change plus evenly spaced samples."""
    if len(points) <= limit:
        return points
    keep = {0, len(points) - 1}
    keep.update(i for i in range(1, len(points)) if points[i][1] != points[i - 1][1])
    if len(keep) < limit:
        step = len(points) / (limit - len(keep))
        keep.update(int(i * step) for i in range(limit - len(keep)))
    chosen = sorted(keep)
    if len(chosen) > limit:  # too many changes: sample them evenly
        stride = len(chosen) / limit
        chosen = sorted({chosen[int(i * stride)] for i in range(limit)} | {0, len(points) - 1})
    return [points[i] for i in chosen]


def chart_rows(agent_id: str, question: str, limit_series: int = 6) -> list[dict[str, str]]:
    """Long-format rows (timestamp, metric, value) for the SVG renderer; booleans become 0/1.

    Columns named in the question come first, then columns whose value changes.
    """
    text = question.lower()
    picked: list[tuple[int, str, list[tuple[str, float]]]] = []
    for dataset in select(question):
        series: dict[str, list[tuple[str, float]]] = {}
        for sample in samples(agent_id, dataset):
            for column, value in sample["values"].items():
                number = 1.0 if value == "True" else 0.0 if value == "False" else _as_float(value)
                if number is not None:
                    series.setdefault(column, []).append((sample["time"], number))
        for column, points in series.items():
            if len(points) < 2:
                continue
            named = column.lower() in text or column.lower().replace("_", " ") in text
            varies = len({value for _, value in points}) > 1
            score = (2 if named else 0) + (1 if varies else 0)
            picked.append((score, column, points))
    picked.sort(key=lambda item: -item[0])
    rows: list[dict[str, str]] = []
    for _, column, points in picked[:limit_series]:
        rows.extend(
            {"timestamp": t, "metric": column, "value": f"{v:g}"} for t, v in _thin(points)
        )
    return rows
