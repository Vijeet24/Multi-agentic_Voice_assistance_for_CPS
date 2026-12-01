"""Subscribe to the lab MQTT topics and file each sample in the realtime folder."""

from __future__ import annotations

import json
import logging
import os
import threading

from multi_agent.realtime_store import record_sample

logger = logging.getLogger("cps_voice_assistant.realtime")

TOPICS = (
    "icps/device_status",
    "plc/sensors",
    "icps/rfid",
    "icps/ap_status",
    "cnc/status",
    "icps/robots",
    "icps/mv540",
    "icps/cognex",
)

_client = None
_started = False
_connected = False
_lock = threading.Lock()


def is_connected() -> bool:
    return _connected


def start_realtime_feed() -> None:
    global _client, _started
    if os.environ.get("MQTT_ENABLED", "1") == "0":
        logger.info("MQTT realtime feed disabled")
        return
    with _lock:
        if _started:
            return
        _started = True
    try:
        import paho.mqtt.client as mqtt
        from paho.mqtt.client import CallbackAPIVersion
    except ImportError:
        logger.warning("paho-mqtt is not installed; realtime answers use the saved snapshot only")
        return

    broker = os.environ.get("MQTT_BROKER", "132.207.153.90")
    port = int(os.environ.get("MQTT_PORT", "1883"))
    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id="cps-voice-assistant-reader",
    )

    def on_connect(client, userdata, flags, reason_code, properties=None):
        global _connected
        _connected = str(reason_code) in {"0", "Success"}
        if not _connected:
            logger.warning("MQTT connect failed: %s", reason_code)
            return
        for topic in TOPICS:
            client.subscribe(topic, qos=0)
        logger.info("Realtime feed subscribed to %s topics on %s:%s", len(TOPICS), broker, port)

    def on_disconnect(client, userdata, flags, reason_code, properties=None):
        global _connected
        _connected = False
        logger.warning("Realtime feed disconnected: %s", reason_code)

    def on_message(client, userdata, message):
        try:
            payload = json.loads(message.payload.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            payload = {"raw": message.payload.decode("utf-8", errors="replace")[:500]}
        if not isinstance(payload, dict):
            payload = {"value": payload}
        record_sample(message.topic, payload, origin="live")

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    try:
        client.connect_async(broker, port, keepalive=30)
        client.loop_start()
    except Exception:
        logger.exception("Could not start the realtime MQTT feed")
        return
    _client = client


def stop_realtime_feed() -> None:
    global _client, _connected, _started
    client = _client
    _client = None
    _connected = False
    _started = False
    if client is not None:
        client.loop_stop()
        client.disconnect()
