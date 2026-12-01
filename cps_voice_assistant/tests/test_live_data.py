"""Behaviour while the lab logger keeps writing the status CSVs."""

import time
from pathlib import Path

import pytest

from multi_agent import datasets
from multi_agent.datasets import DATASET_BY_NAME, _thin, chart_rows, latest_report, samples
from multi_agent.main import run_query

CNC = DATASET_BY_NAME["cnc_status"]


def _now_ms(offset_s: float = 0) -> int:
    return int((time.time() + offset_s) * 1000)


def _append(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8", newline="") as handle:
        handle.write(text)


def test_new_rows_are_seen_on_the_next_question(isolated_env):
    path = isolated_env / "realtime" / "data" / "cnc_status.csv"
    before = latest_report("realtime", "Is the CNC connected?")["cnc_status"]
    assert before["freshness"] == "stale"

    _append(path, f"{_now_ms()},False\n")
    after = latest_report("realtime", "Is the CNC connected?")["cnc_status"]
    assert after["file"] == "cnc_status.csv"
    assert after["values"]["connected"] == "False"
    assert after["freshness"] == "live"
    assert "live" in run_query("Is the CNC connected?").answer


def test_rows_written_only_to_historical_folder_reach_realtime_agent(isolated_env):
    path = isolated_env / "historical" / "data" / "cnc_status.csv"
    _append(path, f"{_now_ms()},False\n")
    assert latest_report("realtime", "CNC")["cnc_status"]["path"] == str(path)


def test_identical_rows_in_both_folders_are_not_double_counted():
    rows = samples(None, CNC)
    keys = [(row["ts"], row["file"]) for row in rows]
    assert len(keys) == len(set(keys))


def test_half_written_line_is_ignored_until_complete(isolated_env):
    path = isolated_env / "realtime" / "data" / "cnc_status.csv"
    stamp = _now_ms()
    _append(path, f"{stamp},Tr")  # logger mid-write, no newline yet
    assert latest_report("realtime", "CNC")["cnc_status"]["sample_time"] != datasets.to_iso(stamp)

    _append(path, "ue\n")
    latest = latest_report("realtime", "CNC")["cnc_status"]
    assert latest["sample_time"] == datasets.to_iso(stamp)
    assert latest["values"]["connected"] == "True"


def test_locked_file_falls_back_to_last_good_copy(isolated_env, monkeypatch):
    first = samples(None, CNC)
    path = isolated_env / "realtime" / "data" / "cnc_status.csv"
    _append(path, f"{_now_ms()},False\n")  # changes the file so a re-read is attempted

    real_open = Path.open

    def locked(self, *args, **kwargs):
        if self.name == "cnc_status.csv":
            raise PermissionError("locked by writer")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", locked)
    monkeypatch.setenv("CSV_READ_RETRIES", "2")
    assert len(samples(None, CNC)) == len(first)  # no crash, previous rows kept


def test_file_caught_empty_during_rewrite_keeps_last_copy(isolated_env, monkeypatch):
    first = samples(None, CNC)
    monkeypatch.setenv("CSV_READ_RETRIES", "1")
    for folder in ("realtime", "historical"):
        (isolated_env / folder / "data" / "cnc_status.csv").write_text("", encoding="utf-8")
    assert len(samples(None, CNC)) == len(first)


def test_status_data_dir_override(isolated_env, monkeypatch, tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "cnc_status.csv").write_text(f"timestamp,connected\n{_now_ms()},True\n", encoding="utf-8")
    monkeypatch.setenv("STATUS_DATA_DIR", str(shared))
    rows = samples(None, CNC)
    assert len(rows) == 1 and rows[0]["path"] == str(shared / "cnc_status.csv")


@pytest.mark.parametrize("count", [50, 5000])
def test_large_history_is_thinned_for_charts(count):
    points = [(f"2026-10-28T15:{i // 60 % 60:02d}:{i % 60:02d}+00:00", float(i % 7 == 0)) for i in range(count)]
    thinned = _thin(points)
    assert len(thinned) <= datasets.MAX_CHART_POINTS + 2
    assert thinned[0] == points[0] and thinned[-1] == points[-1]


def test_appended_rows_are_parsed_incrementally(isolated_env):
    path = isolated_env / "realtime" / "data" / "system_telemetry_log.csv"
    samples(None, CNC)
    offset = datasets._CACHE[path].offset
    _append(path, f"{_now_ms()},CNCStatus,False,False,,\n")
    rows = samples(None, CNC)
    assert datasets._CACHE[path].offset > offset
    assert rows[-1]["values"]["connected"] == "False"


def test_chart_rows_still_work_after_appends(isolated_env):
    path = isolated_env / "historical" / "data" / "cnc_status.csv"
    for i in range(5):
        _append(path, f"{_now_ms(i)},{'True' if i % 2 else 'False'}\n")
    rows = chart_rows("historical", "Plot CNC connected")
    assert any(row["metric"] == "connected" for row in rows)
