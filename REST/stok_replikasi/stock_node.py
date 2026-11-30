#!/usr/bin/env python3
"""Node stok terreplikasi (Topik 5).

Dua strategi, dipilih lewat perintah reset dari buyers_test.py:
  sync  : primary-backup. Hanya primary yang memutuskan pembelian. Pembelian
          berhasil setelah SEMUA replika membalas.
  async : tiap node memutuskan sendiri dari stok lokalnya, membalas pembeli,
          lalu menyebarkan pembelian ke replika setelah --delay detik.

Stok dihitung dari daftar operasi: stok = stok_awal - jumlah(qty operasi "ok").
Replika dikatakan konsisten bila daftar operasinya sama. Data hanya di memori.

Jalankan:  python stock_node.py --id A --config nodes.json
"""
import argparse
import csv
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import requests
from flask import Flask, jsonify, request

BASE_DIR = Path(__file__).resolve().parent
WRITE_WAIT = 10.0  # batas tunggu antrean tulis di primary (detik)

app = Flask(__name__)

state_lock = threading.RLock()   # melindungi seluruh state di bawah
write_lock = threading.Lock()    # primary mode sync: satu pembelian pada satu waktu
log_lock = threading.Lock()

NODE_ID = ""
PRIMARY = ""
PEERS = {}                       # id -> url replika lain

settings = {
    "run_id": "boot",
    "mode": "sync",
    "initial_stock": 100,
    "repl_delay": 0.0,           # async: tunda sebelum pembelian dikirim
    "net_delay": 0.0,            # simulasi pesan antar-node terlambat
    "repl_timeout": 2.0,         # batas tunggu balasan replika
}
ops = {}                         # op_id -> {"id","qty","origin","status"}
ready_at = {}                    # op_id -> waktu monotonic boleh dikirim
acked = {}                       # peer -> {(op_id, status)} yang sudah diterima peer
synced = False                   # sudah menyamakan data sejak menyala?
isolated = False                 # simulasi putus jaringan antar-node
log_writer = None
log_file = None


def log(event, op_id="", detail=""):
    now = time.time()
    with log_lock:
        log_writer.writerow([
            datetime.fromtimestamp(now).isoformat(timespec="milliseconds"),
            int(now * 1000), settings["run_id"], event, op_id, detail,
        ])
        log_file.flush()
    print(f"{datetime.fromtimestamp(now):%H:%M:%S.%f}"[:-3]
          + f" [{NODE_ID}] {event} {op_id[:8]} {detail}", flush=True)


def http(method, url, **kwargs):
    """Satu koneksi baru tiap pesan, tanpa proxy sistem."""
    with requests.Session() as session:
        session.trust_env = False
        return session.request(method, url, **kwargs)


def current_stock():
    sold = sum(o["qty"] for o in ops.values() if o["status"] == "ok")
    return settings["initial_stock"] - sold


def merge(op, source=None):
    """Gabungkan satu operasi. Status "aborted" selalu menang atas "ok".
    Harus dipanggil sambil memegang state_lock."""
    current = ops.get(op["id"])
    if current is None:
        ops[op["id"]] = dict(op)
        ready_at[op["id"]] = time.monotonic()
    elif op["status"] == "aborted" and current["status"] == "ok":
        current["status"] = "aborted"
        ready_at[op["id"]] = time.monotonic()
    if source in acked:
        acked[source].add((op["id"], op["status"]))


def send_ops(peer, batch, run_id):
    """Kirim operasi ke satu replika. True bila replika mengonfirmasi."""
    if isolated:
        time.sleep(settings["repl_timeout"])
        return False
    try:
        response = http(
            "POST", PEERS[peer] + "/replicate",
            json={"from": NODE_ID, "run_id": run_id, "ops": batch},
            timeout=settings["repl_timeout"],
        )
        return response.status_code == 200
    except requests.RequestException:
        return False


def replicator(peer):
    """Thread latar per replika: kirim (dan ulangi) operasi yang belum sampai."""
    failing = False
    while True:
        time.sleep(0.01)
        now = time.monotonic()
        with state_lock:
            run_id = settings["run_id"]
            batch = [
                dict(o) for i, o in ops.items()
                if (i, o["status"]) not in acked[peer] and now >= ready_at[i]
            ]
        if not batch or isolated:
            continue
        if send_ops(peer, batch, run_id):
            with state_lock:
                if settings["run_id"] == run_id:
                    acked[peer].update((o["id"], o["status"]) for o in batch)
            log("terkirim", "", f"ke={peer} jumlah={len(batch)}")
            failing = False
        else:
            if not failing:
                log("kirim_gagal", "", f"ke={peer}, diulang terus")
            failing = True
            time.sleep(0.5)


def catch_up():
    """Saat baru menyala, ambil data dari semua replika sebelum menerima pembelian."""
    global synced
    waiting = set(PEERS)
    while waiting and not synced:
        for peer in list(waiting):
            if isolated:
                break
            try:
                response = http("GET", PEERS[peer] + "/ops", timeout=2)
                response.raise_for_status()
                remote = response.json()
            except (requests.RequestException, ValueError):
                continue
            with state_lock:
                if synced:       # sudah di-reset oleh klien uji
                    return
                remote_settings = remote["settings"]
                if remote_settings["run_id"] != "boot":
                    if remote_settings["run_id"] != settings["run_id"]:
                        clear_data()
                        settings.update(remote_settings)
                    for op in remote["ops"]:
                        merge(op, peer)
            waiting.discard(peer)
        if waiting:
            time.sleep(0.5)
    with state_lock:
        was_synced, synced = synced, True
    if not was_synced:
        log("siap", "", f"stok={current_stock()} mode={settings['mode']}")


def clear_data():
    ops.clear()
    ready_at.clear()
    for sent in acked.values():
        sent.clear()


def reply(code, result, op_id, **extra):
    with state_lock:
        body = {"result": result, "op_id": op_id, "node": NODE_ID,
                "stock": current_stock(), **extra}
    return jsonify(body), code


@app.post("/buy")
def buy():
    data = request.get_json(silent=True) or {}
    op_id, qty = data.get("op_id"), data.get("qty", 1)
    if not isinstance(op_id, str) or not op_id or type(qty) is not int or qty < 1:
        return jsonify({"result": "permintaan_tidak_valid"}), 400

    forwarded_by = request.headers.get("X-Forwarded-By")
    if forwarded_by:
        if isolated:
            time.sleep(settings["repl_timeout"] + 0.2)
            return reply(503, "terisolasi", op_id)
        time.sleep(settings["net_delay"])

    if not synced:
        return reply(503, "belum_sinkron", op_id)

    if settings["mode"] == "sync" and NODE_ID != PRIMARY:
        if forwarded_by:
            return reply(503, "bukan_primary", op_id)
        return forward_to_primary(op_id, qty)

    with state_lock:
        if op_id in ops:   # permintaan diulang: jawab sama, jangan potong dua kali
            ok = ops[op_id]["status"] == "ok"
            return reply(200 if ok else 503, "berhasil" if ok else "replikasi_gagal", op_id)

    if settings["mode"] == "sync":
        return buy_sync(op_id, qty)
    return buy_async(op_id, qty)


def forward_to_primary(op_id, qty):
    if isolated:
        time.sleep(settings["repl_timeout"])
        return reply(503, "primary_tak_terjangkau", op_id)
    try:
        response = http(
            "POST", PEERS[PRIMARY] + "/buy",
            json={"op_id": op_id, "qty": qty},
            headers={"X-Forwarded-By": NODE_ID},
            timeout=WRITE_WAIT + settings["repl_timeout"] + settings["net_delay"] + 3,
        )
        body = response.json()
    except (requests.RequestException, ValueError):
        log("teruskan_gagal", op_id)
        return reply(503, "primary_tak_terjangkau", op_id)
    body["via"] = NODE_ID
    return jsonify(body), response.status_code


def buy_async(op_id, qty):
    with state_lock:
        if current_stock() < qty:
            return reply(409, "stok_habis", op_id)
        merge({"id": op_id, "qty": qty, "origin": NODE_ID, "status": "ok"})
        ready_at[op_id] = time.monotonic() + settings["repl_delay"]
    log("jual_async", op_id, f"stok_lokal={current_stock()}")
    return reply(200, "berhasil", op_id)


def buy_sync(op_id, qty):
    if not write_lock.acquire(timeout=WRITE_WAIT):
        return reply(503, "antrean_penuh", op_id)
    try:
        with state_lock:
            run_id = settings["run_id"]
            if current_stock() < qty:
                return reply(409, "stok_habis", op_id)
        op = {"id": op_id, "qty": qty, "origin": NODE_ID, "status": "ok"}

        peers = list(PEERS)
        with ThreadPoolExecutor(max_workers=max(1, len(peers))) as pool:
            results = list(pool.map(lambda p: send_ops(p, [op], run_id), peers))

        with state_lock:
            if settings["run_id"] != run_id:
                return reply(503, "direset", op_id)
            success = all(results)
            if not success:
                # Replika yang terlanjur menerima akan diberi tahu "aborted"
                # oleh thread replicator.
                op["status"] = "aborted"
            merge(op)
            if success:
                for peer in peers:
                    acked[peer].add((op_id, "ok"))
        if success:
            log("jual_sync", op_id, f"stok={current_stock()}")
            return reply(200, "berhasil", op_id)
        log("batal_sync", op_id, "replika tidak membalas")
        return reply(503, "replikasi_gagal", op_id)
    finally:
        write_lock.release()


@app.post("/replicate")
def replicate():
    if isolated:
        time.sleep(settings["repl_timeout"] + 0.2)
        return jsonify({"error": "terisolasi"}), 503
    time.sleep(settings["net_delay"])
    data = request.get_json()
    with state_lock:
        if data["run_id"] != settings["run_id"]:
            return jsonify({"error": "run_id berbeda"}), 409
        new = [o for o in data["ops"]
               if o["id"] not in ops or ops[o["id"]]["status"] != o["status"]]
        for op in data["ops"]:
            merge(op, data["from"])
    if new:
        log("terima", new[0]["id"],
            f"dari={data['from']} jumlah={len(new)} stok={current_stock()}")
    return jsonify({"ok": True})


@app.get("/ops")
def get_ops():
    if isolated:
        return jsonify({"error": "terisolasi"}), 503
    with state_lock:
        return jsonify({"settings": dict(settings), "ops": list(ops.values())})


@app.get("/stock")
def stock():
    with state_lock:
        return jsonify({
            "node": NODE_ID, "stock": current_stock(), "primary": PRIMARY,
            "synced": synced, "isolated": isolated, **settings,
            "ops": {i: o["status"] for i, o in ops.items()},
        })


@app.post("/admin/reset")
def reset():
    global synced, isolated
    data = request.get_json()
    if data.get("mode") not in ("sync", "async"):
        return jsonify({"error": "mode harus sync atau async"}), 400
    with state_lock:
        clear_data()
        settings.update({k: data[k] for k in settings if k in data})
        synced, isolated = True, False
    log("reset", "", json.dumps(settings))
    return jsonify({"ok": True})


@app.post("/admin/isolate")
def isolate():
    global isolated
    isolated = bool(request.get_json().get("isolated"))
    log("isolasi", "", "PUTUS" if isolated else "TERSAMBUNG")
    return jsonify({"ok": True, "isolated": isolated})


@app.post("/admin/crash")
def crash():
    log("crash", "", "proses dimatikan paksa oleh klien uji")
    threading.Timer(0.1, os._exit, args=(1,)).start()
    return jsonify({"ok": True})


def main():
    global NODE_ID, PRIMARY, log_writer, log_file
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True, help="ID node, mis. A atau B")
    parser.add_argument("--config", default=str(BASE_DIR / "nodes.json"))
    parser.add_argument("--host", default="0.0.0.0")
    args = parser.parse_args()

    config = json.loads(Path(args.config).read_text(encoding="utf-8-sig"))
    nodes = config["nodes"]
    if args.id not in nodes:
        parser.error(f"--id {args.id} tidak ada di {args.config}: {list(nodes)}")
    NODE_ID, PRIMARY = args.id, config["primary"]
    PEERS.update({i: u.rstrip("/") for i, u in nodes.items() if i != NODE_ID})
    acked.update({peer: set() for peer in PEERS})
    port = urlparse(nodes[NODE_ID]).port

    log_dir = BASE_DIR / "logs"
    log_dir.mkdir(exist_ok=True)
    path = log_dir / f"node_{NODE_ID}_{datetime.now():%Y%m%d_%H%M%S}.csv"
    log_file = path.open("w", newline="", encoding="utf-8")
    log_writer = csv.writer(log_file)
    log_writer.writerow(["waktu", "t_ms", "run_id", "event", "op_id", "detail"])

    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    print(f"Node {NODE_ID} | port {port} | primary {PRIMARY} | PID {os.getpid()}")
    print(f"Replika lain: {PEERS}")
    print(f"Log: {path}")
    print("Menunggu replika lain untuk menyamakan data...", flush=True)

    for peer in PEERS:
        threading.Thread(target=replicator, args=(peer,), daemon=True).start()
    threading.Thread(target=catch_up, daemon=True).start()
    app.run(host=args.host, port=port, threaded=True, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
