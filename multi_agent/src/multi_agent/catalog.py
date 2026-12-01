"""Specialists and the data each one owns (used by the offline router and readiness checks)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentSpec:
    agent_id: str
    role: str
    data_files: tuple[str, ...]
    keywords: tuple[str, ...]


STATUS_FILES = (
    "ap_status.csv",
    "device_status.csv",
    "stock_sensors.csv",
    "rfid_status.csv",
    "mv540_status.csv",
    "cognex_status.csv",
    "cnc_status.csv",
    "robot_status.csv",
    "system_telemetry_log.csv",
)

AGENTS: tuple[AgentSpec, ...] = (
    AgentSpec(
        "connection",
        "Connection specialist",
        ("connection_setup.txt",),
        (
            "network", "connect", "connection", "path", "topology", "wired", "wiring",
            "cable", "switch", "access point", "ap1", "ap2", "ap3", "ap4", "power supply",
            "io module", "edge pc", "wi-fi adapter", "wifi adapter", "ros", "linked",
            "s0", "s1", "s5", "s10", "s13", "architecture", "infrastructure", "port",
        ),
    ),
    AgentSpec(
        "software",
        "Software operations specialist",
        ("software_doc.txt",),
        (
            "software", "tia", "portal", "workstation", "ws 2", "ws2", "login", "log in",
            "password", "remote desktop", "simatic", "software plc", "mes", "project",
            "zap18", "hmi", "db13", "go online", "monitor value", "test", "how do i",
            "how to", "procedure", "steps", "students folder", "crvi", "browser",
            "interface", "plc tags", "io link sensor", "install", "application",
        ),
    ),
    AgentSpec(
        "maintenance",
        "Maintenance specialist",
        ("maintainance_doc.txt",),
        (
            "maintenance", "maintain", "service", "guidance", "inspect", "check",
            "attention", "troubleshoot", "meaning", "mean", "interpret", "error id",
            "enablelogic", "cognexerror",
        ),
    ),
    AgentSpec(
        "realtime",
        "Real-time status analyst",
        STATUS_FILES,
        (
            "latest", "current", "currently", "live", "real-time", "realtime", "now",
            "status", "state", "online", "offline", "reachable", "up", "occupied",
            "occupancy", "rfid", "sensor", "stock", "rack", "robot", "scout", "rosie",
            "cnc", "door", "chuck", "alarm", "cognex", "camera", "mv540", "device",
        ),
    ),
    AgentSpec(
        "historical",
        "Historical analysis specialist",
        STATUS_FILES,
        (
            "history", "historical", "trend", "previous", "past", "log", "logged",
            "over time", "uptime", "availability", "how often", "how many times",
            "changes", "changed", "dataset", "recorded", "telemetry", "summary of",
        ),
    ),
    AgentSpec(
        "visualization",
        "Visualization specialist",
        STATUS_FILES,
        ("plot", "chart", "graph", "visual", "visualize", "diagram", "draw"),
    ),
)

AGENT_BY_ID = {agent.agent_id: agent for agent in AGENTS}
