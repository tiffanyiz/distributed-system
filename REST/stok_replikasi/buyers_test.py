#!/usr/bin/env python3
"""Klien uji Topik 5: pembeli, pengukur waktu, pemicu gangguan, dan audit.

Semua waktu diukur dengan satu jam (jam komputer yang menjalankan skrip ini),
sehingga selisih jam antar-laptop tidak memengaruhi hasil.

Perintah:
  status    cek semua node dan waktu pulang-pergi (RTT)
  reset     kosongkan data dan atur mode
  latency   pembelian satu per satu: latensi, stale read, waktu konvergen
  rush      banyak pembeli berebut stok: overselling
  failure   pembelian terus-menerus dengan putus jaringan / node mati
  audit     cocokkan CSV pembelian dengan data akhir semua node
  matrix    jalankan seluruh skenario normal berulang kali

Contoh:  python buyers_test.py --config nodes.json rush --mode async --delay 0.5
"""
import argparse
import csv
import json
import math
import random
import statistics
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests

BASE_DIR = Path(__file__).resolve().parent
RESULT_DIR = BASE_DIR / "results"
BUY_TIMEOUT = 30

DETAIL_COLUMNS = ["op_id", "target", "t_kirim_s", "waktu", "status_http", "hasil",
                  "latensi_ms", "stale", "konvergen_ms"]
SUMMARY_COLUMNS = [
    "waktu", "skenario", "label", "mode", "delay_s", "netdelay_s", "stok_awal",
    "percobaan", "berhasil", "stok_habis", "gagal", "oversell", "hilang",
    "tak_dikonfirmasi", "konsisten", "stok_akhir",
    "lat_mean_ms", "lat_p50_ms", "lat_p95_ms",
    "lat_primary_ms", "lat_nonprimary_ms",
    "stale_persen", "konvergen_mean_ms", "konvergen_p95_ms", "detail_csv",
]

NODES = {}
PRIMARY = ""


def http(method, url, **kwargs):
    with requests.Session() as session:
        session.trust_env = False
        return session.request(method, url, **kwargs)


def get_state(node, timeout=2.0):
    try:
        response = http("GET", NODES[node] + "/stock", timeout=timeout)
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        return None


def all_states():
    with ThreadPoolExecutor(max_workers=len(NODES)) as pool:
        return dict(zip(NODES, pool.map(get_state, NODES)))


def admin(node, path, body=None):
    response = http("POST", NODES[node] + "/admin/" + path, json=body or {}, timeout=5)
    response.raise_for_status()


def reset_cluster(mode, stock, delay=0.0, netdelay=0.0, timeout=2.0):
    body = {"run_id": uuid.uuid4().hex[:8], "mode": mode, "initial_stock": stock,
            "repl_delay": delay, "net_delay": netdelay, "repl_timeout": timeout}
    try:
        for node in NODES:
            admin(node, "reset", body)
    except requests.RequestException as error:
        raise SystemExit(f"Reset gagal di node {node}: {error}\nPastikan semua node hidup.")
    time.sleep(0.5)


def buy(target, start):
    """Satu pembelian. Mengembalikan satu baris data."""
    op_id = uuid.uuid4().hex
    sent = time.perf_counter()
    row = {"op_id": op_id, "target": target, "t_kirim_s": round(sent - start, 3),
           "waktu": datetime.now().isoformat(timespec="milliseconds"),
           "stale": "", "konvergen_ms": ""}
    try:
        response = http("POST", NODES[target] + "/buy",
                        json={"op_id": op_id, "qty": 1}, timeout=BUY_TIMEOUT)
        row["status_http"] = response.status_code
        row["hasil"] = response.json().get("result", "?")
    except requests.Timeout:
        row["status_http"], row["hasil"] = 0, "timeout"
    except (requests.RequestException, ValueError):
        row["status_http"], row["hasil"] = 0, "tak_terhubung"
    row["latensi_ms"] = round((time.perf_counter() - sent) * 1000, 2)
    return row


def wait_converged(limit):
    """Tunggu sampai semua node hidup dan daftar operasinya sama."""
    deadline = time.perf_counter() + limit
    while True:
        states = all_states()
        values = list(states.values())
        if all(values) and all(
            v["ops"] == values[0]["ops"] and v["run_id"] == values[0]["run_id"]
            for v in values
        ):
            return states, time.perf_counter()
        if time.perf_counter() > deadline:
            return states, None
        time.sleep(0.01)


def mean(values):
    return round(statistics.fmean(values), 2) if values else ""


def percentile(values, p):
    if not values:
        return ""
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)], 2)


def audit_rows(rows, states):
    """Bandingkan jawaban yang diterima pembeli dengan data akhir node."""
    alive = [s for s in states.values() if s]
    if not alive:
        return {"konsisten": False}
    final = {}
    for state in alive:
        for op_id, status in state["ops"].items():
            if final.get(op_id) != "aborted":
                final[op_id] = status
    confirmed = {r["op_id"] for r in rows if str(r["status_http"]) == "200"}
    attempted = {r["op_id"] for r in rows}
    initial = alive[0]["initial_stock"]
    return {
        "stok_awal": initial,
        "berhasil": len(confirmed),
        "oversell": max(0, len(confirmed) - initial),
        # dikonfirmasi ke pembeli, tetapi tidak ada di data akhir
        "hilang": sum(final.get(i) != "ok" for i in confirmed),
        # stok terpotong, tetapi pembeli tidak menerima konfirmasi
        "tak_dikonfirmasi": sum(final.get(i) == "ok" for i in attempted - confirmed),
        "konsisten": len(alive) == len(states) and all(s["ops"] == alive[0]["ops"] for s in alive),
        "stok_akhir": " ".join(
            f"{n}={s['stock'] if s else 'mati'}" for n, s in states.items()),
    }


def save(scenario, args, rows, extra):
    RESULT_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    detail = RESULT_DIR / f"{scenario}_{args.mode}_{stamp}.csv"
    with detail.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=DETAIL_COLUMNS)
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: r["t_kirim_s"]))

    ok = [r["latensi_ms"] for r in rows if r["status_http"] == 200]
    summary = {
        "waktu": datetime.now().isoformat(timespec="seconds"),
        "skenario": scenario, "label": args.label, "mode": args.mode,
        "delay_s": args.delay, "netdelay_s": args.netdelay,
        "percobaan": len(rows),
        "stok_habis": sum(r["status_http"] == 409 for r in rows),
        "gagal": sum(r["status_http"] not in (200, 409) for r in rows),
        "lat_mean_ms": mean(ok), "lat_p50_ms": percentile(ok, 50),
        "lat_p95_ms": percentile(ok, 95),
        "lat_primary_ms": mean([r["latensi_ms"] for r in rows
                                if r["status_http"] == 200 and r["target"] == PRIMARY]),
        "lat_nonprimary_ms": mean([r["latensi_ms"] for r in rows
                                   if r["status_http"] == 200 and r["target"] != PRIMARY]),
        "detail_csv": detail.name, **extra,
    }
    path = RESULT_DIR / "ringkasan.csv"
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=SUMMARY_COLUMNS)
        if new:
            writer.writeheader()
        writer.writerow(summary)

    print("\n--- Ringkasan ---")
    for key in SUMMARY_COLUMNS:
        if summary.get(key, "") != "":
            print(f"{key:30s} {summary[key]}")
    print(f"Detail: {detail}")
    return summary


def cmd_status(args):
    for node, url in NODES.items():
        times, state = [], None
        for _ in range(10):
            start = time.perf_counter()
            state = get_state(node)
            if state is None:
                break
            times.append((time.perf_counter() - start) * 1000)
        if state is None:
            print(f"{node} {url}: TIDAK TERJANGKAU")
            continue
        print(f"{node} {url}: stok={state['stock']} mode={state['mode']} "
              f"operasi={len(state['ops'])} siap={state['synced']} "
              f"terisolasi={state['isolated']} RTT median={statistics.median(times):.1f} ms")


def cmd_reset(args):
    reset_cluster(args.mode, args.stock, args.delay, args.netdelay, args.timeout)
    cmd_status(args)


def cmd_latency(args):
    stock = args.stock or args.n + 10
    reset_cluster(args.mode, stock, args.delay, args.netdelay, args.timeout)
    targets = args.target.split(",") if args.target else list(NODES)
    rows, start = [], time.perf_counter()
    for i in range(args.n):
        row = buy(targets[i % len(targets)], start)
        confirmed = time.perf_counter()
        if row["status_http"] == 200:
            deadline = confirmed + args.delay + 15
            first = True
            while time.perf_counter() < deadline:
                states = all_states()
                have = all(s and s["ops"].get(row["op_id"]) == "ok" for s in states.values())
                if first:   # stale read: ada replika yang belum tahu tepat setelah konfirmasi
                    row["stale"] = int(not have)
                    first = False
                if have:
                    row["konvergen_ms"] = round((time.perf_counter() - confirmed) * 1000, 2)
                    break
                time.sleep(0.005)
        rows.append(row)
        print(f"{i + 1:3d}/{args.n} {row['target']} {row['hasil']:12s} "
              f"latensi={row['latensi_ms']:8.2f} ms konvergen={row['konvergen_ms']} ms")
    states, _ = wait_converged(args.delay + 15)
    stale = [r["stale"] for r in rows if r["stale"] != ""]
    conv = [r["konvergen_ms"] for r in rows if r["konvergen_ms"] != ""]
    return save("latency", args, rows, {
        **audit_rows(rows, states),
        "stale_persen": round(100 * statistics.fmean(stale), 1) if stale else "",
        "konvergen_mean_ms": mean(conv), "konvergen_p95_ms": percentile(conv, 95),
    })


def cmd_rush(args):
    reset_cluster(args.mode, args.stock, args.delay, args.netdelay, args.timeout)
    rng = random.Random(args.seed)
    offsets = sorted(rng.uniform(0, args.spread) for _ in range(args.buyers))
    targets = args.target.split(",") if args.target else list(NODES)
    start = time.perf_counter() + 0.5
    done = []

    everywhere = {}          # op_id -> waktu pertama terlihat di SEMUA node
    stop = threading.Event()

    def monitor():
        while not stop.is_set():
            states = list(all_states().values())
            now = time.perf_counter()
            if all(states):
                common = set.intersection(*(
                    {i for i, status in s["ops"].items() if status == "ok"}
                    for s in states))
                for op_id in common:
                    everywhere.setdefault(op_id, now)
            time.sleep(0.02)

    def buyer(i):
        time.sleep(max(0.0, start + offsets[i] - time.perf_counter()))
        row = buy(targets[i % len(targets)], start)
        done.append((time.perf_counter(), row))
        return row

    watcher = threading.Thread(target=monitor, daemon=True)
    watcher.start()
    print(f"{args.buyers} pembeli, stok {args.stock}, datang dalam {args.spread} detik...")
    with ThreadPoolExecutor(max_workers=args.buyers) as pool:
        rows = list(pool.map(buyer, range(args.buyers)))
    states, _ = wait_converged(args.delay + 30)
    time.sleep(0.1)          # beri monitor satu putaran terakhir
    stop.set()
    watcher.join()
    for confirmed, row in done:
        if row["status_http"] == 200 and row["op_id"] in everywhere:
            lag = max(0.0, everywhere[row["op_id"]] - confirmed)
            row["konvergen_ms"] = round(lag * 1000, 2)
    conv = [r["konvergen_ms"] for r in rows if r["konvergen_ms"] != ""]
    return save("rush", args, rows, {
        **audit_rows(rows, states),
        "konvergen_mean_ms": mean(conv), "konvergen_p95_ms": percentile(conv, 95)})


def cmd_failure(args):
    if not args.no_reset:
        reset_cluster(args.mode, args.stock, args.delay, args.netdelay, args.timeout)
    else:
        state = next((s for s in all_states().values() if s), None)
        if state is None:
            raise SystemExit("Tidak ada node yang terjangkau.")
        args.mode, args.delay, args.netdelay = (
            state["mode"], state["repl_delay"], state["net_delay"])
    targets = args.target.split(",") if args.target else list(NODES)
    start = time.perf_counter()
    rows, threads = [], []

    def event(name, action):
        stamp = f"t={time.perf_counter() - start:6.2f} s"
        try:
            action()
            print(f"=== {stamp} {name}\n", end="")
        except requests.RequestException as error:
            print(f"=== {stamp} {name} GAGAL: {error}\n", end="")

    timers = []
    if args.partition:
        timers.append(threading.Timer(args.at, event, (
            f"jaringan node {args.partition} DIPUTUS",
            lambda: admin(args.partition, "isolate", {"isolated": True}))))
        timers.append(threading.Timer(args.heal, event, (
            f"jaringan node {args.partition} DISAMBUNG",
            lambda: admin(args.partition, "isolate", {"isolated": False}))))
    if args.crash:
        timers.append(threading.Timer(args.at, event, (
            f"node {args.crash} DIMATIKAN (jalankan lagi secara manual)",
            lambda: admin(args.crash, "crash"))))
    for timer in timers:
        timer.start()

    def one(target):
        row = buy(target, start)
        rows.append(row)
        print(f"t={row['t_kirim_s']:6.2f} s {target} {row['hasil']:22s} "
              f"{row['latensi_ms']:9.1f} ms\n", end="")

    i = 0
    try:
        while i * args.interval < args.duration:
            time.sleep(max(0.0, start + i * args.interval - time.perf_counter()))
            thread = threading.Thread(target=one, args=(targets[i % len(targets)],))
            thread.start()
            threads.append(thread)
            i += 1
    except KeyboardInterrupt:
        print("Pengiriman dihentikan.")
    for thread in threads:
        thread.join()
    for timer in timers:
        timer.join()

    print("\nPer node:")
    for target in targets:
        mine = sorted((r for r in rows if r["target"] == target), key=lambda r: r["t_kirim_s"])
        bad = [r["t_kirim_s"] for r in mine if r["status_http"] not in (200, 409)]
        info = f"gagal pertama t={bad[0]} s, gagal terakhir t={bad[-1]} s" if bad else "tanpa gagal"
        print(f"  {target}: berhasil={sum(r['status_http'] == 200 for r in mine)} "
              f"gagal={len(bad)} ({info})")

    print(f"\nMenunggu semua node hidup dan datanya sama (maks {args.wait} s)...")
    states, converged = wait_converged(args.wait)
    if converged is None:
        print("BELUM konsisten. Hidupkan/sambungkan node, lalu jalankan perintah audit.")
    return save("failure", args, rows, audit_rows(rows, states))


def cmd_audit(args):
    rows = []
    for name in args.files:
        with open(name, newline="", encoding="utf-8") as file:
            rows.extend(csv.DictReader(file))
    states, _ = wait_converged(args.wait)
    result = audit_rows(rows, states)
    print(f"File: {len(args.files)}, percobaan: {len(rows)}")
    for key, value in result.items():
        print(f"{key:20s} {value}")


def cmd_matrix(args):
    def run(func, **values):
        base = dict(label=args.label, delay=0.0, netdelay=0.0, timeout=2.0,
                    target="", stock=0)
        base.update(values)
        print(f"\n########## {func.__name__} {values}")
        func(argparse.Namespace(**base))

    for r in range(args.repeat):
        print(f"\n=============== ULANGAN {r + 1}/{args.repeat} ===============")
        # S1: kondisi normal
        run(cmd_latency, mode="sync", n=args.n)
        for delay in (0.0, 0.5, 2.0):
            run(cmd_latency, mode="async", n=args.n, delay=delay)
        # S2: pesan antar-node terlambat
        for netdelay in (0.05, 0.2):
            for mode in ("sync", "async"):
                run(cmd_latency, mode=mode, n=args.n, netdelay=netdelay)
        # S3: berebut stok
        rush = dict(stock=20, buyers=40, spread=4.0, seed=42 + r)
        run(cmd_rush, mode="sync", **rush)
        for delay in (0.0, 0.1, 0.5, 1.0, 2.0, 5.0):
            run(cmd_rush, mode="async", delay=delay, **rush)
    print(f"\nSelesai. Rekap: {RESULT_DIR / 'ringkasan.csv'}")


def main():
    global PRIMARY
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(BASE_DIR / "nodes.json"))
    parser.add_argument("--url", action="append", default=[], metavar="ID=URL",
                        help="ganti alamat satu node, mis. B=http://127.0.0.1:5002")
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name, func, run_options=True):
        p = sub.add_parser(name)
        p.set_defaults(func=func)
        if run_options:
            p.add_argument("--mode", choices=["sync", "async"], default="sync")
            p.add_argument("--delay", type=float, default=0.0, help="tunda replikasi async (s)")
            p.add_argument("--netdelay", type=float, default=0.0, help="keterlambatan pesan antar-node (s)")
            p.add_argument("--timeout", type=float, default=2.0, help="timeout replikasi (s)")
            p.add_argument("--target", default="", help="node tujuan pembeli, mis. A atau A,B")
            p.add_argument("--label", default="", help="catatan, mis. wifi-hotspot")
        return p

    command("status", cmd_status, False)
    command("reset", cmd_reset).add_argument("--stock", type=int, default=100)

    p = command("latency", cmd_latency)
    p.add_argument("--n", type=int, default=30)
    p.add_argument("--stock", type=int, default=0)

    p = command("rush", cmd_rush)
    p.add_argument("--stock", type=int, default=20)
    p.add_argument("--buyers", type=int, default=40)
    p.add_argument("--spread", type=float, default=4.0, help="rentang kedatangan pembeli (s)")
    p.add_argument("--seed", type=int, default=42)

    p = command("failure", cmd_failure)
    p.add_argument("--stock", type=int, default=30)
    p.add_argument("--duration", type=float, default=40)
    p.add_argument("--interval", type=float, default=0.5)
    p.add_argument("--partition", help="node yang jaringannya diputus (simulasi)")
    p.add_argument("--crash", help="node yang dimatikan paksa")
    p.add_argument("--at", type=float, default=10, help="detik gangguan dimulai")
    p.add_argument("--heal", type=float, default=25, help="detik jaringan disambung lagi")
    p.add_argument("--wait", type=float, default=60)
    p.add_argument("--no-reset", action="store_true")

    p = command("audit", cmd_audit, False)
    p.add_argument("files", nargs="+")
    p.add_argument("--wait", type=float, default=30)

    p = command("matrix", cmd_matrix, False)
    p.add_argument("--repeat", type=int, default=3)
    p.add_argument("--n", type=int, default=30)
    p.add_argument("--label", default="")

    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text(encoding="utf-8-sig"))
    NODES.update({i: u.rstrip("/") for i, u in config["nodes"].items()})
    for item in args.url:
        node, _, url = item.partition("=")
        if node not in NODES or not url:
            parser.error(f"--url tidak valid: {item}")
        NODES[node] = url.rstrip("/")
    PRIMARY = config["primary"]
    args.func(args)


if __name__ == "__main__":
    main()
