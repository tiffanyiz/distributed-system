#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
P4 - Benchmark: lock pesimistik (zk.Lock) vs optimistik (CAS version znode) vs tanpa kontrol.

Setiap worker = thread dengan KazooClient (sesi ZooKeeper) sendiri. Tiap worker menambah
counter +1 sebanyak --ops kali. Di antara baca dan tulis ada "kerja" selama --think-ms
(meniru sleep() pada klien1.py), jadi jendela bentrok sungguh ada.

Metrik: throughput, lost update (expected - final), jumlah retry & conflict rate (CAS),
latensi per operasi (p50/p95).

Contoh:
    python bench_p4.py --workers 1 2 4 8 --ops 50 --think-ms 0 10 --modes none lock cas --repeat 3
Hasil dicetak sebagai tabel dan disimpan ke p4_results.csv.
"""
import argparse
import csv
import threading
import time

from kazoo.client import KazooClient
from kazoo.exceptions import NodeExistsError

from cas_balance import cas_modify

ROOT = "/p4_bench"
COUNTER = ROOT + "/counter"
LOCK = ROOT + "/lock"


def percentile(sorted_vals, q):
    if not sorted_vals:
        return 0.0
    return sorted_vals[min(len(sorted_vals) - 1, int(q * len(sorted_vals)))]


def _worker(make_client, mode, wid, ops, think, barrier, results):
    zk = make_client()
    zk.start()
    lock = zk.Lock(LOCK, "w%d" % wid) if mode == "lock" else None
    latencies, retries, failed = [], 0, 0
    barrier.wait()
    for _ in range(ops):
        t0 = time.perf_counter()
        if mode == "cas":
            r = cas_modify(zk, COUNTER, 1, think=think)
            retries += r["conflicts"]
            failed += 0 if r["ok"] else 1
        elif mode == "lock":
            if not lock.acquire(timeout=300):
                failed += 1
                continue
            try:
                data, _ = zk.get(COUNTER)
                if think:
                    time.sleep(think)
                zk.set(COUNTER, str(int(data) + 1).encode())
            finally:
                lock.release()
        else:                                      # "none": baca-tunda-tulis buta
            data, _ = zk.get(COUNTER)
            if think:
                time.sleep(think)
            zk.set(COUNTER, str(int(data) + 1).encode())
        latencies.append(time.perf_counter() - t0)
    results[wid] = (latencies, retries, failed)
    zk.stop()
    zk.close()


def run_case(make_client, mode, workers, ops, think):
    admin = make_client()
    admin.start()
    admin.ensure_path(ROOT)
    try:
        admin.create(COUNTER, b"0")
    except NodeExistsError:
        admin.set(COUNTER, b"0")

    barrier = threading.Barrier(workers + 1)
    results = {}
    threads = [threading.Thread(target=_worker,
                                args=(make_client, mode, i, ops, think, barrier, results))
               for i in range(workers)]
    for t in threads:
        t.start()
    barrier.wait()
    t0 = time.perf_counter()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - t0

    final = int(admin.get(COUNTER)[0])
    admin.stop()
    admin.close()

    lat = sorted(x for r in results.values() for x in r[0])
    retries = sum(r[1] for r in results.values())
    expected = workers * ops
    done = len(lat)
    return {
        "mode": mode, "workers": workers, "think_ms": round(think * 1000, 1), "ops": expected,
        "elapsed_s": round(elapsed, 3), "throughput_ops_s": round(done / elapsed, 1),
        "final": final, "expected": expected, "lost_updates": expected - final,
        "retries": retries,
        "conflict_rate_pct": round(100.0 * retries / (done + retries), 1) if (done + retries) else 0,
        "lat_p50_ms": round(percentile(lat, 0.50) * 1000, 1),
        "lat_p95_ms": round(percentile(lat, 0.95) * 1000, 1),
    }


COLUMNS = ["run", "mode", "workers", "think_ms", "ops", "elapsed_s", "throughput_ops_s", "final",
           "expected", "lost_updates", "retries", "conflict_rate_pct", "lat_p50_ms", "lat_p95_ms"]


def print_table(rows):
    widths = [max(len(c), *(len(str(r[c])) for r in rows)) for c in COLUMNS]
    line = "  ".join(c.ljust(w) for c, w in zip(COLUMNS, widths))
    print(line)
    print("-" * len(line))
    for r in rows:
        print("  ".join(str(r[c]).ljust(w) for c, w in zip(COLUMNS, widths)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hosts", default="127.0.0.1:2181")
    ap.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4, 8])
    ap.add_argument("--ops", type=int, default=50, help="operasi per worker")
    ap.add_argument("--think-ms", type=float, nargs="+", default=[0, 10])
    ap.add_argument("--modes", nargs="+", default=["none", "lock", "cas"],
                    choices=["none", "lock", "cas"])
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--csv", default="p4_results.csv")
    args = ap.parse_args()

    make_client = lambda: KazooClient(hosts=args.hosts)
    rows = []
    for run in range(1, args.repeat + 1):
        for think_ms in args.think_ms:
            for workers in args.workers:
                for mode in args.modes:
                    row = run_case(make_client, mode, workers, args.ops, think_ms / 1000.0)
                    row["run"] = run
                    rows.append(row)
                    print("run=%d mode=%-4s workers=%d think=%gms -> final=%d/%d  %.1f ops/s"
                          % (run, mode, workers, think_ms, row["final"], row["expected"],
                             row["throughput_ops_s"]), flush=True)

    print()
    print_table(rows)
    with open(args.csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    print("\nTersimpan: %s" % args.csv)


if __name__ == "__main__":
    main()
