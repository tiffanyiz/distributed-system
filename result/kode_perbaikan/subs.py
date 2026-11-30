import csv
import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt
from dotenv import load_dotenv

# Membaca .env yang berada di folder MQTT.
load_dotenv(
    Path(__file__).with_name(".env"),
    override=True,
    encoding="utf-8-sig",
)

BROKER = os.environ["MQTT_BROKER"]
PORT = int(os.environ.get("MQTT_PORT", "8883"))
USERNAME = os.environ["MQTT_USERNAME"]
PASSWORD = os.environ["MQTT_PASSWORD"]

# Harus sama dengan publisher.
TOPIC = os.environ.get("MQTT_TOPIC", "sister/temp/kelompok_asus")
QOS = int(os.environ.get("MQTT_QOS", "1"))
# client_id HARUS unik per penerima (set SUB_ID=sub01, sub02, ... di .env/terminal)
SUB_ID = os.environ.get("SUB_ID", "sub01")

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
LOG_DIR.mkdir(exist_ok=True)

session_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
LOG_FILE = LOG_DIR / f"mqtt_receiver_{SUB_ID}_{session_id}.csv"

COLUMNS = [
    "timestamp_iso",
    "node_id",
    "protocol",
    "t_send_ms",
    "t_recv_ms",
    "payload_bytes",
    "suhu",
    "sequence_no",
]

log_file = LOG_FILE.open("w", newline="", encoding="utf-8")
writer = csv.DictWriter(log_file, fieldnames=COLUMNS)
writer.writeheader()
log_file.flush()


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        print(f"Koneksi ditolak: {reason_code}", flush=True)
        return

    print(f"Terhubung ke {BROKER}", flush=True)
    result, message_id = client.subscribe(TOPIC, qos=QOS)

    if result != mqtt.MQTT_ERR_SUCCESS:
        print(f"Gagal meminta subscription: {result}", flush=True)


def on_subscribe(client, userdata, mid, reason_codes, properties):
    if any(code.is_failure for code in reason_codes):
        print(f"Subscription ditolak: {reason_codes}", flush=True)
    else:
        print(f"SIAP menerima pesan pada topic: {TOPIC}", flush=True)


def on_message(client, userdata, message):
    t_recv_ms = time.time_ns() // 1_000_000

    try:
        data = json.loads(message.payload.decode("utf-8"))

        if not isinstance(data, dict):
            raise ValueError("Payload bukan objek JSON")

        if not isinstance(data["node_id"], str) or not data["node_id"]:
            raise ValueError("node_id tidak valid")

        if type(data["t_send"]) is not int or data["t_send"] <= 0:
            raise ValueError("t_send tidak valid")

        if type(data["sequence_no"]) is not int or data["sequence_no"] < 1:
            raise ValueError("sequence_no tidak valid")

        if (
            type(data["suhu"]) not in (int, float)
            or not math.isfinite(data["suhu"])
        ):
            raise ValueError("suhu tidak valid")

    except (ValueError, KeyError, UnicodeDecodeError) as error:
        print(f"Pesan diabaikan: {error}", flush=True)
        return

    writer.writerow({
        "timestamp_iso": datetime.fromtimestamp(
            t_recv_ms / 1000, tz=timezone.utc
        ).isoformat(),
        "node_id": data["node_id"],
        "protocol": "mqtt",
        "t_send_ms": data["t_send"],
        "t_recv_ms": t_recv_ms,
        "payload_bytes": len(message.payload),
        "suhu": data["suhu"],
        "sequence_no": data["sequence_no"],
    })
    log_file.flush()

    print(
        f"DITERIMA | node={data['node_id']} | "
        f"seq={data['sequence_no']} | suhu={data['suhu']:.2f} C",
        flush=True,
    )


client = mqtt.Client(
    callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
    client_id=f"kelompok_asus_{SUB_ID}",
    protocol=mqtt.MQTTv311,
    clean_session=False,
)

client.username_pw_set(USERNAME, PASSWORD)
client.tls_set()

client.on_connect = on_connect
client.on_subscribe = on_subscribe
client.on_message = on_message

try:
    print(f"Log penerima: {LOG_FILE}")
    print(f"Menghubungkan ke {BROKER}:{PORT}...")
    client.connect(BROKER, PORT, keepalive=60)
    client.loop_forever()

except KeyboardInterrupt:
    print("\nSubscriber dihentikan.")

except Exception as error:
    print(f"Subscriber gagal: {error}")

finally:
    client.disconnect()
    log_file.close()