import csv
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from flask import Flask, request, jsonify

app = Flask(__name__)

# Folder logs berada di folder utama proyek.
LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
LOG_DIR.mkdir(exist_ok=True)

# Setiap server dijalankan, gunakan file log baru.
session_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
LOG_FILE = LOG_DIR / f"rest_receiver_{session_id}.csv"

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

with LOG_FILE.open("w", newline="", encoding="utf-8") as file:
    csv.writer(file).writerow(COLUMNS)

log_lock = Lock()


@app.route("/suhu", methods=["POST"])
def receive_temperature():
    # Waktu masuk ke handler aplikasi.
    t_recv_ms = time.time_ns() // 1_000_000

    raw_payload = request.get_data()
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({"error": "Payload harus berupa objek JSON"}), 400

    try:
        node_id = data["node_id"]
        t_send_ms = data["t_send"]
        sequence_no = data["sequence_no"]
        suhu = data["suhu"]

        if not isinstance(node_id, str) or not node_id.strip():
            raise ValueError("node_id tidak valid")

        if type(t_send_ms) is not int or t_send_ms <= 0:
            raise ValueError("t_send harus integer positif")

        if type(sequence_no) is not int or sequence_no < 1:
            raise ValueError("sequence_no harus integer positif")

        if type(suhu) not in (int, float) or not math.isfinite(suhu):
            raise ValueError("suhu harus angka yang valid")

    except (KeyError, ValueError) as error:
        return jsonify({"error": str(error)}), 400

    row = {
        "timestamp_iso": datetime.fromtimestamp(
            t_recv_ms / 1000, tz=timezone.utc
        ).isoformat(),
        "node_id": node_id,
        "protocol": "rest",
        "t_send_ms": t_send_ms,
        "t_recv_ms": t_recv_ms,
        "payload_bytes": len(raw_payload),
        "suhu": suhu,
        "sequence_no": sequence_no,
    }

    # Lock mencegah penulisan bersamaan oleh beberapa request.
    with log_lock:
        with LOG_FILE.open("a", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=COLUMNS)
            writer.writerow(row)

    print(
        f"DITERIMA | node={node_id} | "
        f"seq={sequence_no} | suhu={suhu:.2f} C",
        flush=True,
    )

    return jsonify({
        "status": "ok",
        "node_id": node_id,
        "sequence_no": sequence_no,
        "t_recv_ms": t_recv_ms,
    }), 200


if __name__ == "__main__":
    print(f"Log penerima: {LOG_FILE}", flush=True)
    app.run(
        host="127.0.0.1",
        port=5151,
        debug=False,
        use_reloader=False,
    )