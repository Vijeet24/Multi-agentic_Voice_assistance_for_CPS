#!/usr/bin/env python3
"""
lab_services.py – Script unifié pour le dashboard I‑CPS.
Partage une seule connexion Snap7 par PLC (principal + CNC) entre tous les threads.
Ajoute une gestion de reconnexion automatique en cas de perte.
Correction des offsets RFID pour RF615R_1 et RF615R_2.
Mise à jour CNC avec adresses DB13 et sécurité porte.
Inclut un thread dédié à l'écriture des états réseau dans DB53 (IP_Device_States).
"""

import socket
import snap7
import subprocess
from snap7.type import Areas
from snap7.util import get_bool, get_string, get_int, get_word
from PIL import Image
import io
import time
import json
import base64
import re
import threading
import requests
import paho.mqtt.client as mqtt
from paho.mqtt.client import CallbackAPIVersion
from playwright.sync_api import sync_playwright

# =============================================================================
# CONFIGURATION GLOBALE
# =============================================================================
PLC_MAIN_IP = '192.168.100.2'
PLC_CNC_IP  = '192.168.100.56'
RACK, SLOT = 0, 1
DB_NUMBER = 13

MQTT_BROKER ="132.207.153.90"
MQTT_PORT = 1883

# --- Nouvelle configuration pour DB53 (IP_Device_States) ---
DB53_DEVICES = [
    (0, "AP1", "192.168.100.11"),
    (1, "AP2", "192.168.100.20"),
    (2, "AP3", "192.168.100.30"),
    (3, "AP4", "192.168.100.40"),
    (4, "Switch", "192.168.100.10"),
    (5, "Edge PC", "192.168.100.4"),
]
DB53_INTERVAL = 5

# =============================================================================
# CONNEXIONS PLC PARTAGÉES (avec verrous)
# =============================================================================
plc_main = None
plc_cnc  = None
lock_main = threading.Lock()
lock_cnc  = threading.Lock()

def connect_plc(ip, name):
    client = snap7.client.Client()
    try:
        client.connect(ip, RACK, SLOT)
        if client.get_connected():
            print(f"✅ [{name}] Connecté à {ip}")
            return client
        else:
            print(f"❌ [{name}] Échec de connexion à {ip}")
            return None
    except Exception as e:
        print(f"❌ [{name}] Exception lors de la connexion à {ip} : {e}")
        return None

def reconnect_plc(ip, name):
    global plc_main, plc_cnc
    while True:
        print(f"🔄 [{name}] Tentative de reconnexion à {ip} …")
        client = connect_plc(ip, name)
        if client:
            if ip == PLC_MAIN_IP:
                with lock_main:
                    plc_main = client
            else:
                with lock_cnc:
                    plc_cnc = client
            return
        time.sleep(5)

# =============================================================================
# DÉMARRAGE AUTOMATIQUE DE MOSQUITTO
# =============================================================================
def start_mosquitto_if_needed():
    """Démarre le broker Mosquitto s’il n’est pas déjà en écoute sur le port 1883."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(1)
    result = sock.connect_ex(('127.0.0.1', 1883))
    sock.close()
    if result != 0:
        print("[Mosquitto] Démarrage automatique…")
        mosquitto_path = r"C:\Program Files\Mosquitto\mosquitto.exe"  # Windows
        config_path = r"C:\Users\Admin\Documents\mosquitto_custom.conf"
        try:
            subprocess.Popen(
                [mosquitto_path, "-v", "-c", config_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
            )
            time.sleep(2)
            print("[Mosquitto] Broker démarré.")
        except Exception as e:
            print(f"[Mosquitto] Erreur lors du démarrage : {e}")
    else:
        print("[Mosquitto] Broker déjà actif sur le port 1883.")

# =============================================================================
# CLIENT MQTT AVEC RECONNEXION AUTOMATIQUE
# =============================================================================
def create_mqtt_client(client_id):
    """Crée un client MQTT avec reconnexion automatique après déconnexion."""
    client = mqtt.Client(callback_api_version=CallbackAPIVersion.VERSION2, client_id=client_id)

    def on_disconnect(client, userdata, reason_code, properties=None):
        print(f"[MQTT] {client_id} déconnecté (code {reason_code}). Tentative de reconnexion…")
        while True:
            try:
                client.reconnect()
                print(f"[MQTT] {client_id} reconnexion réussie.")
                break
            except Exception:
                time.sleep(5)

    client.on_disconnect = on_disconnect
    return client

def connect_mqtt(client, client_name="?"):
    """Connexion au broker avec tentatives multiples jusqu'à succès."""
    print(f"[MQTT] Connexion de {client_name} au broker {MQTT_BROKER}:{MQTT_PORT}…")
    while True:
        try:
            client.connect(MQTT_BROKER, MQTT_PORT, keepalive=30)
            print(f"[MQTT] {client_name} connecté.")
            return True
        except Exception as e:
            print(f"[MQTT] {client_name} échec connexion ({e}). Nouvelle tentative dans 5s…")
            time.sleep(5)

# =============================================================================
# Connexions initiales PLC
# =============================================================================
plc_main = connect_plc(PLC_MAIN_IP, "PLC principal")
if not plc_main:
    print("❌ Impossible de se connecter au PLC principal. Arrêt.")
    exit(1)

plc_cnc = connect_plc(PLC_CNC_IP, "PLC CNC")
if not plc_cnc:
    print("⚠️  Connexion au PLC CNC échouée. L'Air Blower ne sera pas mis à jour.")

# =============================================================================
# 1. DEVICE STATUS
# =============================================================================
DEVICE_BITS = {
    "IOL_Master_1":  1,
    "IOL_Master_2":  2,
    "IOL_Master_3":  3,
    "MV540":         4,
    "RFID_1":        5,
    "RFID_2":        6,
    "Cognex_Camera": 7,
}

def ping(host):
    try:
        result = subprocess.run(
            ["ping", "-n", "1", "-w", "2000", host],
            capture_output=True, text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        )
        return result.returncode == 0
    except Exception:
        return False

def read_switch_status():
    try:
        with lock_main:
            data = plc_main.read_area(Areas.PE, 0, 765, 1)
        return get_bool(data, 0, 1)
    except Exception as e:
        print(f"[DeviceStatus] Erreur lecture switch : {e}")
        return False

def device_status_thread():
    client = create_mqtt_client("lab-device-status")
    connect_mqtt(client, "DeviceStatus")
    client.loop_start()

    DEBOUNCE_COUNT = 3
    previous_bits = {}
    bit_counters = {}
    previous_network = {}
    network_counters = {}
    for dev in ("EdgePC", "PLC_Principal", "PLC_CNC", "CNC", "SWITCH"):
        previous_network[dev] = False
        network_counters[dev] = 0

    while True:
        try:
            with lock_main:
                data = plc_main.read_area(Areas.PE, 0, 1, 1)
            payload = {"readStartTime": int(time.time() * 1000)}

            for name, bit in DEVICE_BITS.items():
                current = get_bool(data, 0, bit)
                if name not in previous_bits:
                    previous_bits[name] = current
                    bit_counters[name] = 0
                    payload[name] = current
                    continue

                if current != previous_bits[name]:
                    bit_counters[name] += 1
                    if bit_counters[name] >= DEBOUNCE_COUNT:
                        previous_bits[name] = current
                        bit_counters[name] = 0
                        payload[name] = current
                    else:
                        payload[name] = previous_bits[name]
                else:
                    bit_counters[name] = 0
                    payload[name] = current

            new_values = {
                "EdgePC":        ping("192.168.100.4"),
                "PLC_Principal": ping("192.168.100.2"),
                "PLC_CNC":       ping("192.168.100.56"),
                "CNC":           ping("192.168.100.56"),
                "SWITCH":        ping("192.168.100.10"),
            }

            for dev, current in new_values.items():
                if dev not in previous_network:
                    previous_network[dev] = current
                    network_counters[dev] = 0
                    payload[dev] = current
                    continue

                if current != previous_network[dev]:
                    network_counters[dev] += 1
                    if network_counters[dev] >= DEBOUNCE_COUNT:
                        previous_network[dev] = current
                        network_counters[dev] = 0
                        payload[dev] = current
                    else:
                        payload[dev] = previous_network[dev]
                else:
                    network_counters[dev] = 0
                    payload[dev] = current

            client.publish("icps/device_status", json.dumps(payload), qos=0)
            status_str = " ".join(
                f"{k[:4]}:{'🟢' if v else '🔴'}"
                for k, v in payload.items()
                if k != "readStartTime" and isinstance(v, bool)
            )
            print(f"[DeviceStatus] {status_str}")
            time.sleep(1)

        except Exception as e:
            print(f"[DeviceStatus] Erreur : {e}")
            reconnect_plc(PLC_MAIN_IP, "PLC principal")

# =============================================================================
# 2. STOCK SENSORS
# =============================================================================
SENSOR_LIST = [
    ("Sensor_1",  384, 0, 401,  4),
    ("Sensor_2",  417, 0, 434, 4),
    ("Sensor_3",  450, 0, 467, 4),
    ("Sensor_4",  186, 0, 203, 4),
    ("Sensor_5",  219, 0, 236, 4),
    ("Sensor_6",  252, 0, 269, 4),
    ("Sensor_7",  582, 0, 599, 4),
    ("Sensor_8",  615, 0, 632, 4),
    ("Sensor_9",  648, 0, 665, 4),
    ("Sensor_10", 483, 0, 500, 4),
    ("Sensor_11", 516, 0, 533, 4),
    ("Sensor_12", 549, 0, 566, 4),
    ("Sensor_13", 285, 0, 302, 4),
    ("Sensor_14", 318, 0, 335, 4),
    ("Sensor_15", 351, 0, 368, 4),
    ("Sensor_16", 681, 0, 698, 4),
    ("Sensor_17", 747, 0, 731, 4),
    ("Sensor_18", 714, 0, 764, 4),
]

def stock_sensors_thread():
    client = create_mqtt_client("lab-stock-sensors")
    connect_mqtt(client, "StockSensors")
    client.loop_start()

    UNIQUE_VALUE_BYTES = sorted(set(addr for _, addr, _, _, _ in SENSOR_LIST))
    UNIQUE_ONLINE_BYTES = sorted(set(addr_on for _, _, _, addr_on, _ in SENSOR_LIST))

    while True:
        try:
            with lock_main:
                value_data = {addr: plc_main.read_area(Areas.PE, 0, addr, 1) for addr in UNIQUE_VALUE_BYTES}
                online_data = {addr: plc_main.read_area(Areas.PE, 0, addr, 1) for addr in UNIQUE_ONLINE_BYTES}

            payload = {}
            for name, byte_val, bit_val, byte_on, bit_on in SENSOR_LIST:
                payload[name] = {
                    "value": get_bool(value_data[byte_val], 0, bit_val),
                    "connected": get_bool(online_data[byte_on], 0, bit_on)
                }
            payload["readStartTime"] = int(time.time() * 1000)

            client.publish("plc/sensors", json.dumps(payload), qos=0)
            print(f"[StockSensors] Publié {len(payload)-1} capteurs")
            time.sleep(1)
        except Exception as e:
            print(f"[StockSensors] Erreur : {e}")
            reconnect_plc(PLC_MAIN_IP, "PLC principal")

# =============================================================================
# 3. RFID STATUS
# =============================================================================

def clean_string(raw: str) -> str:
    """Nettoie la chaîne en coupant au premier caractère nul et en supprimant les espaces superflus."""
    return raw.split('\x00')[0].strip()

def read_s7string(data: bytearray, start: int, max_len: int) -> str:
    """
    Lit une chaîne S7-String depuis un buffer et la nettoie.
    - Respecte la longueur réelle indiquée dans le header S7.
    - Coupe au premier octet nul.
    - Supprime les caractères non imprimables.
    """
    try:
        actual_len = data[start + 1]
        if actual_len > max_len:
            actual_len = max_len
        raw = bytes(data[start + 2 : start + 2 + actual_len])
        text = raw.split(b'\x00')[0].decode('ascii', errors='ignore')
        return ''.join(ch for ch in text if ch.isprintable())
    except Exception:
        # Fallback : lecture brute jusqu'à max_len puis nettoyage
        raw = bytes(data[start : start + max_len])
        text = raw.split(b'\x00')[0].decode('ascii', errors='ignore')
        return ''.join(ch for ch in text if ch.isprintable())

def read_int(data: bytearray, start: int, signed: bool = True) -> int:
    """Lit un entier 16 bits signé ou non signé."""
    return int.from_bytes(data[start:start+2], byteorder='big', signed=signed)

def extract_rf615_data(data: bytearray, base: int) -> dict:
    """
    Extrait les champs d'un lecteur RFID à partir d'un buffer de données.
    `base` est l'offset de départ de la structure dans la DB13.
    """
    return {
        "readRequest":   get_bool(data, base + 0, 0),
        "readDataAvail": get_bool(data, base + 0, 1),
        "readDataLen":   read_int(data,  base + 2, signed=False),
        "readData":      read_s7string(data, base + 4, 254),
        "readError":     get_bool(data, base + 260, 0),
        "readErrorMsg":  read_s7string(data, base + 262, 254),
        "readReset":     get_bool(data, base + 518, 0),
        "writeRequest":  get_bool(data, base + 518, 1),
        "writeData":     read_s7string(data, base + 520, 254),
        "writeDone":     get_bool(data, base + 776, 0),
        "writeError":    get_bool(data, base + 776, 1),
        "writeErrorMsg": read_s7string(data, base + 778, 254),
        "writeReset":    get_bool(data, base + 1034, 0),
        "enableLogic":   get_bool(data, base + 1034, 1)
    }

def rfid_status_thread():
    """Thread de publication de l'état des deux lecteurs RFID."""
    client = create_mqtt_client("lab-rfid-status")
    connect_mqtt(client, "RFIDStatus")
    client.loop_start()

    while True:
        try:
            with lock_main:
                data = plc_main.db_read(DB_NUMBER, 0, 3000)
                input_byte = plc_main.read_area(Areas.PE, 0, 1, 1)

            timestamp = int(time.time() * 1000)
            rfid1_connected = get_bool(input_byte, 0, 5)
            rfid2_connected = get_bool(input_byte, 0, 6)

            rfid1_data = extract_rf615_data(data, 550)
            rfid2_data = extract_rf615_data(data, 1586)

            rfid1_data["enableLogic"] = rfid1_connected
            rfid2_data["enableLogic"] = rfid2_connected

            payload = {
                "RF615R_1": rfid1_data,
                "RF615R_2": rfid2_data,
                "readStartTime": timestamp
            }

            client.publish("icps/rfid", json.dumps(payload), qos=0)
            print(f"[RFIDStatus] 1:connected={rfid1_connected} 2:connected={rfid2_connected}")

            time.sleep(1)

        except Exception as e:
            print(f"[RFIDStatus] Erreur : {e}")
            reconnect_plc(PLC_MAIN_IP, "PLC principal")
# =============================================================================
# 4. AP STATUS
# =============================================================================
ACCESS_POINTS = {
    "AP1": "192.168.100.11",
    "AP2": "192.168.100.20",
    "AP3": "192.168.100.30",
    "AP4": "192.168.100.40",
}

def ap_status_thread():
    client = create_mqtt_client("lab-ap-status")
    connect_mqtt(client, "APStatus")
    client.loop_start()
    while True:
        payload = {}
        for ap_name, ip in ACCESS_POINTS.items():
            try:
                result = subprocess.run(["ping", "-n", "1", "-w", "2000", ip],
                                        capture_output=True, text=True,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
                payload[ap_name] = (result.returncode == 0)
            except Exception:
                payload[ap_name] = False
        client.publish("icps/ap_status", json.dumps(payload), qos=0)
        status_str = " ".join(f"{k}:{'🟢' if v else '🔴'}" for k, v in payload.items())
        print(f"[APStatus] {status_str}")
        time.sleep(5)

# =============================================================================
# 5. CNC STATUS
# =============================================================================
def cnc_status_thread():
    client = create_mqtt_client("lab-cnc-status")
    connect_mqtt(client, "CNCStatus")
    client.loop_start()

    TIMEOUT = 5
    last_success_time = 0

    while True:
        try:
            plc_cnc_ok = False
            if plc_cnc:
                try:
                    with lock_cnc:
                        plc_cnc.read_area(Areas.MK, 0, 1, 1)
                    plc_cnc_ok = True
                except Exception:
                    plc_cnc_ok = False

            if not plc_cnc_ok:
                if time.time() - last_success_time > TIMEOUT:
                    payload = {"connected": False}
                    client.publish("cnc/status", json.dumps(payload), qos=0)
                    print("[CNCStatus] PLC CNC injoignable – envoi état déconnecté")
                time.sleep(1)
                continue

            with lock_main:
                data = plc_main.db_read(DB_NUMBER, 4956, 2)

            doorOpen    = get_bool(data, 0, 0)
            doorClosed  = get_bool(data, 0, 1)
            chuckOpen   = get_bool(data, 0, 2)
            chuckClosed = get_bool(data, 0, 3)
            cycleDone   = get_bool(data, 0, 4)

            airBlower = False
            if plc_cnc:
                with lock_cnc:
                    mk_data = plc_cnc.read_area(Areas.MK, 0, 2, 1)
                airBlower = get_bool(mk_data, 0, 6)

            payload = {
                "connected": True,
                "doorUp":         doorOpen and not doorClosed,
                "doorDown":       doorClosed and not doorOpen,
                "doorMoving":     not doorOpen and not doorClosed,
                "chuckClamped":   chuckClosed,
                "chuckUnclamped": chuckOpen,
                "alarm":          False,
                "machineReady":   not cycleDone,
                "cycleStart":     False,
                "airBlower":      airBlower,
            }
            client.publish("cnc/status", json.dumps(payload), qos=0)
            last_success_time = time.time()
            print(f"[CNCStatus] Porte:{'⬆' if payload['doorUp'] else '⬇' if payload['doorDown'] else '⏳'} "
                  f"Blower:{'💨' if payload['airBlower'] else '⏸'}")
            time.sleep(1)

        except Exception as e:
            print(f"[CNCStatus] Erreur : {e}")
            reconnect_plc(PLC_MAIN_IP, "PLC principal")

# =============================================================================
# 6. ROBOT STATUS
# =============================================================================
def robot_status_thread():
    client = create_mqtt_client("lab-robot-status")
    connect_mqtt(client, "RobotStatus")
    client.loop_start()

    ROBOTS = {
        'SCOUT_1': {
            'base': 2622, 'size': 1400,
            'command': 2622, 'execute': 2878, 'reset': 2878, 'done': 2878,
            'error': 2878, 'errorMsg': 2880, 'statusMsg': 3136, 'enableLogic': 3392
        },
        'SCOUT_2': {
            'base': 3394, 'size': 800,
            'command': 3394, 'execute': 3650, 'reset': 3650, 'done': 3650,
            'error': 3650, 'errorMsg': 3652, 'statusMsg': 3908, 'enableLogic': 4164
        },
        'ROSIE': {
            'base': 4166, 'size': 800,
            'command': 4166, 'execute': 4422, 'reset': 4422, 'done': 4422,
            'error': 4422, 'errorMsg': 4424, 'statusMsg': 4680, 'enableLogic': 4936
        }
    }

    while True:
        try:
            payload = {}
            for robot_name, cfg in ROBOTS.items():
                with lock_main:
                    data = plc_main.db_read(DB_NUMBER, cfg['base'], cfg['size'])

                byte_off = cfg['execute'] - cfg['base']
                status_byte = data[byte_off]
                execute = bool(status_byte & (1 << 0))
                reset   = bool(status_byte & (1 << 1))
                done    = bool(status_byte & (1 << 2))
                error   = bool(status_byte & (1 << 3))

                command    = read_s7string(data, cfg['command'] - cfg['base'], 254)
                error_msg  = read_s7string(data, cfg['errorMsg'] - cfg['base'], 254)
                status_msg = read_s7string(data, cfg['statusMsg'] - cfg['base'], 254)

                en_off = cfg['enableLogic'] - cfg['base']
                enable_logic = bool(data[en_off] & (1 << 0))

                position = None
                if status_msg:
                    match = re.search(r'x:([\d.-]+)\s*y:([\d.-]+)', status_msg)
                    if match:
                        position = {'x': float(match.group(1)), 'y': float(match.group(2))}

                payload[robot_name] = {
                    "command": command,
                    "enableLogic": enable_logic,
                    "execute": execute,
                    "reset": reset,
                    "done": done,
                    "error": error,
                    "errorMsg": error_msg,
                    "statusMsg": status_msg,
                    "position": position
                }

            client.publish("icps/robots", json.dumps(payload), qos=0)
            print(f"[Robots] Publié : {', '.join(payload.keys())}")
            time.sleep(1)
        except Exception as e:
            print(f"[Robots] Erreur : {e}")
            reconnect_plc(PLC_MAIN_IP, "PLC principal")

# =============================================================================
# 7. MV540 STATUS
# =============================================================================
def mv540_status_thread():
    client = create_mqtt_client("lab-mv540-status")
    connect_mqtt(client, "MV540Status")
    client.loop_start()
    while True:
        try:
            with lock_main:
                ctrl_byte = plc_main.db_read(DB_NUMBER, 0, 1)
                data_block = plc_main.db_read(DB_NUMBER, 2, 770)

            read_request = get_bool(ctrl_byte, 0, 0)
            read_avail   = get_bool(ctrl_byte, 0, 1)

            read_data = read_s7string(data_block, 0, 254)

            read_error = get_bool(data_block, 256, 0)
            read_error_msg = read_s7string(data_block, 258, 254)

            payload = {
                "enabled": True,
                "activity": "reading" if read_request else ("data_available" if read_avail else "idle"),
                "read": {
                    "request": read_request,
                    "dataAvailable": read_avail,
                    "data": read_data,
                    "error": read_error,
                    "errorMsg": read_error_msg
                },
                "write": {"request": False, "data": "", "done": False, "error": False, "errorMsg": ""}
            }
            client.publish("icps/mv540", json.dumps(payload), qos=0)
            print(f"[MV540] Activité: {payload['activity']}, Data: {read_data[:30]}...")
            time.sleep(1)
        except Exception as e:
            print(f"[MV540] Erreur : {e}")
            reconnect_plc(PLC_MAIN_IP, "PLC principal")

# =============================================================================
# 8. COGNEX PUBLISHER
# =============================================================================
def read_cognex_explicit(plc):
    with lock_main:
        pa_data = plc.read_area(Areas.PA, 0, 12, 6)
        pe_data = plc.read_area(Areas.PE, 0, 13, 45)
    cognex = {}
    cognex["online"]                = get_bool(pe_data, 0, 7)
    cognex["triggerEnable"]         = get_bool(pa_data, 0, 0)
    cognex["trigger"]               = get_bool(pa_data, 0, 1)
    cognex["triggerAck"]            = get_bool(pe_data, 0, 1)
    cognex["inspectionCompleted"]   = get_bool(pa_data, 3, 1)
    cognex["inspectionResultsAck"]  = get_bool(pa_data, 1, 1)
    cognex["resultValid"]           = get_bool(pe_data, 3, 3)
    cognex["acquisitionID"] = get_int(pe_data, 1)
    cognex["inspectionID"] = get_word(pe_data, 40)
    cognex["inspectionResults"] = pe_data[44]
    cognex["error"]    = get_bool(pe_data, 4, 7)
    cognex["errorID"]  = get_word(pe_data, 5)
    return cognex

def cognex_publisher_thread():
    client = create_mqtt_client("lab-cognex-pub")
    connect_mqtt(client, "CognexPub")
    client.loop_start()
    while True:
        try:
            data = read_cognex_explicit(plc_main)
            timestamp = int(time.time() * 1000)
            message = {
                "triggerEnable":             data["triggerEnable"],
                "trigger":                   data["trigger"],
                "triggerAck":                data["triggerAck"],
                "acquisitionID":             data["acquisitionID"],
                "reset":                     False,
                "inspectionComplete":        data["inspectionCompleted"],
                "inspectionID":              data["inspectionID"],
                "inspectionResults":         data["inspectionResults"],
                "inspectionResultsAccepted": data["resultValid"],
                "inspectionResultsCode":     0,
                "enableLogic":               data["online"],
                "cognexError":               data["error"],
                "cognexErrorID":             data["errorID"],
                "readStartTime":             timestamp
            }
            client.publish("icps/cognex", json.dumps(message), qos=0)
            print(f"[CognexPub] inspectionComplete: {data['inspectionCompleted']}, resultValid: {data['resultValid']}")
            time.sleep(1)
        except Exception as e:
            print(f"[CognexPub] Erreur : {e}")
            reconnect_plc(PLC_MAIN_IP, "PLC principal")

# =============================================================================
# 9. IMAGE PUBLISHER
# =============================================================================
IMAGE_PATH_RE = re.compile(r'cam0/img/\d+')

def image_publisher_thread():
    client = create_mqtt_client("lab-image-publisher")
    connect_mqtt(client, "ImagePublisher")
    client.loop_start()

    VIEWPORT_WIDTH = 1920
    VIEWPORT_HEIGHT = 1080
    DISPLAY_SELECTOR = 'svg[id$="__display_svgdisplay"]'
    IMAGE_SELECTOR = 'image.pixelated'
    PAN_CONTROLS_SELECTOR = '[id$="__pnPanArrows"]'
    IMAGE_PATH_RE = re.compile(r'cam0/img/\d+')

    def get_native_dimensions(page, image_url):
        js_code = f"""
            new Promise((resolve) => {{
                const img = new Image();
                img.onload = () => resolve({{ width: img.naturalWidth, height: img.naturalHeight }});
                img.onerror = () => resolve(null);
                img.src = '{image_url}';
            }})
        """
        result = page.evaluate(js_code)
        if result:
            return result["width"], result["height"]
        raise RuntimeError("Impossible d'obtenir les dimensions natives")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": VIEWPORT_WIDTH, "height": VIEWPORT_HEIGHT},
            device_scale_factor=1
        )
        page = context.new_page()
        page.goto("http://192.168.100.6/")

        page.wait_for_selector(DISPLAY_SELECTOR, state="attached", timeout=10000)
        page.wait_for_selector(IMAGE_SELECTOR, state="attached", timeout=10000)

        page.evaluate(f"""
            (function() {{
                const pan = document.querySelector('{PAN_CONTROLS_SELECTOR}');
                if (pan) pan.style.display = 'none';
            }})();
        """)

        svg_element = page.locator(DISPLAY_SELECTOR).first
        image_element = page.locator(IMAGE_SELECTOR).first
        svg_box = svg_element.bounding_box()
        image_box = image_element.bounding_box()

        if not svg_box or not image_box:
            print("[ImagePublisher] Erreur : impossible d'obtenir les boîtes des éléments")
            return

        left_css = image_box["x"] - svg_box["x"]
        top_css = image_box["y"] - svg_box["y"]
        width_css = image_box["width"]
        height_css = image_box["height"]
        print(f"[ImagePublisher] Coordonnées image : x={left_css:.1f}, y={top_css:.1f}, w={width_css:.1f}, h={height_css:.1f}")

        last_url = None

        while True:
            try:
                new_url = page.evaluate(f"""
                    () => {{
                        const html = document.documentElement.outerHTML;
                        const match = html.match(/cam0\\/img\\/\\d+/);
                        return match ? 'http://192.168.100.6/' + match[0] : null;
                    }}
                """)

                if new_url and new_url != last_url:
                    print(f"[ImagePublisher] Nouvelle image : {new_url}")

                    try:
                        raw_w, raw_h = get_native_dimensions(page, new_url)
                        print(f"   Dimensions natives : {raw_w}x{raw_h}")
                    except Exception as e:
                        print(f"   ❌ Erreur dimensions : {e}")
                        last_url = new_url
                        continue

                    screenshot_bytes = svg_element.screenshot(type="png")
                    full_img = Image.open(io.BytesIO(screenshot_bytes)).convert("RGB")
                    print(f"   ✅ Capture SVG : {full_img.size[0]}x{full_img.size[1]}")

                    left = int(left_css)
                    top = int(top_css)
                    right = int(left_css + width_css)
                    bottom = int(top_css + height_css)

                    left = max(0, left)
                    top = max(0, top)
                    right = min(full_img.width, right)
                    bottom = min(full_img.height, bottom)

                    cropped = full_img.crop((left, top, right, bottom))
                    print(f"   ✅ Recadrage : {cropped.size[0]}x{cropped.size[1]}")

                    if cropped.size != (raw_w, raw_h):
                        cropped = cropped.resize((raw_w, raw_h), Image.LANCZOS)
                        print(f"   ⚠️ Redimensionné à {raw_w}x{raw_h}")

                    buf = io.BytesIO()
                    cropped.save(buf, format="JPEG", quality=95)
                    img_bytes = buf.getvalue()
                    b64 = base64.b64encode(img_bytes).decode('ascii')
                    client.publish("cognex/image/data", b64, qos=1)
                    print(f"   ✅ Publié ({len(img_bytes)} octets)")

                    last_url = new_url

                time.sleep(0.5)

            except Exception as e:
                print(f"[ImagePublisher] Erreur boucle : {e}")
                time.sleep(1)

# =============================================================================
# 10. MISE À JOUR DB53
# =============================================================================
def update_db53_network_states():
    states = [False] * 6
    for idx, _, ip in DB53_DEVICES:
        states[idx] = ping(ip)

    new_byte = 0
    for idx, online in enumerate(states):
        if online:
            new_byte |= (1 << idx)

    try:
        with lock_main:
            current_byte = plc_main.db_read(53, 0, 1)[0]
        if new_byte != current_byte:
            with lock_main:
                plc_main.db_write(53, 0, bytearray([new_byte]))
            state_str = " ".join(f"{name}:{states[idx]}" for idx, name, _ in DB53_DEVICES)
            print(f"[DB53] {state_str}  (octet={new_byte:08b})")
    except Exception as e:
        print(f"[DB53] Erreur : {e}")
        reconnect_plc(PLC_MAIN_IP, "PLC principal")

def network_db53_thread():
    while True:
        try:
            update_db53_network_states()
        except Exception as e:
            print(f"[DB53] Erreur : {e}")
        time.sleep(DB53_INTERVAL)

# =============================================================================
# 11. COMMAND HANDLER
# =============================================================================
COMMANDS = {
    "mv540": {
        "readRequest":  {"offset": 0,   "bit": 0, "type": "bool"},
        "readReset":    {"offset": 516, "bit": 0, "type": "bool"},
        "enableLogic":  {"offset": 516, "bit": 1, "type": "bool"},
    },
    "rf615r_1": {
        "readRequest":  {"offset": 550,  "bit": 0, "type": "bool"},
        "readReset":    {"offset": 1068, "bit": 0, "type": "bool"},
        "writeRequest": {"offset": 1068, "bit": 1, "type": "bool"},
        "writeReset":   {"offset": 1584, "bit": 0, "type": "bool"},
        "enableLogic":  {"offset": 1584, "bit": 1, "type": "bool"},
        "writeData":    {"offset": 1070, "bit": None, "type": "string", "maxLen": 254},
    },
    "rf615r_2": {
        "readRequest":  {"offset": 1586, "bit": 0, "type": "bool"},
        "readReset":    {"offset": 2104, "bit": 0, "type": "bool"},
        "writeRequest": {"offset": 2104, "bit": 1, "type": "bool"},
        "writeReset":   {"offset": 2620, "bit": 0, "type": "bool"},
        "enableLogic":  {"offset": 2620, "bit": 1, "type": "bool"},
        "writeData":    {"offset": 2106, "bit": None, "type": "string", "maxLen": 254},
    },
    "scout_1": {
        "execute":      {"offset": 2878, "bit": 0, "type": "bool"},
        "reset":        {"offset": 2878, "bit": 1, "type": "bool"},
        "enableLogic":  {"offset": 3392, "bit": 0, "type": "bool"},
        "command":      {"offset": 2622, "bit": None, "type": "string", "maxLen": 254},
    },
    "scout_2": {
        "execute":      {"offset": 3650, "bit": 0, "type": "bool"},
        "reset":        {"offset": 3650, "bit": 1, "type": "bool"},
        "enableLogic":  {"offset": 4164, "bit": 0, "type": "bool"},
        "command":      {"offset": 2622+772, "bit": None, "type": "string", "maxLen": 254},
    },
    "rosie": {
        "execute":      {"offset": 4422, "bit": 0, "type": "bool"},
        "reset":        {"offset": 4422, "bit": 1, "type": "bool"},
        "enableLogic":  {"offset": 4936, "bit": 0, "type": "bool"},
        "command":      {"offset": 2622+1544, "bit": None, "type": "string", "maxLen": 254},
    },
    "cognex": {
        "triggerEnable":        {"offset": 4938, "bit": 0, "type": "bool"},
        "trigger":              {"offset": 4938, "bit": 1, "type": "bool"},
        "reset":                {"offset": 4942, "bit": 0, "type": "bool"},
        "inspectionResultsAck": {"offset": 4947, "bit": 0, "type": "bool"},
        "enableLogic":          {"offset": 4950, "bit": 2, "type": "bool"},
    },
    "cnc": {
        "doorClose":   {"offset": 4958, "bit": 0, "type": "bool_cnc"},
        "doorOpen":    {"offset": 4958, "bit": 1, "type": "bool_cnc"},
        "chuckClose":  {"offset": 4958, "bit": 2, "type": "bool_cnc"},
        "chuckOpen":   {"offset": 4958, "bit": 3, "type": "bool_cnc"},
        "startCycle":  {"offset": 4958, "bit": 4, "type": "bool_cnc"},
        "reset":       {"offset": 4960, "bit": 0, "type": "bool_cnc"},
        "enableLogic": {"offset": 4960, "bit": 1, "type": "bool_cnc"},
    },
    "cnc_air": {
        "airBlower": {"offset": 2, "bit": 6, "type": "bool_mk"},
    },
    "manuel": {
        "exe_rosie":   {"offset": 4982, "bit": 0, "type": "bool"},
        "exe_scout_1": {"offset": 4982, "bit": 1, "type": "bool"},
        "exe_scout_2": {"offset": 4982, "bit": 2, "type": "bool"},
        "mode_manuel": {"offset": 4982, "bit": 3, "type": "bool"},
    },
    "scenarios": {
        "launch_b": {"offset": 6, "bit": 7, "type": "bool_q"},
    },
}

def write_bool(offset, bit, value):
    with lock_main:
        data = plc_main.db_read(DB_NUMBER, offset, 1)
        byte_val = data[0]
        if value:
            byte_val |= (1 << bit)
        else:
            byte_val &= ~(1 << bit)
        plc_main.db_write(DB_NUMBER, offset, bytearray([byte_val]))

def write_string(offset, max_len, value):
    header = bytes([max_len, len(value)])
    payload = header + value.encode('ascii') + b'\x00' * (max_len - len(value))
    with lock_main:
        plc_main.db_write(DB_NUMBER, offset, bytearray(payload))

def write_bool_q(offset, bit, value):
    with lock_main:
        data = plc_main.read_area(Areas.PA, 0, offset, 1)
        byte_val = data[0]
        if value:
            byte_val |= (1 << bit)
        else:
            byte_val &= ~(1 << bit)
        plc_main.write_area(Areas.PA, 0, offset, bytearray([byte_val]))

def write_bool_mk(offset, bit, value):
    if not plc_cnc:
        return
    with lock_cnc:
        data = plc_cnc.read_area(Areas.MK, 0, offset, 1)
        byte_val = data[0]
        if value:
            byte_val |= (1 << bit)
        else:
            byte_val &= ~(1 << bit)
        plc_cnc.write_area(Areas.MK, 0, offset, bytearray([byte_val]))

def write_cnc_bool(offset, bit, value):
    with lock_main:
        if offset == 4958:
            data = plc_main.db_read(DB_NUMBER, 4958, 1)
            door_close_active = get_bool(data, 0, 0)
            door_open_active  = get_bool(data, 0, 1)
            if bit == 1 and value and door_close_active:
                print("⚠️ Sécurité CNC : doorClose actif, impossible d'ouvrir la porte.")
                return
            if bit == 0 and value and door_open_active:
                print("⚠️ Sécurité CNC : doorOpen actif, impossible de fermer la porte.")
                return
        data = plc_main.db_read(DB_NUMBER, offset, 1)
        byte_val = data[0]
        if value:
            byte_val |= (1 << bit)
        else:
            byte_val &= ~(1 << bit)
        plc_main.db_write(DB_NUMBER, offset, bytearray([byte_val]))

def command_handler_thread():
    if not plc_main:
        print("[CommandHandler] PLC principal non connecté. Thread arrêté.")
        return

    client = create_mqtt_client("lab-command-handler")
    connect_mqtt(client, "CommandHandler")
    client.on_connect = None  # on réutilise la connexion

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe("command/plc", qos=1)
            print("[CommandHandler] Abonné à command/plc")
        else:
            print(f"[CommandHandler] Échec connexion MQTT, code {reason_code}")

    def on_message(client, userdata, msg):
        try:
            cmd = json.loads(msg.payload.decode())
            equipment = cmd.get("equipment", "").lower()
            variable  = cmd.get("variable")
            value     = cmd.get("value")
            timestamp = cmd.get("timestamp", int(time.time() * 1000))

            if not equipment or not variable or value is None:
                return

            if equipment == "cnc" and variable == "airBlower":
                addr = COMMANDS.get("cnc_air", {}).get("airBlower")
                if addr:
                    write_bool_mk(addr["offset"], addr["bit"], bool(value))
                    print(f"[CommandHandler] ✅ cnc/airBlower = {value}")
                    ack = {"equipment": "cnc", "variable": "airBlower", "value": value,
                           "status": "ok", "timestamp": timestamp}
                    client.publish("command/ack", json.dumps(ack), qos=0)
                return

            addr = COMMANDS.get(equipment, {}).get(variable)
            if not addr:
                print(f"[CommandHandler] Variable inconnue : {cmd.get('equipment')}/{variable}")
                return

            t = addr["type"]
            if t == "bool":
                write_bool(addr["offset"], addr["bit"], bool(value))
            elif t == "string":
                write_string(addr["offset"], addr["maxLen"], str(value))
            elif t == "bool_mk":
                write_bool_mk(addr["offset"], addr["bit"], bool(value))
            elif t == "bool_cnc":
                write_cnc_bool(addr["offset"], addr["bit"], bool(value))
            elif t == "bool_q":
                write_bool_q(addr["offset"], addr["bit"], bool(value))
            else:
                return

            print(f"[CommandHandler] ✅ {equipment}/{variable} = {value}")
            ack = {"equipment": equipment, "variable": variable, "value": value,
                   "status": "ok", "timestamp": timestamp}
            client.publish("command/ack", json.dumps(ack), qos=0)

        except Exception as e:
            print(f"[CommandHandler] Erreur : {e}")

    # Ajouter les callbacks
    client.on_connect = on_connect
    client.on_message = on_message
    client.loop_forever()

# =============================================================================
# LANCEMENT DE TOUS LES THREADS
# =============================================================================
if __name__ == "__main__":
    print("🚀 Lancement de tous les services...")
    start_mosquitto_if_needed()
    threads = [
        threading.Thread(target=device_status_thread, daemon=True, name="DeviceStatus"),
        threading.Thread(target=stock_sensors_thread, daemon=True, name="StockSensors"),
        threading.Thread(target=rfid_status_thread, daemon=True, name="RFIDStatus"),
        threading.Thread(target=ap_status_thread, daemon=True, name="APStatus"),
        threading.Thread(target=robot_status_thread, daemon=True, name="RobotStatus"),
        threading.Thread(target=mv540_status_thread, daemon=True, name="MV540Status"),
        threading.Thread(target=cnc_status_thread, daemon=True, name="CNCStatus"),
        threading.Thread(target=cognex_publisher_thread, daemon=True, name="CognexPub"),
        threading.Thread(target=image_publisher_thread, daemon=True, name="ImagePublisher"),
        threading.Thread(target=command_handler_thread, daemon=True, name="CommandHandler"),
        threading.Thread(target=network_db53_thread, daemon=True, name="NetworkDB53"),
    ]
    for t in threads:
        t.start()
    print("🟢 Tous les services sont actifs. Ctrl+C pour arrêter.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n🛑 Arrêt demandé.")