import csv
import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

URL = "http://10.212.158.94:5151/suhu"
NODE_ID = "sensor01"
INTERVAL_SECONDS = 1.0
DURATION_SECONDS = 300  # Lima menit.

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
LOG_DIR.mkdir(exist_ok=True)

session_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
LOG_FILE = LOG_DIR / f"rest_sender_{NODE_ID}_{session_id}.csv"

COLUMNS = [
    "timestamp_iso",
    "node_id",
    "protocol",
    "t_send_ms",
    "payload_bytes",
    "suhu",
    "sequence_no",
    "event",
    "detail",
]

# Seed tetap agar rangkaian suhu dapat dibuat ulang.
rng = random.Random(42)

sequence_no = 0
start = time.perf_counter()

print(f"Tujuan: {URL}")
print(f"Log pengirim: {LOG_FILE}")
print("Pengiriman berlangsung lima menit. Ctrl+C untuk berhenti.")

with requests.Session() as session:
    with LOG_FILE.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=COLUMNS)
        writer.writeheader()

        try:
            while time.perf_counter() - start < DURATION_SECONDS:
                cycle_start = time.perf_counter()
                sequence_no += 1

                suhu = round(rng.uniform(25.0, 35.0), 2)
                t_send_ms = time.time_ns() // 1_000_000

                payload = {
                    "node_id": NODE_ID,
                    "t_send": t_send_ms,
                    "suhu": suhu,
                    "sequence_no": sequence_no,
                }

                raw_payload = json.dumps(
                    payload, separators=(",", ":")
                ).encode("utf-8")

                row = {
                    "timestamp_iso": datetime.fromtimestamp(
                        t_send_ms / 1000, tz=timezone.utc
                    ).isoformat(),
                    "node_id": NODE_ID,
                    "protocol": "rest",
                    "t_send_ms": t_send_ms,
                    "payload_bytes": len(raw_payload),
                    "suhu": suhu,
                    "sequence_no": sequence_no,
                }

                # Catat sebelum mencoba mengirim.
                writer.writerow({
                    **row,
                    "event": "attempt",
                    "detail": "",
                })
                file.flush()

                try:
                    response = session.post(
                        URL,
                        data=raw_payload,
                        headers={"Content-Type": "application/json"},
                        timeout=(2, 5),
                    )
                    response.raise_for_status()

                    event = "http_success"
                    detail = str(response.status_code)

                    print(
                        f"BERHASIL | seq={sequence_no} | "
                        f"suhu={suhu:.2f} C | HTTP {response.status_code}"
                    )

                except requests.RequestException as error:
                    event = "error"
                    detail = str(error)
                    print(f"GAGAL | seq={sequence_no} | {error}")

                writer.writerow({
                    **row,
                    "event": event,
                    "detail": detail,
                })
                file.flush()

                elapsed = time.perf_counter() - cycle_start
                remaining = DURATION_SECONDS - (
                    time.perf_counter() - start
                )

                time.sleep(
                    max(0.0, min(INTERVAL_SECONDS - elapsed, remaining))
                )

        except KeyboardInterrupt:
            print("\nPengiriman dihentikan oleh pengguna.")

print(f"Selesai. Jumlah percobaan pengiriman: {sequence_no}")