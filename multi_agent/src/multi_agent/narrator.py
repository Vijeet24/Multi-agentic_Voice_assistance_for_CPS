"""Describe lab data in plain spoken sentences, the way a colleague would.

Used by the conversation layer when no LLM is configured. Every sentence is built from the
values the specialists read (status CSVs, the MQTT snapshot, the documents): nothing is
invented, it is only phrased like speech instead of a table.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from multi_agent.datasets import describe_age, freshness, history_report, latest_report, select
from multi_agent.paths import agent_data_dir
from multi_agent.realtime_store import load_snapshot

_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_NUMBERS = "zero one two three four five six seven eight nine ten eleven twelve".split()

TOPIC_GROUP = {
    "plc/sensors": "stock_sensors",
    "icps/rfid": "rfid_status",
    "icps/mv540": "mv540_status",
    "icps/cognex": "cognex_status",
    "icps/robots": "robot_status",
    "cnc/status": "cnc_status",
    "icps/device_status": "device_status",
    "icps/ap_status": "ap_status",
}
GROUP_NAMES = {
    "stock_sensors": "the stock rack",
    "rfid_status": "the RFID readers",
    "mv540_status": "the MV540 code reader",
    "cognex_status": "the Cognex camera",
    "robot_status": "the robots",
    "cnc_status": "the CNC machine",
    "device_status": "network reachability",
    "ap_status": "the access points",
}
DEVICE_NAMES = {
    "IOL_Master_1": "IO-Link master 1",
    "IOL_Master_2": "IO-Link master 2",
    "IOL_Master_3": "IO-Link master 3",
    "MV540": "the MV540 reader",
    "RFID_1": "RFID reader 1",
    "RFID_2": "RFID reader 2",
    "Cognex_Camera": "the Cognex camera",
    "EdgePC": "the Edge PC",
    "PLC_Principal": "the main PLC",
    "PLC_CNC": "the CNC's PLC",
    "CNC": "the CNC machine",
    "SWITCH": "the main switch",
}
ROBOT_NAMES = {"SCOUT_1": "Scout 1", "SCOUT_2": "Scout 2", "ROSIE": "Rosie"}


# ---- small language helpers --------------------------------------------------------------------


def join(items: list[str], word: str = "and") -> str:
    items = [str(item) for item in items]
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} {word} {items[-1]}"


def number(n: int) -> str:
    return _NUMBERS[n] if 0 <= n < len(_NUMBERS) else str(n)


def capitalise(text: str) -> str:
    return text[:1].upper() + text[1:]


def decapitalise(text: str) -> str:
    """Lower-case the first letter unless it starts an acronym (RFID, CNC, MV540...)."""
    if len(text) > 1 and text[1].isupper():
        return text
    return text[:1].lower() + text[1:]


def be(count: int) -> str:
    return "is" if count == 1 else "are"


def friendly_time(iso: str) -> str:
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})", iso or "")
    if not match:
        return iso
    _, month, day, hour, minute = match.groups()
    return f"{hour}:{minute} UTC on {_MONTHS[int(month) - 1]} {int(day)}"


def spoken_age(seconds: float) -> str:
    text = describe_age(seconds)
    return (
        text.replace(" s ago", " seconds ago")
        .replace(" min ago", " minutes ago")
        .replace(" h ago", " hours ago")
        .replace("1 days ago", "a day ago")
    )


def field_name(column: str) -> str:
    """RFID1_enableLogic -> "reader 1's enable logic"; doorMoving -> "door moving"."""
    owner = ""
    match = re.match(r"^(RFID(\d)|Sensor_(\d+)|SCOUT_\d|ROSIE|cognex|mv540)_(.+)$", column)
    if match:
        prefix, rfid, sensor, rest = match.group(1), match.group(2), match.group(3), match.group(4)
        if rfid:
            owner = f"reader {rfid}'s "
        elif sensor:
            owner = f"sensor {sensor}'s "
        elif prefix in ROBOT_NAMES:
            owner = f"{ROBOT_NAMES[prefix]}'s "
        column = rest
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", column).replace("_", " ").lower()
    return f"{owner}{words}".strip()


# ---- reading the newest data for each device group ----------------------------------------------


def _value(raw: object) -> object:
    if isinstance(raw, str):
        if raw in ("True", "TRUE", "true"):
            return True
        if raw in ("False", "FALSE", "false"):
            return False
        try:
            return int(raw)
        except ValueError:
            try:
                return float(raw)
            except ValueError:
                return raw
    return raw


_NESTING = {
    "stock_sensors": re.compile(r"^(Sensor_\d+)_(value|connected)$"),
    "rfid_status": re.compile(r"^(RFID\d)_(.+)$"),
    "robot_status": re.compile(r"^(SCOUT_\d|ROSIE)_(.+)$"),
}


def _nest(group: str, flat: dict) -> dict:
    """Give CSV rows the same shape as the MQTT payloads (one dict per reader, robot...)."""
    pattern = _NESTING.get(group)
    nested: dict = {}
    for key, raw in flat.items():
        value = _value(raw)
        match = pattern.match(key) if pattern else None
        if match:
            nested.setdefault(match.group(1), {})[match.group(2)] = value
        else:
            nested[key] = value
    return nested


@dataclass
class Reading:
    group: str
    data: dict
    time: str
    age: float
    live: bool
    source: str


def _iso_to_ms(iso: str) -> float | None:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000
    except (TypeError, ValueError):
        return None


def current_readings(question: str) -> list[Reading]:
    """Newest reading per device group asked about, from the status CSVs or the MQTT snapshot."""
    groups = [dataset.name for dataset in select(question)]
    readings: dict[str, Reading] = {}
    for group, entry in latest_report("realtime", question).items():
        readings[group] = Reading(
            group=group,
            data=_nest(group, entry["values"]),
            time=entry["sample_time"],
            age=entry["age_seconds"],
            live=entry["freshness"] == "live",
            source=entry["path"],
        )
    snapshot_path = str(agent_data_dir("realtime") / "current_data.json")
    for topic, sample in (load_snapshot().get("topics") or {}).items():
        group = TOPIC_GROUP.get(topic)
        if group not in groups or not isinstance(sample.get("payload"), dict):
            continue
        epoch_ms = _iso_to_ms(sample.get("received_at", ""))
        if epoch_ms is None:
            continue
        age, state = freshness(epoch_ms)
        if group in readings and readings[group].age <= age:
            continue
        readings[group] = Reading(
            group=group,
            data=sample["payload"],
            time=sample.get("received_at", ""),
            age=age,
            live=state == "live",
            source=snapshot_path,
        )
    return [readings[group] for group in groups if group in readings]


# ---- one narrator per device group --------------------------------------------------------------
# Each returns (sentence, healthy) where healthy is False when something needs attention.


def _bools(data: dict) -> dict[str, bool]:
    return {k: v for k, v in data.items() if isinstance(v, bool)}


def _asked_numbers(question: str) -> set[int]:
    return {int(n) for n in re.findall(r"\b(\d{1,2})\b", question)}


def _access_points(data: dict, question: str) -> tuple[str, bool]:
    states = {k: v for k, v in _bools(data).items() if k.upper().startswith("AP")}
    up = sorted(k for k, v in states.items() if v)
    down = sorted(k for k, v in states.items() if not v)
    if not states:
        return "I don't have a reading for the access points.", True
    if not down:
        return f"All {number(len(up))} access points ({join(up)}) are up and reachable.", True
    if not up:
        return "None of the access points are responding at the moment.", False
    return (
        f"{join(down)} {be(len(down))}n't responding, but {join(up)} {be(len(up))} up.",
        False,
    )


def _devices(data: dict, question: str) -> tuple[str, bool]:
    states = _bools(data)
    down = [DEVICE_NAMES.get(k, k) for k, v in states.items() if not v]
    total = len(states)
    if not states:
        return "I don't have a reachability reading for the network devices.", True
    if not down:
        return (
            f"Everything on the network is answering: all {number(total)} devices, from the main "
            "PLC and switch to the Edge PC, are reachable.",
            True,
        )
    reachable = total - len(down)
    return (
        f"{capitalise(number(reachable))} of the {number(total)} networked devices are reachable. "
        f"The {'one' if len(down) == 1 else 'ones'} not answering {be(len(down))} {join(down)}.",
        False,
    )


def _stock(data: dict, question: str) -> tuple[str, bool]:
    sensors = {k: v for k, v in data.items() if isinstance(v, dict)}
    if not sensors:
        return "I don't have a reading from the stock rack sensors.", True

    def slot(name: str) -> int:
        return int(re.sub(r"\D", "", name) or 0)

    occupied = sorted(slot(k) for k, v in sensors.items() if v.get("value") is True)
    missing = sorted(slot(k) for k, v in sensors.items() if v.get("connected") is False)
    total = len(sensors)
    asked = _asked_numbers(question) & {slot(k) for k in sensors}
    if asked and re.search(r"\b(slot|sensor|position)\b", question.lower()):
        full = sorted(asked & set(occupied))
        empty = sorted(asked - set(occupied))
        parts = []
        if full:
            parts.append(f"slot {join(full)} {be(len(full))} occupied")
        if empty:
            parts.append(f"slot {join(empty)} {be(len(empty))} empty")
        return capitalise(join(parts, "while")) + ".", not empty

    if not occupied:
        sentence = f"The stock rack is empty right now; nothing is sitting in any of the {total} slots."
    elif len(occupied) == total:
        sentence = f"Every one of the {total} slots in the stock rack is occupied."
    else:
        sentence = (
            f"{capitalise(number(len(occupied)))} of the {total} rack slots "
            f"{be(len(occupied))} occupied: slot{'s' if len(occupied) > 1 else ''} {join(occupied)}. "
            "The rest are empty."
        )
    if missing:
        sentence += (
            f" Sensor{'s' if len(missing) > 1 else ''} {join(missing)} "
            f"{'is' if len(missing) == 1 else 'are'}n't connected though, so I can't vouch for "
            f"{'that slot' if len(missing) == 1 else 'those slots'}."
        )
    else:
        sentence += " All the sensors are connected, so that picture should be accurate."
    return sentence, not missing


def _rfid(data: dict, question: str) -> tuple[str, bool]:
    readers = {}
    for key, values in data.items():
        if isinstance(values, dict):
            match = re.search(r"(\d+)$", key)
            readers[int(match.group(1)) if match else key] = values
    if not readers:
        return "I don't have a reading from the RFID readers.", True
    asked = _asked_numbers(question) & set(readers)
    if asked:
        readers = {n: readers[n] for n in sorted(asked)}

    online = [n for n, r in readers.items() if r.get("enableLogic") is not False]
    offline = [n for n, r in readers.items() if r.get("enableLogic") is False]
    errors = []
    for n, r in readers.items():
        for kind in ("read", "write"):
            if r.get(f"{kind}Error") is True:
                message = r.get(f"{kind}ErrorMsg") or ""
                errors.append(f"reader {n} has a {kind} error" + (f" ({message})" if message else ""))
    tags = [
        (n, r.get("readData"))
        for n, r in readers.items()
        if r.get("readDataAvail") is True and r.get("readData") not in (None, "")
    ]

    if len(readers) == 1:
        n = next(iter(readers))
        sentence = f"RFID reader {n} is {'online' if n in online else 'offline'}"
    elif not offline:
        sentence = f"{'Both' if len(readers) == 2 else 'All'} RFID readers are online"
    elif not online:
        sentence = f"{'Both' if len(readers) == 2 else 'All'} RFID readers are offline"
    else:
        sentence = f"RFID reader {join(online)} is online, but reader {join(offline)} is offline"
    if errors:
        sentence += f", and {join(errors)}."
    else:
        sentence += " with no read or write errors." if not offline or len(readers) == 1 else "."
    if tags:
        sentence += " " + " ".join(f"Reader {n} has just read a tag: “{tag}”." for n, tag in tags)
    elif online:
        sentence += " Neither is reading a tag at the moment." if len(online) == 2 else " No tag is being read at the moment."
    return sentence, not offline and not errors


def _mv540(data: dict, question: str) -> tuple[str, bool]:
    enabled = data.get("enabled", data.get("enableLogic"))
    activity = str(data.get("activity") or "").replace("_", " ")
    read = data.get("read") if isinstance(data.get("read"), dict) else {}
    error = read.get("error") or data.get("readError") or data.get("read_error")
    message = read.get("errorMsg") or data.get("readErrorMsg") or ""
    code = read.get("data") or data.get("readData") or ""
    available = read.get("dataAvailable") or data.get("readAvail")

    sentence = "The MV540 code reader is " + ("disabled" if enabled is False else "enabled")
    if activity:
        sentence += f" and {activity}"
    sentence += "."
    if error is True:
        sentence += " It's reporting a read error" + (f": {message}." if message else ".")
    else:
        sentence += " There are no errors."
    if available is True and code:
        sentence += f" The last code it read was “{code}”."
    return sentence, enabled is not False and error is not True


def _cognex(data: dict, question: str) -> tuple[str, bool]:
    online = data.get("enableLogic")
    error = data.get("cognexError", data.get("error"))
    error_id = data.get("cognexErrorID")
    ready = data.get("triggerEnable")
    inspection = data.get("inspectionID")
    accepted = data.get("inspectionResultsAccepted", data.get("resultValid"))

    if online is False:
        sentence = "The Cognex camera is offline as far as the PLC can tell"
    else:
        sentence = "The Cognex camera is online"
        if ready is True:
            sentence += " and ready to be triggered"
    if error is True:
        sentence += f", but it's reporting an error{f' (error ID {error_id})' if error_id else ''}."
    else:
        sentence += ", with no errors."
    if inspection not in (None, "", 0):
        sentence += f" Its most recent inspection was number {inspection}"
        if accepted is True:
            sentence += ", and the result was accepted."
        elif accepted is False:
            sentence += ", and the result was rejected."
        else:
            sentence += "."
    return sentence, online is not False and error is not True


def _cnc(data: dict, question: str) -> tuple[str, bool]:
    connected = data.get("connected")
    if connected is False:
        return (
            "The CNC machine isn't connected at the moment, so I can't see its door, chuck or "
            "alarm state.",
            False,
        )
    details = []
    if data.get("doorMoving") is True:
        details.append("its door is moving")
    elif data.get("doorUp") is True:
        details.append("its door is open")
    elif data.get("doorDown") is True:
        details.append("its door is closed")
    if data.get("chuckClamped") is True:
        details.append("the chuck is clamped")
    elif data.get("chuckUnclamped") is True:
        details.append("the chuck is unclamped")
    if data.get("cycleStart") is True:
        details.append("a cycle is running")
    if data.get("machineReady") is True:
        details.append("it's ready")
    if data.get("airBlower") is True:
        details.append("the air blower is on")
    alarm = data.get("alarm") is True
    sentence = "The CNC machine is connected"
    if details:
        sentence += ", " + join(details)
    sentence += "."
    sentence += " It has an active alarm." if alarm else " There's no alarm."
    return sentence, not alarm


def _robots(data: dict, question: str) -> tuple[str, bool]:
    robots = {k: v for k, v in data.items() if isinstance(v, dict)}
    if not robots:
        return "I don't have a reading from the robots.", True
    named = {ROBOT_NAMES.get(k, k): v for k, v in robots.items()}
    enabled = [n for n, r in named.items() if r.get("enableLogic") is True]
    disabled = [n for n, r in named.items() if r.get("enableLogic") is not True]
    if not enabled:
        sentence = "None of the robots are enabled right now." if len(named) > 1 else f"{disabled[0]} isn't enabled right now."
    elif not disabled:
        sentence = f"All {number(len(enabled))} robots are enabled."
    else:
        sentence = f"{join(enabled)} {be(len(enabled))} enabled, while {join(disabled)} {be(len(disabled))} not."
    for name, robot in named.items():
        command = robot.get("command")
        if command:
            sentence += f" {name}'s last command was “{command}”."
            if robot.get("done") is True:
                sentence = sentence[:-1] + ", and it has finished."
    errors = [
        f"{name}{': ' + robot['errorMsg'] if robot.get('errorMsg') else ''}"
        for name, robot in named.items()
        if robot.get("error") is True
    ]
    if errors:
        sentence += f" {join(errors)} {be(len(errors))} reporting an error."
    else:
        sentence += " None of them are reporting errors." if len(named) > 1 else " It isn't reporting any errors."
    return sentence, not errors


def _generic(data: dict, question: str) -> tuple[str, bool]:
    states = _bools(data)
    on = [field_name(k) for k, v in states.items() if v]
    off = [field_name(k) for k, v in states.items() if not v]
    parts = []
    if on:
        parts.append(f"{join(on)} {be(len(on))} on")
    if off:
        parts.append(f"{join(off)} {be(len(off))} off")
    return (capitalise(join(parts, "while")) + ".") if parts else "I have a reading but no clear states in it.", True


NARRATORS = {
    "ap_status": _access_points,
    "device_status": _devices,
    "stock_sensors": _stock,
    "rfid_status": _rfid,
    "mv540_status": _mv540,
    "cognex_status": _cognex,
    "cnc_status": _cnc,
    "robot_status": _robots,
}


# ---- whole replies ------------------------------------------------------------------------------


def _is_yes_no(question: str) -> bool:
    return bool(re.match(r"^\s*(is|are|was|were|does|do|did|has|have|can)\b", question.lower()))


def describe_status(query: str, question: str | None = None) -> tuple[str, list[str], bool]:
    """Spoken answer about current device status: (text, sources, everything_ok).

    ``query`` picks the devices (it may include earlier turns); ``question`` is what the
    operator literally asked, used to decide whether to lead with "yes" or "no".
    """
    question = question or query
    readings = current_readings(query)
    if not readings:
        return (
            "I don't have any status readings to look at yet. Neither the live feed nor the "
            "status logs have data right now. Once the lab publisher or logger is running, ask "
            "me again and I'll tell you what the devices are doing.",
            [],
            True,
        )
    described = [(r, *NARRATORS.get(r.group, _generic)(r.data, query)) for r in readings]
    # Things that need attention first, so the answer leads with what matters.
    described.sort(key=lambda item: item[2])
    healthy = all(ok for _, _, ok in described)
    sentences = [sentence for _, sentence, _ in described]

    overview = len(described) > 3
    if overview:
        intro = (
            "Here's a quick rundown of the lab. Everything looks healthy."
            if healthy
            else "Here's a quick rundown of the lab, starting with what needs attention."
        )
        paragraphs = [intro]
        for i in range(0, len(sentences), 2):
            paragraphs.append(" ".join(sentences[i:i + 2]))
        text = "\n\n".join(paragraphs)
    else:
        text = " ".join(sentences)
        if _is_yes_no(question):
            text = ("Yes, " if healthy else "No, ") + decapitalise(text)

    stale = [r for r in readings if not r.live]
    newest = min(readings, key=lambda r: r.age)
    if not stale:
        text += "\n\nThat's from the live feed, updated moments ago."
    elif len(stale) == len(readings):
        text += (
            f"\n\nJust so you know, the most recent update I have is from {friendly_time(newest.time)}, "
            f"{spoken_age(newest.age)}, so things may have changed since then."
        )
    else:
        names = join([GROUP_NAMES.get(r.group, r.group) for r in stale])
        text += f"\n\nThe reading for {names} is older than the rest, so treat it with some caution."
    sources = sorted({r.source for r in readings})
    return text, sources, healthy


def describe_history(question: str) -> tuple[str, list[str]]:
    """Spoken summary of the recorded history for the device groups asked about."""
    report = history_report("historical", question)
    if not report:
        return (
            "I couldn't find any recorded history to work with yet, because the status logs are "
            "empty. Once the lab logger has written some data, I'll be able to summarise it.",
            [],
        )
    paragraphs = []
    for group, entry in report.items():
        name = GROUP_NAMES.get(group, entry["label"])
        start, end = friendly_time(entry["from"]), friendly_time(entry["to"])
        span = f"at {start}" if start == end else f"between {start} and {end}"
        sentence = f"For {name}, I have {entry['samples']} recorded sample{'s' if entry['samples'] != 1 else ''} {span}."
        booleans = [
            (column, stats) for column, stats in entry["columns"].items() if stats["type"] == "boolean"
        ]
        changing = sorted(
            [(c, s) for c, s in booleans if s["changes"]], key=lambda item: -item[1]["changes"]
        )
        for column, stats in changing[:3]:
            total = stats["true"] + stats["false"]
            now = "on" if stats["last"] == "True" else "off"
            sentence += (
                f" {capitalise(field_name(column))} changed {stats['changes']} "
                f"time{'s' if stats['changes'] != 1 else ''}; it was on in {stats['true']} of "
                f"{total} samples and is {now} now."
            )
        texts = [
            (column, stats) for column, stats in entry["columns"].items()
            if stats["type"] == "text" and len(stats["distinct"]) > 1
        ]
        for column, stats in texts[:1]:
            values = [v for v in stats["distinct"] if v][:3]
            if values:
                sentence += f" {capitalise(field_name(column))} took values such as {join([f'“{v}”' for v in values])}."
        if not changing and booleans:
            sentence += " Nothing changed over that period; every reading held steady."
        elif len(changing) > 3:
            sentence += f" A few other fields changed too ({number(len(changing) - 3)} more)."
        paragraphs.append(sentence)
    paths = sorted({p for entry in report.values() for p in entry["paths"]})
    return "\n\n".join(paragraphs), paths


# ---- documents as speech ------------------------------------------------------------------------

_IMPERATIVE = re.compile(
    r"^(click|double-click|right-click|open|go|enter|select|locate|press|navigate|log|type|wait|"
    r"check|use|connect|start|choose|expand|find|launch|run|set|turn|make|ensure|verify|"
    r"close|save|copy|paste|load|download|upload|drag|switch|follow|record|look|scroll|insert|"
    r"remove|add|monitor|observe|reset|confirm|repeat|login|sign|access|return)\b",
    re.IGNORECASE,
)
_FIGURE = re.compile(
    r",?\s*\(?\s*(?:as\s+)?(?:shown|seen|illustrated|depicted)\s+(?:in|below|above)"
    r"(?:\s+the)?(?:\s+(?:following\s+)?fig(?:ure|\.)?\s*\d*)?\s*\)?"
    r"|,?\s*\(\s*fig(?:ure|\.)?\s*\d+\s*\)"
    r"|,?\s+(?:in|see)\s+fig(?:ure|\.)?\s*\d+",
    re.IGNORECASE,
)
_PARTICIPLE = re.compile(
    r"^(used|connected|located|powered|linked|installed|mounted|managed|controlled|equipped|"
    r"designed|deployed|placed|wired|positioned|attached)\b",
    re.IGNORECASE,
)
_ACTION_VERB = re.compile(
    r"^(manages|relays|connects|provides|forwards|receives|sends|controls|supports|handles|"
    r"enables|allows|uses|transmits|hosts|links|powers|serves|acts|communicates|reads|"
    r"detects|monitors|stores|runs|feeds|distributes|extends|offers)\b",
    re.IGNORECASE,
)


def _sentence(text: str) -> str:
    text = _FIGURE.sub("", text).strip().rstrip(";,")
    example = re.match(r"^(?:for )?example\s*[:\-–]\s*(.+?)\.?$", text, re.IGNORECASE)
    if example:
        text = f"Next, it covers {_lower_words(example.group(1))}"
    text = re.sub(r"\s{2,}", " ", text)
    if not re.search(r"[A-Za-z0-9]", text):
        return ""
    return text if text[-1] in ".!?:”\"" else text + "."


def _is_plural(subject: str) -> bool:
    head = re.sub(r"\s*\(.*\)\s*$", "", subject).strip()
    return head.lower().endswith("s") and not head.lower().endswith(("ss", "us", "is"))


def _noun(heading: str) -> str:
    """ "Barcode Reader (S6)" -> "The barcode reader (S6)"; "AP3 (S4)" stays as it is."""
    words = heading.split()
    if words and sum(c.isupper() for c in words[0]) >= 2:
        return heading
    lowered = [w if sum(c.isupper() or c.isdigit() for c in w) >= 2 else w.lower() for w in words]
    return "The " + " ".join(lowered)


def _with_subject(item: str, heading: str, index: int) -> str:
    """Bullets like "Connected to AP4 via a wired link" get a subject: "It is connected to..."."""
    text = _sentence(item)
    if not text or not heading:
        return text
    plural = _is_plural(heading)
    subject = _noun(heading) if index == 0 else ("They" if plural else "It")
    if _PARTICIPLE.match(text):
        return f"{subject} {'are' if plural else 'is'} {decapitalise(text)}"
    if _ACTION_VERB.match(text):
        verb, _, rest = text.partition(" ")
        verb = verb.lower()[:-1] if plural else verb.lower()
        return f"{subject} {verb} {rest}".strip()
    return text


def _steps_to_speech(steps: list[str], intro: str = "") -> str:
    """Actions get "First / Then / Finally"; results in between ("this clears the data") don't."""
    steps = [s for s in (_sentence(step) for step in steps) if s]
    actions = [i for i, step in enumerate(steps) if _IMPERATIVE.match(step)]
    sentences = []
    for index, step in enumerate(steps):
        if index not in actions:
            sentences.append(step)
            continue
        order = actions.index(index)
        if order == 0:
            sentences.append(f"{intro}, {decapitalise(step)}" if intro else f"First, {decapitalise(step)}")
        elif order == len(actions) - 1 and len(actions) >= 3:
            sentences.append(f"Finally, {decapitalise(step)}")
        elif order == 1:
            sentences.append(f"Then {decapitalise(step)}")
        else:
            sentences.append(f"{['Next', 'After that', 'Then'][order % 3]}, {decapitalise(step)}")
    return " ".join(sentences)


def _lower_words(text: str) -> str:
    return " ".join(
        w if sum(c.isupper() or c.isdigit() for c in w) >= 2 else w.lower() for w in text.split()
    )


def _is_subheading(line: str) -> bool:
    """Short title lines inside a section, such as "Going Online" or "Reset the Reader"."""
    words = line.split()
    return (
        0 < len(words) <= 6
        and line[-1:] not in ".!?:;,"
        and sum(w[:1].isupper() for w in words) >= max(1, len(words) - 2)
    )


def _intro_for(subheading: str) -> str:
    first = subheading.split()[0].lower()
    lowered = _lower_words(subheading)
    if first.endswith("ing"):
        return f"For {lowered}"
    if _IMPERATIVE.match(subheading):
        return f"To {lowered}"
    return f"For {lowered}"


def section_to_speech(block: str) -> tuple[str, str]:
    """(heading, spoken text) for one cleaned document section."""
    heading = ""
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    if lines and re.fullmatch(r"\*\*[^*]+\*\*", lines[0]):
        heading = lines.pop(0).strip("*").strip().rstrip(":")
    paragraphs: list[str] = []
    items: list[str] = []
    intro = ""
    pending_title = ""

    def flush() -> None:
        nonlocal items, intro, pending_title
        if not items:
            if intro:
                paragraphs.append(_sentence(intro))
            intro = ""
            return
        imperative = sum(bool(_IMPERATIVE.match(i)) for i in items) >= max(1, len(items) // 2)
        if imperative:
            lead = intro or (_intro_for(pending_title) if pending_title else "")
            paragraphs.append(_steps_to_speech(items, lead))
        else:
            facts = " ".join(
                s for s in (_with_subject(i, heading, n) for n, i in enumerate(items)) if s
            )
            if intro and facts:
                paragraphs.append(f"{_sentence(intro)[:-1]}: {facts}")
            elif facts:
                paragraphs.append(facts)
        items, intro, pending_title = [], "", ""

    for line in lines:
        item = re.match(r"^(?:-|\d+[.)])\s*(.*)$", line)
        content = re.sub(r"\*\*", "", item.group(1) if item else line).strip()
        if not re.search(r"[A-Za-z0-9]", content):
            continue
        if content.endswith(":") and len(content) < 90:
            flush()
            intro = content.rstrip(":").strip()
            continue
        if item:
            items.append(content)
        elif _is_subheading(content):
            flush()
            pending_title = content
        else:
            flush()
            pending_title = ""
            spoken = _sentence(content)
            if spoken:
                paragraphs.append(spoken)
    flush()
    return heading, " ".join(p for p in paragraphs if p)
